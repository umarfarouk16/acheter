"""
auth.py — locks every route of this service except /health and static files.
Sibling services send the shared X-Service-Key header. People sign in with the
store's admin login (Basic auth).
"""

import hmac, os
from urllib.parse import urlsplit

from flask import Response, jsonify, request

DEV_SERVICE_KEY = "dev-service-key"


def _same(a, b):
    return hmac.compare_digest(a.encode(), b.encode())


def init_auth(app, realm):
    service_key = os.getenv("SERVICE_API_KEY") or DEV_SERVICE_KEY
    username    = os.getenv("ADMIN_USERNAME") or "admin"
    password    = os.getenv("ADMIN_PASSWORD") or "changeme"
    if os.getenv("FLASK_ENV") == "production" and (service_key == DEV_SERVICE_KEY or password == "changeme"):
        raise RuntimeError("Set SERVICE_API_KEY and ADMIN_PASSWORD before running in production")

    @app.before_request
    def require_auth():
        if request.endpoint in ("health", "static"):
            return None
        key = request.headers.get("X-Service-Key")
        if key is not None:
            return None if _same(key, service_key) else (jsonify({"error": "Unauthorized"}), 401)
        login = request.authorization
        if not (login and login.type == "basic"
                and _same(login.username or "", username) and _same(login.password or "", password)):
            return Response("Login required", 401, {"WWW-Authenticate": f'Basic realm="{realm}"'})
        # Browsers resend Basic logins automatically, so refuse forms posted from other sites
        origin = request.headers.get("Origin")
        if request.method != "GET" and origin and urlsplit(origin).netloc != request.host:
            return jsonify({"error": "Cross-site request refused"}), 403
        return None
