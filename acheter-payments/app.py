"""
acheter-payments — app.py
Simulated payment gateway for Acheter Electronics Store.
Owns its own database and dashboard. The main app POSTs to /payments during
checkout and only confirms the order when the payment is approved.

No real money moves. Only the published test cards below are accepted, so a
real card number is rejected and never stored. For accepted cards, only the
brand and last four digits are saved.
"""

import functools, hmac, logging, os, re, uuid
from datetime import datetime, timezone

from flask import Flask, Response, jsonify, render_template, request
from dotenv import load_dotenv

load_dotenv()

import db

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
log = logging.getLogger("acheter-payments")
logging.basicConfig(level=logging.INFO)

DEV_API_KEY    = "dev-payments-key"
API_KEY        = os.getenv("PAYMENTS_API_KEY") or DEV_API_KEY
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME") or "admin"
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD") or "changeme"

if os.getenv("FLASK_ENV") == "production" and (API_KEY == DEV_API_KEY or ADMIN_PASSWORD == "changeme"):
    raise RuntimeError("Set PAYMENTS_API_KEY and ADMIN_PASSWORD before running in production")

# number -> (brand, decline reason or None when approved)
TEST_CARDS = {
    "4242424242424242": ("Visa", None),
    "5555555555554444": ("Mastercard", None),
    "4000000000000002": ("Visa", "Your card was declined. Try a different card."),
    "4000000000009995": ("Visa", "Your card has insufficient funds. Try a different card."),
}


TABLES = {
    "payments": """
        id              VARCHAR(40) PRIMARY KEY,
        idempotency_key VARCHAR(64) NOT NULL UNIQUE,
        order_id        INTEGER NOT NULL,
        amount_cents    INTEGER NOT NULL CHECK(amount_cents > 0),
        currency        VARCHAR(3) NOT NULL DEFAULT 'USD',
        card_brand      VARCHAR(20) NOT NULL,
        card_last4      VARCHAR(4) NOT NULL,
        status          VARCHAR(20) NOT NULL CHECK(status IN ('approved','declined','refunded')),
        decline_reason  TEXT,
        created_at      VARCHAR(40) NOT NULL,
        updated_at      VARCHAR(40) NOT NULL
    """,
}


def now():
    return datetime.now(timezone.utc).isoformat()


def same(a, b):
    return hmac.compare_digest(a.encode(), b.encode())


def require_service_key(view):
    """Only sibling services that hold the shared key may move money."""
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if not same(request.headers.get("X-Service-Key", ""), API_KEY):
            return jsonify({"error": "Unauthorized"}), 401
        return view(*args, **kwargs)
    return wrapped


def require_admin(view):
    """The dashboard uses the same admin login as the store, via Basic auth."""
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        auth = request.authorization
        ok = (auth and auth.type == "basic"
              and same(auth.username or "", ADMIN_USERNAME)
              and same(auth.password or "", ADMIN_PASSWORD))
        if not ok:
            return Response("Login required", 401, {"WWW-Authenticate": 'Basic realm="Acheter Payments"'})
        return view(*args, **kwargs)
    return wrapped


def validate_card(card):
    """Return (number, None) or (None, (field, message))."""
    if not isinstance(card, dict):
        return None, ("number", "Enter your card details.")
    number = re.sub(r"[ -]", "", str(card.get("number", "")))
    if number not in TEST_CARDS:
        return None, ("number", "Use one of the demo cards. Real cards are not accepted.")
    match = re.fullmatch(r"(0[1-9]|1[0-2])/([0-9]{2})", str(card.get("expiry", "")).strip())
    if not match:
        return None, ("expiry", "Enter the expiry date as MM/YY.")
    today = datetime.now(timezone.utc)
    if (2000 + int(match[2]), int(match[1])) < (today.year, today.month):
        return None, ("expiry", "This card has expired. Enter a future date.")
    if not re.fullmatch(r"[0-9]{3}", str(card.get("cvc", ""))):
        return None, ("cvc", "Enter the 3-digit security code.")
    return number, None


def payment_response(row):
    body = {k: row[k] for k in ("id", "order_id", "amount_cents", "currency", "card_brand",
                                "card_last4", "status", "decline_reason")}
    return jsonify(body), 402 if row["status"] == "declined" else 200


@app.route("/health")
def health():
    return jsonify({"status": "ok", "service": "acheter-payments", "mode": "simulated"}), 200


@app.route("/payments", methods=["POST"])
@require_service_key
def create_payment():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "A JSON object is required"}), 400
    key, order_id, amount = data.get("idempotency_key"), data.get("order_id"), data.get("amount_cents")
    if not isinstance(key, str) or not 16 <= len(key) <= 64:
        return jsonify({"error": "idempotency_key must be 16 to 64 characters"}), 400
    if type(order_id) is not int or type(amount) is not int or order_id < 1 or not 0 < amount <= 100_000_000:
        return jsonify({"error": "order_id and amount_cents must be positive integers"}), 400

    number, problem = validate_card(data.get("card"))
    if problem:
        return jsonify({"error": problem[1], "field": problem[0]}), 422

    brand, decline_reason = TEST_CARDS[number]
    status, ts = ("declined" if decline_reason else "approved"), now()
    try:
        # The UNIQUE key makes a retry return the first result, never a second charge.
        db.execute(
            "INSERT INTO payments (id,idempotency_key,order_id,amount_cents,card_brand,card_last4,"
            "status,decline_reason,created_at,updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (f"pay_{uuid.uuid4().hex}", key, order_id, amount, brand, number[-4:], status, decline_reason, ts, ts))
    except db.IntegrityError:
        pass  # this key was used before: answer with the first result
    row = db.query("SELECT * FROM payments WHERE idempotency_key=%s", (key,), one=True)
    if (row["order_id"], row["amount_cents"], row["card_last4"]) != (order_id, amount, number[-4:]):
        return jsonify({"error": "idempotency_key was already used for a different payment"}), 409
    log.info("payment %s order=%s amount_cents=%s status=%s", row["id"], order_id, amount, row["status"])
    return payment_response(row)


@app.route("/payments/by-key/<key>")
@require_service_key
def find_payment(key):
    """Lets the store find out what happened after a timeout."""
    row = db.query("SELECT * FROM payments WHERE idempotency_key=%s", (key,), one=True)
    if not row:
        return jsonify({"error": "Payment not found"}), 404
    return payment_response(row)[0], 200


@app.route("/payments/<payment_id>/refund", methods=["POST"])
@require_service_key
def refund_payment(payment_id):
    db.execute("UPDATE payments SET status='refunded', updated_at=%s WHERE id=%s AND status='approved'",
               (now(), payment_id))
    row = db.query("SELECT * FROM payments WHERE id=%s", (payment_id,), one=True)
    if not row:
        return jsonify({"error": "Payment not found"}), 404
    if row["status"] != "refunded":
        return jsonify({"error": "Only approved payments can be refunded"}), 409
    log.info("refund %s order=%s", payment_id, row["order_id"])
    return payment_response(row)


@app.route("/")
@require_admin
def dashboard():
    payments = db.query("SELECT * FROM payments ORDER BY created_at DESC LIMIT 100")
    totals = {r["status"]: r for r in db.query(
        "SELECT status, COUNT(*) AS cnt, SUM(amount_cents) AS cents FROM payments GROUP BY status")}
    return render_template("index.html", payments=payments, totals=totals)


db.init("payments.db", TABLES)

if __name__ == "__main__":
    print("  acheter-payments starting on :5004")
    app.run(host="127.0.0.1", port=5004)
