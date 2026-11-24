import pytest
from flask.testing import FlaskClient

from app.extensions import db
from app.models import Role, User
from app.services import users
from tests.helpers import PASSWORD, login, make_user, post

pytestmark = pytest.mark.db

ADMIN_PAGES = ["/admin/users", "/admin/users/new"]


def refreshed(username: str) -> User:
    db.session.expire_all()
    user = users.find_by_username(username)
    assert user is not None
    return user


@pytest.mark.parametrize("role", [r for r in Role if r is not Role.ADMIN])
@pytest.mark.parametrize("path", ADMIN_PAGES)
def test_non_admins_are_forbidden(web: FlaskClient, role: Role, path: str) -> None:
    make_user("someone", role)
    login(web, "someone")
    assert web.get(path).status_code == 403


@pytest.mark.parametrize("role", [r for r in Role if r is not Role.ADMIN])
def test_non_admins_cannot_create_users(web: FlaskClient, role: Role) -> None:
    make_user("someone", role)
    login(web, "someone")
    resp = post(
        web,
        "/admin/users/new",
        {"username": "evil", "full_name": "Evil", "role": "admin", "password": PASSWORD},
        token_from="/",
    )
    assert resp.status_code == 403
    assert users.find_by_username("evil") is None


@pytest.mark.parametrize("path", ADMIN_PAGES)
def test_anonymous_cannot_reach_admin_pages(web: FlaskClient, path: str) -> None:
    resp = web.get(path)
    assert resp.status_code == 302
    assert resp.headers["Location"].startswith("/login")


def test_admin_sees_user_list(web: FlaskClient) -> None:
    make_user("boss", Role.ADMIN)
    make_user("seller", Role.SALES)
    login(web, "boss")
    resp = web.get("/admin/users")
    assert resp.status_code == 200
    assert b"seller" in resp.data and b"boss" in resp.data


def test_admin_creates_user_who_must_change_password(web: FlaskClient, migrated_app) -> None:  # type: ignore[no-untyped-def]
    make_user("boss", Role.ADMIN)
    login(web, "boss")
    resp = post(
        web,
        "/admin/users/new",
        {"username": "new.sales", "full_name": "New Sales", "role": "sales", "password": PASSWORD},
    )
    assert resp.status_code == 302
    created = refreshed("new.sales")
    assert created.role is Role.SALES
    assert created.must_change_password is True

    newcomer = migrated_app.test_client()
    login(newcomer, "new.sales")
    assert newcomer.get("/").headers["Location"] == "/account/password"


@pytest.mark.parametrize(
    ("username", "password", "message"),
    [
        ("bad name!", PASSWORD, b"Username"),
        ("ok.name", "short", b"at least 12"),
        ("boss", PASSWORD, b"already taken"),
        ("BOSS", PASSWORD, b"already taken"),
    ],
)
def test_create_user_validation(
    web: FlaskClient, username: str, password: str, message: bytes
) -> None:
    make_user("boss", Role.ADMIN)
    login(web, "boss")
    resp = post(
        web,
        "/admin/users/new",
        {"username": username, "full_name": "X", "role": "sales", "password": password},
    )
    assert resp.status_code == 200
    assert message in resp.data


def test_invalid_role_value_is_rejected(web: FlaskClient) -> None:
    make_user("boss", Role.ADMIN)
    login(web, "boss")
    resp = post(
        web,
        "/admin/users/new",
        {"username": "x.y.z", "full_name": "X", "role": "root", "password": PASSWORD},
    )
    assert resp.status_code == 200
    assert users.find_by_username("x.y.z") is None


def test_admin_edits_user(web: FlaskClient) -> None:
    make_user("boss", Role.ADMIN)
    target = make_user("seller", Role.SALES)
    login(web, "boss")
    resp = post(
        web,
        f"/admin/users/{target.id}",
        {"full_name": "Seller Renamed", "role": "noc", "is_active": "y"},
    )
    assert resp.status_code == 302
    edited = refreshed("seller")
    assert (edited.full_name, edited.role, edited.is_active) == ("Seller Renamed", Role.NOC, True)


def test_admin_deactivates_user(web: FlaskClient) -> None:
    make_user("boss", Role.ADMIN)
    target = make_user("seller", Role.SALES)
    login(web, "boss")
    post(web, f"/admin/users/{target.id}", {"full_name": "Seller", "role": "sales"})
    assert refreshed("seller").is_active is False


def test_admin_cannot_lock_themselves_out(web: FlaskClient) -> None:
    me = make_user("boss", Role.ADMIN)
    login(web, "boss")
    resp = post(web, f"/admin/users/{me.id}", {"full_name": "Boss", "role": "admin"})  # inactive
    assert resp.status_code == 200
    assert b"cannot remove your own admin access" in resp.data
    resp = post(
        web, f"/admin/users/{me.id}", {"full_name": "Boss", "role": "sales", "is_active": "y"}
    )
    assert b"cannot remove your own admin access" in resp.data
    assert refreshed("boss").role is Role.ADMIN


def test_last_active_admin_cannot_be_removed(web: FlaskClient) -> None:
    make_user("boss", Role.ADMIN)
    other = make_user("other", Role.ADMIN)
    other_id = other.id
    login(web, "boss")
    # Two admins: demoting one is fine.
    assert (
        post(
            web,
            f"/admin/users/{other_id}",
            {"full_name": "Other", "role": "sales", "is_active": "y"},
        ).status_code
        == 302
    )
    # Now `boss` is the only admin; an inactive admin cannot be used to bypass the rule either.
    with pytest.raises(users.UserError):
        users.update_user(
            user=refreshed("boss"),
            actor=refreshed("other"),
            full_name="Boss",
            role=Role.SALES,
            is_active=True,
        )


def test_admin_resets_password(web: FlaskClient, migrated_app) -> None:  # type: ignore[no-untyped-def]
    make_user("boss", Role.ADMIN)
    target = make_user("seller", Role.SALES)
    login(web, "boss")
    temp = "temporary passphrase"
    resp = post(
        web,
        f"/admin/users/{target.id}/reset-password",
        {"password": temp},
        token_from=f"/admin/users/{target.id}",
    )
    assert resp.status_code == 302
    seller = migrated_app.test_client()
    assert b"Invalid username or password" in login(seller, "seller", PASSWORD).data  # old: no
    assert login(seller, "seller", temp).status_code == 302
    assert refreshed("seller").must_change_password is True


def test_unknown_user_id_is_404(web: FlaskClient) -> None:
    make_user("boss", Role.ADMIN)
    login(web, "boss")
    assert web.get("/admin/users/9999").status_code == 404


def test_create_admin_cli(migrated_app, session) -> None:  # type: ignore[no-untyped-def]
    runner = migrated_app.test_cli_runner()
    result = runner.invoke(
        args=["create-admin", "--username", "first.admin", "--full-name", "First Admin"],
        input=f"{PASSWORD}\n{PASSWORD}\n",
    )
    assert result.exit_code == 0, result.output
    admin = refreshed("first.admin")
    assert admin.role is Role.ADMIN and admin.must_change_password is False
    assert PASSWORD not in result.output


def test_create_admin_cli_rejects_weak_password(migrated_app, session) -> None:  # type: ignore[no-untyped-def]
    runner = migrated_app.test_cli_runner()
    result = runner.invoke(
        args=["create-admin", "--username", "weak.admin", "--full-name", "Weak"],
        input="short\nshort\n",
    )
    assert result.exit_code != 0
    assert users.find_by_username("weak.admin") is None
