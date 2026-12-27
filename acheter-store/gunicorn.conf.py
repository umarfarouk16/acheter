# Gunicorn reads this file by itself. Threads do not survive the fork that
# creates a worker process, so the email retry starts afterwards.


def post_worker_init(worker):
    import app
    if app.ORDER_EMAIL_QUEUE_URL:
        import threading
        threading.Thread(target=app.retry_unsent_emails, name="email-retry", daemon=True).start()
