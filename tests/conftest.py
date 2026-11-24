"""Test fixtures.

Tests marked ``db`` need PostgreSQL. CI provides one as a service; locally run:

    docker run --rm -d --name tb-test-db -p 5432:5432 \
        -e POSTGRES_USER=ticketbridge -e POSTGRES_PASSWORD=test -e POSTGRES_DB=ticketbridge_test \
        postgres:16.16-bookworm

and set TEST_DB_HOST=localhost (the default).
"""

import os
from collections.abc import Iterator
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient
from sqlalchemy.orm import Session

from app import create_app
from app.config import Settings


@pytest.fixture
def settings() -> Settings:
    return Settings(
        secret_key="test-" + "x" * 40,
        db_host=os.environ.get("TEST_DB_HOST", "localhost"),
        db_port=int(os.environ.get("TEST_DB_PORT", "5432")),
        db_name=os.environ.get("TEST_DB_NAME", "ticketbridge_test"),
        db_user=os.environ.get("TEST_DB_USER", "ticketbridge"),
        db_password=os.environ.get("TEST_DB_PASSWORD", "test"),
        session_cookie_secure=False,
        rate_limit_enabled=False,
    )


@pytest.fixture
def app(settings: Settings) -> Iterator[Flask]:
    app = create_app(settings)
    app.config.update(TESTING=True)
    yield app


@pytest.fixture
def client(app: Flask) -> FlaskClient:
    return app.test_client()


# ---- database fixtures (tests marked ``db``) ----


class IsolatedClient(FlaskClient):
    """A test client whose every request gets its own app context.

    The ``migrated_app`` fixture keeps an app context open so tests can use ``db.session``.
    Flask reuses an already-open app context for requests, which would share ``g`` (and so
    Flask-Login's cached user) between requests and between clients.
    """

    def open(self, *args: Any, **kwargs: Any) -> Any:
        with self.application.app_context():
            return super().open(*args, **kwargs)


@pytest.fixture(scope="session")
def migrated_app() -> Iterator[Flask]:
    """An app whose test database was rebuilt from scratch by running the migrations."""
    from flask_migrate import upgrade
    from sqlalchemy import text

    from app.extensions import db

    cfg = Settings(
        secret_key="test-" + "x" * 40,
        db_host=os.environ.get("TEST_DB_HOST", "localhost"),
        db_port=int(os.environ.get("TEST_DB_PORT", "5432")),
        db_name=os.environ.get("TEST_DB_NAME", "ticketbridge_test"),
        db_user=os.environ.get("TEST_DB_USER", "ticketbridge"),
        db_password=os.environ.get("TEST_DB_PASSWORD", "test"),
        session_cookie_secure=False,
        rate_limit_enabled=False,
    )
    app = create_app(cfg)
    app.config.update(TESTING=True)
    app.test_client_class = IsolatedClient
    with app.app_context():
        db.session.execute(text("DROP SCHEMA public CASCADE"))
        db.session.execute(text("CREATE SCHEMA public"))
        db.session.commit()
        upgrade()
        yield app
        db.session.remove()
        db.engine.dispose()


@pytest.fixture
def session(migrated_app: Flask) -> Iterator[Session]:
    """A database session; every table is emptied after the test."""
    from sqlalchemy import text

    from app.extensions import db

    yield db.session
    db.session.rollback()
    tables = ", ".join(t.name for t in db.metadata.sorted_tables)
    db.session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    db.session.commit()


@pytest.fixture(autouse=True)
def fast_password_hashing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Argon2 is deliberately slow; use the cheapest settings so the tests stay fast."""
    from argon2 import PasswordHasher

    from app.auth import passwords

    monkeypatch.setattr(
        passwords, "_hasher", PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    )


@pytest.fixture
def web(migrated_app: Flask, session: Session) -> FlaskClient:
    """A test client for database-backed tests (tables are emptied after each test)."""
    return migrated_app.test_client()
