import pytest
from flask.testing import FlaskClient

from app import create_app
from app.config import Settings


def test_healthz(client: FlaskClient) -> None:
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok"}


@pytest.mark.db
def test_readyz_with_database(client: FlaskClient) -> None:
    resp = client.get("/readyz")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok"}


def test_readyz_without_database(settings: Settings) -> None:
    # Nothing listens on port 1: the check must fail cleanly with 503, without leaking details.
    unreachable = settings.model_copy(update={"db_host": "127.0.0.1", "db_port": 1})
    app = create_app(unreachable)
    resp = app.test_client().get("/readyz")
    assert resp.status_code == 503
    assert resp.get_json() == {"status": "unavailable"}


def test_session_cookie_flags(client: FlaskClient) -> None:
    cfg = client.application.config
    assert cfg["SESSION_COOKIE_HTTPONLY"] is True
    assert cfg["SESSION_COOKIE_SAMESITE"] == "Lax"
