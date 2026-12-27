"""
acheter-notify — app.py
Order confirmation emails for Acheter Electronics Store.
Sends a "your order is confirmed" email to the customer, always CC'ing
ALWAYS_CC_EMAIL. Runs in its own container with its own audit log.
On AWS the orders arrive through SQS. Without a queue, the store calls this service.
Demo mode (no SMTP configured) logs the email instead of sending it.
"""

import json, os, smtplib, logging, random, string, time
from email.mime.text import MIMEText
from datetime import datetime, timezone

from flask import Flask, g, request, jsonify, render_template
from dotenv import load_dotenv

load_dotenv()

import db, staff
from auth import init_auth
from email_queue import Worker

log = logging.getLogger("acheter-notify")
logging.basicConfig(level=logging.INFO)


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

app = Flask(__name__, static_url_path="/assets")  # on AWS, CloudFront sends /static/ to the store's files in S3
init_auth(app, "notify", "Acheter Notifications", {"dashboard": staff.ANYONE})
SEES_CUSTOMERS = ("support",)

SMTP_HOST     = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT     = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER     = os.getenv("SMTP_USER", "").strip()
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
FROM_EMAIL    = os.getenv("FROM_EMAIL", "orders@acheter.example").strip()
FROM_NAME     = os.getenv("FROM_NAME", "Acheter Electronics").strip()
ALWAYS_CC_EMAIL = os.getenv("ALWAYS_CC_EMAIL", "").strip()
DEMO_MODE     = not bool(SMTP_HOST)


TABLES = {
    "notifications": """
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id        INTEGER NOT NULL,
        tracking_number VARCHAR(40),
        customer_name   TEXT,
        customer_email  TEXT,
        cc_email        TEXT,
        subject         TEXT,
        body            TEXT,
        status          VARCHAR(20) NOT NULL DEFAULT 'sent',
        detail          TEXT,
        created_at      VARCHAR(40) NOT NULL
    """,
    # One row per message from the queue. SQS can deliver the same message twice.
    "email_messages": """
        message_id      VARCHAR(64) PRIMARY KEY,
        tracking_number VARCHAR(40) NOT NULL,
        status          VARCHAR(20) NOT NULL,
        claimed_at      BIGINT NOT NULL
    """,
}


def init_db():
    db.init("notifications.db", TABLES)


def generate_tracking_number():
    return "ACH-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=8))


def render_email(customer_name, tracking_number, order_id):
    subject = f"Your Acheter order #{order_id} is confirmed!"
    body = (
        f"Hi {customer_name},\n\n"
        f"Thank you for shopping at Acheter Electronics! Your order has been confirmed "
        f"and is being processed.\n\n"
        f"Order #: {order_id}\n"
        f"Tracking number: {tracking_number}\n\n"
        f"We'll notify you once your order ships.\n\n"
        f"— {FROM_NAME}\n"
    )
    return subject, body


def send_email(to_email, subject, body):
    to_email = (to_email or "").strip()
    cc_email = ALWAYS_CC_EMAIL if ALWAYS_CC_EMAIL and ALWAYS_CC_EMAIL.lower() != to_email.lower() else None

    if DEMO_MODE:
        log.info("DEMO MODE — would send email to %s (cc: %s)\nSubject: %s\n%s",
                  to_email, cc_email or "-", subject, body)
        return "logged", "SMTP not configured — logged instead of sent (demo mode)", cc_email

    try:
        msg = MIMEText(body)
        msg["Subject"] = subject
        msg["From"] = f"{FROM_NAME} <{FROM_EMAIL}>"
        msg["To"] = to_email
        recipients = [to_email]
        if cc_email:
            msg["Cc"] = cc_email
            recipients.append(cc_email)
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=10) as server:
            server.starttls()
            if SMTP_USER:
                server.login(SMTP_USER, SMTP_PASSWORD)
            server.sendmail(FROM_EMAIL, recipients, msg.as_string())
        log.info("SENT: %s", subject)  # no addresses in the log
        return "sent", None, cc_email
    except Exception as e:
        # The full error can contain the address, so it is only on the dashboard
        log.error("FAILED to send: %s (%s)", subject, type(e).__name__)
        return "failed", str(e), cc_email


def send_confirmation(order_id, customer_name, customer_email, tracking_number, message_id=None):
    subject, body = render_email(customer_name, tracking_number, order_id)
    status, detail, cc_email = send_email(customer_email, subject, body)
    with db.transaction() as run:
        run("INSERT INTO notifications (order_id,tracking_number,customer_name,customer_email,cc_email,subject,body,status,detail,created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (order_id, tracking_number, customer_name, customer_email, cc_email, subject, body, status, detail,
             datetime.now(timezone.utc).isoformat()))
        if message_id:
            run("UPDATE email_messages SET status=%s WHERE message_id=%s", (status, message_id))
    return status, detail, cc_email


# ── Email queue ──────────────────────────────────────────────────────────────
CLAIM_SECONDS = 120  # longer than sending one email can take


def claim_message(message_id):
    """Returns (may send now, status, tracking number). Only one copy of this service may send."""
    now = int(time.time())
    # Saved on its own. In one transaction with the update, copies that get the same message deadlock on MySQL.
    db.execute("INSERT IGNORE INTO email_messages (message_id,tracking_number,status,claimed_at) VALUES (%s,%s,'waiting',0)",
               (message_id, generate_tracking_number()))
    with db.transaction() as run:
        # A claim older than CLAIM_SECONDS belongs to a copy that stopped halfway.
        # That email may have gone out, but a second one is better than none.
        claimed = run("UPDATE email_messages SET status='sending', claimed_at=%s WHERE message_id=%s "
                      "AND (status IN ('waiting','failed') OR (status='sending' AND claimed_at<%s))",
                      (now, message_id, now - CLAIM_SECONDS)).rowcount
        row = run("SELECT status, tracking_number FROM email_messages WHERE message_id=%s", (message_id,)).fetchone()
    return claimed == 1, row["status"], row["tracking_number"]


def handle_message(text):
    """Sends the email of one queue message. Returns True when the message can be deleted."""
    try:
        data = json.loads(text)
        message_id, order_id = data["message_id"], data["order_id"]
        name, email = data["customer_name"], data["customer_email"].strip()
        if not (isinstance(message_id, str) and 16 <= len(message_id) <= 64 and type(order_id) is int
                and isinstance(name, str) and email):
            raise ValueError("wrong values")
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        log.error("email message cannot be read, leaving it for the failed queue: %r", e)
        return False
    may_send, status, tracking_number = claim_message(message_id)
    if not may_send:
        return status in ("sent", "logged")  # otherwise another copy is sending it now
    return send_confirmation(order_id, name, email, tracking_number, message_id)[0] != "failed"


ORDER_EMAIL_QUEUE_URL = os.getenv("ORDER_EMAIL_QUEUE_URL", "").strip()
email_worker = Worker(ORDER_EMAIL_QUEUE_URL, handle_message) if ORDER_EMAIL_QUEUE_URL else None  # started in gunicorn.conf.py


@app.route("/health")
def health():
    return jsonify({"status": "ok", "service": "acheter-notify", "demo_mode": DEMO_MODE}), 200


@app.route("/notify/order-confirmed", methods=["POST"])
def notify_order_confirmed():
    data = request.get_json(silent=True) or {}
    order_id = data.get("order_id")
    customer_name = data.get("customer_name", "Customer")
    customer_email = (data.get("customer_email") or "").strip()

    if not order_id or not customer_email:
        return jsonify({"error": "order_id and customer_email are required"}), 400

    tracking_number = generate_tracking_number()
    status, detail, cc_email = send_confirmation(order_id, customer_name, customer_email, tracking_number)

    if status == "failed":
        return jsonify({"status": status, "tracking_number": tracking_number, "detail": detail}), 502
    return jsonify({"status": status, "tracking_number": tracking_number, "cc": cc_email, "detail": detail}), 200


@app.route("/")
def dashboard():
    rows = db.query("SELECT * FROM notifications ORDER BY id DESC LIMIT 100")
    # The detail column can hold an address too, in an error from the mail server
    rows = staff.hide_customers(rows, ("customer_name", "customer_email", "detail"), SEES_CUSTOMERS)
    return render_template("index.html", notifications=rows, demo_mode=DEMO_MODE,
                           cc_email=ALWAYS_CC_EMAIL if staff.may(g.staff, SEES_CUSTOMERS) else "")


if __name__ == "__main__":
    init_db()
    print(f"  acheter-notify starting — demo_mode={DEMO_MODE}  always_cc={ALWAYS_CC_EMAIL or '(none)'}")
    app.run(host="0.0.0.0", port=5001, use_reloader=False)
else:
    init_db()
