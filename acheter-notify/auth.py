"""
auth.py — locks every route of this service except /health and static files.
Sibling services send the shared X-Service-Key header. People sign in as
staff.py describes. The same file is used by notify, orders and warehouse.
"""

import os

from flask import jsonify, request

import staff

DEV_SERVICE_KEY = "dev-service-key"


def init_auth(app, service, realm, roles):
    """roles: endpoint -> roles that may use it. Admins may use everything."""
    service_key = os.getenv("SERVICE_API_KEY") or DEV_SERVICE_KEY
    if os.getenv("FLASK_ENV") == "production" and (
            service_key == DEV_SERVICE_KEY
            or (not staff.ENABLED and (os.getenv("ADMIN_PASSWORD") or "changeme") == "changeme")):
        raise RuntimeError("Set SERVICE_API_KEY and ADMIN_PASSWORD before running in production")
    staff.init(app, service)

    @app.before_request
    def require_auth():
        if request.endpoint in ("health", "static", *staff.OPEN_ENDPOINTS):
            return None
        key = request.headers.get("X-Service-Key")
        if key is not None:
            return None if staff.same(key, service_key) else (jsonify({"error": "Unauthorized"}), 401)
        # No endpoint means no such page: let everyone signed in see the 404
        return staff.guard(roles.get(request.endpoint, ()) if request.endpoint else staff.ANYONE, realm)
