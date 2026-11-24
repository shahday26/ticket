"""Health endpoints.

- ``/healthz``: liveness. The process is up and serving requests.
- ``/readyz``: readiness. The app can reach the database.
"""

import logging

from flask import Blueprint, Response, jsonify
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db

bp = Blueprint("health", __name__)
log = logging.getLogger(__name__)


@bp.get("/healthz")
def healthz() -> Response:
    return jsonify(status="ok")


@bp.get("/readyz")
def readyz() -> tuple[Response, int]:
    try:
        db.session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        log.exception("Readiness check failed: database unreachable")
        return jsonify(status="unavailable"), 503
    return jsonify(status="ok"), 200
