"""Structured logging with mandatory secret redaction.

Every handler installed here carries a `RedactionFilter` that masks:
* registered secret values (e.g. the IBKR account id) anywhere in the message
  or in `extra` fields;
* any `extra` field whose NAME looks sensitive (password, token, account, ...).
"""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
from datetime import UTC, datetime
from typing import Any, ClassVar

REDACTED = "***REDACTED***"

_SENSITIVE_KEY = re.compile(
    r"(pass(word)?|secret|token|api[_-]?key|account|credential|auth)", re.IGNORECASE
)
_STANDARD_ATTRS = frozenset(
    logging.LogRecord("", 0, "", 0, "", None, None).__dict__.keys()
) | {"message", "asctime", "taskName"}


class RedactionFilter(logging.Filter):
    _secrets: ClassVar[set[str]] = set()
    _lock: ClassVar[threading.Lock] = threading.Lock()

    @classmethod
    def register_secret(cls, value: str) -> None:
        # Very short values would mask ordinary text; refuse them loudly.
        if len(value) < 4:
            raise ValueError("refusing to register a secret shorter than 4 characters")
        with cls._lock:
            cls._secrets.add(value)

    @classmethod
    def clear_secrets(cls) -> None:
        with cls._lock:
            cls._secrets.clear()

    @classmethod
    def redact(cls, text: str) -> str:
        for secret in sorted(cls._secrets, key=len, reverse=True):
            text = text.replace(secret, REDACTED)
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self.redact(record.getMessage())
        record.args = None
        if record.exc_info:
            record.exc_text = self.redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        for key, value in list(record.__dict__.items()):
            if key in _STANDARD_ATTRS:
                continue
            if _SENSITIVE_KEY.search(key):
                setattr(record, key, REDACTED)
            else:
                setattr(record, key, self._redact_value(value))
        return True

    @classmethod
    def _redact_value(cls, value: Any) -> Any:
        if isinstance(value, str):
            return cls.redact(value)
        if isinstance(value, list | tuple):
            return type(value)(cls._redact_value(v) for v in value)
        if isinstance(value, dict):
            return {
                k: (REDACTED if _SENSITIVE_KEY.search(str(k)) else cls._redact_value(v))
                for k, v in value.items()
            }
        return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS:
                payload[key] = value
        if record.exc_text:
            payload["exc"] = record.exc_text
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO", fmt: str = "json") -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.addFilter(RedactionFilter())
    if fmt == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s")
        )
    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level)
