"""Test fixtures.

Tests marked ``db`` need PostgreSQL. CI provides one as a service; locally run:

    docker run --rm -d --name tb-test-db -p 5432:5432 \
        -e POSTGRES_USER=ticketbridge -e POSTGRES_PASSWORD=test -e POSTGRES_DB=ticketbridge_test \
        postgres:16.16-bookworm

and set TEST_DB_HOST=localhost (the default).
"""

import os
from collections.abc import Iterator

import pytest
from flask import Flask
from flask.testing import FlaskClient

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
    )


@pytest.fixture
def app(settings: Settings) -> Iterator[Flask]:
    app = create_app(settings)
    app.config.update(TESTING=True)
    yield app


@pytest.fixture
def client(app: Flask) -> FlaskClient:
    return app.test_client()
