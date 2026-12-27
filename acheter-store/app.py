"""
app.py — Acheter Electronics Store
Production: Flask + Gunicorn + MySQL (RDS) + S3 + Rate Limiting + HTTPS
"""

import os, re, time, uuid, json, pathlib, random, sqlite3, logging, hmac, functools, contextlib
import requests
from flask import (Flask, render_template, request, redirect,
                   url_for, jsonify, flash, send_from_directory, session, abort, g)
from dotenv import load_dotenv

load_dotenv()

log = logging.getLogger("acheter")


def _load_secrets_manager_env():
    secret_name = os.getenv("SECRETS_MANAGER_SECRET_NAME", "").strip()
    if not secret_name:
        return
    try:
        import boto3, json
        client = boto3.client("secretsmanager", region_name=os.getenv("AWS_REGION", "us-east-1"))
        secret = json.loads(client.get_secret_value(SecretId=secret_name)["SecretString"])
        for k, v in secret.items():
            os.environ[k] = str(v)
        log.info("Loaded %d values from Secrets Manager secret '%s'", len(secret), secret_name)
    except Exception as e:
        log.warning("Could not load Secrets Manager secret '%s': %s — falling back to local env vars",
                    secret_name, e)


_load_secrets_manager_env()

import staff

# Each release serves its CSS and JS from its own folder, so that two versions
# running side by side during a canary release never mix files.
app = Flask(__name__, static_url_path=os.getenv("STATIC_URL_PATH") or "/static")
app.url_map.strict_slashes = False  # /store/ and /store are the same page
app.secret_key = os.getenv("SECRET_KEY") or "change-me-in-production"
# Behind CloudFront and the load balancer, read the visitor's address from the
# proxies instead of treating every shopper as the load balancer. 0 = no proxy.
TRUSTED_PROXIES = int(os.getenv("TRUSTED_PROXIES") or 0)
if TRUSTED_PROXIES:
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=TRUSTED_PROXIES, x_proto=1)
# Stops other sites from submitting admin forms with the admin's session
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

# ── Sibling microservices ────────────────────────────────────────────────────
NOTIFICATION_SERVICE_URL = os.getenv("NOTIFICATION_SERVICE_URL", "http://localhost:5001")
WAREHOUSE_SERVICE_URL    = os.getenv("WAREHOUSE_SERVICE_URL",    "http://localhost:5002")
ORDERS_SERVICE_URL       = os.getenv("ORDERS_SERVICE_URL",       "http://localhost:5003")
PAYMENTS_SERVICE_URL     = os.getenv("PAYMENTS_SERVICE_URL",     "http://localhost:5004")
SERVICE_API_KEY          = os.getenv("SERVICE_API_KEY") or "dev-service-key"
PAYMENTS_API_KEY         = os.getenv("PAYMENTS_API_KEY") or "dev-payments-key"
NOTIFICATION_PUBLIC_URL  = os.getenv("NOTIFICATION_PUBLIC_URL",  NOTIFICATION_SERVICE_URL)
WAREHOUSE_PUBLIC_URL     = os.getenv("WAREHOUSE_PUBLIC_URL",     WAREHOUSE_SERVICE_URL)
ORDERS_PUBLIC_URL        = os.getenv("ORDERS_PUBLIC_URL",        ORDERS_SERVICE_URL)
PAYMENTS_PUBLIC_URL      = os.getenv("PAYMENTS_PUBLIC_URL",      PAYMENTS_SERVICE_URL)

# ── Shipping ──────────────────────────────────────────────────────────────────
FREE_SHIPPING_THRESHOLD = 99
SHIPPING_FEE = 9.99

# ── Admin credentials ─────────────────────────────────────────────────────────
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME") or "admin"
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD") or "changeme"

if os.getenv("FLASK_ENV") == "production" and (
        app.secret_key in ("change-me-in-production", "dev-secret-key-change-in-prod")
        or (ADMIN_PASSWORD == "changeme" and not staff.ENABLED)
        or SERVICE_API_KEY == "dev-service-key" or PAYMENTS_API_KEY == "dev-payments-key"):
    raise RuntimeError("Set SECRET_KEY, ADMIN_PASSWORD, SERVICE_API_KEY and PAYMENTS_API_KEY before running in production")
staff.init(app, "store")

@app.context_processor
def inject_service_links():
    return dict(
        notification_public_url=NOTIFICATION_PUBLIC_URL,
        warehouse_public_url=WAREHOUSE_PUBLIC_URL,
        orders_public_url=ORDERS_PUBLIC_URL,
        payments_public_url=PAYMENTS_PUBLIC_URL,
        free_shipping_threshold=FREE_SHIPPING_THRESHOLD, shipping_fee=SHIPPING_FEE,
        store_departments=lambda: query("SELECT id,name FROM categories ORDER BY name"),
    )

@app.template_filter("photo")
def photo(url, width):
    """Ask Unsplash for the size a page needs. Other image URLs are left alone."""
    return re.sub(r"([?&]w=)\d+", rf"\g<1>{int(width)}", url) if "images.unsplash.com" in url else url

# ── Mode detection ────────────────────────────────────────────────────────────
MYSQL_HOST = os.getenv("MYSQL_HOST", "")
S3_BUCKET  = os.getenv("S3_BUCKET", "")
USE_MYSQL  = bool(MYSQL_HOST)
USE_S3     = bool(S3_BUCKET)

# Raised when a value breaks a rule of the table, such as a second customer with the same email
IntegrityError = sqlite3.IntegrityError
if USE_MYSQL:
    import pymysql
    IntegrityError = pymysql.err.IntegrityError
if USE_S3:
    import boto3
    s3_client = boto3.client(
        "s3",
        region_name           = os.getenv("AWS_REGION","us-east-1"),
        aws_access_key_id     = os.getenv("AWS_ACCESS_KEY_ID"),
        aws_secret_access_key = os.getenv("AWS_SECRET_ACCESS_KEY"),
    )
    S3_BASE = (os.getenv("S3_PUBLIC_URL") or f"https://{S3_BUCKET}.s3.amazonaws.com") + "/"

SQLITE_PATH   = os.path.join(os.getenv("DATA_DIR") or os.path.dirname(__file__), "app.db")
ALLOWED_IMAGE = {"png","jpg","jpeg","gif","webp"}
ALLOWED_VIDEO = {"mp4","mov","avi","webm"}
ALLOWED_FILE  = ALLOWED_IMAGE | ALLOWED_VIDEO | {"pdf","docx","txt"}

# ── Rate limiting ─────────────────────────────────────────────────────────────
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

limiter = Limiter(
    app=app,
    key_func=get_remote_address,
    default_limits=["500 per day", "100 per hour"],
    default_limits_exempt_when=lambda: bool(staff_member()),  # staff open many pages
    storage_uri=os.getenv("RATELIMIT_STORAGE_URL") or "memory://",
    storage_options={"password": os.environ["REDIS_PASSWORD"]} if os.getenv("REDIS_PASSWORD") else {},
    in_memory_fallback_enabled=bool(os.getenv("RATELIMIT_STORAGE_URL")),  # Redis down: count per task
)

# ── Staff ─────────────────────────────────────────────────────────────────────
# Page -> roles that may use it. Admins may use everything, and a page that is
# not listed here is for admins only.
STAFF_PAGES = {
    "dashboard": staff.ANYONE, "api_dashboard": staff.ANYONE, "products": staff.ANYONE,
    "orders": ("warehouse", "support"), "order_detail": ("warehouse", "support"),
    "update_order_status": ("warehouse",),  # shipping steps only, see the function
    "sync_now": ("warehouse",),
    "customers": ("support",), "documents": ("support",),
}

def staff_member():
    if staff.ENABLED:
        return staff.signed_in()
    return {"name": session.get("admin_username", "admin"), "role": "admin"} if session.get("admin_logged_in") else None

@app.context_processor
def inject_can():
    """can('orders') in a template: may this person open that page?"""
    return {"can": lambda page: staff.may(g.get("staff"), STAFF_PAGES.get(page, ()))}

# ── Helpers ───────────────────────────────────────────────────────────────────
def allowed(filename, types):
    return "." in filename and filename.rsplit(".",1)[1].lower() in types

def upload_file(file, folder="uploads"):
    if not USE_S3:
        return None
    ext = file.filename.rsplit(".",1)[1].lower()
    key = f"uploads/{folder}/{uuid.uuid4().hex}.{ext}"
    s3_client.upload_fileobj(file, S3_BUCKET, key,
        ExtraArgs={"ContentType": file.content_type})
    return S3_BASE + key

# ── Service calls ─────────────────────────────────────────────────────────────
# On AWS, order emails go through SQS. Without a queue, the store calls notify directly.
ORDER_EMAIL_QUEUE_URL = os.getenv("ORDER_EMAIL_QUEUE_URL", "").strip()
if ORDER_EMAIL_QUEUE_URL:
    import boto3
    from botocore.config import Config
    EMAIL_RETRY_SECONDS = int(os.getenv("EMAIL_RETRY_SECONDS") or 60)
    sqs_client = boto3.client("sqs", region_name=os.getenv("AWS_REGION","us-east-1"),
        config=Config(connect_timeout=2, read_timeout=3, retries={"total_max_attempts": 2}))  # a shopper is waiting

def record_email(run, order_id):
    """Note that an order needs an email, in the same transaction that confirms it.
    The row stays until the queue has the email, so a crash or an outage loses nothing."""
    if ORDER_EMAIL_QUEUE_URL:
        run("INSERT INTO unsent_emails (id,order_id,created_at) VALUES (%s,%s,%s)",
            (uuid.uuid4().hex, order_id, int(time.time())))

def queue_emails(order_id=None):
    """Put unsent emails on the queue: one order's, or all that have waited a minute.
    Sending one twice is harmless, because notify skips an ID it has already sent."""
    rows = (query("SELECT id,order_id FROM unsent_emails WHERE order_id=%s", (order_id,)) if order_id else
            query("SELECT id,order_id FROM unsent_emails WHERE created_at<%s ORDER BY created_at LIMIT 50", (int(time.time())-EMAIL_RETRY_SECONDS,)))
    for row in rows:
        payload = order_email(row["order_id"])
        if payload:
            sqs_client.send_message(QueueUrl=ORDER_EMAIL_QUEUE_URL, MessageBody=json.dumps(dict(payload, message_id=row["id"])))
        execute("DELETE FROM unsent_emails WHERE id=%s", (row["id"],))

def retry_unsent_emails():
    """Runs in the background of every worker process, started in gunicorn.conf.py."""
    while True:
        time.sleep(EMAIL_RETRY_SECONDS * random.uniform(.75, 1.25))  # so the copies do not all try at once
        try:
            queue_emails()
        except Exception as e:
            log.warning("order emails are still waiting: %s", e)

def order_email(order_id):
    order = query("""SELECT o.id, COALESCE(oc.name,c.name) AS customer_name, c.email AS customer_email
                      FROM orders o JOIN customers c ON c.id=o.customer_id
                      LEFT JOIN order_contacts oc ON oc.order_id=o.id WHERE o.id=%s""",
                  (order_id,), one=True)
    return dict(order_id=order["id"], customer_name=order["customer_name"], customer_email=order["customer_email"]) if order else None

def notify_order_confirmed(order_id):
    """Never raises: the order is already confirmed, so an email problem must not look like a failed order."""
    if ORDER_EMAIL_QUEUE_URL:
        try:
            queue_emails(order_id)
        except Exception as e:
            log.warning("email for order %s is waiting for the queue: %s", order_id, e)
        return
    payload = order_email(order_id)
    if not payload:
        return
    try:
        requests.post(f"{NOTIFICATION_SERVICE_URL}/notify/order-confirmed", json=payload, timeout=3,
                      headers={"X-Service-Key": SERVICE_API_KEY}).raise_for_status()
    except requests.exceptions.RequestException as e:
        log.warning("notification-service failed for order %s: %s", order_id, e)

def sync_services():
    """Send current stock and recent orders to the warehouse and orders services.

    This database is the source of truth. Each call sends the whole picture, not
    just the change, so a service that was down catches up on the next call.
    Returns the names of services that could not be updated.
    """
    with transaction() as run:
        # Taking this row lock first means a higher version always holds newer data
        run("UPDATE sync_state SET runs=runs+1 WHERE id=1")
        version  = time.time_ns() // 1000
        products = run("SELECT sku,name,stock FROM products WHERE sku IS NOT NULL AND sku != ''").fetchall()
        orders   = run("""SELECT o.id,o.status,o.total,o.created_at,COALESCE(oc.name,c.name) AS name,c.email
                          FROM orders o JOIN customers c ON c.id=o.customer_id
                          LEFT JOIN order_contacts oc ON oc.order_id=o.id
                          ORDER BY o.id DESC LIMIT 200""").fetchall()
        items    = run("""SELECT oi.order_id,oi.quantity,oi.unit_price,p.sku,p.name
                          FROM order_items oi JOIN products p ON p.id=oi.product_id
                          WHERE oi.order_id >= %s""", (orders[-1]["id"] if orders else 0,)).fetchall()
    items_by_order = {}
    for i in items:
        items_by_order.setdefault(i["order_id"], []).append(
            {"sku": i["sku"], "name": i["name"], "quantity": i["quantity"], "price": float(i["unit_price"])})
    order_data = [{
        "order_id": o["id"], "status": o["status"], "total": float(o["total"]),
        "customer_name": o["name"], "customer_email": o["email"],
        "created_at": str(o["created_at"]).replace(" ", "T"), "items": items_by_order.get(o["id"], []),
    } for o in reversed(orders)]
    inventory = [{"sku": p["sku"], "name": p["name"], "quantity": p["stock"]} for p in products]

    failed = []
    for name, url, payload in (
        ("warehouse", f"{WAREHOUSE_SERVICE_URL}/warehouse/sync",
         {"version": version, "inventory": inventory, "orders": order_data}),
        ("orders", f"{ORDERS_SERVICE_URL}/orders/sync", {"version": version, "orders": order_data}),
    ):
        try:
            requests.put(url, json=payload, timeout=3, headers={"X-Service-Key": SERVICE_API_KEY}).raise_for_status()
        except requests.exceptions.RequestException as e:
            log.warning("%s-service not synced: %s", name, e)
            failed.append(name)
    return failed

def sync_and_warn():
    """Sync after an admin change, and say so on the page if a service missed it."""
    failed = sync_services()
    if failed:
        flash(f"Saved, but these services are out of date: {', '.join(failed)}. "
              "They catch up on the next change, or use Sync Services on the dashboard.","warning")

def payments_request(method, path, payload=None):
    return requests.request(method, f"{PAYMENTS_SERVICE_URL}{path}", json=payload, timeout=5,
                            headers={"X-Service-Key": PAYMENTS_API_KEY})

def charge_payment(order_id, total, card, key):
    """Returns (outcome, details). Outcome: approved, declined, invalid, failed or unknown.

    "unknown" means the request may have reached the payment service, so the
    order must stay pending instead of being treated as unpaid.
    """
    payload = {"idempotency_key": key, "order_id": order_id,
               "amount_cents": round(total * 100), "card": card}
    outcome = "failed"
    for _ in range(2):  # same key, so a retry can never charge twice
        try:
            res = payments_request("POST", "/payments", payload)
            body = res.json()
            if res.status_code == 200 and body.get("status") == "approved":
                return "approved", body
            if res.status_code == 402:
                return "declined", body
            if res.status_code == 422:
                return "invalid", body
            log.error("payments-service returned %s for order %s", res.status_code, order_id)
            if res.status_code < 500:
                return outcome, {}
            outcome = "unknown"
        except requests.exceptions.ConnectTimeout as e:
            log.warning("payments-service unreachable for order %s: %s", order_id, e)
        except requests.exceptions.ConnectionError as e:
            # Refused connections never arrive; dropped ones might have
            if "NewConnectionError" not in repr(e) and "NameResolutionError" not in repr(e):
                outcome = "unknown"
            log.warning("payments-service connection failed for order %s: %s", order_id, e)
        except (requests.exceptions.RequestException, ValueError) as e:
            outcome = "unknown"
            log.warning("payments-service gave no answer for order %s: %s", order_id, e)
    return outcome, {}

def refund_order(order_id):
    """Refund an order's payment, if it has one. Returns True if money was returned.
    Raises RequestException if the payment service cannot complete the refund."""
    payment = query("SELECT * FROM order_payments WHERE order_id=%s", (order_id,), one=True)
    if not payment or payment["status"] not in ("approved", "unknown"):
        return False
    payment_id = payment["payment_id"]
    if payment["status"] == "unknown":
        res = payments_request("GET", f"/payments/by-key/{payment['idempotency_key']}")
        if res.status_code != 404:
            res.raise_for_status()
        found = res.json() if res.status_code == 200 else {}
        if found.get("status") not in ("approved", "refunded"):
            execute("UPDATE order_payments SET status=%s WHERE order_id=%s", ("failed", order_id))
            return False
        payment_id = found["id"]
    payments_request("POST", f"/payments/{payment_id}/refund").raise_for_status()
    execute("UPDATE order_payments SET status=%s, payment_id=%s WHERE order_id=%s",
            ("refunded", payment_id, order_id))
    return True

# ── DB ────────────────────────────────────────────────────────────────────────
def get_db():
    if USE_MYSQL:
        return pymysql.connect(
            host     = MYSQL_HOST,
            port     = int(os.getenv("MYSQL_PORT", 3306)),
            user     = os.getenv("MYSQL_USER","admin"),
            password = os.getenv("MYSQL_PASSWORD",""),
            db       = os.getenv("MYSQL_DB","acheterdb"),
            charset  = "utf8mb4",
            ssl_ca   = os.getenv("MYSQL_SSL_CA") or None,  # set on AWS: encrypt and verify the server
            ssl_verify_identity = bool(os.getenv("MYSQL_SSL_CA")),  # without this, PyMySQL accepts any server
            cursorclass = pymysql.cursors.DictCursor,
            autocommit  = True,
        )
    return None

def query(sql, params=(), one=False):
    # closing() also closes after an error. A connection left open would keep SQLite locked.
    if USE_MYSQL:
        with contextlib.closing(get_db()) as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            rows = list(cur.fetchall())  # a list, as in SQLite mode
        return (rows[0] if rows else None) if one else rows
    sql = (sql.replace("%s","?")
              .replace("DATE_FORMAT(o.created_at,'%%Y-%%m-%%d')","substr(o.created_at,1,10)")
              .replace("DATE_FORMAT(o.created_at,'%%Y-%%m')","substr(o.created_at,1,7)"))
    with contextlib.closing(sqlite3.connect(SQLITE_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    return (rows[0] if rows else None) if one else rows

def execute(sql, params=()):
    if USE_MYSQL:
        with contextlib.closing(get_db()) as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.lastrowid
    with contextlib.closing(sqlite3.connect(SQLITE_PATH)) as conn:
        cur = conn.execute(sql.replace("%s","?"), params)
        conn.commit()
        return cur.lastrowid

@contextlib.contextmanager
def transaction():
    """Yields run(sql, params) -> cursor. Everything run inside is saved together or not at all."""
    if USE_MYSQL:
        conn = get_db()
        conn.begin()
        def run(sql, params=()):
            cur = conn.cursor()
            cur.execute(sql, params)
            return cur
    else:
        conn = sqlite3.connect(SQLITE_PATH)
        conn.row_factory = sqlite3.Row
        def run(sql, params=()):
            return conn.execute(sql.replace("%s","?"), params)
    try:
        yield run
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()

# ── Stock ─────────────────────────────────────────────────────────────────────
class OutOfStock(Exception):
    pass

def reserve_stock(run, order_id, quantities):
    """Take stock for an order. The WHERE clause stops two buyers getting the last item.

    Call this before adding order_items, and keep the sorting. In any other order,
    MySQL makes checkouts for the same product wait on each other and stops one.
    """
    for pid, qty in sorted(quantities.items()):
        if run("UPDATE products SET stock=stock-%s WHERE id=%s AND stock>=%s", (qty,pid,qty)).rowcount != 1:
            prod = run("SELECT name,stock FROM products WHERE id=%s", (pid,)).fetchone()
            raise OutOfStock(f"Only {prod['stock']} of {prod['name']} available. Lower the quantity."
                             if prod else "A product in this order is no longer sold.")
    run("INSERT INTO stock_reservations (order_id) VALUES (%s)", (order_id,))

def release_stock(run, order_id):
    """Put an order's stock back. Deleting the reservation makes sure it happens only once."""
    if run("DELETE FROM stock_reservations WHERE order_id=%s", (order_id,)).rowcount == 1:
        for i in run("SELECT product_id,quantity FROM order_items WHERE order_id=%s ORDER BY product_id", (order_id,)).fetchall():
            run("UPDATE products SET stock=stock+%s WHERE id=%s", (i["quantity"],i["product_id"]))

def cancel_order(order_id):
    with transaction() as run:
        shipped = run("UPDATE orders SET status='cancelled' WHERE id=%s AND status IN ('shipped','delivered')",
                      (order_id,)).rowcount
        run("UPDATE orders SET status='cancelled' WHERE id=%s", (order_id,))
        if not shipped:  # shipped goods are no longer on the shelf
            release_stock(run, order_id)

# HTTPS is enforced in front of the store: CloudFront redirects, and the load
# balancer listens on 443 only. A redirect here would also catch health checks and
# calls from the other services, which arrive marked as plain http.
@app.before_request
def require_admin_login():
    public_prefixes = ("/login", "/logout", "/auth/", "/health", "/ready", "/store", "/static", "/internal/")
    if request.path.startswith(public_prefixes) or request.endpoint == "shortcut":
        return
    if request.url_rule is None:
        return  # no such page: show the 404 instead of asking for a login
    g.staff = staff_member()
    if not g.staff:
        if staff.ENABLED:
            return staff.ask_to_sign_in()
        if request.is_json or request.path.startswith("/api/"):
            return jsonify({"error": "Unauthorized"}), 401
        return redirect(url_for("login", next=request.path))
    return staff.check_role(g.staff, STAFF_PAGES.get(request.endpoint, ()))

# ── Error handlers ────────────────────────────────────────────────────────────
@app.errorhandler(404)
def not_found(e):
    return render_template("errors/404.html"), 404

@app.errorhandler(500)
def server_error(e):
    return render_template("errors/500.html"), 500

@app.errorhandler(429)
def rate_limited(e):
    if request.path.startswith("/api/") or request.is_json:
        return jsonify({"error":"Rate limit exceeded","retry_after":60}), 429
    return render_template("errors/429.html"), 429

# ── Authentication ────────────────────────────────────────────────────────────
@app.route("/login", methods=["GET", "POST"])
# Counts wrong passwords only: a successful login redirects
@limiter.limit("10 per 15 minutes", methods=["POST"], deduct_when=lambda response: response.status_code != 302)
def login():
    if staff.ENABLED:  # the shared password does not work here
        # nosemgrep: python.flask.security.open-redirect.open-redirect -- our own page, and staff.py checks next
        return redirect(url_for("staff_login", next=request.args.get("next", "/")))
    if session.get("admin_logged_in"):
        return redirect(url_for("dashboard"))
    error = None
    if request.method == "POST":
        u = request.form.get("username", "")
        p = request.form.get("password", "")
        if hmac.compare_digest(u.encode(), ADMIN_USERNAME.encode()) and hmac.compare_digest(p.encode(), ADMIN_PASSWORD.encode()):
            session["admin_logged_in"] = True
            session["admin_username"] = u
            session.permanent = True
            # Only follow paths on this site, never links to other sites
            # nosemgrep: python.flask.security.open-redirect.open-redirect -- checked below, tested in e2e.py
            target = request.args.get("next", "")
            if not target.startswith("/") or target.startswith("//") or "\\" in target:
                target = url_for("dashboard")
            return redirect(target)
        error = "Invalid username or password."
    return render_template("login.html", error=error)

@app.route("/logout", methods=["POST"])
def logout():
    if staff.ENABLED:
        return staff.logout()
    session.clear()
    return redirect(url_for("login"))

# ── Shortcuts ─────────────────────────────────────────────────────────────────
# Addresses people type by hand, sent to the page they mean
SHORTCUTS = {
    "/shop": "/store", "/cart": "/store/checkout", "/store/cart": "/store/checkout",
    "/checkout": "/store/checkout", "/store/product": "/store/products",
    "/admin": "/", "/dashboard": "/", "/store/orders": "/orders",
    "/payments": PAYMENTS_PUBLIC_URL, "/warehouse": WAREHOUSE_PUBLIC_URL,
    "/notifications": NOTIFICATION_PUBLIC_URL,
}

def shortcut():
    return redirect(SHORTCUTS[request.path.rstrip("/")])

for _path in SHORTCUTS:
    app.add_url_rule(_path, "shortcut", shortcut)

# ── Dashboard ─────────────────────────────────────────────────────────────────
@app.route("/")
def dashboard():
    stats = {
        "products":  query("SELECT COUNT(*) AS n FROM products", one=True)["n"],
        "customers": query("SELECT COUNT(*) AS n FROM customers", one=True)["n"],
        "orders":    query("SELECT COUNT(*) AS n FROM orders",    one=True)["n"],
        "revenue":   query("SELECT COALESCE(SUM(total),0) AS n FROM orders WHERE status != 'cancelled'", one=True)["n"],
    }
    date_expr = "DATE_FORMAT(o.created_at,'%%Y-%%m-%%d')" if USE_MYSQL else "substr(o.created_at,1,10)"
    recent_orders = query(f"""
        SELECT o.id, COALESCE(oc.name,c.name) AS customer, o.status, o.total, {date_expr} AS date
        FROM orders o JOIN customers c ON c.id=o.customer_id LEFT JOIN order_contacts oc ON oc.order_id=o.id
        ORDER BY o.created_at DESC, o.id DESC LIMIT 8""")
    low_stock     = query("SELECT name, stock, image_url FROM products WHERE stock < 15 ORDER BY stock LIMIT 6")
    status_counts = query("SELECT status, COUNT(*) AS cnt FROM orders GROUP BY status")
    recent_orders = staff.hide_customers(recent_orders, ("customer",), STAFF_PAGES["orders"])
    top_products  = query("""SELECT p.name, SUM(oi.quantity) AS sold, p.image_url
        FROM order_items oi JOIN products p ON p.id=oi.product_id
        GROUP BY p.id ORDER BY sold DESC LIMIT 5""")
    return render_template("dashboard.html", stats=stats, recent_orders=recent_orders,
        low_stock=low_stock, status_counts=status_counts, top_products=top_products,
        use_s3=USE_S3, use_mysql=USE_MYSQL)

# ── Products ──────────────────────────────────────────────────────────────────
@app.route("/products")
def products():
    q, cat = request.args.get("q",""), request.args.get("category","")
    ph  = "%s" if USE_MYSQL else "?"
    sql = "SELECT p.*, c.name AS category_name FROM products p LEFT JOIN categories c ON c.id=p.category_id WHERE 1=1"
    params = []
    if q:
        sql += f" AND (p.name LIKE {ph} OR p.description LIKE {ph} OR p.sku LIKE {ph})"
        params += [f"%{q}%"]*3
    if cat:
        sql += f" AND p.category_id={ph}"; params.append(cat)
    rows = query(sql+" ORDER BY p.name", params)
    categories = query("SELECT * FROM categories ORDER BY name")
    return render_template("products.html", products=rows, categories=categories, q=q, cat=cat)

def read_product_form(f, pid=0):
    """Returns (values, None), or (None, what to correct)."""
    name, sku = f.get("name","").strip(), f.get("sku","").strip() or None
    if not name or len(name) > 255:
        return None, "Enter a product name of up to 255 characters."
    if sku and len(sku) > 100:
        return None, "Enter a SKU of up to 100 characters."
    try:
        price = round(float(f.get("price","")), 2)
        if not 0 <= price < 1e8:
            raise ValueError
    except (ValueError, OverflowError):
        return None, "Enter a price of 0 or more, such as 49.99."
    try:
        stock = int(f.get("stock",""))
        if not 0 <= stock <= 1_000_000:
            raise ValueError
    except ValueError:
        return None, "Enter the stock as a whole number of 0 or more."
    try:
        category = int(f["category_id"]) if f.get("category_id") else None
    except ValueError:
        category = 0
    if category is not None and not query("SELECT id FROM categories WHERE id=%s",(category,),one=True):
        return None, "Pick a category from the list."
    if sku and query("SELECT id FROM products WHERE sku=%s AND id!=%s",(sku,pid),one=True):
        return None, f"Another product already uses the SKU {sku}."
    return (name, f.get("description"), price, stock, category, sku), None

@app.route("/products/new", methods=["GET","POST"])
@limiter.limit("30 per hour")
def new_product():
    categories = query("SELECT * FROM categories ORDER BY name")
    if request.method == "POST":
        values, problem = read_product_form(request.form)
        if problem:
            flash(f"Product not saved: {problem}","warning")
            return render_template("product_form.html", product=request.form.to_dict(), editing=False, categories=categories, use_s3=USE_S3), 400
        image_url = upload_file(request.files["image"], "products/images") if request.files.get("image") and request.files["image"].filename and allowed(request.files["image"].filename, ALLOWED_IMAGE) else None
        video_url = upload_file(request.files["video"], "products/videos") if request.files.get("video") and request.files["video"].filename and allowed(request.files["video"].filename, ALLOWED_VIDEO) else None
        execute("INSERT INTO products (name,description,price,stock,category_id,sku,image_url,video_url) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (*values,image_url,video_url))
        flash("Product created.","success")
        sync_and_warn()
        return redirect(url_for("products"))
    return render_template("product_form.html", product=None, editing=False, categories=categories, use_s3=USE_S3)

@app.route("/products/<int:pid>/edit", methods=["GET","POST"])
@limiter.limit("60 per hour")
def edit_product(pid):
    product = query("SELECT * FROM products WHERE id=%s",(pid,),one=True)
    if not product:
        abort(404)
    categories = query("SELECT * FROM categories ORDER BY name")
    if request.method == "POST":
        values, problem = read_product_form(request.form, pid)
        if problem:
            flash(f"Product not saved: {problem}","warning")
            return render_template("product_form.html", product={**product, **request.form.to_dict()}, editing=True, categories=categories, use_s3=USE_S3), 400
        image_url = upload_file(request.files["image"],"products/images") if request.files.get("image") and request.files["image"].filename and allowed(request.files["image"].filename,ALLOWED_IMAGE) else product["image_url"]
        video_url = upload_file(request.files["video"],"products/videos") if request.files.get("video") and request.files["video"].filename and allowed(request.files["video"].filename,ALLOWED_VIDEO) else product["video_url"]
        execute("UPDATE products SET name=%s,description=%s,price=%s,stock=%s,category_id=%s,sku=%s,image_url=%s,video_url=%s WHERE id=%s",
                (*values,image_url,video_url,pid))
        flash("Product updated.","success")
        sync_and_warn()
        return redirect(url_for("products"))
    return render_template("product_form.html", product=product, editing=True, categories=categories, use_s3=USE_S3)

@app.route("/products/<int:pid>/delete", methods=["POST"])
@limiter.limit("30 per hour")
def delete_product(pid):
    with transaction() as run:
        sold = run("SELECT id FROM order_items WHERE product_id=%s LIMIT 1",(pid,)).fetchone()
        if not sold:
            run("UPDATE documents SET product_id=NULL WHERE product_id=%s",(pid,))  # keep the documents
            run("DELETE FROM products WHERE id=%s",(pid,))
    if sold:
        flash("Product not deleted: it is part of an order. Set its stock to 0 to stop selling it.","warning")
        return redirect(url_for("products"))
    flash("Product deleted.","warning")
    sync_and_warn()
    return redirect(url_for("products"))

# ── Customers ─────────────────────────────────────────────────────────────────
@app.route("/customers")
def customers():
    q  = request.args.get("q","")
    ph = "%s" if USE_MYSQL else "?"
    sql = "SELECT * FROM customers WHERE 1=1"
    params = []
    if q:
        sql += f" AND (name LIKE {ph} OR email LIKE {ph})"; params += [f"%{q}%"]*2
    rows = query(sql+" ORDER BY name", params)
    return render_template("customers.html", customers=rows, q=q)

EMAIL = r"[^@\s]+@[^@\s]+\.[^@\s]+"

def read_customer_form(f, cid=0):
    """Returns (values, None), or (None, what to correct)."""
    name, email, phone, address = (f.get(k,"").strip() for k in ("name","email","phone","address"))
    if not name or len(name) > 255:
        return None, "Enter a name of up to 255 characters."
    if len(email) > 255 or not re.fullmatch(EMAIL, email):
        return None, "Enter a valid email address."
    if len(phone) > 50 or len(address) > 1000:
        return None, "Shorten the phone number or address."
    if query("SELECT id FROM customers WHERE email=%s AND id!=%s",(email,cid),one=True):
        return None, f"Another customer already uses {email}."
    return (name, email, phone, address), None

@app.route("/customers/new", methods=["GET","POST"])
@limiter.limit("30 per hour")
def new_customer():
    if request.method == "POST":
        values, problem = read_customer_form(request.form)
        if problem:
            flash(f"Customer not saved: {problem}","warning")
            return render_template("customer_form.html", customer=request.form.to_dict(), editing=False, use_s3=USE_S3), 400
        avatar_url = upload_file(request.files["avatar"],"customers/avatars") if request.files.get("avatar") and request.files["avatar"].filename and allowed(request.files["avatar"].filename,ALLOWED_IMAGE) else None
        execute("INSERT INTO customers (name,email,phone,address,avatar_url) VALUES (%s,%s,%s,%s,%s)",
                (*values,avatar_url))
        flash("Customer added.","success")
        return redirect(url_for("customers"))
    return render_template("customer_form.html", customer=None, editing=False, use_s3=USE_S3)

@app.route("/customers/<int:cid>/edit", methods=["GET","POST"])
@limiter.limit("60 per hour")
def edit_customer(cid):
    customer = query("SELECT * FROM customers WHERE id=%s",(cid,),one=True)
    if not customer:
        abort(404)
    if request.method == "POST":
        values, problem = read_customer_form(request.form, cid)
        if problem:
            flash(f"Customer not saved: {problem}","warning")
            return render_template("customer_form.html", customer={**customer, **request.form.to_dict()}, editing=True, use_s3=USE_S3), 400
        avatar_url = upload_file(request.files["avatar"],"customers/avatars") if request.files.get("avatar") and request.files["avatar"].filename and allowed(request.files["avatar"].filename,ALLOWED_IMAGE) else customer.get("avatar_url")
        execute("UPDATE customers SET name=%s,email=%s,phone=%s,address=%s,avatar_url=%s WHERE id=%s",
                (*values,avatar_url,cid))
        flash("Customer updated.","success")
        return redirect(url_for("customers"))
    return render_template("customer_form.html", customer=customer, editing=True, use_s3=USE_S3)

@app.route("/customers/<int:cid>/delete", methods=["POST"])
@limiter.limit("30 per hour")
def delete_customer(cid):
    with transaction() as run:
        ordered = run("SELECT id FROM orders WHERE customer_id=%s LIMIT 1",(cid,)).fetchone()
        if not ordered:
            run("DELETE FROM customers WHERE id=%s",(cid,))
    if ordered:
        flash("Customer not deleted: they have orders. Delete their cancelled orders first.","warning")
    else:
        flash("Customer deleted.","warning")
    return redirect(url_for("customers"))

# ── Orders ────────────────────────────────────────────────────────────────────
@app.route("/orders")
def orders():
    status = request.args.get("status","")
    ph = "%s" if USE_MYSQL else "?"
    date_expr = "DATE_FORMAT(o.created_at,'%%Y-%%m-%%d')" if USE_MYSQL else "substr(o.created_at,1,10)"
    sql = f"SELECT o.*, COALESCE(oc.name,c.name) AS customer_name, {date_expr} AS date FROM orders o JOIN customers c ON c.id=o.customer_id LEFT JOIN order_contacts oc ON oc.order_id=o.id WHERE 1=1"
    params = []
    if status:
        sql += f" AND o.status={ph}"; params.append(status)
    rows = query(sql+" ORDER BY o.created_at DESC, o.id DESC", params)
    return render_template("orders.html", orders=rows, status=status)

@app.route("/orders/new", methods=["GET","POST"])
@limiter.limit("30 per hour")
def new_order():
    customers_list = query("SELECT * FROM customers ORDER BY name")
    products_list  = query("SELECT * FROM products ORDER BY name")
    if request.method == "POST":
        f = request.form
        try:
            lines = [(int(pid), int(qty), float(price)) for pid,qty,price in
                     zip(f.getlist("product_id[]"),f.getlist("quantity[]"),f.getlist("unit_price[]")) if pid and qty]
            customer_id = int(f["customer_id"])
        except ValueError:
            lines = []
        quantities = {pid: qty for pid,qty,_ in lines}
        if not lines or len(quantities) != len(lines) or any(qty < 1 or not 0 <= price < 1e8 for _,qty,price in lines):
            flash("Order not created: pick a customer and list each product once, with a quantity of at least 1.","warning")
            return redirect(url_for("new_order"))
        total = round(sum(qty*price for _,qty,price in lines), 2)
        try:
            with transaction() as run:
                oid = run("INSERT INTO orders (customer_id,status,total,notes) VALUES (%s,%s,%s,%s)",
                          (customer_id,"confirmed",total,f.get("notes"))).lastrowid
                reserve_stock(run, oid, quantities)
                for pid,qty,price in lines:
                    run("INSERT INTO order_items (order_id,product_id,quantity,unit_price) VALUES (%s,%s,%s,%s)",(oid,pid,qty,price))
                record_email(run, oid)
        except OutOfStock as e:
            flash(f"Order not created: {e}","warning")
            return redirect(url_for("new_order"))
        notify_order_confirmed(oid)
        flash("Order created and confirmed.","success")
        sync_and_warn()
        return redirect(url_for("orders"))
    return render_template("order_form.html", customers=customers_list, products=products_list)

@app.route("/orders/<int:oid>")
def order_detail(oid):
    # What the shopper typed for this order comes before what is on file for the customer
    order = query("""SELECT o.*,COALESCE(oc.name,c.name) AS customer_name,c.email,COALESCE(oc.phone,c.phone) AS phone,
                            COALESCE(oc.address,c.address) AS address,c.avatar_url
                     FROM orders o JOIN customers c ON c.id=o.customer_id
                     LEFT JOIN order_contacts oc ON oc.order_id=o.id WHERE o.id=%s""",(oid,),one=True)
    if not order:
        abort(404)
    items = query("SELECT oi.*,p.name AS product_name,p.sku,p.image_url FROM order_items oi JOIN products p ON p.id=oi.product_id WHERE oi.order_id=%s",(oid,))
    docs  = query("SELECT * FROM documents WHERE order_id=%s",(oid,)) if staff.may(g.staff, STAFF_PAGES["documents"]) else []
    payment = query("SELECT * FROM order_payments WHERE order_id=%s",(oid,),one=True)
    return render_template("order_detail.html", order=order, items=items, docs=docs, payment=payment, statuses=statuses_for(order["status"]))

ORDER_STATUSES = ("pending","confirmed","processing","shipped","delivered","cancelled")
WAREHOUSE_STATUSES = ("confirmed","processing","shipped")  # what the warehouse may set, and only from one of these

def statuses_for(order_status):
    """The statuses that the signed-in person may give this order."""
    if g.staff["role"] == "admin":
        return ORDER_STATUSES
    return WAREHOUSE_STATUSES if staff.may(g.staff, STAFF_PAGES["update_order_status"]) and order_status in WAREHOUSE_STATUSES else ()

@app.route("/orders/<int:oid>/status", methods=["POST"])
def update_order_status(oid):
    new_status = request.form.get("status")
    order = query("SELECT status FROM orders WHERE id=%s",(oid,),one=True)
    if not order:
        abort(404)
    if new_status not in ORDER_STATUSES:
        abort(400)
    if order["status"] == "cancelled":
        flash("Cancelled orders cannot be reopened. Create a new order instead.","warning")
        return redirect(url_for("order_detail",oid=oid))
    if new_status not in statuses_for(order["status"]):
        flash("Only an admin can make that change.","warning")
        return redirect(url_for("order_detail",oid=oid))
    if new_status == "cancelled":
        try:
            refunded = refund_order(oid)
        except requests.exceptions.RequestException as e:
            log.error("refund failed for order %s: %s", oid, e)
            flash("Order not cancelled: the refund failed. Check the payment service and try again.","warning")
            return redirect(url_for("order_detail",oid=oid))
        cancel_order(oid)
        flash("Order cancelled and payment refunded." if refunded else "Order cancelled.","success")
    else:
        # The status check stops this from undoing a cancellation made at the same moment
        confirming = new_status == "confirmed" and order["status"] != "confirmed"
        # The same goes for the warehouse and an order that an admin has just delivered
        allowed_from = WAREHOUSE_STATUSES if g.staff["role"] != "admin" else [s for s in ORDER_STATUSES if s != "cancelled"]
        with transaction() as run:
            changed = run(f"UPDATE orders SET status=%s WHERE id=%s AND status IN ({','.join(['%s']*len(allowed_from))})",
                          (new_status,oid,*allowed_from)).rowcount
            if confirming and changed:
                record_email(run, oid)
        if confirming and changed:
            notify_order_confirmed(oid)
            flash("Status updated — confirmation email queued.","success")
        else:
            flash("Status updated.","success")
    sync_and_warn()
    return redirect(url_for("order_detail",oid=oid))

@app.route("/orders/<int:oid>/delete", methods=["POST"])
@limiter.limit("20 per hour")
def delete_order(oid):
    order = query("SELECT status FROM orders WHERE id=%s",(oid,),one=True)
    if order and order["status"] != "cancelled":
        flash("Cancel the order first, so its payment and stock are returned.","warning")
        return redirect(url_for("order_detail",oid=oid))
    with transaction() as run:
        run("UPDATE documents SET order_id=NULL WHERE order_id=%s",(oid,))  # keep the documents
        for table in ("order_payments","order_contacts","stock_reservations","unsent_emails","order_items"):
            run(f"DELETE FROM {table} WHERE order_id=%s",(oid,))
        run("DELETE FROM orders WHERE id=%s",(oid,))
    flash("Order deleted.","warning")
    return redirect(url_for("orders"))

@app.route("/sync", methods=["POST"])
def sync_now():
    failed = sync_services()
    if failed:
        flash(f"Could not reach: {', '.join(failed)}. Check that they are running and try again.","warning")
    else:
        flash("Stock and orders are up to date in every service.","success")
    return redirect(url_for("dashboard"))

# ── Internal API (sibling services only) ──────────────────────────────────────
@app.before_request
def require_service_key():
    if request.path.startswith("/internal/") and not hmac.compare_digest(
            request.headers.get("X-Service-Key","").encode(), SERVICE_API_KEY.encode()):
        return jsonify({"error":"Unauthorized"}), 401

@app.route("/internal/stock/<sku>/adjust", methods=["POST"])
@limiter.exempt
def internal_adjust_stock(sku):
    data = request.get_json(silent=True)
    delta = data.get("delta") if isinstance(data, dict) else None
    if type(delta) is not int or not 0 < abs(delta) <= 10000:
        return jsonify({"error":"delta must be a whole number between -10000 and 10000, and not 0"}), 400
    with transaction() as run:
        changed = run("UPDATE products SET stock=stock+%s WHERE sku=%s AND stock+%s>=0",(delta,sku,delta)).rowcount
    if not changed:
        return jsonify({"error":"Unknown SKU, or stock would drop below zero"}), 409
    sync_services()
    return jsonify({"status":"ok"})

@app.route("/internal/orders/<int:oid>/status", methods=["POST"])
@limiter.exempt
def internal_order_status(oid):
    """The warehouse may move an order along, but not cancel, deliver or reopen it."""
    data = request.get_json(silent=True)
    status = data.get("status") if isinstance(data, dict) else None
    if status not in WAREHOUSE_STATUSES:
        return jsonify({"error":f"status must be one of {WAREHOUSE_STATUSES}"}), 400
    execute("UPDATE orders SET status=%s WHERE id=%s AND status IN ('confirmed','processing','shipped')",(status,oid))
    order = query("SELECT status FROM orders WHERE id=%s",(oid,),one=True)
    if not order or order["status"] != status:
        return jsonify({"error":"Order not found, delivered or cancelled"}), 409
    sync_services()
    return jsonify({"status":"ok"})

# ── Documents ─────────────────────────────────────────────────────────────────
@app.route("/documents")
def documents():
    doc_type,q = request.args.get("type",""),request.args.get("q","")
    ph = "%s" if USE_MYSQL else "?"
    sql = "SELECT d.*,o.id AS order_ref,p.name AS product_name FROM documents d LEFT JOIN orders o ON o.id=d.order_id LEFT JOIN products p ON p.id=d.product_id WHERE 1=1"
    params = []
    if doc_type:
        sql += f" AND d.doc_type={ph}"; params.append(doc_type)
    if q:
        sql += f" AND (d.title LIKE {ph} OR d.content LIKE {ph})"; params += [f"%{q}%"]*2
    rows = query(sql+" ORDER BY d.created_at DESC", params)
    return render_template("documents.html", docs=rows, doc_type=doc_type, q=q)

@app.route("/documents/new", methods=["GET","POST"])
@limiter.limit("30 per hour")
def new_document():
    orders_list   = query("SELECT id FROM orders ORDER BY id DESC")
    products_list = query("SELECT id,name FROM products ORDER BY name")
    if request.method == "POST":
        f = request.form
        file_url = upload_file(request.files["file"],"documents") if request.files.get("file") and request.files["file"].filename and allowed(request.files["file"].filename,ALLOWED_FILE) else None
        execute("INSERT INTO documents (title,content,doc_type,file_url,order_id,product_id) VALUES (%s,%s,%s,%s,%s,%s)",
                (f["title"],f.get("content"),f.get("doc_type","note"),file_url,f.get("order_id") or None,f.get("product_id") or None))
        flash("Document saved.","success")
        return redirect(url_for("documents"))
    return render_template("document_form.html", doc=None, orders=orders_list, products=products_list, use_s3=USE_S3)

@app.route("/documents/<int:did>/delete", methods=["POST"])
@limiter.limit("20 per hour")
def delete_document(did):
    execute("DELETE FROM documents WHERE id=%s",(did,))
    flash("Document deleted.","warning")
    return redirect(url_for("documents"))

# ── SQL Console ───────────────────────────────────────────────────────────────
# Off on AWS, where one stolen sign-in could otherwise read every customer
SQL_CONSOLE = (os.getenv("SQL_CONSOLE") or "on") != "off"

@app.context_processor
def console_switch():
    return {"sql_console_on": SQL_CONSOLE}

@app.route("/sql")
def sql_console():
    if not SQL_CONSOLE:
        abort(404)
    return render_template("sql_console.html", use_mysql=USE_MYSQL)

@app.route("/api/sql", methods=["POST"])
@limiter.limit("30 per hour; 5 per minute")
def run_sql():
    if not SQL_CONSOLE:
        abort(404)
    sql = request.json.get("sql","").strip()
    if not sql: return jsonify({"error":"No SQL."})
    first = sql.upper().split()[0] if sql.split() else ""
    if first not in {"SELECT","SHOW","DESCRIBE","EXPLAIN","WITH","PRAGMA"}:
        return jsonify({"error":"Only SELECT / SHOW / DESCRIBE / PRAGMA allowed."})
    try:
        if USE_MYSQL:
            conn = get_db()
            with conn.cursor() as cur:
                # The database refuses changes, whatever the query says
                cur.execute("START TRANSACTION READ ONLY")
                cur.execute(sql); rows = cur.fetchmany(500)
            conn.close()
            if not rows: return jsonify({"columns":[],"rows":[]})
            return jsonify({"columns":list(rows[0].keys()),"rows":[list(r.values()) for r in rows]})
        else:
            conn = sqlite3.connect(f"{pathlib.Path(SQLITE_PATH).absolute().as_uri()}?mode=ro", uri=True); conn.row_factory = sqlite3.Row
            cur  = conn.execute(sql); rows = cur.fetchmany(500); conn.close()
            if not rows: return jsonify({"columns":[],"rows":[]})
            return jsonify({"columns":list(rows[0].keys()),"rows":[list(dict(r).values()) for r in rows]})
    except Exception as e:
        return jsonify({"error":str(e)})

# ── Health ────────────────────────────────────────────────────────────────────
@app.route("/health")
@limiter.exempt
def health():
    """Is this process alive? Leaves the database out, so a short database
    failover does not make ECS replace every store task."""
    return jsonify({"status":"ok"}), 200

@app.route("/ready")
@limiter.exempt
def ready():
    """Can this process serve customers? Used by monitoring and release checks."""
    try:
        query("SELECT 1 AS ok", one=True)
        return jsonify({"status":"ok","db":"connected","s3":USE_S3}), 200
    except Exception as e:
        log.error("readiness check failed: %s", e)
        return jsonify({"status":"error"}), 503

# ══════════════════════════════════════════════════════════════════════════════
# STOREFRONT
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/store")
@limiter.limit("200 per hour")
def store_home():
    featured   = query("SELECT p.*,c.name AS category_name FROM products p LEFT JOIN categories c ON c.id=p.category_id WHERE p.stock>0 ORDER BY p.id DESC LIMIT 8")
    categories = query("SELECT * FROM categories ORDER BY name")
    return render_template("store/home.html", featured=featured, categories=categories)

@app.route("/store/products")
@limiter.limit("200 per hour")
def store_products():
    q,cat,sort = request.args.get("q",""),request.args.get("category",""),request.args.get("sort","")
    ph  = "%s" if USE_MYSQL else "?"
    sql = "SELECT p.*,c.name AS category_name FROM products p LEFT JOIN categories c ON c.id=p.category_id WHERE 1=1"
    params = []
    if q:
        sql += f" AND (p.name LIKE {ph} OR p.description LIKE {ph})"; params += [f"%{q}%"]*2
    if cat:
        sql += f" AND p.category_id={ph}"; params.append(cat)
    sql += {
        "price_asc": " ORDER BY p.price ASC", "price_desc": " ORDER BY p.price DESC",
        "name": " ORDER BY p.name ASC"
    }.get(sort, " ORDER BY p.name ASC")
    rows = query(sql, params)
    categories = query("SELECT * FROM categories ORDER BY name")
    return render_template("store/products.html", products=rows, categories=categories, q=q, cat=cat, sort=sort)

@app.route("/store/product/<int:pid>")
@limiter.limit("300 per hour")
def store_product(pid):
    product = query("SELECT p.*,c.name AS category_name FROM products p LEFT JOIN categories c ON c.id=p.category_id WHERE p.id=%s",(pid,),one=True)
    if not product: return redirect(url_for("store_products"))
    ph = "%s" if USE_MYSQL else "?"
    related = query(f"SELECT p.*,c.name AS category_name FROM products p LEFT JOIN categories c ON c.id=p.category_id WHERE p.category_id={ph} AND p.id!={ph} AND p.stock>0 LIMIT 4",(product["category_id"],pid)) if product.get("category_id") else []
    if len(related) < 4:  # top up with other products so the page always has suggestions
        have = [pid] + [r["id"] for r in related]
        marks = ",".join([ph] * len(have))
        # nosemgrep: python.flask.security.injection.tainted-sql-string.tainted-sql-string -- marks holds only placeholders
        related += query(f"SELECT p.*,c.name AS category_name FROM products p LEFT JOIN categories c ON c.id=p.category_id WHERE p.id NOT IN ({marks}) AND p.stock>0 ORDER BY p.id DESC LIMIT {4 - len(related)}",have)
    return render_template("store/product.html", product=product, related=related)

@app.route("/store/checkout")
def store_checkout():
    return render_template("store/checkout.html",
                           free_shipping_threshold=FREE_SHIPPING_THRESHOLD, shipping_fee=SHIPPING_FEE)

def parse_cart(cart):
    """Turn the browser's cart into {product_id: quantity}, or None if it is malformed."""
    if not isinstance(cart, list) or not 0 < len(cart) <= 50:
        return None
    quantities = {}
    for item in cart:
        if not isinstance(item, dict) or type(item.get("id")) is not int or type(item.get("qty")) is not int:
            return None
        if item["qty"] < 1:
            return None
        quantities[item["id"]] = quantities.get(item["id"], 0) + item["qty"]
    return quantities

@app.route("/store/order", methods=["POST"])
@limiter.limit("30 per hour; 6 per minute")
def store_place_order():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error":"Invalid request."}), 400
    quantities = parse_cart(data.get("cart"))
    if not quantities:
        return jsonify({"error":"Your cart is empty or invalid. Refresh the page and try again."}), 400
    name,email,phone,address,notes = (str(data.get(k) or "").strip() for k in ("name","email","phone","address","notes"))
    if not name or len(name) > 255:
        return jsonify({"error":"Enter your full name.","field":"name"}), 400
    if len(email) > 255 or not re.fullmatch(EMAIL, email):
        return jsonify({"error":"Enter a valid email address.","field":"email"}), 400
    if len(phone) > 50 or len(address) > 1000 or len(notes) > 2000:
        return jsonify({"error":"Shorten your phone, address or notes."}), 400
    try:
        cart_items = []
        for pid, qty in quantities.items():
            prod = query("SELECT name,sku,price,stock FROM products WHERE id=%s",(pid,),one=True)
            if not prod:
                return jsonify({"error":"A product in your cart is no longer sold. Remove it and try again."}), 400
            if qty > prod["stock"]:
                return jsonify({"error":f"Only {prod['stock']} of {prod['name']} available. Lower the quantity."}), 400
            cart_items.append({"id": pid, "qty": qty, "actual_price": float(prod["price"]), "prod": prod})
        # Prices always come from the database, never from the browser
        subtotal = sum(ci["actual_price"] * ci["qty"] for ci in cart_items)
        shipping = 0 if subtotal >= FREE_SHIPPING_THRESHOLD else SHIPPING_FEE
        total    = round(subtotal + shipping, 2)
        # The page sends the total it showed. Never charge a different one.
        if "total" in data:
            shown = data["total"]
            if type(shown) not in (int, float) or not abs(shown - total) < 0.005:
                return jsonify({"error":"A price has changed since you added it to your cart. Check the new total, then pay again.",
                                "prices":{ci["id"]: ci["actual_price"] for ci in cart_items}}), 409

        # Anyone can type any email here, so an order never changes a customer that
        # exists. Its own name, phone and address are kept with the order instead.
        existing = query("SELECT id FROM customers WHERE email=%s",(email,),one=True)
        if existing:
            cid = existing["id"]
        else:
            try:
                cid = execute("INSERT INTO customers (name,email,phone,address) VALUES (%s,%s,%s,%s)",(name,email,phone,address))
            except IntegrityError:  # the same new customer ordered twice at the same moment
                cid = query("SELECT id FROM customers WHERE email=%s",(email,),one=True)["id"]
        # Nothing ships and no email goes out until the payment is approved.
        # The payment starts as "unknown" so a crash mid-charge can still be traced.
        # Stock is held first, so nobody pays for an item that has just sold out.
        key = uuid.uuid4().hex
        try:
            with transaction() as run:
                oid = run("INSERT INTO orders (customer_id,status,total,notes) VALUES (%s,%s,%s,%s)",(cid,"pending",total,notes)).lastrowid
                run("INSERT INTO order_contacts (order_id,name,phone,address) VALUES (%s,%s,%s,%s)",(oid,name,phone,address))
                reserve_stock(run, oid, quantities)
                for ci in cart_items:
                    run("INSERT INTO order_items (order_id,product_id,quantity,unit_price) VALUES (%s,%s,%s,%s)",(oid,ci["id"],ci["qty"],ci["actual_price"]))
                run("INSERT INTO order_payments (order_id,idempotency_key,status) VALUES (%s,%s,%s)",(oid,key,"unknown"))
        except OutOfStock as e:
            return jsonify({"error":str(e)}), 409
        outcome, payment = charge_payment(oid, total, data.get("card"), key)
        if outcome == "invalid":
            with transaction() as run:
                release_stock(run, oid)
                run("DELETE FROM order_payments WHERE order_id=%s",(oid,))
                run("DELETE FROM order_contacts WHERE order_id=%s",(oid,))
                run("DELETE FROM order_items WHERE order_id=%s",(oid,))
                run("DELETE FROM orders WHERE id=%s",(oid,))
            return jsonify({"error":payment.get("error","Check your card details."),"field":payment.get("field")}), 422
        execute("UPDATE order_payments SET status=%s,payment_id=%s,card_brand=%s,card_last4=%s WHERE order_id=%s",
                (outcome,payment.get("id"),payment.get("card_brand"),payment.get("card_last4"),oid))
        if outcome == "unknown":
            return jsonify({"error":f"We could not confirm your payment. Order #{oid} is on hold. Contact us before trying again."}), 503
        if outcome != "approved":
            cancel_order(oid)
            if outcome == "declined":
                return jsonify({"error":payment.get("decline_reason") or "Your card was declined.","field":"number"}), 402
            return jsonify({"error":"Payments are unavailable and you were not charged. Try again in a few minutes."}), 503

        with transaction() as run:
            run("UPDATE orders SET status=%s WHERE id=%s",("confirmed",oid))
            record_email(run, oid)
        notify_order_confirmed(oid)
        sync_services()
        return jsonify({"order_id":oid})
    except Exception:
        log.exception("checkout failed")
        return jsonify({"error":"Something went wrong. Contact us before trying again."}), 500

@app.route("/store/success")
def store_success():
    return render_template("store/success.html", order_id=request.args.get("order",""))

# ── API ───────────────────────────────────────────────────────────────────────
@app.route("/api/dashboard")
@limiter.limit("60 per hour")
def api_dashboard():
    status_counts = query("SELECT status,COUNT(*) AS cnt FROM orders GROUP BY status")
    return jsonify({"status_counts":[dict(r) for r in status_counts]})

@app.route("/static/images/<path:filename>")
def serve_image(filename):
    return send_from_directory(
        os.path.join(os.path.dirname(__file__), "static", "images"),
        filename
    )

if USE_MYSQL:
    from db_migrate_mysql import init_mysql
    init_mysql()
elif not os.path.exists(SQLITE_PATH):
    from db_init import init_db
    init_db()

# Created here, not in db_init, so databases that already exist get it too
execute("""CREATE TABLE IF NOT EXISTS order_payments (
    order_id        INTEGER PRIMARY KEY,
    idempotency_key VARCHAR(64) NOT NULL,
    payment_id      VARCHAR(64),
    status          VARCHAR(20) NOT NULL,
    card_brand      VARCHAR(20),
    card_last4      VARCHAR(4)
)""")
# Who a shop order is for, as typed at checkout
execute("""CREATE TABLE IF NOT EXISTS order_contacts (
    order_id INTEGER PRIMARY KEY,
    name     VARCHAR(255) NOT NULL,
    phone    VARCHAR(50),
    address  TEXT
)""")
# One row per order that is holding stock
execute("CREATE TABLE IF NOT EXISTS stock_reservations (order_id INTEGER PRIMARY KEY)")
# One row per order email that the queue does not have yet
execute("CREATE TABLE IF NOT EXISTS unsent_emails (id VARCHAR(64) PRIMARY KEY, order_id INTEGER NOT NULL, created_at BIGINT NOT NULL)")
execute("CREATE TABLE IF NOT EXISTS sync_state (id INTEGER PRIMARY KEY, runs INTEGER NOT NULL)")
if not query("SELECT id FROM sync_state WHERE id=1", one=True):
    execute("INSERT INTO sync_state (id,runs) VALUES (1,0)")
if os.getenv("FLASK_ENV") != "release":  # the release task has no services to update
    try:
        sync_services()  # catch the other services up after a restart
    except Exception:
        log.exception("startup sync failed")

if __name__ == "__main__":
    print(f"  Acheter — Electronics Store")
    print(f"  Mode:    {'MySQL (RDS)' if USE_MYSQL else 'SQLite (local)'}")
    print(f"  Storage: {'S3 (' + S3_BUCKET + ')' if USE_S3 else 'Local (static/images/)'}")
    app.run(debug=True, port=5111, use_reloader=False)
