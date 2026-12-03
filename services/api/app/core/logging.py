"""Logging: plain text for development, one JSON object per line for production.

Every record carries the request and correlation IDs of the request it was logged in
(``-`` outside a request), so one request can be followed across log lines. A redaction
filter scrubs things that must never reach a log: API keys, bearer tokens, session tokens,
passwords embedded in URLs, and any ``extra`` field whose name looks like a secret.
"""

import json
import logging
import re
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
correlation_id_var: ContextVar[str | None] = ContextVar("correlation_id", default=None)

REDACTED = "[redacted]"

# Attributes every LogRecord has; anything else came in through ``extra=``.
_STANDARD_ATTRS = frozenset(
    logging.LogRecord("", 0, "", 0, "", None, None).__dict__.keys()
    | {"message", "asctime", "request_id", "correlation_id", "taskName"}
)
_SECRET_KEY = re.compile(r"pass(word)?|secret|token|api_?key|authori[sz]ation|cookie", re.I)
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Public API keys (itw_<prefix>_<secret>): keep the identifying prefix only.
    (re.compile(r"\b(itw_[0-9a-f]{10})_[A-Za-z0-9_-]{16,}"), r"\1_" + REDACTED),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + REDACTED),
    # Credentials in connection URLs: scheme://user:password@host
    (re.compile(r"(\w+://[^:/\s@]+):[^@\s/]+@"), r"\1:" + REDACTED + "@"),
    # Anthropic-style API keys.
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "sk-" + REDACTED),
)


def scrub(text: str) -> str:
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class ContextFilter(logging.Filter):
    """Adds request_id / correlation_id to every record and redacts secrets."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get() or "-"
        record.correlation_id = correlation_id_var.get() or "-"
        # Render the message once, scrub it, and freeze it so handlers see the scrubbed text.
        try:
            message = record.getMessage()
        except Exception:  # a broken format string must not lose the record
            message = str(record.msg)
        record.msg = scrub(message)
        record.args = None
        for key in list(record.__dict__):
            if (
                key not in _STANDARD_ATTRS
                and _SECRET_KEY.search(key)
                and not key.endswith("_id")  # identifiers such as api_key_id are not secret
            ):
                setattr(record, key, REDACTED)
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
            "correlation_id": getattr(record, "correlation_id", "-"),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                entry[key] = value
        if record.exc_info:
            entry["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
            entry["exc"] = scrub(self.formatException(record.exc_info))
        return json.dumps(entry, default=str)


TEXT_FORMAT = "%(asctime)s %(levelname)s [%(name)s] [%(request_id)s] %(message)s"


def configure_logging(level: str, fmt: str = "text") -> None:
    """Install one stdout handler on the root logger (idempotent)."""
    handler = logging.StreamHandler()
    handler.addFilter(ContextFilter())
    handler.setFormatter(JsonFormatter() if fmt == "json" else logging.Formatter(TEXT_FORMAT))
    root = logging.getLogger()
    for old in list(root.handlers):
        if getattr(old, "_itw_handler", False):
            root.removeHandler(old)
    handler._itw_handler = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.setLevel(level.upper())
    # Uvicorn's own handlers would print a second, unstructured copy of each line.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True
