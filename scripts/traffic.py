"""Sends steady traffic, so that a canary release has visitors to judge.

  TEST_TOKEN=... python scripts/traffic.py https://cyberfk.live --minutes 15 --per-second 5

Stop it with Ctrl+C or SIGTERM. Always ends with a count of the answers.
For the scaling drill, raise --per-second and use --path /ready.
"""
import argparse, collections, concurrent.futures, os, signal, time, urllib.error, urllib.request

parser = argparse.ArgumentParser()
parser.add_argument("url")
parser.add_argument("--minutes", type=float, default=15)
parser.add_argument("--per-second", type=float, default=5)
parser.add_argument("--path", default="/ready")
args = parser.parse_args()
answers, stop = collections.Counter(), False


def finish(*_):
    global stop
    stop = True


signal.signal(signal.SIGTERM, finish)
signal.signal(signal.SIGINT, finish)


def visit(path):
    request = urllib.request.Request(args.url.rstrip("/") + path, headers={
        "X-Acheter-Test": os.environ.get("TEST_TOKEN", ""), "User-Agent": "acheter-traffic"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            answers[response.status] += 1
    except urllib.error.HTTPError as error:
        answers[error.code] += 1
    except OSError:
        answers["no answer"] += 1


end, count = time.time() + args.minutes * 60, 0
with concurrent.futures.ThreadPoolExecutor(max_workers=50) as pool:
    while time.time() < end and not stop:
        # The shop allows 200 home page views an hour per visitor, so one request
        # in 150 opens the real page and the rest use the unlimited check
        pool.submit(visit, "/store" if count % 150 == 0 else args.path)
        count += 1
        time.sleep(1 / args.per_second)
print("answers:", dict(answers))
