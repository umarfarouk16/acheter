# Gunicorn reads this file by itself. Threads do not survive the fork that
# creates a worker process, so the email worker starts afterwards.


def post_worker_init(worker):
    import app
    if app.email_worker:
        app.email_worker.start()


def worker_exit(server, worker):
    import app
    if app.email_worker:
        app.email_worker.stop()
