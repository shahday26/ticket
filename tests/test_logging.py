"""Logs are one JSON object per line, with extra fields and exceptions included."""

import json
import logging

import pytest

from app.log_config import JsonFormatter, configure_logging


def render(record: logging.LogRecord) -> dict[str, object]:
    line = JsonFormatter().format(record)
    assert "\n" not in line
    parsed: dict[str, object] = json.loads(line)
    return parsed


def make_record(msg: str = "hello", *args: object, **extra: object) -> logging.LogRecord:
    record = logging.LogRecord("app.test", logging.WARNING, __file__, 1, msg, args or None, None)
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_basic_fields() -> None:
    entry = render(make_record("hello %s", "world"))
    assert entry["msg"] == "hello world"
    assert entry["level"] == "WARNING"
    assert entry["logger"] == "app.test"
    assert str(entry["ts"]).endswith("+00:00")


def test_extra_fields_are_kept_and_standard_attributes_are_not_duplicated() -> None:
    entry = render(make_record("x", user_id=7, ticket="T-1"))
    assert entry["user_id"] == 7
    assert entry["ticket"] == "T-1"
    assert "levelno" not in entry
    assert "pathname" not in entry


def test_quotes_newlines_and_non_ascii_stay_valid_json() -> None:
    entry = render(make_record('he said "hi"\nsecond line — ✓'))
    assert entry["msg"] == 'he said "hi"\nsecond line — ✓'


def test_exceptions_go_into_one_field() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "failed", None, sys.exc_info())
    entry = render(record)
    assert "ValueError: boom" in str(entry["exc"])


def test_configure_logging_writes_json_to_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    logging.getLogger("app.check").info("started", extra={"port": 8000})
    logging.getLogger("app.check").debug("hidden")
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["port"] == 8000


def test_plain_text_format_is_still_available(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", as_json=False)
    logging.getLogger("app.check").info("plain")
    assert "INFO app.check: plain" in capsys.readouterr().out
