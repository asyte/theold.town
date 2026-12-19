"""Logging: one line per request, a request ID on every line, and no personal data.

What is logged, where and for how long is listed in `docs/privacy-engineering.md`;
keep the two in step.

- `configure_logging()` sends every log line (the app's, uvicorn's, libraries')
  to standard error: one JSON object per line in production, readable text in
  development (`LOG_FORMAT`, see `app/config.py`).
- `RequestLogMiddleware` gives each request a random ID, stored on
  `request.state.request_id` and returned in the `X-Request-ID` header, and adds it
  to every line logged while the request runs. When the request ends it writes one
  access line: method, host, path (never the query string), status, duration and
  the client's network (the address truncated to /24 for IPv4 or /48 for IPv6).
- Uncaught exceptions are handled in the same middleware: the traceback (a safe
  summary for database errors) is logged with the request ID. The visitor gets
  the 500 page, which shows the ID so it can be quoted in a report.
  Doing it here, rather than in Starlette's outermost
  error handler, means each failure is logged once, with its ID; Starlette would
  re-raise it and uvicorn would log it a second time without one.

uvicorn's own access log is switched off: it records full IP addresses and query
strings.
"""

import contextvars
import copy
import ipaddress
import json
import logging
import re
import secrets
import sys
import time
from datetime import UTC, datetime
from typing import Any

import asyncpg
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import Settings
from app.errors import server_error_response

REQUEST_ID_HEADER = "X-Request-ID"
NO_REQUEST = "-"
MAX_PATH_LENGTH = 300

access_logger = logging.getLogger("app.access")
error_logger = logging.getLogger("app.error")

_request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default=NO_REQUEST)


def current_request_id() -> str:
    """The ID of the request being handled, or `-` outside a request."""
    return _request_id.get()


def bind_request_id(value: str) -> contextvars.Token[str]:
    """Show `value` as the request ID on log lines until `reset_request_id`.

    For work outside a request: background jobs use `job-<task ID>`.
    """
    return _request_id.set(value)


def reset_request_id(token: contextvars.Token[str]) -> None:
    _request_id.reset(token)


def new_request_id() -> str:
    """16 hexadecimal characters: short enough to read out, random enough not to repeat."""
    return secrets.token_hex(8)


# --- IP addresses --------------------------------------------------------------


def truncate_ip(address: str | None) -> str | None:
    """The network an address belongs to, never the address itself: `203.0.113.0/24`
    for IPv4 and `2001:db8:1::/48` for IPv6. `None` for anything that is not an IP
    address (no client, or a test client's name), so nothing unexpected is logged."""
    if not address:
        return None
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    prefix = 24 if ip.version == 4 else 48
    return str(ipaddress.ip_network(f"{ip}/{prefix}", strict=False))


# --- Formatting ------------------------------------------------------------------

# Attributes every LogRecord has; anything else on a record came from `extra=`.
_STANDARD_ATTRIBUTES = frozenset(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
    "request_id",
    "taskName",
}


class RequestIdFilter(logging.Filter):
    """Put the current request ID on every record, as `record.request_id`."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = _request_id.get()
        return True


def database_error_summary(exc: BaseException) -> str | None:
    """Only log known-safe fields if any part of the exception is a database error.

    PostgreSQL can repeat a value in DETAIL, and wrappers can copy it into
    their own messages. Never format any of those messages, notes or SQL.
    """
    pending = [exc]
    seen: set[int] = set()
    fallback = None
    while pending:
        error = pending.pop()
        if id(error) in seen:
            continue
        seen.add(id(error))
        if isinstance(error, asyncpg.PostgresError):
            fields = [type(error).__name__]
            if re.fullmatch(r"[A-Z0-9]{5}", error.sqlstate or ""):
                fields.append(f"SQLSTATE={error.sqlstate}")
            if re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,62}", error.constraint_name or ""):
                fields.append(f"constraint={error.constraint_name}")
            return " ".join(fields)
        if isinstance(
            error, (SQLAlchemyError, asyncpg.InterfaceError, asyncpg.InternalClientError)
        ):
            fallback = fallback or type(error).__name__
        if isinstance(error, BaseExceptionGroup):
            pending.extend(error.exceptions)
        # SQLAlchemy and its asyncpg adapter also keep the original in .orig,
        # even when the exception has not been raised with an explicit cause.
        for other in (error.__context__, error.__cause__, vars(error).get("orig")):
            if isinstance(other, BaseException):
                pending.append(other)
    return fallback


def _safe_value(value: object) -> object:
    if isinstance(value, BaseException):
        return database_error_summary(value) or value
    return value


def _safe_record(record: logging.LogRecord) -> logging.LogRecord:
    # Job retries and connection pool logs can interpolate an exception as a
    # message argument, even without exc_info. Leave other handlers' records alone.
    record = copy.copy(record)
    record.msg = _safe_value(record.msg)
    if isinstance(record.args, tuple):
        record.args = tuple(_safe_value(value) for value in record.args)
    elif record.args:
        record.args = {key: _safe_value(value) for key, value in record.args.items()}
    if record.exc_info and (exc := record.exc_info[1]) is not None:
        # Replace any traceback cached by an earlier handler. The text
        # formatter uses exc_text when set and formats the traceback otherwise.
        record.exc_text = database_error_summary(exc)
    return record


class JsonFormatter(logging.Formatter):
    """One JSON object per line: time (UTC), level, logger, request ID, message, any
    `extra=` fields, and the traceback as one string."""

    def format(self, record: logging.LogRecord) -> str:
        record = _safe_record(record)
        entry: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", NO_REQUEST),
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRIBUTES and not key.startswith("_"):
                entry[key] = value
        if record.exc_info:
            entry["exception"] = record.exc_text or self.formatException(record.exc_info)
        if record.stack_info:
            entry["stack"] = self.formatStack(record.stack_info)
        return json.dumps(entry, default=lambda value: str(_safe_value(value)), ensure_ascii=False)


class _TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return super().format(_safe_record(record))


TEXT_FORMAT = "%(asctime)s %(levelname)-7s %(name)s [%(request_id)s] %(message)s"


def text_formatter() -> logging.Formatter:
    return _TextFormatter(TEXT_FORMAT, datefmt="%H:%M:%S")


# --- Setup -------------------------------------------------------------------------

HANDLER_MARK = "_theoldtown_handler"

# Libraries whose INFO lines can carry personal data or secrets.
# botocore and aiobotocore (S3 storage) log request headers and presigned URLs at
# DEBUG; aiohttp is their HTTP client.
QUIET_LOGGERS = (
    "httpx",
    "httpcore",
    "botocore",
    "aiobotocore",
    "aioboto3",
    "aiohttp",
    "s3transfer",
)


def configure_logging(settings: Settings) -> None:
    """Send every log line to standard error in the configured format.

    Safe to call more than once: it replaces only the handler it added itself, so
    handlers added by others (pytest's `caplog`, for one) stay.
    """
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter() if settings.log_json else text_formatter())
    handler.addFilter(RequestIdFilter())
    setattr(handler, HANDLER_MARK, True)

    root = logging.getLogger()
    for old in [h for h in root.handlers if getattr(h, HANDLER_MARK, False)]:
        root.removeHandler(old)
        old.close()
    root.addHandler(handler)
    root.setLevel(settings.log_level)

    # uvicorn sets up its own handlers before it builds the app: send its lines
    # through ours instead, and silence its access log (full IPs, query strings).
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    uvicorn_access = logging.getLogger("uvicorn.access")
    uvicorn_access.handlers.clear()
    uvicorn_access.propagate = False
    uvicorn_access.disabled = True

    # HTTP clients log every request's full URL: query strings, API keys for the
    # Google Cloud services, signed storage URLs. Keep only their warnings.
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


# --- The middleware ------------------------------------------------------------------


def _log_path(scope: Scope) -> str:
    """The path as the client sent it, still percent-encoded (so it cannot break a
    log line), without the query string, cut to a sane length."""
    raw = scope.get("raw_path")
    path: str = raw.decode("latin-1") if raw else scope.get("path", "")
    path = path.split("?", 1)[0]
    if not path.isprintable():
        path = path.encode("unicode_escape").decode("ascii")
    if len(path) > MAX_PATH_LENGTH:
        path = path[:MAX_PATH_LENGTH] + "..."
    return path


def _log_host(scope: Scope) -> str:
    """The site's host as `HostMiddleware` parsed it, or `-` when the `Host` header
    was malformed (it is not repeated into the log)."""
    site = scope.get("state", {}).get("site")
    if site is None:
        return NO_REQUEST
    host: str = site.host
    return host if site.port is None else f"{host}:{site.port}"


class RequestLogMiddleware:
    """Request ID, access log and the 500 page. Runs just inside the proxy headers
    middleware, so the client address and host are the visitor's, not nginx's."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = new_request_id()
        scope.setdefault("state", {})["request_id"] = request_id
        token = _request_id.set(request_id)
        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_with_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            try:
                await self.app(scope, receive, send_with_id)
            except Exception:
                error_logger.exception(
                    "Unhandled exception in %s %s", scope["method"], _log_path(scope)
                )
                status = 500
                if not response_started:
                    response = server_error_response(Request(scope, receive))
                    await response(scope, receive, send_with_id)
                # A response already under way cannot become an error page; the
                # failure is logged and the connection is closed by the server.
            finally:
                self._log_access(scope, status, time.perf_counter() - started)
        finally:
            _request_id.reset(token)

    def _log_access(self, scope: Scope, status: int, seconds: float) -> None:
        method = scope["method"]
        host = _log_host(scope)
        path = _log_path(scope)
        duration_ms = round(seconds * 1000, 1)
        client = scope.get("client")
        network = truncate_ip(client[0] if client else None)
        access_logger.info(
            "%s %s%s %d %.1fms %s",
            method,
            host,
            path,
            status,
            duration_ms,
            network or "-",
            extra={
                "method": method,
                "host": host,
                "path": path,
                "status": status,
                "duration_ms": duration_ms,
                "client_network": network,
            },
        )
