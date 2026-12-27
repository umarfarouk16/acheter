"""
staff.py — who is signed in, and what their role allows.
The same file is used by all five services. Change one, copy it to the others.

On AWS, staff sign in through Amazon Cognito with their own account and an
authenticator app. Without COGNITO_USER_POOL_ID, as on your computer, there is
one shared admin login instead.

A role is checked on the server for every request. Pages that a service does
not list are for admins only, so a forgotten page is closed, not open.
"""

import base64, functools, hashlib, hmac, html, json, logging, os, secrets, time
import urllib.error, urllib.request
from urllib.parse import quote, urlencode, urlsplit

from flask import Response, g, jsonify, redirect, request, session

log = logging.getLogger("acheter-staff")

POOL_ID       = os.getenv("COGNITO_USER_POOL_ID", "").strip()
CLIENT_ID     = os.getenv("COGNITO_CLIENT_ID", "").strip()
CLIENT_SECRET = os.getenv("COGNITO_CLIENT_SECRET", "").strip()
ENABLED       = bool(POOL_ID)
# COGNITO_ISSUER is only set by the tests
ISSUER = os.getenv("COGNITO_ISSUER") or f"https://cognito-idp.{POOL_ID.split('_')[0]}.amazonaws.com/{POOL_ID}"

ROLES = ("admin", "warehouse", "support", "viewer")  # highest first; Cognito groups with these names
ANYONE = ROLES
SESSION_SECONDS = 3600  # a removed account or changed role takes effect within this time

if ENABLED and not (CLIENT_ID and CLIENT_SECRET):
    raise RuntimeError("Set COGNITO_CLIENT_ID and COGNITO_CLIENT_SECRET, or remove COGNITO_USER_POOL_ID")


def same(a, b):
    return hmac.compare_digest(a.encode(), b.encode())


# ── Who is signed in ─────────────────────────────────────────────────────────
def signed_in():
    """The Cognito account of this visitor as {"name", "role"}, or None."""
    person = session.get("staff") if ENABLED else None
    return person if person and person["until"] > time.time() else None


def may(person, roles):
    return bool(person) and (person["role"] == "admin" or person["role"] in roles)


def from_other_site():
    """Browsers send cookies and Basic logins by themselves, so refuse forms posted from
    other addresses. SameSite cookies do not cover the other subdomains of our own domain."""
    origin = request.headers.get("Origin")
    return request.method not in ("GET", "HEAD", "OPTIONS") and origin and urlsplit(origin).netloc != request.host


def check_role(person, roles):
    """None when this person may go on, otherwise the answer to send."""
    if from_other_site():
        return jsonify({"error": "Cross-site request refused"}), 403
    if may(person, roles):
        return None
    if request.is_json or request.path.startswith("/api/"):
        return jsonify({"error": "Your role does not allow this"}), 403
    return page(403, "Not allowed", f"Your role ({person['role']}) does not allow this. Ask an admin if you need it.")


def guard(roles, realm):
    """Protects a dashboard: Cognito on AWS, the shared admin login elsewhere."""
    if ENABLED:
        person = signed_in()
        if not person:
            return ask_to_sign_in()
    else:
        login = request.authorization
        if not (login and login.type == "basic"
                and same(login.username or "", os.getenv("ADMIN_USERNAME") or "admin")
                and same(login.password or "", os.getenv("ADMIN_PASSWORD") or "changeme")):
            return Response("Login required", 401, {"WWW-Authenticate": f'Basic realm="{realm}"'})
        person = {"name": login.username, "role": "admin"}
    g.staff = person
    return check_role(person, roles)


def ask_to_sign_in():
    if request.method == "GET" and not request.is_json and not request.path.startswith("/api/"):
        return redirect("/auth/login?next=" + quote(request.full_path.rstrip("?"), safe=""))
    if request.is_json or request.path.startswith("/api/"):
        return jsonify({"error": "Unauthorized"}), 401
    return page(401, "Signed out", "Nothing was saved, because your session has ended. Sign in, then try again.")


def hide_customers(rows, fields, roles):
    """Blanks customer details for people whose role does not include them."""
    if may(g.get("staff"), roles):
        return rows
    return [{k: "Hidden" if k in fields and v else v for k, v in row.items()} for row in rows]


def page(status, title, text):
    link = '<p><a href="/auth/login">Sign in</a></p>' if not signed_in() else (
        '<p><a href="/">Dashboard</a></p><form method="post" action="/auth/logout"><button>Sign out</button></form>')
    return Response(f"""<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/><title>{html.escape(title)} — Acheter</title>
<style>body{{font:16px/1.5 'Helvetica Neue',Arial,sans-serif;color:#141414;max-width:420px;margin:12vh auto;padding:0 20px}}
h1{{font-size:26px}}a{{color:inherit}}button{{height:44px;padding:0 20px;background:#141414;color:#fff;border:0;border-radius:3px;font:inherit;font-weight:700;cursor:pointer}}</style>
</head><body><h1>{html.escape(title)}</h1><p>{html.escape(text)}</p>{link if ENABLED else ''}</body></html>""", status)


# ── Signing in with Cognito ──────────────────────────────────────────────────
def _fetch(url, form=None):
    req = urllib.request.Request(url, urlencode(form).encode() if form else None)
    if form:
        login = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
        req.add_header("Authorization", f"Basic {login}")
    with urllib.request.urlopen(req, timeout=5) as res:
        return json.load(res)


@functools.lru_cache(maxsize=1)  # failures are not cached
def _endpoints():
    found = _fetch(f"{ISSUER}/.well-known/openid-configuration")
    return found["authorization_endpoint"], found["token_endpoint"]


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _read_id_token(token, nonce):
    """Returns the claims of an ID token, or raises ValueError.

    The token comes straight from Cognito over verified HTTPS, never through the
    browser, so OpenID Connect allows that connection to stand in for checking
    the signature (Core 1.0, section 3.1.3.7). Do not use this for any other token.
    """
    body = token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    if (claims.get("iss") != ISSUER or claims.get("aud") != CLIENT_ID or claims.get("token_use") != "id"
            or claims.get("exp", 0) <= time.time() or not same(str(claims.get("nonce", "")), nonce)):
        raise ValueError("the ID token is not meant for this sign-in")
    return claims


def _callback_url():
    # Cognito refuses any address that is not on its list, so a forged Host header leads nowhere
    return f"https://{request.host}/auth/callback"


def _login():
    try:
        authorize, _ = _endpoints()
    except (OSError, ValueError, KeyError) as e:
        log.error("Cognito cannot be reached: %s", e)
        return page(503, "Sign-in unavailable", "The sign-in service did not respond. Try again in a few minutes.")
    target = request.args.get("next", "")
    # Only paths on this site, never links to other sites
    if not target.startswith("/") or target.startswith("//") or "\\" in target or any(ord(c) < 32 for c in target):
        target = "/"
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    session["signing_in"] = {"state": state, "nonce": nonce, "verifier": verifier, "next": target[:500]}
    return redirect(authorize + "?" + urlencode({
        "response_type": "code", "client_id": CLIENT_ID, "redirect_uri": _callback_url(),
        "scope": "openid email profile", "state": state, "nonce": nonce, "code_challenge_method": "S256",
        "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest())}))


def _callback():
    started = session.pop("signing_in", None)
    code = request.args.get("code")
    if not started or not code or not same(request.args.get("state", ""), started["state"]):
        return page(400, "Sign-in not finished", "This sign-in link was already used or has expired. Start again.")
    try:
        answer = _fetch(_endpoints()[1], {
            "grant_type": "authorization_code", "code": code, "client_id": CLIENT_ID,
            "redirect_uri": _callback_url(), "code_verifier": started["verifier"]})
        claims = _read_id_token(answer["id_token"], started["nonce"])
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
        log.warning("staff sign-in failed: %s", e)
        return page(502, "Sign-in failed", "The sign-in service did not accept this attempt. Start again.")
    groups = claims.get("cognito:groups") or []
    role = next((r for r in ROLES if r in groups), None)
    session.clear()
    if not role:
        log.warning("staff account %s has no role", claims.get("sub"))
        return page(403, "No role yet", "Your account works, but it has no role. Ask an admin to add you to a group.")
    session["staff"] = {"name": claims.get("email") or claims["sub"], "role": role,
                        "until": int(min(claims["exp"], time.time() + SESSION_SECONDS))}
    log.info("staff account %s signed in as %s", claims.get("sub"), role)
    # nosemgrep: python.flask.security.open-redirect.open-redirect -- checked in _login, kept in the signed cookie
    return redirect(started["next"])


def logout():
    """Signs out here and at Cognito. Other dashboards stay open until their session ends."""
    if from_other_site():
        return jsonify({"error": "Cross-site request refused"}), 403
    session.clear()
    try:
        cognito = _endpoints()[0].removesuffix("/oauth2/authorize")
    except (OSError, ValueError, KeyError):
        return page(200, "Signed out", "You are signed out of this page.")
    return redirect(f"{cognito}/logout?" + urlencode({"client_id": CLIENT_ID, "logout_uri": f"https://{request.host}/"}))


def init(app, service):
    """Adds the sign-in pages, and tells templates who is signed in."""
    @app.context_processor
    def who():
        return {"staff": g.get("staff"), "cognito": ENABLED}

    if not ENABLED:
        return
    if service != "store":  # the store has its own SECRET_KEY
        app.secret_key = hmac.new(CLIENT_SECRET.encode(), f"acheter session {service}".encode(), hashlib.sha256).hexdigest()
    app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
    app.add_url_rule("/auth/login", "staff_login", _login)
    app.add_url_rule("/auth/callback", "staff_callback", _callback)
    app.add_url_rule("/auth/logout", "staff_logout", logout, methods=["POST"])


OPEN_ENDPOINTS = ("staff_login", "staff_callback", "staff_logout")
