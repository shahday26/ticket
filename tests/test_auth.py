import re
from datetime import UTC, datetime, timedelta

import pytest
from flask import Flask
from flask.testing import FlaskClient
from flask.wrappers import Response
from sqlalchemy.orm import Session

from app.config import Settings
from app.extensions import db
from app.models import Role, User
from app.services import users
from tests.helpers import PASSWORD, csrf_token, login, make_user, post

pytestmark = pytest.mark.db


def reload_user(username: str) -> User:
    db.session.expire_all()
    user = users.find_by_username(username)
    assert user is not None
    return user


def test_anonymous_is_redirected_to_login(web: FlaskClient) -> None:
    resp = web.get("/")
    assert resp.status_code == 302
    assert resp.headers["Location"].startswith("/login?next=")


def test_health_endpoints_are_public(web: FlaskClient) -> None:
    assert web.get("/healthz").status_code == 200
    assert web.get("/readyz").status_code == 200


def test_login_page_security_headers(web: FlaskClient) -> None:
    resp = web.get("/login")
    assert resp.status_code == 200
    assert "default-src 'none'" in resp.headers["Content-Security-Policy"]
    assert resp.headers["Cache-Control"] == "no-store"
    assert b"<script" not in resp.data and b"style=" not in resp.data  # CSP-compatible


def test_post_without_csrf_token_is_rejected(web: FlaskClient) -> None:
    make_user("moe")
    resp = web.post("/login", data={"username": "moe", "password": PASSWORD})
    assert resp.status_code == 400


def test_successful_login(web: FlaskClient) -> None:
    make_user("moe", Role.SYSOPS)
    resp = login(web, "moe")
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/"
    home = web.get("/")
    assert home.status_code == 200
    assert b"Moe" in home.data
    assert reload_user("moe").last_login_at is not None
    cookie = resp.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie


def test_username_is_case_insensitive(web: FlaskClient) -> None:
    make_user("Moe")
    assert login(web, "mOe").status_code == 302


def test_wrong_password_and_unknown_user_look_identical(web: FlaskClient) -> None:
    make_user("moe")
    wrong = login(web, "moe", "not the password")
    unknown = login(web, "nobody", "not the password")
    assert wrong.status_code == unknown.status_code == 200

    def normalized(resp: Response, username: str) -> str:
        # The CSRF token changes on every request (it contains a timestamp); the echoed
        # username differs by construction. Everything else must be identical.
        html = resp.get_data(as_text=True)
        html = re.sub(r'(name="csrf_token" type="hidden" value=")[^"]+', r"\1TOKEN", html)
        return html.replace(f'value="{username}"', 'value="USER"')

    assert normalized(wrong, "moe") == normalized(unknown, "nobody")
    assert "Invalid username or password" in wrong.get_data(as_text=True)
    assert web.get("/").status_code == 302  # still signed out


def test_account_locks_after_repeated_failures(web: FlaskClient) -> None:
    make_user("moe")
    for _ in range(users.MAX_FAILED_LOGINS):
        login(web, "moe", "wrong password!!")
    # Even the right password is refused while locked, with the same generic message.
    resp = login(web, "moe")
    assert resp.status_code == 200
    assert b"Invalid username or password" in resp.data
    assert reload_user("moe").locked_until is not None

    user = reload_user("moe")
    user.locked_until = datetime.now(UTC) - timedelta(seconds=1)
    db.session.commit()
    assert login(web, "moe").status_code == 302


def test_successful_login_resets_failure_counter(web: FlaskClient) -> None:
    make_user("moe")
    login(web, "moe", "wrong password!!")
    login(web, "moe", "wrong password!!")
    assert reload_user("moe").failed_logins == 2
    login(web, "moe")
    assert reload_user("moe").failed_logins == 0


def test_deactivated_user_cannot_log_in(web: FlaskClient) -> None:
    user = make_user("moe")
    user.is_active = False
    db.session.commit()
    resp = login(web, "moe")
    assert resp.status_code == 200
    assert b"Invalid username or password" in resp.data


def test_deactivating_a_user_ends_their_session(web: FlaskClient) -> None:
    make_user("moe")
    login(web, "moe")
    assert web.get("/").status_code == 200
    reload_user("moe").is_active = False
    db.session.commit()
    assert web.get("/").status_code == 302


@pytest.mark.parametrize(
    ("next_url", "expected"),
    [
        ("/admin/users", "/admin/users"),
        ("//evil.example/x", "/"),
        ("https://evil.example/", "/"),
        ("/\\evil.example", "/"),
        ("javascript:alert(1)", "/"),
        ("", "/"),
    ],
)
def test_next_parameter_cannot_redirect_off_site(
    web: FlaskClient, next_url: str, expected: str
) -> None:
    make_user("moe", Role.ADMIN)
    token = csrf_token(web, "/login")
    resp = web.post(
        "/login",
        query_string={"next": next_url},
        data={"username": "moe", "password": PASSWORD, "csrf_token": token},
    )
    assert resp.headers["Location"] == expected


def test_logout_requires_post_and_ends_session(web: FlaskClient) -> None:
    make_user("moe")
    login(web, "moe")
    assert web.get("/logout").status_code == 405
    resp = post(web, "/logout", {}, token_from="/")
    assert resp.status_code == 302
    assert web.get("/").status_code == 302


def test_already_signed_in_user_skips_login_page(web: FlaskClient) -> None:
    make_user("moe")
    login(web, "moe")
    assert web.get("/login").headers["Location"] == "/"


class TestPasswordChange:
    def test_temporary_password_forces_a_change(self, web: FlaskClient) -> None:
        make_user("moe", must_change_password=True)
        login(web, "moe")
        resp = web.get("/")
        assert resp.status_code == 302
        assert resp.headers["Location"] == "/account/password"
        assert web.get("/account/password").status_code == 200

        new = "a much better passphrase"
        resp = post(
            web,
            "/account/password",
            {"current_password": PASSWORD, "new_password": new, "confirm": new},
        )
        assert resp.headers["Location"] == "/"
        assert web.get("/").status_code == 200
        assert reload_user("moe").must_change_password is False

    def test_wrong_current_password(self, web: FlaskClient) -> None:
        make_user("moe")
        login(web, "moe")
        new = "a much better passphrase"
        resp = post(
            web,
            "/account/password",
            {"current_password": "nope nope nope", "new_password": new, "confirm": new},
        )
        assert resp.status_code == 200
        assert b"current password is wrong" in resp.data

    @pytest.mark.parametrize("weak", ["short", "moe", "x" * 129])
    def test_weak_password_is_rejected(self, web: FlaskClient, weak: str) -> None:
        make_user("moe")
        login(web, "moe")
        resp = post(
            web,
            "/account/password",
            {"current_password": PASSWORD, "new_password": weak, "confirm": weak},
        )
        assert resp.status_code == 200
        assert (
            reload_user("moe").password_fingerprint() == reload_user("moe").password_fingerprint()
        )
        assert users.authenticate("moe", PASSWORD).ok  # unchanged

    def test_changing_password_signs_out_other_sessions(
        self, web: FlaskClient, migrated_app: Flask
    ) -> None:
        make_user("moe")
        other = migrated_app.test_client()
        login(other, "moe")
        assert other.get("/").status_code == 200

        login(web, "moe")
        new = "a much better passphrase"
        post(
            web,
            "/account/password",
            {"current_password": PASSWORD, "new_password": new, "confirm": new},
        )
        assert web.get("/").status_code == 200  # this session continues
        assert other.get("/").status_code == 302  # the other one is gone


def test_rate_limit_on_login(settings: Settings, session: Session) -> None:
    from app import create_app
    from app.extensions import limiter

    app = create_app(settings.model_copy(update={"rate_limit_enabled": True}))
    client = app.test_client()
    try:
        statuses = [
            post(client, "/login", {"username": "nobody", "password": "x" * 12}).status_code
            for _ in range(11)
        ]
    finally:
        limiter.enabled = False  # the limiter is shared by every app in the test process
        limiter.reset()
    assert statuses[:10] == [200] * 10
    assert statuses[10] == 429
