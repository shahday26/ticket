"""Gunicorn settings. Values can be overridden with GUNICORN_* environment variables."""

import os

bind = "0.0.0.0:8000"  # inside the container only; nginx is the public entry point
workers = int(os.environ.get("GUNICORN_WORKERS", "2"))
threads = int(os.environ.get("GUNICORN_THREADS", "4"))
timeout = 30
graceful_timeout = 30
keepalive = 5
accesslog = "-"
errorlog = "-"
# Only nginx on the Compose network talks to gunicorn.
forwarded_allow_ips = "*"
