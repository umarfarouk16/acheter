"""
acheter-orders — app.py
Dedicated order tracking microservice for Acheter Electronics Store.
Receives order registration events from the main app and maintains an
independent audit log with full status history. Provides a dashboard
showing all orders across the system.
"""

import logging
from datetime import datetime, timezone

from flask import Flask, g, request, jsonify, render_template
from dotenv import load_dotenv

load_dotenv()

import db, staff
from auth import init_auth

app = Flask(__name__, static_url_path="/assets")  # on AWS, CloudFront sends /static/ to the store's files in S3
init_auth(app, "orders", "Acheter Orders", {"dashboard": staff.ANYONE, "list_orders": staff.ANYONE})
CUSTOMER_FIELDS, SEES_CUSTOMERS = ("customer_name", "customer_email"), ("support", "warehouse")
log = logging.getLogger("acheter-orders")
logging.basicConfig(level=logging.INFO)

TABLES = {
    "orders": """
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id       INTEGER NOT NULL UNIQUE,
        customer_name  TEXT,
        customer_email TEXT,
        total          DOUBLE PRECISION,
        status         VARCHAR(20) NOT NULL DEFAULT 'confirmed',
        created_at     VARCHAR(40) NOT NULL,
        updated_at     VARCHAR(40) NOT NULL
    """,
    "order_events": """
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id   INTEGER NOT NULL,
        event_type VARCHAR(40) NOT NULL,
        detail     TEXT,
        created_at VARCHAR(40) NOT NULL,
        FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
    """,
    "sync_state": """
        id      INTEGER PRIMARY KEY CHECK(id = 1),
        version BIGINT NOT NULL
    """,
}


def init_db():
    db.init("orders.db", TABLES)
    db.execute("INSERT IGNORE INTO sync_state (id,version) VALUES (1,0)")


@app.route("/health")
def health():
    return jsonify({"status": "ok", "service": "acheter-orders"}), 200


@app.route("/orders/sync", methods=["PUT"])
def sync_orders():
    """The store sends its recent orders here after every change. Safe to repeat."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or type(data.get("version")) is not int or not isinstance(data.get("orders"), list):
        return jsonify({"error": "version and orders are required"}), 400
    now = datetime.now(timezone.utc).isoformat()
    try:
        with db.transaction() as run:
            # Also locks this row, so copies of this service apply syncs one at a time
            if run("UPDATE sync_state SET version=%s WHERE id=1 AND version<%s", (data["version"],) * 2).rowcount == 0:
                return jsonify({"status": "ignored", "reason": "newer data already applied"})
            for o in data["orders"]:
                row = run("SELECT id, status FROM orders WHERE order_id=%s", (o["order_id"],)).fetchone()
                if not row:
                    if o["status"] in ("pending", "cancelled"):
                        continue  # never paid, so never a real order here
                    row_id = run(
                        "INSERT INTO orders (order_id,customer_name,customer_email,total,status,created_at,updated_at) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                        (o["order_id"], o["customer_name"], o["customer_email"], o["total"], o["status"],
                         o["created_at"], now)).lastrowid
                    event = ("registered", f"status={o['status']}")
                elif row["status"] != o["status"]:
                    row_id = row["id"]
                    run("UPDATE orders SET status=%s, updated_at=%s WHERE id=%s", (o["status"], now, row_id))
                    event = ("status_change", f"{row['status']} -> {o['status']}")
                else:
                    continue
                run("INSERT INTO order_events (order_id,event_type,detail,created_at) VALUES (%s,%s,%s,%s)",
                    (row_id, *event, now))
    except (KeyError, TypeError, *db.BAD_DATA) as e:
        log.error("rejected order sync: %r", e)
        return jsonify({"error": "Malformed order data"}), 400
    return jsonify({"status": "ok"})


@app.route("/orders", methods=["GET"])
def list_orders():
    rows = db.query("SELECT * FROM orders ORDER BY created_at DESC LIMIT 200")
    if "staff" in g:  # sibling services get everything
        rows = staff.hide_customers(rows, CUSTOMER_FIELDS, SEES_CUSTOMERS)
    return jsonify(rows)


@app.route("/")
def dashboard():
    orders = staff.hide_customers(db.query("SELECT * FROM orders ORDER BY created_at DESC LIMIT 100"),
                                  CUSTOMER_FIELDS, SEES_CUSTOMERS)
    total_count = db.query("SELECT COUNT(*) AS n FROM orders", one=True)["n"]
    total_revenue = db.query("SELECT COALESCE(SUM(total),0) AS n FROM orders WHERE status != 'cancelled'", one=True)["n"]
    status_counts = db.query("SELECT status, COUNT(*) AS cnt FROM orders GROUP BY status")
    return render_template(
        "index.html",
        orders=orders,
        total_count=total_count,
        total_revenue=total_revenue,
        status_counts=status_counts,
    )


if __name__ == "__main__":
    init_db()
    print("  acheter-orders starting on :5003")
    app.run(host="0.0.0.0", port=5003, use_reloader=False)
else:
    init_db()
