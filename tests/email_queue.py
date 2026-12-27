"""Checks order emails through the queue: store -> SQS -> notify, against a stand-in for SQS.

Run: python tests/email_queue.py   (uses each service's own .venv when it has one)
With TEST_MYSQL=1 the services use the MySQL of tests/compose.mysql.yml instead of SQLite.
Services run with the exact gunicorn command of their Dockerfile.
"""
import datetime, hashlib, http.server, json, os, pathlib, signal, subprocess, sys, tempfile, threading, time, uuid

import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRATCH = pathlib.Path(tempfile.mkdtemp())
PORTS = {"store": 17111, "notify": 17001, "payments": 17004}
MYSQL = os.getenv("TEST_MYSQL") == "1"
HIDE_SECONDS = 2  # SQS hides a message this long after handing it out. 60 on AWS
failures = 0


def check(name, passed, info=""):
    global failures
    failures += not passed
    print("PASS" if passed else "FAIL", name, "" if passed else info)


def until(test, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if test():
            return True
        time.sleep(0.1)
    return False


# ── A stand-in for SQS ───────────────────────────────────────────────────────
lock = threading.Lock()
queue = {}   # message id -> {"body", "visible", "receives"}
sent = []    # every body the store sent
down = threading.Event()


class SQS(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args): pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        action = self.headers["X-Amz-Target"].split(".")[1]
        reply, status = {}, 200
        if down.is_set():
            reply, status = {"__type": "ServiceUnavailable", "message": "down"}, 503
        elif action == "SendMessage":
            with lock:
                put(data["MessageBody"])
                sent.append(data["MessageBody"])
            reply = {"MessageId": "m", "MD5OfMessageBody": hashlib.md5(data["MessageBody"].encode()).hexdigest()}
        elif action == "ReceiveMessage":
            end = time.time() + min(data.get("WaitTimeSeconds", 0), 1)
            while not reply and time.time() < end:
                with lock:
                    for key, m in queue.items():
                        if m["visible"] <= time.time():
                            m["visible"] = time.time() + HIDE_SECONDS
                            m["receives"] += 1
                            reply = {"Messages": [{"MessageId": key, "ReceiptHandle": key, "Body": m["body"],
                                                   "MD5OfBody": hashlib.md5(m["body"].encode()).hexdigest()}]}
                            break
                time.sleep(0.05)
        elif action == "DeleteMessage":
            with lock:
                queue.pop(data["ReceiptHandle"], None)
        body = json.dumps(reply).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/x-amz-json-1.0")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass  # the service was stopped while it waited


def put(body):
    key = uuid.uuid4().hex
    queue[key] = {"body": body, "visible": 0, "receives": 0}
    return key


sqs = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SQS)
threading.Thread(target=sqs.serve_forever, daemon=True).start()

# ── Services ─────────────────────────────────────────────────────────────────
for name in ("MYSQL_HOST", "S3_BUCKET", "AWS_PROFILE", "AWS_SESSION_TOKEN", "COGNITO_USER_POOL_ID"):
    os.environ.pop(name, None)
base = dict(os.environ, SERVICE_API_KEY="s" * 32, PAYMENTS_API_KEY="k" * 32, SECRET_KEY="t" * 32, ADMIN_PASSWORD="test-admin", PYTHONDONTWRITEBYTECODE="1",
            NO_PROXY="*",  # on a Mac, looking up the system's proxy settings crashes forked processes
            AWS_ENDPOINT_URL_SQS=f"http://127.0.0.1:{sqs.server_port}", AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test", AWS_REGION="us-east-1",
            ORDER_EMAIL_QUEUE_URL=f"http://127.0.0.1:{sqs.server_port}/1/emails", EMAIL_RETRY_SECONDS="2",
            # Nothing listens on port 1, so the store cannot reach notify except through the queue
            **{f"{s}_SERVICE_URL": "http://127.0.0.1:1" for s in ("NOTIFICATION", "WAREHOUSE", "ORDERS", "STORE")},
            PAYMENTS_SERVICE_URL=f"http://127.0.0.1:{PORTS['payments']}")
log = open(SCRATCH / "log", "w")
procs = {}


def python(service):
    venv = ROOT / f"acheter-{service}/.venv/bin/python"
    return str(venv) if venv.exists() else sys.executable


def mysql(**k):
    import pymysql
    return pymysql.connect(host="127.0.0.1", port=13306, user="root", password="root-test", autocommit=True, **k)


def env(service):
    (SCRATCH / service).mkdir(exist_ok=True)
    extra = dict(MYSQL_HOST="127.0.0.1", MYSQL_PORT="13306", MYSQL_USER=f"queue_{service}", MYSQL_PASSWORD=f"{service}-Test-Passw0rd", MYSQL_DB=f"queue_{service}") if MYSQL else {}
    return dict(base, DATA_DIR=str(SCRATCH / service), **extra)


if MYSQL:
    names = ("store", "payments", "orders", "warehouse", "notify")
    c = mysql()
    for n in names:
        c.cursor().execute(f"DROP DATABASE IF EXISTS queue_{n}")
    c.close()
    logins = {f"DB_{n.upper()}": json.dumps({"username": f"queue_{n}", "password": f"{n}-Test-Passw0rd"}) for n in names}
    subprocess.run([python("store"), "release.py"], cwd=ROOT / "acheter-store", check=True, timeout=120, stdout=log, stderr=log,
                   env=dict(base, MYSQL_HOST="127.0.0.1", MYSQL_PORT="13306", DB_ADMIN=json.dumps({"username": "root", "password": "root-test"}), **logins))


def start(service):
    text = (ROOT / f"acheter-{service}/Dockerfile").read_text()
    command = json.loads(text[text.rindex("CMD [") + 4:].replace("\\\n", ""))
    command[command.index("--bind") + 1] = f"127.0.0.1:{PORTS[service]}"
    procs[service] = subprocess.Popen([python(service), "-m", *command], cwd=ROOT / f"acheter-{service}", env=env(service), stdout=log, stderr=log)
    if not until(lambda: up(service)):
        raise SystemExit(f"{service} did not start\n" + (SCRATCH / "log").read_text()[-3000:])


def up(service):
    try:
        return requests.get(f"http://127.0.0.1:{PORTS[service]}/health", timeout=1).status_code == 200
    except requests.RequestException:
        return False


def rows(service, sql):
    if MYSQL:
        c = mysql(db=f"queue_{service}")
        cur = c.cursor()
        cur.execute(sql)
        out = list(cur.fetchall())
    else:
        import sqlite3
        c = sqlite3.connect(SCRATCH / service / {"store": "app.db", "notify": "notifications.db"}[service], timeout=10)
        out = c.execute(sql).fetchall()
    c.close()
    return out


def order(name):
    expiry = f"12/{(datetime.date.today().year + 2) % 100:02d}"
    return requests.post(f"http://127.0.0.1:{PORTS['store']}/store/order", timeout=30, json={
        "name": name, "email": "buyer@example.com", "cart": [{"id": 6, "qty": 1}],
        "card": {"number": "4242424242424242", "expiry": expiry, "cvc": "123"}})


def emails(order_id):
    return rows("notify", f"SELECT status,customer_name,tracking_number FROM notifications WHERE order_id={int(order_id)}")


def message(order_id, **k):
    return json.dumps(dict(dict(message_id=uuid.uuid4().hex, order_id=order_id, customer_name="Direct", customer_email="d@example.com"), **k))


# Runs inside notify's own Python, to control what the mail server does
INSIDE = """
import json, sys, threading, time
import app, db
outcomes, sends = json.loads(sys.argv[1]), []
def fake(to, subject, body):
    sends.append(body); time.sleep(.5)
    status = outcomes.pop(0) if outcomes else "sent"
    if status == "crash": raise SystemError("stopped halfway")
    return status, None, None
app.send_email = fake
"""


def inside(code, *outcomes):
    r = subprocess.run([python("notify"), "-c", INSIDE + code, json.dumps(outcomes)], cwd=ROOT / "acheter-notify", env=env("notify"), capture_output=True, text=True, timeout=60)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return r.stderr[-1500:]


try:
    start("payments"); start("notify"); start("store")

    r = order("Queue Buyer")
    first = r.json().get("order_id")
    check("purchase works", r.status_code == 200 and first, r.text)
    check("email goes store -> queue -> notify", until(lambda: emails(first)) and emails(first)[0][:2] == ("logged", "Queue Buyer"), emails(first))
    check("message is deleted afterwards", until(lambda: not queue), queue)
    check("nothing is left to send", rows("store", "SELECT COUNT(*) FROM unsent_emails") == [(0,)])
    fields = set(json.loads(sent[-1]))
    check("message holds only what the email needs", fields == {"message_id", "order_id", "customer_name", "customer_email"}, fields)
    with lock:
        put(sent[-1]); put(sent[-1])
    check("the same message again sends no second email", until(lambda: not queue) and len(emails(first)) == 1, (queue, emails(first)))

    # Queue away: the order still succeeds, and the email follows by itself
    down.set()
    before = time.time()
    r = order("Outage Buyer")
    second = r.json().get("order_id")
    check("order succeeds while the queue is down", r.status_code == 200 and time.time() - before < 15, (r.text, time.time() - before))
    check("its email is remembered", rows("store", f"SELECT COUNT(*) FROM unsent_emails WHERE order_id={second}") == [(1,)])
    down.clear()
    check("email is sent when the queue returns", until(lambda: emails(second), 30), emails(second))
    check("and only once", until(lambda: rows("store", "SELECT COUNT(*) FROM unsent_emails") == [(0,)] and not queue) and len(emails(second)) == 1, emails(second))

    # Notify away: the message waits
    procs["notify"].send_signal(signal.SIGTERM)
    before = time.time()
    procs["notify"].wait(timeout=40)
    check("notify stops within ECS's 30 seconds", time.time() - before < 25, time.time() - before)
    third = order("Patient Buyer").json().get("order_id")
    check("email waits while notify is stopped", third and len(queue) == 1 and not emails(third), queue)
    start("notify")
    check("and is sent when notify returns", until(lambda: emails(third) and not queue), queue)

    # A broken message must not block the others, and must stay for the failed queue
    with lock:
        broken = [put(b) for b in ("not json", "[]", message("1"), message(900005, message_id="short"), message(900005, customer_email=""), message(900005, customer_name=None))]
    fourth = order("After Broken").json().get("order_id")
    check("broken messages do not block good ones", until(lambda: emails(fourth), 30), emails(fourth))
    check("broken messages are left for the failed queue", until(lambda: all(queue[b]["receives"] >= 2 for b in broken), 40) and not emails(900005), queue)
    with lock:
        queue.clear()

    # ── Rules for sending, checked directly ──
    text = message(501)
    got = inside(f"t={text!r}\nout=[app.handle_message(t) for _ in range(3)]\nprint(json.dumps([out, len(sends)]))", "failed", "sent")
    check("failed email is tried again, then never again", got == [[False, True, True], 2], got)
    check("every try keeps the same tracking number", len({e[2] for e in emails(501)}) == 1 and [e[0] for e in emails(501)] == ["failed", "sent"], emails(501))
    got = inside(f"""t={message(502)!r}
out=[]
ts=[threading.Thread(target=lambda: out.append(app.handle_message(t))) for _ in range(2)]
[x.start() for x in ts]; [x.join() for x in ts]
print(json.dumps([sorted(out), len(sends)]))""")
    check("two copies with the same message send one email", got == [[False, True], 1], got)
    got = inside("""app.send_email = lambda *a: sends.append(1) or ("sent", None, None)
errors=[]
def go(t, b):
    b.wait()
    try: app.handle_message(t)
    except Exception as e: errors.append(repr(e)[:80])
for n in range(20):
    t=json.dumps(dict(message_id=f"{n:032d}", order_id=600+n, customer_name="x", customer_email="x@example.com")); b=threading.Barrier(6)
    ts=[threading.Thread(target=go, args=(t, b)) for _ in range(6)]
    [x.start() for x in ts]; [x.join() for x in ts]
print(json.dumps([errors, len(sends)]))""")
    check("six copies at once never block each other", got == [[], 20], got)
    got = inside(f"""t={message(503)!r}
out=[]
try: app.handle_message(t)
except SystemError: out.append("crash")
out.append(app.handle_message(t))
time.sleep(1.1); app.CLAIM_SECONDS=0
out.append(app.handle_message(t))
print(json.dumps([out, len(sends)]))""", "crash")
    check("an email interrupted halfway is taken over later", got == [["crash", False, True], 2], got)
    # No mail server on port 1: sending fails, and the log must not name the customer
    r = subprocess.run([python("notify"), "-c", "import app; print(app.send_email('private@example.com', 'Order #7', 'x')[0])"], cwd=ROOT / "acheter-notify",
                       env=dict(env("notify"), SMTP_HOST="127.0.0.1", SMTP_PORT="1"), capture_output=True, text=True, timeout=60)
    check("a failed email leaves no address in the log", r.stdout.strip() == "failed" and "Order #7" in r.stderr and "private@example.com" not in r.stderr, r.stdout + r.stderr)
    text = (SCRATCH / "log").read_text()
    check("no worker process crashed", "Worker failed to boot" not in text and "WORKER TIMEOUT" not in text, text[-3000:])
finally:
    # Not kill(): that leaves gunicorn's workers behind, still answering on these ports
    for p in procs.values():
        p.terminate()
    for p in procs.values():
        try:
            p.wait(timeout=35)
        except subprocess.TimeoutExpired:
            p.kill()
print("fails", failures)
sys.exit(1 if failures else 0)
