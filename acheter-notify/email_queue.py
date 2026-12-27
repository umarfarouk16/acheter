"""
email_queue.py — reads order emails from SQS in a background thread.

A message is deleted only after it was handled. Anything else makes SQS offer
it again after a minute, and after five tries it moves to the failed queue.
"""

import logging, os, threading

log = logging.getLogger("acheter-notify")


class Worker:
    def __init__(self, url, handle):
        """handle(text) returns True when the message is finished and can be deleted."""
        self.url, self.handle = url, handle
        self.stopping = threading.Event()
        self.busy = threading.Lock()  # held while one message is being handled

    def start(self):
        threading.Thread(target=self.run, name="email-queue", daemon=True).start()

    def stop(self, timeout=20):
        """Take no new messages, and let the one being sent finish."""
        self.stopping.set()
        if self.busy.acquire(timeout=timeout):
            self.busy.release()

    def run(self):
        import boto3
        from botocore.config import Config
        client = None
        while not self.stopping.is_set():
            try:
                client = client or boto3.client(
                    "sqs", region_name=os.getenv("AWS_REGION", "us-east-1"),
                    config=Config(connect_timeout=5, read_timeout=30, retries={"total_max_attempts": 2}))
                # One at a time, so that a slow mail server never holds up messages already taken
                found = client.receive_message(QueueUrl=self.url, MaxNumberOfMessages=1, WaitTimeSeconds=20)
                for message in found.get("Messages", []):
                    with self.busy:
                        if not self.stopping.is_set() and self.handle(message["Body"]):
                            client.delete_message(QueueUrl=self.url, ReceiptHandle=message["ReceiptHandle"])
            except Exception:  # queue or database away: the messages wait in SQS
                log.exception("email queue problem, trying again in 10 seconds")
                self.stopping.wait(10)
