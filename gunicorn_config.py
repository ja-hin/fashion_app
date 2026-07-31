# Gunicorn config for AImageGen (faishon.studio) — used on the VPS.
#
# ⚠️  workers MUST stay at 1.
# This app keeps active shoots (PRODUCTS) and generation jobs (jobs) in memory
# and uses an in-process lock for per-user balances. Running >1 worker would
# break generation/polling and could miscount balances. Concurrency comes from
# the async event loop + threadpool within this single worker, which is plenty
# for the current scale.
#
# It's a FastAPI (ASGI) app, so it runs under the uvicorn worker class — not
# the default (WSGI) gunicorn worker your Flask apps use.

bind = "127.0.0.1:8020"
workers = 1
worker_class = "uvicorn.workers.UvicornWorker"
timeout = 600            # image generation is slow; don't let the worker get killed
graceful_timeout = 30
keepalive = 5
accesslog = "/var/log/gunicorn/faishon-access.log"
errorlog = "/var/log/gunicorn/faishon-error.log"
loglevel = "info"