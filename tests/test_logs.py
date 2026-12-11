"""Operational logging: JSON lines, redaction, and who may configure it."""

from __future__ import annotations

import ast
import io
import json
import logging
import sys
from pathlib import Path

import pytest

from countersign.logs import REDACTED, JsonFormatter, configure_logging, redact

SRC = Path(__file__).resolve().parents[1] / "src" / "countersign"


@pytest.fixture
def restore_logging():
    """configure_logging changes the shared ``countersign`` logger; put it back."""
    logger = logging.getLogger("countersign")
    saved = (list(logger.handlers), logger.level, logger.propagate)
    yield
    logger.handlers[:] = saved[0]
    logger.setLevel(saved[1])
    logger.propagate = saved[2]


def record(msg: str = "something happened", **extra) -> logging.LogRecord:
    rec = logging.makeLogRecord({"name": "countersign.test", "levelname": "INFO", "msg": msg})
    for key, value in extra.items():
        setattr(rec, key, value)
    return rec


def test_a_line_is_one_json_object_with_context():
    """Covers: M5-REQ-05a"""
    line = JsonFormatter().format(record(service="servicenow", attempt=2))
    payload = json.loads(line)
    assert "\n" not in line
    assert payload["event"] == "something happened"
    assert payload["level"] == "INFO"
    assert payload["logger"] == "countersign.test"
    assert payload["ts"].endswith("Z")
    assert payload["service"] == "servicenow"
    assert payload["attempt"] == 2


@pytest.mark.parametrize(
    "field",
    ["password", "client_secret", "access_token", "Authorization", "api_key", "raw_key"],
)
def test_secret_named_fields_are_redacted(field):
    """Covers: M5-REQ-05b"""
    payload = json.loads(JsonFormatter().format(record(**{field: "hunter2-value"})))
    assert payload[field] == REDACTED
    assert "hunter2-value" not in json.dumps(payload)


def test_redaction_reaches_nested_fields():
    """Covers: M5-REQ-05b"""
    value = {"headers": {"Authorization": "Basic abc"}, "items": [{"token": "t"}], "ok": 1}
    assert redact("context", value) == {
        "headers": {"Authorization": REDACTED},
        "items": [{"token": REDACTED}],
        "ok": 1,
    }


def test_known_secret_values_are_replaced_anywhere_in_the_line():
    """A secret that slipped into a message is still caught by value.

    Covers: M5-REQ-05b
    """
    formatter = JsonFormatter(secrets=["s3cret-password-value", "short"])
    line = formatter.format(record("login with s3cret-password-value failed", note="short"))
    assert "s3cret-password-value" not in line
    assert REDACTED in json.loads(line)["event"]
    # Too short to replace safely: replacing it everywhere would wreck lines.
    assert json.loads(line)["note"] == "short"


def test_an_exception_is_included():
    """Covers: M5-REQ-05a"""
    try:
        raise RuntimeError("bad thing")
    except RuntimeError:
        rec = logging.LogRecord(
            "countersign.t", logging.ERROR, __file__, 1, "failed", (), sys.exc_info()
        )
    payload = json.loads(JsonFormatter().format(rec))
    assert "RuntimeError: bad thing" in payload["exception"]


def test_configure_logging_writes_json_lines(restore_logging):
    """Covers: M5-REQ-05a"""
    stream = io.StringIO()
    configure_logging("info", stream=stream, secrets=["hunter2-secret"])
    logging.getLogger("countersign.connectors").info(
        "called", extra={"service": "graph", "detail": "hunter2-secret"}
    )
    logging.getLogger("countersign.connectors").debug("hidden at info")
    (line,) = stream.getvalue().splitlines()
    payload = json.loads(line)
    assert payload["service"] == "graph"
    assert payload["detail"] == REDACTED


def test_configuring_twice_does_not_duplicate_lines(restore_logging):
    """Covers: M5-REQ-05f"""
    stream = io.StringIO()
    configure_logging(stream=stream)
    configure_logging(stream=stream)
    logging.getLogger("countersign.x").warning("once")
    assert len(stream.getvalue().splitlines()) == 1


HANDLER_SETUP = {"addHandler", "basicConfig", "dictConfig", "fileConfig"}


def handler_setups(source: str) -> list[int]:
    """Line numbers in ``source`` that set up a log handler."""
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Attribute) and node.attr in HANDLER_SETUP
    ]


def test_only_the_logs_module_configures_handlers():
    """Library modules create loggers and nothing else, so importing
    Countersign never changes a host application's logging.

    Covers: M5-REQ-05f
    """
    offenders = [
        f"{path.relative_to(SRC)}:{line}"
        for path in SRC.rglob("*.py")
        if path.name != "logs.py"
        for line in handler_setups(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_the_scan_catches_an_offender():
    """Control: the scan finds a handler set up, and ignores a plain logger."""
    assert handler_setups("import logging\nlogging.basicConfig()\n") == [2]
    assert handler_setups("import logging\nlog = logging.getLogger(__name__)\n") == []
