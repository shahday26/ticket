"""Gunicorn settings. Values can be overridden with GUNICORN_* environment variables."""

import json
import os
from datetime import UTC, datetime
from typing import Any

from gunicorn.glogging import Logger

bind = "0.0.0.0:8000"  # inside the container only; nginx is the public entry point
workers = int(os.environ.get("GUNICORN_WORKERS", "2"))
threads = int(os.environ.get("GUNICORN_THREADS", "4"))
timeout = 30
graceful_timeout = 30
keepalive = 5
# Only nginx on the Compose network talks to gunicorn.
forwarded_allow_ips = "*"
# The control socket needs a writable home directory. The container is read-only and doesn't use it.
control_socket_disable = True


class AccessLogger(Logger):  # type: ignore[misc]
    """Write each request as one JSON line. Built with json.dumps, so odd characters can't break it.

    The query string is left out on purpose: it can carry tokens or personal data.
    """

    def access(self, resp: Any, req: Any, environ: Any, request_time: Any) -> None:
        if not self.access_log_enabled:
            return
        entry = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "level": "INFO",
            "logger": "gunicorn.access",
            "method": environ.get("REQUEST_METHOD"),
            "path": environ.get("PATH_INFO"),
            "status": getattr(resp, "status_code", None),
            "bytes": getattr(resp, "sent", None),
            "duration_ms": round(request_time.total_seconds() * 1000, 1),
            "request_id": environ.get("HTTP_X_REQUEST_ID"),
        }
        self.access_log.info(json.dumps(entry, ensure_ascii=False))


logger_class = AccessLogger
logconfig_dict = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "json": {"()": "app.log_config.JsonFormatter"},
        "raw": {"format": "%(message)s"},
    },
    "handlers": {
        "errors": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stdout",
            "formatter": "json",
        },
        "access": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stdout",
            "formatter": "raw",
        },
    },
    "root": {"level": "INFO", "handlers": ["errors"]},
    "loggers": {
        "gunicorn.error": {"level": "INFO", "handlers": ["errors"], "propagate": False},
        "gunicorn.access": {"level": "INFO", "handlers": ["access"], "propagate": False},
    },
}
