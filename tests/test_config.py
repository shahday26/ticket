import pytest
from pydantic import ValidationError

from app.config import Settings

VALID = {
    "secret_key": "k" * 32,
    "db_name": "tb",
    "db_user": "tb",
    "db_password": "p@ss/word:with#chars",
}


def test_missing_secret_key_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(ValidationError):
        Settings(**{k: v for k, v in VALID.items() if k != "secret_key"})


def test_short_secret_key_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(**{**VALID, "secret_key": "too-short"})


def test_cookie_is_secure_by_default() -> None:
    assert Settings(**VALID).session_cookie_secure is True


def test_database_url_escapes_password() -> None:
    url = Settings(**VALID).database_url
    assert url.password == VALID["db_password"]
    assert "p@ss/word" not in url.render_as_string(hide_password=True)


def test_secrets_are_read_from_files(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "secret_key").write_text("f" * 40)
    (tmp_path / "db_password").write_text("from-file")
    monkeypatch.setenv("SECRETS_DIR", str(tmp_path))
    monkeypatch.setenv("DB_NAME", "tb")
    monkeypatch.setenv("DB_USER", "tb")

    from app.config import load_settings

    s = load_settings()
    assert s.secret_key.get_secret_value() == "f" * 40
    assert s.db_password.get_secret_value() == "from-file"


def test_secrets_are_not_shown_in_repr() -> None:
    assert VALID["db_password"] not in repr(Settings(**VALID))
