"""Checks the shop the way it runs on AWS: MySQL, Redis, a release task, two copies of every service.

Run after `docker compose -f tests/compose.mysql.yml up -d --wait`:
    python tests/store_mysql.py   (uses acheter-store/.venv when it exists)
"""
import concurrent.futures, datetime, json, os, pathlib, subprocess, sys, tempfile, time

import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASE_PORTS = {"notify": 16010, "warehouse": 16020, "orders": 16030, "payments": 16040, "store": 16110}
PORTS = {f"{s}-{copy}": port + copy for s, port in BASE_PORTS.items() for copy in (1, 2)}
failures = 0
procs = []


def check(name, passed, info=""):
    global failures
    failures += not passed
    print("PASS" if passed else "FAIL", name, "" if passed else info)


def python(service):
    venv = ROOT / f"acheter-{service}/.venv/bin/python"
    return str(venv) if venv.exists() else sys.executable


def wait(port):
    for _ in range(100):
        try:
            return requests.get(f"http://127.0.0.1:{port}/health", timeout=1)
        except requests.RequestException:
            time.sleep(0.2)
    raise SystemExit(f"port {port} never answered")


def login(name):
    return json.dumps({"username": f"acheter_{name}", "password": f"{name}-Test-Passw0rd"})


services = ("store", "payments", "orders", "warehouse", "notify")
keys = dict(SERVICE_API_KEY="s" * 32, PAYMENTS_API_KEY="k" * 32, ADMIN_PASSWORD="test-admin", SECRET_KEY="t" * 32)
mysql = dict(MYSQL_HOST="127.0.0.1", MYSQL_PORT="13306")
# Nothing listens on port 1. Without this, a test store could send its data to a shop running on the usual ports.
nowhere = {f"{s}_SERVICE_URL": "http://127.0.0.1:1" for s in ("STORE", "NOTIFICATION", "WAREHOUSE", "ORDERS", "PAYMENTS")}
env = {**os.environ, **keys, **mysql, **nowhere, "PYTHONDONTWRITEBYTECODE": "1"}
# On AWS the release task runs as production but gets database logins only
release = dict({k: v for k, v in env.items() if k not in keys}, FLASK_ENV="production", DB_ADMIN=json.dumps({"username": "root", "password": "root-test"}),
               **{f"DB_{s.upper()}": login(s) for s in services})
store_dir = ROOT / "acheter-store"

try:
    for attempt in ("first", "second"):
        r = subprocess.run([python("store"), "release.py"], cwd=store_dir, env=release, capture_output=True, text=True, timeout=120)
        check(f"release task, {attempt} run", r.returncode == 0, r.stdout + r.stderr[-2000:])
    check("second run keeps the catalogue", "catalogue already loaded" in r.stdout, r.stdout)

    # The test server's certificate is not signed by a public authority, so with
    # the public list every service must refuse to connect
    for service, script in [(s, ["-c", "import app"]) for s in services] + [("store", ["release.py"])]:
        account = json.loads(login(service))
        r = subprocess.run([python(service), *script], cwd=ROOT / f"acheter-{service}", capture_output=True, text=True, timeout=60,
                           env=dict(release, **keys, MYSQL_USER=account["username"], MYSQL_PASSWORD=account["password"], MYSQL_DB=account["username"],
                                    DATA_DIR=tempfile.mkdtemp(), MYSQL_SSL_CA=requests.certs.where()))
        check(f"{service} {script[-1]}: refuses a database it cannot verify",
              r.returncode != 0 and "CERTIFICATE_VERIFY_FAILED" in r.stderr, r.stderr[-300:])

    log = open(pathlib.Path(tempfile.mkdtemp()) / "log", "w")

    def url(service, copy):
        return f"http://127.0.0.1:{PORTS[f'{service}-{copy}']}"

    def start(service, copy):
        """Store copy 1 talks to copy 1 of the others, and store copy 2 to copy 2."""
        account = json.loads(login(service))
        extra = dict(FLASK_ENV="production", MYSQL_USER=account["username"], MYSQL_PASSWORD=account["password"],
                     MYSQL_DB=account["username"], DATA_DIR=tempfile.mkdtemp(), STORE_SERVICE_URL=url("store", copy))
        if service == "store":
            extra.update(RATELIMIT_STORAGE_URL="redis://127.0.0.1:16379/0", REDIS_PASSWORD="redis-test",
                         TRUSTED_PROXIES="2", SQL_CONSOLE="off", STATIC_URL_PATH="/static/abc123",
                         NOTIFICATION_SERVICE_URL=url("notify", copy), WAREHOUSE_SERVICE_URL=url("warehouse", copy),
                         ORDERS_SERVICE_URL=url("orders", copy), PAYMENTS_SERVICE_URL=url("payments", copy))
        procs.append(subprocess.Popen(
            [python(service), "-m", "flask", "--app", "app", "run", "-p", str(PORTS[f"{service}-{copy}"])],
            cwd=ROOT / f"acheter-{service}", env={**env, **extra}, stdout=log, stderr=log))
        return procs[-1]

    # Both copies start together on empty databases, as they do on ECS
    running = {(s, copy): start(s, copy) for s in BASE_PORTS for copy in (1, 2)}
    for port in PORTS.values():
        wait(port)
    one, two = url("store", 1), url("store", 2)

    def visitor(ip, cloudfront="203.0.113.9"):
        return {"X-Forwarded-For": f"{ip}, {cloudfront}", "X-Forwarded-Proto": "https"}

    check("ready checks the database", requests.get(one + "/ready").json().get("db") == "connected")
    # Service Connect marks health checks and calls between services as plain http
    plain = {"X-Forwarded-Proto": "http"}
    for path in ("/health", "/ready", "/store"):
        check(f"{path} is not redirected behind Service Connect",
              requests.get(one + path, headers=plain, allow_redirects=False).status_code == 200)
    home = requests.get(one + "/store", headers=visitor("198.51.100.1"))
    check("shop shows the catalogue", "iPhone 16 Pro" in home.text)
    check("static files use the release folder", "/static/abc123/css/store.css" in home.text)
    check("release folder is served", requests.get(one + "/static/abc123/css/store.css").status_code == 200)
    for path in ("/store/products?q=sony&sort=price_asc", "/store/product/3", "/store/checkout"):
        check(f"page {path}", requests.get(one + path, headers=visitor("198.51.100.1")).status_code == 200)

    expiry = "12/" + str(datetime.date.today().year + 2)[-2:]

    def order(base, ip, number="4242424242424242"):
        return requests.post(base + "/store/order", headers=visitor(ip), timeout=30, json={
            "name": "Test", "email": "test@example.com", "cart": [{"id": 3, "qty": 1}],
            "card": {"number": number, "expiry": expiry, "cvc": "123"}})

    r = order(one, "198.51.100.1")
    check("purchase on MySQL", r.status_code == 200 and r.json().get("order_id"), r.text)
    admin = requests.Session()
    admin.post(two + "/login", data={"username": "admin", "password": "test-admin"}, headers=visitor("198.51.100.7"))
    for path in ("/", "/orders", f"/orders/{r.json().get('order_id')}", "/products", "/customers", "/documents"):
        p = admin.get(two + path, headers=visitor("198.51.100.7"))
        check(f"other copy, admin page {path}", p.status_code == 200, p.status_code)
    check("SQL console is off and not in the menu", admin.get(two + "/sql", headers=visitor("198.51.100.7")).status_code == 404
          and admin.post(two + "/api/sql", json={"sql": "SELECT 1"}, headers=visitor("198.51.100.7")).status_code == 404
          and 'href="/sql"' not in admin.get(two + "/", headers=visitor("198.51.100.7")).text)
    check("declined card", order(two, "198.51.100.2", "4000000000000002").status_code == 402)
    codes = [order(b, "198.51.100.3", "4111111111111111").status_code for b in (one, two) * 4]
    check("copies share one rate limit", codes[:6] == [422] * 6 and codes[6:] == [429] * 2, codes)
    check("another visitor is not limited", order(one, "198.51.100.4", "4111111111111111").status_code == 422)

    # ── Two copies of the other four services share their data ──
    staff, service_key, payments_key = ("admin", "test-admin"), {"X-Service-Key": "s" * 32}, {"X-Service-Key": "k" * 32}
    r = order(one, "198.51.100.5")
    paid = r.json().get("order_id")

    def seen(service, copy, path="/"):
        return requests.get(url(service, copy) + path, auth=staff, timeout=10)

    for service in ("payments", "orders", "warehouse", "notify"):
        pages = [seen(service, copy) for copy in (1, 2)]
        check(f"{service}: both copies show the order", all(p.status_code == 200 and f"#{paid}" in p.text for p in pages),
              [p.status_code for p in pages])
        check(f"{service}: both copies show the same page", pages[0].text == pages[1].text)

    def at_once(calls):
        with concurrent.futures.ThreadPoolExecutor(len(calls)) as pool:
            return [f.result() for f in [pool.submit(c) for c in calls]]

    # Buyers with the same two products in opposite order must not block each other
    carts = [[{"id": 1, "qty": 1}, {"id": 8, "qty": 1}], [{"id": 8, "qty": 1}, {"id": 1, "qty": 1}]]
    answers = at_once([lambda i=i: requests.post((one, two)[i // 2 % 2] + "/store/order", headers=visitor(f"198.51.100.{20 + i}"), timeout=60, json={
                           "name": "Test", "email": f"buyer{i}@example.com", "cart": carts[i % 2],
                           "card": {"number": "4242424242424242", "expiry": expiry, "cvc": "123"}}) for i in range(12)])
    check("12 checkouts at once all succeed", [a.status_code for a in answers] == [200] * 12, [a.status_code for a in answers])

    payment = {"idempotency_key": "z" * 32, "order_id": 9001, "amount_cents": 500,
               "card": {"number": "4242424242424242", "expiry": expiry, "cvc": "123"}}
    answers = at_once([lambda copy=copy: requests.post(url("payments", copy) + "/payments", json=payment, headers=payments_key, timeout=20)
                       for copy in (1, 2) * 10])
    check("same payment sent 20 times to both copies is charged once",
          {a.status_code for a in answers} == {200} and len({a.json()["id"] for a in answers}) == 1, [a.status_code for a in answers])

    # Many syncs at once, in mixed order: the newest one must win on both copies
    now = time.time_ns() // 1000

    def picture(n):
        return {"version": now + n, "inventory": [{"sku": "ACH-001", "name": "iPhone 16 Pro", "quantity": n}],
                "orders": [{"order_id": 9100 + k, "status": "confirmed", "total": 5.0, "customer_name": "Zoë 🛒",
                            "customer_email": "z@example.com", "created_at": "2026-01-01T00:00:00",
                            "items": [{"sku": "ACH-001", "name": "iPhone", "quantity": 1, "price": 5.0}]} for k in range(5)]}

    arrival = [3, 9, 1, 12, 5, 20, 7, 2, 15, 11, 19, 4]
    answers = at_once([lambda n=n, i=i, service=service, path=path: requests.put(
                           url(service, i % 2 + 1) + path, json=picture(n), headers=service_key, timeout=30)
                       for service, path in (("warehouse", "/warehouse/sync"), ("orders", "/orders/sync"))
                       for i, n in enumerate(arrival)])
    check("24 syncs at once all succeed", {a.status_code for a in answers} == {200}, [(a.status_code, a.text[:80]) for a in answers])
    stock = [{i["sku"]: i["quantity"] for i in seen("warehouse", copy, "/warehouse/inventory").json()} for copy in (1, 2)]
    check("newest stock count wins", stock == [{"ACH-001": 20}] * 2, stock)
    rows = [o["order_id"] for o in seen("orders", 1, "/orders").json() if o["order_id"] >= 9100]
    check("no order is registered twice", sorted(rows) == list(range(9100, 9105)), rows)
    check("names keep accents and emoji", "Zoë 🛒" in seen("orders", 2).text)

    # New containers replace the old ones, as in a deployment
    others = ("payments", "orders", "warehouse", "notify")
    for service in others:
        for copy in (1, 2):
            running[service, copy].kill()
            running[service, copy].wait()
    for service in others:
        for copy in (1, 2):
            start(service, copy)
    for port in PORTS.values():
        wait(port)
    for service in others:
        check(f"{service}: data survives new containers", f"#{paid}" in seen(service, 1).text)
    stock = [i["sku"] for i in seen("warehouse", 2, "/warehouse/inventory").json()]
    check("restart does not bring back removed products", stock == ["ACH-001"], stock)
    # The payment went through copy 1. The refund goes through copy 2.
    admin.post(two + f"/orders/{paid}/status", data={"status": "cancelled"}, headers=visitor("198.51.100.7"))
    page = admin.get(two + f"/orders/{paid}", headers=visitor("198.51.100.7")).text
    check("other copy refunds the payment", "refunded" in page.lower())
    text = open(log.name).read()
    check("no crash in any log", "Traceback" not in text, text[-3000:])
finally:
    for p in procs:
        p.kill()
print("fails", failures)
sys.exit(1 if failures else 0)
