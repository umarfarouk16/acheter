"""Checks staff sign-in and roles in all five services, against a stand-in for Amazon Cognito.

Run: python tests/staff_login.py   (uses each service's own .venv when it has one)
"""
import base64, hashlib, http.server, json, os, pathlib, re, subprocess, sys, tempfile, threading, time
from urllib.parse import parse_qs, urlsplit

ROOT = pathlib.Path(__file__).resolve().parent.parent
SERVICES = ("store", "notify", "orders", "warehouse", "payments")

if len(sys.argv) < 2:
    copies = {(ROOT / f"acheter-{s}/staff.py").read_text() for s in SERVICES}
    print("PASS" if len(copies) == 1 else "FAIL", "every service has the same staff.py")
    failed = len(copies) != 1
    runs = {}
    for s in SERVICES:
        venv = ROOT / f"acheter-{s}/.venv/bin/python"
        runs[s] = subprocess.Popen([str(venv) if venv.exists() else sys.executable, __file__, s], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for s, run in runs.items():
        output = run.communicate(timeout=120)[0]
        print(output, end="")
        failed |= run.returncode != 0
    sys.exit(1 if failed else 0)

SERVICE = sys.argv[1]
failures = 0


def check(name, passed, info=""):
    global failures
    failures += not passed
    print("PASS" if passed else "FAIL", f"{SERVICE}: {name}", "" if passed else info)


# ── A stand-in for Cognito ───────────────────────────────────────────────────
CLIENT, SECRET, HOST = "client-1", "client-secret-1", f"{SERVICE}.example.com"
codes = {}  # code -> what the browser was sent with, and the claims to answer


class Cognito(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args): pass

    def answer(self, status, body):
        self.send_response(status); self.end_headers(); self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        self.answer(200, {"authorization_endpoint": ISSUER + "/oauth2/authorize", "token_endpoint": ISSUER + "/oauth2/token"})

    def do_POST(self):
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
        asked, claims = codes.pop(form["code"], (None, None))
        login = "Basic " + base64.b64encode(f"{CLIENT}:{SECRET}".encode()).decode()
        proof = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        if not asked or self.headers["Authorization"] != login or proof != asked["code_challenge"] or form["redirect_uri"] != asked["redirect_uri"]:
            return self.answer(400, {"error": "invalid_grant"})
        part = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
        self.answer(200, {"id_token": f"{part({'alg': 'RS256'})}.{part(claims)}.signature"})


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Cognito)
threading.Thread(target=server.serve_forever, daemon=True).start()
ISSUER = f"http://127.0.0.1:{server.server_port}"

nowhere = {f"{s}_SERVICE_URL": "http://127.0.0.1:1" for s in ("STORE", "NOTIFICATION", "WAREHOUSE", "ORDERS", "PAYMENTS")}
for name in ("MYSQL_HOST", "S3_BUCKET", "ORDER_EMAIL_QUEUE_URL", "ADMIN_PASSWORD"):
    os.environ.pop(name, None)
# No ADMIN_PASSWORD: with Cognito, production must start without the shared password
os.environ.update(nowhere, DATA_DIR=tempfile.mkdtemp(), FLASK_ENV="production", SECRET_KEY="t" * 32, SERVICE_API_KEY="s" * 32, PAYMENTS_API_KEY="k" * 32,
                  COGNITO_USER_POOL_ID="us-east-1_Test", COGNITO_CLIENT_ID=CLIENT, COGNITO_CLIENT_SECRET=SECRET, COGNITO_ISSUER=ISSUER)
os.chdir(ROOT / f"acheter-{SERVICE}")
sys.path.insert(0, os.getcwd())
sys.dont_write_bytecode = True
import app as service  # noqa: E402

app = service.app


def browser():
    return app.test_client()


def go(client, path, method="GET", **k):
    return client.open(path, method=method, base_url=f"https://{HOST}", **k)


def begin(client, path="/auth/login"):
    r = go(client, path)
    return {k: v[0] for k, v in parse_qs(urlsplit(r.headers["Location"]).query).items()}, r


def finish(client, asked, groups=("admin",), **changed):
    claims = {"iss": ISSUER, "aud": CLIENT, "token_use": "id", "exp": time.time() + 3600, "nonce": asked["nonce"],
              "sub": "abc-123", "email": "ann@example.com", "cognito:groups": list(groups)}
    codes["code-1"] = (asked, {**claims, **changed})
    return go(client, f"/auth/callback?code=code-1&state={asked['state']}")


def signed_in(*groups):
    client = browser()
    finish(client, begin(client)[0], groups)
    return client


# ── Signing in ───────────────────────────────────────────────────────────────
c = browser()
r = go(c, "/?a=1")
check("dashboard sends visitors to sign in", r.status_code == 302 and r.headers["Location"] == "/auth/login?next=%2F%3Fa%3D1", r.headers)
check("health needs no sign-in", go(c, "/health").status_code == 200)
check("the shared password no longer works", go(c, "/", auth=("admin", "changeme")).status_code == 302)
asked, r = begin(c, "/auth/login?next=/%3Fa%3D1")
check("sign-in asks Cognito for the right thing", r.headers["Location"].startswith(ISSUER + "/oauth2/authorize?") and asked["redirect_uri"] == f"https://{HOST}/auth/callback"
      and asked["client_id"] == CLIENT and asked["code_challenge_method"] == "S256" and asked["response_type"] == "code", asked)
r = finish(c, asked)
cookie = r.headers.get("Set-Cookie", "")
check("sign-in returns to the page", r.status_code == 302 and r.headers["Location"] == "/?a=1", r.data[:300])
check("session cookie is protected", all(w in cookie for w in ("Secure", "HttpOnly", "SameSite=Lax")), cookie)
r = go(c, "/")
check("dashboard opens and shows who is signed in", r.status_code == 200 and b"ann@example.com (admin)" in r.data, r.status_code)
check("unknown page is a 404, not a refusal", go(c, "/nothing-here").status_code == 404)
for target in ("//evil.example", "https://evil.example", "/\\evil.example", "/%0d%0aX: y"):
    c = browser()
    r = finish(c, begin(c, "/auth/login?next=" + target)[0])
    check(f"next={target} stays on this site", r.headers["Location"] == "/", r.headers["Location"])

for name, changed in {"another app": {"aud": "other"}, "another pool": {"iss": "https://evil.example"}, "an old sign-in": {"nonce": "old"},
                      "an expired token": {"exp": time.time() - 1}, "an access token": {"token_use": "access"}}.items():
    c = browser()
    r = finish(c, begin(c)[0], **changed)
    check(f"token of {name} is refused", r.status_code == 502 and go(c, "/").status_code == 302, r.status_code)
c = browser()
asked, _ = begin(c)
check("wrong state is refused", finish(c, dict(asked, state="x")).status_code == 400 and go(c, "/").status_code == 302)
c = browser()
check("callback without a sign-in is refused", go(c, "/auth/callback?code=code-1&state=x").status_code == 400)
c = browser()
asked, _ = begin(c)
finish(c, asked)
check("a callback works once", finish(c, asked).status_code == 400)
c = browser()
r = finish(c, begin(c)[0], groups=())
check("account without a role gets nothing", r.status_code == 403 and go(c, "/").status_code == 302, r.status_code)
c = browser()
with c.session_transaction(base_url=f"https://{HOST}") as s:
    s["staff"] = {"name": "x", "role": "admin", "until": time.time() - 1}
check("session ends after its time", go(c, "/").status_code == 302)
c = signed_in("viewer", "warehouse")
check("the highest group counts", b"(warehouse)" in go(c, "/").data)
if SERVICE != "store":
    check("sessions of services differ", app.secret_key not in (SECRET, "t" * 32) and len(app.secret_key) == 64)

c = signed_in("admin")
r = go(c, "/auth/logout", "POST", headers={"Origin": "https://evil.example.com"})
check("another site cannot sign you out", r.status_code == 403 and go(c, "/").status_code == 200)
r = go(c, "/auth/logout", "POST", headers={"Origin": f"https://{HOST}"})
check("sign out here and at Cognito", r.headers["Location"].startswith(ISSUER + "/logout?client_id=client-1&logout_uri=https%3A%2F%2F" + HOST) and go(c, "/").status_code == 302, r.headers)

# ── Roles ────────────────────────────────────────────────────────────────────
people = {role: signed_in(role) for role in ("admin", "warehouse", "support", "viewer")}


def who_may(path, method="GET", **k):
    """Roles that are not refused. A signed-out visitor must always be refused."""
    k.setdefault("headers", {"Origin": f"https://{HOST}"})
    out = go(browser(), path, method, **k).status_code
    check(f"{method} {path} needs a sign-in", out in (302, 401), out)
    return [role for role, client in people.items() if go(client, path, method, **k).status_code != 403]


def expect(path, roles, method="GET", **k):
    got = who_may(path, method, **k)
    check(f"{method} {path} is for {', '.join(roles)}", got == roles, got)


EVERYONE, ADMIN = ["admin", "warehouse", "support", "viewer"], ["admin"]
expect("/", EVERYONE)
if SERVICE == "store":
    order = service.query("SELECT id FROM orders WHERE status='confirmed' LIMIT 1", one=True) or service.query("SELECT id FROM orders LIMIT 1", one=True)
    oid = order["id"]
    service.execute("UPDATE orders SET status='confirmed' WHERE id=%s", (oid,))
    name = service.query("SELECT c.name FROM orders o JOIN customers c ON c.id=o.customer_id WHERE o.id=%s", (oid,), one=True)["name"].encode()
    for path, roles in {"/products": EVERYONE, "/api/dashboard": EVERYONE, "/orders": ["admin", "warehouse", "support"], f"/orders/{oid}": ["admin", "warehouse", "support"],
                        "/customers": ["admin", "support"], "/documents": ["admin", "support"], "/products/new": ADMIN, "/products/1/edit": ADMIN, "/customers/new": ADMIN,
                        "/customers/1/edit": ADMIN, "/orders/new": ADMIN, "/documents/new": ADMIN, "/sql": ADMIN}.items():
        expect(path, roles)
    for path, roles in {"/products/new": ADMIN, "/products/999/delete": ADMIN, "/customers/999/delete": ADMIN, "/documents/999/delete": ADMIN,
                        "/orders/999/delete": ADMIN, "/orders/new": ADMIN, "/orders/999/status": ["admin", "warehouse"], "/sync": ["admin", "warehouse"]}.items():
        expect(path, roles, "POST")
    expect("/api/sql", ADMIN, "POST", json={"sql": "SELECT 1"})
    # A page added later without a rule must be closed
    listed = set(service.STAFF_PAGES)
    check("every listed page exists", listed <= set(app.view_functions), listed - set(app.view_functions))
    status = lambda: service.query("SELECT status FROM orders WHERE id=%s", (oid,), one=True)["status"]

    def move(role, to):
        go(people[role], f"/orders/{oid}/status", "POST", data={"status": to})
        return status()
    check("warehouse ships an order", move("warehouse", "shipped") == "shipped", status())
    check("warehouse cannot cancel or deliver", move("warehouse", "cancelled") == "shipped" and move("warehouse", "delivered") == "shipped", status())
    check("admin delivers", move("admin", "delivered") == "delivered", status())
    check("warehouse cannot reopen", move("warehouse", "processing") == "delivered", status())
    checked = service.statuses_for
    service.statuses_for = lambda status: service.ORDER_STATUSES  # as if the order was delivered just after the check
    check("warehouse cannot undo a delivery made at the same moment", move("warehouse", "processing") == "delivered", status())
    service.statuses_for = checked
    pages = {role: go(client, "/").data for role, client in people.items()}
    names = [r["name"].encode() for r in service.query("SELECT DISTINCT c.name FROM customers c JOIN orders o ON o.customer_id=c.id")]
    check("viewer sees no customer names", not any(n in pages["viewer"] for n in names) and any(n in pages["support"] for n in names))
    check("viewer has no links to closed pages", b'href="/orders' not in pages["viewer"] and b'href="/sql"' not in pages["support"] and b'href="/sql"' in pages["admin"])
    check("support sees no edit buttons", b"/edit" not in go(people["support"], "/customers").data and b"/edit" in go(people["admin"], "/customers").data)
    page = go(people["support"], f"/orders/{oid}").data
    check("support sees the order but cannot change it", name in page and b"Update status" not in page)
    check("the shop stays open", go(browser(), "/store").status_code == 200)
    check("the old login page leads to Cognito", go(browser(), "/login").headers["Location"].startswith("/auth/login"))
    r = go(people["admin"], "/sync", "POST", headers={"Origin": "https://notify.example.com"})
    check("a form on a sibling address is refused", r.status_code == 403)
else:
    import db
    secret_name, now = b"Zelda Quill", "2026-01-01T00:00:00"
    if SERVICE == "notify":
        db.execute("INSERT INTO notifications (order_id,customer_name,customer_email,status,detail,created_at) VALUES (1,%s,'zelda@example.com','failed','zelda@example.com refused',%s)", (secret_name.decode(), now))
        sees, hidden = ["admin", "support"], b"zelda@example.com"
        expect("/notify/order-confirmed", ADMIN, "POST", json={})
    elif SERVICE == "orders":
        db.execute("INSERT INTO orders (order_id,customer_name,customer_email,total,created_at,updated_at) VALUES (1,%s,'zelda@example.com',5,%s,%s)", (secret_name.decode(), now, now))
        sees, hidden = ["admin", "warehouse", "support"], b"zelda@example.com"
        expect("/orders", EVERYONE)
        expect("/orders/sync", ADMIN, "PUT", json={})
        got = [role for role, client in people.items() if hidden in go(client, "/orders").data]
        check("the API hides customers in the same way", got == sees, got)
        check("sibling services still see customers", hidden in go(browser(), "/orders", headers={"X-Service-Key": "s" * 32}).data)
    elif SERVICE == "warehouse":
        db.execute("INSERT INTO warehouse_orders (order_id,customer_name,created_at,updated_at) VALUES (1,%s,%s,%s)", (secret_name.decode(), now, now))
        sees, hidden = ["admin", "warehouse", "support"], secret_name
        expect("/warehouse/inventory", EVERYONE)
        expect("/warehouse/inventory/ACH-001/adjust", ["admin", "warehouse"], "POST", data={"delta": "1"})
        expect("/warehouse/orders/1/status", ["admin", "warehouse"], "POST", data={"status": "picking"})
        expect("/warehouse/sync", ADMIN, "PUT", json={})
        got = [role for role, client in people.items() if b"/adjust" in go(client, "/").data]
        check("only people who may change stock see the buttons", got == ["admin", "warehouse"], got)
    else:
        db.execute("INSERT INTO payments (id,idempotency_key,order_id,amount_cents,card_brand,card_last4,status,created_at,updated_at) VALUES ('pay_1','key',1,500,'Visa','7391','approved',%s,%s)", (now, now))
        sees, hidden = ["admin", "support"], b"7391"
        for path in ("/payments", "/payments/pay_1/refund"):
            got = {go(client, path, "POST", json={}).status_code for client in people.values()}
            check(f"nobody can use {path} with a staff account", got == {401}, got)
    got = [role for role, client in people.items() if hidden in go(client, "/").data]
    check("customer details are for " + ", ".join(sees), got == sees, got)

print(f"{SERVICE}: fails {failures}")
sys.exit(1 if failures else 0)
