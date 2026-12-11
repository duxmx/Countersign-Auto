"""Operational logging: one JSON object per line, credentials never included.

Library modules only call ``logging.getLogger(__name__)`` and pass context
as ``extra`` fields (M5-REQ-05f). The entry point (the agent, the dashboard,
the API) calls ``configure_logging`` once; nothing is printed until it does,
so importing Countersign never changes a host application's logging.

The audit log (ADR-0004) records *what was decided, by whom*. This log
records *how the machinery behaved*: retries, failed calls, rejected keys.
The two are deliberately separate: the audit log is evidence and must not be
lost; this one is diagnostics and can rotate.

Two layers keep credentials out (M5-REQ-05b). First, a field whose name
suggests a secret has its value replaced, whatever the value. Second, any
known secret value passed to ``configure_logging`` is replaced wherever it
appears in a line, which catches one that slipped into a message. Neither is
a licence to log carelessly: connectors never log headers or bodies at all.
"""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any, TextIO

ROOT_LOGGER = "countersign"
REDACTED = "[redacted]"

# Substrings of a field name that mark its value as secret.
SENSITIVE_NAME_PARTS: tuple[str, ...] = (
    "authorization",
    "password",
    "secret",
    "token",
    "api_key",
    "raw_key",
    "key_hash",
    "cookie",
)

# Secrets shorter than this are not replaced by value: replacing "a" or "12"
# everywhere would wreck the line while protecting nothing.
_MIN_SECRET_LENGTH = 6

# Attributes every LogRecord has; anything else on a record came from
# ``extra`` and is context worth emitting.
_RECORD_ATTRIBUTES = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


def is_sensitive(name: str) -> bool:
    lowered = name.lower()
    return any(part in lowered for part in SENSITIVE_NAME_PARTS)


def redact(name: str, value: Any) -> Any:
    """``value`` with every secret-named field replaced, at any depth."""
    if is_sensitive(name):
        return REDACTED
    if isinstance(value, Mapping):
        return {k: redact(str(k), v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(name, v) for v in value]
    return value


class JsonFormatter(logging.Formatter):
    """One JSON object per line: ``ts``, ``level``, ``logger``, ``event``,
    then every ``extra`` field, redacted."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        super().__init__()
        # Longest first, so a secret containing another is replaced whole.
        self._secrets = sorted(
            {s for s in secrets if s and len(s) >= _MIN_SECRET_LENGTH}, key=len, reverse=True
        )

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        for name, value in vars(record).items():
            if name not in _RECORD_ATTRIBUTES and not name.startswith("_"):
                payload[name] = redact(name, value)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        line = json.dumps(payload, default=str, ensure_ascii=False)
        for secret in self._secrets:
            line = line.replace(secret, REDACTED)
        return line


def configure_logging(
    level: str | int = "INFO",
    *,
    stream: TextIO | None = None,
    secrets: Iterable[str] = (),
) -> logging.Handler:
    """Send Countersign's logs to ``stream`` (stderr by default) as JSON lines.

    Safe to call again: it replaces the handler it installed before rather
    than adding a second one. Returns the handler, so a caller can remove it.
    """
    logger = logging.getLogger(ROOT_LOGGER)
    for handler in list(logger.handlers):
        if getattr(handler, "_countersign", False):
            logger.removeHandler(handler)
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(JsonFormatter(secrets))
    handler._countersign = True  # type: ignore[attr-defined]
    logger.addHandler(handler)
    logger.setLevel(level.upper() if isinstance(level, str) else level)
    # The handler above is the output; without this a host that also logs
    # from the root would print every line twice.
    logger.propagate = False
    return handler
