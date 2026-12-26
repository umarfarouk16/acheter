"""
acheter-notify — app.py
Order confirmation emails for Acheter Electronics Store.
Sends a "your order is confirmed" email to the customer, always CC'ing
ALWAYS_CC_EMAIL. Runs in its own pod with its own audit log.
Demo mode (no SMTP configured) logs the email instead of sending it.
"""

import os, smtplib, logging, random, string
from email.mime.text import MIMEText
from datetime import datetime, timezone

from flask import Flask, request, jsonify, render_template
from dotenv import load_dotenv

load_dotenv()

import db
from auth import init_auth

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

app = Flask(__name__)
init_auth(app, "Acheter Notifications")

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
        log.info("SENT email to %s (cc: %s)", to_email, cc_email or "-")
        return "sent", None, cc_email
    except Exception as e:
        log.error("FAILED to send email to %s: %s", to_email, e)
        return "failed", str(e), cc_email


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
    subject, body = render_email(customer_name, tracking_number, order_id)
    status, detail, cc_email = send_email(customer_email, subject, body)

    db.execute(
        "INSERT INTO notifications (order_id,tracking_number,customer_name,customer_email,cc_email,subject,body,status,detail,created_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (order_id, tracking_number, customer_name, customer_email, cc_email, subject, body, status, detail,
         datetime.now(timezone.utc).isoformat()))

    if status == "failed":
        return jsonify({"status": status, "tracking_number": tracking_number, "detail": detail}), 502
    return jsonify({"status": status, "tracking_number": tracking_number, "cc": cc_email, "detail": detail}), 200


@app.route("/")
def dashboard():
    rows = db.query("SELECT * FROM notifications ORDER BY id DESC LIMIT 100")
    return render_template("index.html", notifications=rows, demo_mode=DEMO_MODE, cc_email=ALWAYS_CC_EMAIL)


if __name__ == "__main__":
    init_db()
    print(f"  acheter-notify starting — demo_mode={DEMO_MODE}  always_cc={ALWAYS_CC_EMAIL or '(none)'}")
    app.run(host="0.0.0.0", port=5001, use_reloader=False)
else:
    init_db()
