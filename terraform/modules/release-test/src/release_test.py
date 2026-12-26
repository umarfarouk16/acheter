"""ECS calls this during a canary release, when the new store version is running
but no customer can reach it. It opens three pages of the new version.
Returning FAILED makes ECS go back to the old version."""

import json
import os
import urllib.request

import boto3

PAGES = {"/ready": b'"ok"', "/store": b"</html>", "/store/products": b"</html>"}


def handler(event, context):
    secret = boto3.client("secretsmanager").get_secret_value(SecretId=os.environ["EDGE_SECRET_ARN"])
    token = json.loads(secret["SecretString"])["TEST_TOKEN"]
    for path, expected in PAGES.items():
        request = urllib.request.Request(os.environ["STORE_URL"] + path, headers={
            "X-Acheter-Test": token, "X-Acheter-Version": "next", "User-Agent": "acheter-release-test"})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                passed = response.status == 200 and expected in response.read()
        except Exception as error:  # any problem at all must stop the release
            print(f"{path}: {error}")
            passed = False
        print(f"{path}: {'ok' if passed else 'FAILED'}")
        if not passed:
            return {"hookStatus": "FAILED"}
    return {"hookStatus": "SUCCEEDED"}
