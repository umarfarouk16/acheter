"""
acheter-warehouse — app.py
Inventory management and fulfillment tracking for Acheter Electronics Store.
Owns its own database and kanban dashboard. The store holds the true stock
counts and order statuses and sends them to /warehouse/sync after every change.
Changes made on this dashboard go to the store first, which then syncs back.
"""

import json, os, logging
import urllib.error, urllib.request
from urllib.parse import quote
from datetime import datetime, timezone

from flask import Flask, g, request, jsonify, render_template, redirect, url_for
from dotenv import load_dotenv

load_dotenv()

import db, staff
from auth import DEV_SERVICE_KEY, init_auth

app = Flask(__name__, static_url_path="/assets")  # on AWS, CloudFront sends /static/ to the store's files in S3
init_auth(app, "warehouse", "Acheter Warehouse", {
    "dashboard": staff.ANYONE, "api_inventory": staff.ANYONE,
    "adjust_inventory": ("warehouse",), "advance_status": ("warehouse",)})
SEES_CUSTOMERS = ("support", "warehouse")
log = logging.getLogger("acheter-warehouse")
logging.basicConfig(level=logging.INFO)

STATUS_FLOW = ["received", "picking", "packed", "shipped"]
# Board column -> order status in the store, and the way back
TO_STORE   = {"received": "confirmed", "picking": "processing", "packed": "processing", "shipped": "shipped"}
FROM_STORE = {"pending": "received", "confirmed": "received", "processing": "picking",
              "shipped": "shipped", "delivered": "shipped", "cancelled": "cancelled"}

STORE_SERVICE_URL = os.getenv("STORE_SERVICE_URL", "http://localhost:5111")
SERVICE_API_KEY   = os.getenv("SERVICE_API_KEY") or DEV_SERVICE_KEY

SEED_INVENTORY = [
    ("ACH-001", "iPhone 16 Pro",              25,  5),
    ("ACH-002", "MacBook Air M3 13\"",         15,  3),
    ("ACH-003", "Sony WH-1000XM5 Headphones", 40, 10),
    ("ACH-004", "iPad Pro 11\" M4",            20,  5),
    ("ACH-005", "Samsung 55\" 4K QLED TV",     10,  3),
    ("ACH-006", "PlayStation 5 Slim",          30,  8),
    ("ACH-007", "DJI Mini 4 Pro Drone",        12,  3),
    ("ACH-008", "Apple Watch Series 10",       35, 10),
]


TABLES = {
    "inventory": """
        sku            VARCHAR(100) PRIMARY KEY,
        product_name   VARCHAR(255) NOT NULL,
        quantity       INTEGER NOT NULL DEFAULT 0,
        reorder_level  INTEGER NOT NULL DEFAULT 5,
        updated_at     VARCHAR(40)
    """,
    "warehouse_orders": """
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id       INTEGER NOT NULL,
        customer_name  TEXT,
        status         VARCHAR(20) NOT NULL DEFAULT 'received',
        created_at     VARCHAR(40) NOT NULL,
        updated_at     VARCHAR(40) NOT NULL
    """,
    "warehouse_order_items": """
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        warehouse_order_id  INTEGER NOT NULL,
        sku                 VARCHAR(100),
        product_name        VARCHAR(255),
        quantity            INTEGER NOT NULL,
        unit_price          DOUBLE PRECISION,
        FOREIGN KEY (warehouse_order_id) REFERENCES warehouse_orders(id) ON DELETE CASCADE
    """,
    "sync_state": """
        id      INTEGER PRIMARY KEY CHECK(id = 1),
        version BIGINT NOT NULL
    """,
}


def init_db():
    db.init("warehouse.db", TABLES)
    db.execute("INSERT IGNORE INTO sync_state (id,version) VALUES (1,0)")
    with db.transaction() as run:
        # Sample stock is only for the time before the store's first sync. After
        # that, a new copy starting up must not bring back products that were removed.
        run("UPDATE sync_state SET version=version WHERE id=1")  # wait for a sync that is running
        if run("SELECT version FROM sync_state WHERE id=1").fetchone()["version"] == 0:
            for sku, name, qty, reorder in SEED_INVENTORY:
                run("INSERT IGNORE INTO inventory (sku,product_name,quantity,reorder_level,updated_at) VALUES (%s,%s,%s,%s,%s)",
                    (sku, name, qty, reorder, datetime.now(timezone.utc).isoformat()))


@app.route("/health")
def health():
    return jsonify({"status": "ok", "service": "acheter-warehouse"}), 200


@app.route("/warehouse/sync", methods=["PUT"])
def sync_from_store():
    """The store sends all stock counts and its recent orders here. Safe to repeat."""
    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or type(data.get("version")) is not int
            or not isinstance(data.get("inventory"), list) or not isinstance(data.get("orders"), list)):
        return jsonify({"error": "version, inventory and orders are required"}), 400
    now = datetime.now(timezone.utc).isoformat()
    try:
        with db.transaction() as run:
            # Also locks this row, so copies of this service apply syncs one at a time
            if run("UPDATE sync_state SET version=%s WHERE id=1 AND version<%s", (data["version"],) * 2).rowcount == 0:
                return jsonify({"status": "ignored", "reason": "newer data already applied"})

            current = {r["sku"]: r for r in run("SELECT * FROM inventory").fetchall()}
            for item in data["inventory"]:
                old = current.pop(item["sku"], None)
                if not old:
                    run("INSERT INTO inventory (sku,product_name,quantity,updated_at) VALUES (%s,%s,%s,%s)",
                        (item["sku"], item["name"], item["quantity"], now))
                elif (old["product_name"], old["quantity"]) != (item["name"], item["quantity"]):
                    run("UPDATE inventory SET product_name=%s, quantity=%s, updated_at=%s WHERE sku=%s",
                        (item["name"], item["quantity"], now, item["sku"]))
            for sku in current:  # no longer sold by the store
                run("DELETE FROM inventory WHERE sku=%s", (sku,))

            for o in data["orders"]:
                status = FROM_STORE[o["status"]]
                row = run("SELECT id, status FROM warehouse_orders WHERE order_id=%s ORDER BY id DESC LIMIT 1",
                          (o["order_id"],)).fetchone()
                if not row:
                    if o["status"] in ("pending", "cancelled"):
                        continue  # not paid, so nothing to pack
                    wo_id = run(
                        "INSERT INTO warehouse_orders (order_id,customer_name,status,created_at,updated_at) VALUES (%s,%s,%s,%s,%s)",
                        (o["order_id"], o["customer_name"], status, o["created_at"], now)).lastrowid
                    for i in o["items"]:
                        run("INSERT INTO warehouse_order_items (warehouse_order_id,sku,product_name,quantity,unit_price) "
                            "VALUES (%s,%s,%s,%s,%s)", (wo_id, i["sku"], i["name"], i["quantity"], i["price"]))
                elif status != row["status"] and not (status == "picking" and row["status"] == "packed"):
                    run("UPDATE warehouse_orders SET status=%s, updated_at=%s WHERE id=%s", (status, now, row["id"]))
    except (KeyError, TypeError, *db.BAD_DATA) as e:
        log.error("rejected sync: %r", e)
        return jsonify({"error": "Malformed sync data"}), 400
    return jsonify({"status": "ok"})


def ask_store(path, payload):
    """Ask the store to make a change. Returns None on success, or an error code."""
    req = urllib.request.Request(f"{STORE_SERVICE_URL}{path}", json.dumps(payload).encode(),
                                 {"Content-Type": "application/json", "X-Service-Key": SERVICE_API_KEY})
    try:
        with urllib.request.urlopen(req, timeout=10):
            return None
    except urllib.error.HTTPError as e:
        log.warning("store refused %s: %s", path, e.code)
        return "refused" if e.code in (404, 409) else "unavailable"
    except OSError as e:
        log.warning("store unreachable for %s: %s", path, e)
        return "unavailable"


def reply(error):
    if request.is_json:
        if error:
            return jsonify({"error": error}), 409 if error == "refused" else 503
        return jsonify({"status": "ok"})
    return redirect(url_for("dashboard", error=error))


@app.route("/warehouse/inventory", methods=["GET"])
def api_inventory():
    return jsonify(db.query("SELECT * FROM inventory ORDER BY product_name"))


@app.route("/warehouse/inventory/<sku>/adjust", methods=["POST"])
def adjust_inventory(sku):
    data = request.get_json(silent=True) or request.form
    try:
        delta = int(data.get("delta", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "delta must be a whole number"}), 400
    return reply(ask_store(f"/internal/stock/{quote(sku, safe='')}/adjust", {"delta": delta}))


@app.route("/warehouse/orders/<int:wo_id>/status", methods=["POST"])
def advance_status(wo_id):
    data = request.get_json(silent=True) or request.form
    new_status = data.get("status")
    if new_status not in STATUS_FLOW:
        return jsonify({"error": f"status must be one of {STATUS_FLOW}"}), 400
    row = db.query("SELECT order_id FROM warehouse_orders WHERE id = %s", (wo_id,), one=True)
    if not row:
        return jsonify({"error": "Order not found"}), 404
    error = ask_store(f"/internal/orders/{row['order_id']}/status", {"status": TO_STORE[new_status]})
    if not error:
        # The store does not tell picking and packed apart, so that detail is kept here
        db.execute("UPDATE warehouse_orders SET status = %s, updated_at = %s WHERE id = %s AND status != 'cancelled'",
                   (new_status, datetime.now(timezone.utc).isoformat(), wo_id))
    return reply(error)


@app.route("/")
def dashboard():
    inventory = db.query("SELECT * FROM inventory ORDER BY product_name")
    orders = staff.hide_customers(db.query("SELECT * FROM warehouse_orders ORDER BY created_at DESC LIMIT 50"),
                                  ("customer_name",), SEES_CUSTOMERS)
    items = {o["id"]: [] for o in orders}
    if items:
        marks = ",".join(["%s"] * len(items))
        for i in db.query(f"SELECT * FROM warehouse_order_items WHERE warehouse_order_id IN ({marks}) ORDER BY id", tuple(items)):
            items[i["warehouse_order_id"]].append(i)
    orders_by_status = {s: [] for s in STATUS_FLOW + ["cancelled"]}
    for o in orders:
        orders_by_status.setdefault(o["status"], []).append({"order": o, "items": items[o["id"]]})
    return render_template(
        "index.html",
        inventory=inventory,
        orders_by_status=orders_by_status,
        status_flow=STATUS_FLOW,
        can_change=staff.may(g.get("staff"), ("warehouse",)),
        error={
            "refused": "The store refused that change. The order may be delivered or cancelled, or the stock would drop below zero.",
            "unavailable": "The store did not respond, so nothing was changed. Try again shortly.",
        }.get(request.args.get("error")),
    )


if __name__ == "__main__":
    init_db()
    print("  acheter-warehouse starting on :5002")
    app.run(host="0.0.0.0", port=5002, use_reloader=False)
else:
    init_db()
