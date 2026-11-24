import re

from flask.testing import FlaskClient
from flask.wrappers import Response

from app.models import Role, User
from app.services import users

PASSWORD = "correct horse battery"
_CSRF = re.compile(r'name="csrf_token"[^>]*value="([^"]+)"')


def csrf_token(client: FlaskClient, path: str = "/login") -> str:
    """Fetch a page and return the CSRF token in its first form."""
    html = client.get(path).get_data(as_text=True)
    match = _CSRF.search(html)
    assert match, f"no CSRF token on {path}: {html[:300]!r}"
    return match.group(1)


def post(
    client: FlaskClient, path: str, data: dict[str, str], *, token_from: str | None = None
) -> Response:
    """POST a form with a valid CSRF token (taken from ``token_from``, default: the same page)."""
    token = csrf_token(client, token_from or path)
    return client.post(path, data={**data, "csrf_token": token})


def make_user(
    username: str,
    role: Role = Role.SALES,
    *,
    password: str = PASSWORD,
    must_change_password: bool = False,
) -> User:
    return users.create_user(
        username=username,
        full_name=username.title(),
        role=role,
        password=password,
        must_change_password=must_change_password,
    )


def login(client: FlaskClient, username: str, password: str = PASSWORD) -> Response:
    return post(client, "/login", {"username": username, "password": password})
