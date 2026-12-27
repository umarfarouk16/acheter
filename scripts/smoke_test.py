"""Buys one product on a running shop and checks that the private parts are closed.

  TEST_TOKEN=... python scripts/smoke_test.py https://dev.cyberfk.live warehouse-dev.cyberfk.live ...

Uses only the standard library. The buyer's address is Amazon's email simulator,
which works while SES is in test mode.
"""
import datetime, json, os, sys, time, urllib.error, urllib.request

STORE, DASHBOARDS = sys.argv[1].rstrip("/"), sys.argv[2:]
TOKEN = os.environ.get("TEST_TOKEN", "")
failures = 0


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


opener = urllib.request.build_opener(NoRedirect)


def call(url, body=None, token=TOKEN):
    headers = {"User-Agent": "acheter-smoke-test"}
    if token:
        headers["X-Acheter-Test"] = token
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers=headers)
    try:
        with opener.open(request, timeout=30) as response:
            return response.status, response.read().decode(errors="replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode(errors="replace")
    except OSError as error:
        return 0, str(error)


def redirect_target(url):
    """Where a page sends the browser next, or "" when it does not redirect."""
    request = urllib.request.Request(url, headers={"User-Agent": "acheter-smoke-test", "X-Acheter-Test": TOKEN})
    try:
        opener.open(request, timeout=30).close()
    except urllib.error.HTTPError as error:
        return error.headers.get("Location") or ""
    except OSError:
        pass
    return ""


def check(name, passed, info=""):
    global failures
    failures += not passed
    print("PASS" if passed else "FAIL", name, "" if passed else str(info)[:300])


# DNS and CloudFront can need a few minutes after the first launch
deadline = time.time() + 300
while call(f"{STORE}/ready")[0] != 200 and time.time() < deadline:
    time.sleep(10)

status, text = call(f"{STORE}/ready")
check("store is ready", status == 200, (status, text))
status, page = call(f"{STORE}/store/products")
check("product list", status == 200 and "</html>" in page, status)
css = page.split('rel="stylesheet" href="')[-1].split('"')[0] if 'rel="stylesheet" href="' in page else "/missing"
status, _ = call(STORE + css if css.startswith("/") else css)
check("CSS loads", status == 200, (css, status))


def buy(number):
    expiry = f"12/{(datetime.date.today().year + 2) % 100:02d}"
    for product in range(1, 9):  # earlier tests may have sold some of them out
        result = call(f"{STORE}/store/order", {
            "name": "Smoke Test", "email": "success@simulator.amazonses.com",
            "cart": [{"id": product, "qty": 1}], "card": {"number": number, "expiry": expiry, "cvc": "123"}})
        if result[0] not in (400, 409) or "available" not in result[1]:
            break
    return result


status, text = buy("4242424242424242")
check("purchase", status == 200 and '"order_id"' in text, (status, text))
status, text = buy("4000000000000002")
check("declined card is refused", status == 402, (status, text))

for path in ("/internal/orders/1/status", "/sql", "/api/sql"):
    check(f"{path} is closed", call(STORE + path)[0] == 404, call(STORE + path)[0])
for host in DASHBOARDS:
    check(f"{host} is closed to the public", call(f"https://{host}/", token="")[0] == 403, call(f"https://{host}/", token="")[0])
    status, text = call(f"https://{host}/assets/dash.css")
    check(f"{host} styles load", status == 200 and "{" in text, status)

# The apps send staff to Cognito. It refuses an unknown app or return address by
# answering with an error page instead of its sign-in page.
for host in [STORE.removeprefix("https://"), *DASHBOARDS]:
    first = redirect_target(f"https://{host}/")
    check(f"{host} asks for a login", first.startswith("/auth/login"), first)
    cognito = redirect_target(f"https://{host}/auth/login")
    try:
        with urllib.request.urlopen(cognito, timeout=30) as response:
            passed, info = ".amazoncognito.com/" in cognito and "/error" not in response.url, response.url.split("?")[0]
    except (OSError, ValueError) as error:
        passed, info = False, error
    check(f"{host} reaches the Cognito sign-in page", passed, info)

print("fails", failures)
sys.exit(1 if failures else 0)
