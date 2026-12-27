"""The service owns an exclusive runtime lock and background worker threads."""

workers = 1
threads = 4
preload_app = False
bind = "127.0.0.1:9080"
graceful_timeout = 210


def worker_exit(server, worker):
    app = getattr(worker, "wsgi", None)
    if app and "instancer" in app.extensions:
        app.extensions["instancer"].close()
