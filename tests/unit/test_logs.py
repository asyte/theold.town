"""Logging, request IDs and the 500 page (app/logs.py, docs/privacy-engineering.md)."""

import json
import logging
import re
from collections.abc import Iterator

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.auth.public import PUBLIC
from app.config import Settings, get_settings
from app.logs import (
    HANDLER_MARK,
    JsonFormatter,
    _log_path,
    configure_logging,
    text_formatter,
    truncate_ip,
)
from app.main import create_app

APEX = "theold.town"
TOWN = "pontiac.theold.town"
ADMIN = "admin.theold.town"
VISITOR_V4 = "203.0.113.57"
VISITOR_V6 = "2001:db8:1:2:3:4:5:6"


def make_app(log_format: str = "json") -> FastAPI:
    settings = get_settings().model_copy(update={"log_format": log_format})
    app = create_app(settings)

    @app.get("/broken", dependencies=[PUBLIC])  # open on the admin host too
    async def broken() -> None:
        raise RuntimeError("boom: secret detail")

    @app.get("/half")
    async def half() -> StreamingResponse:
        async def body() -> Iterator[bytes]:  # type: ignore[misc]
            yield b"started"
            raise RuntimeError("failed mid-response")

        return StreamingResponse(body())

    return app


def client_for(app: FastAPI, ip: str = VISITOR_V4) -> TestClient:
    return TestClient(app, client=(ip, 50000))


def json_lines(err: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in err.splitlines() if line.startswith("{")]


def access_lines(err: str) -> list[dict[str, object]]:
    return [line for line in json_lines(err) if line["logger"] == "app.access"]


# --- IP truncation -------------------------------------------------------------


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("203.0.113.57", "203.0.113.0/24"),
        ("2001:db8:1:2:3:4:5:6", "2001:db8:1::/48"),
        ("::ffff:203.0.113.57", "203.0.113.0/24"),
        ("testclient", None),
        ("", None),
        (None, None),
    ],
)
def test_truncate_ip(address: str | None, expected: str | None) -> None:
    assert truncate_ip(address) == expected


# --- Access log ----------------------------------------------------------------


@pytest.mark.parametrize("host", [APEX, TOWN, ADMIN])
@pytest.mark.parametrize(
    ("ip", "network"), [(VISITOR_V4, "203.0.113.0/24"), (VISITOR_V6, "2001:db8:1::/48")]
)
@pytest.mark.parametrize("log_format", ["json", "text"])
def test_access_log_has_no_full_ip(
    capsys: pytest.CaptureFixture[str], host: str, ip: str, network: str, log_format: str
) -> None:
    response = client_for(make_app(log_format), ip).get("/", headers={"Host": host})
    assert response.status_code == 200
    err = capsys.readouterr().err
    assert ip not in err
    assert network in err
    assert response.headers["x-request-id"] in err


def test_access_log_fields(capsys: pytest.CaptureFixture[str]) -> None:
    response = client_for(make_app()).get(
        "/no-such-page?email=someone%40example.com&q=Main+Street", headers={"Host": TOWN}
    )
    err = capsys.readouterr().err
    [line] = access_lines(err)
    assert line["method"] == "GET"
    assert line["host"] == TOWN
    assert line["path"] == "/no-such-page"
    assert line["status"] == 404
    assert isinstance(line["duration_ms"], float)
    assert line["client_network"] == "203.0.113.0/24"
    assert line["request_id"] == response.headers["x-request-id"]
    assert line["level"] == "INFO"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}\+00:00", str(line["time"]))
    # The query string is never logged.
    assert "example.com" not in err
    assert "Main" not in err
    assert "email" not in err


def test_text_format_is_one_readable_line(capsys: pytest.CaptureFixture[str]) -> None:
    response = client_for(make_app("text")).get("/", headers={"Host": APEX})
    [line] = capsys.readouterr().err.splitlines()
    request_id = response.headers["x-request-id"]
    assert re.fullmatch(
        rf"\d\d:\d\d:\d\d INFO    app\.access \[{request_id}\] "
        rf"GET theold\.town/ 200 \d+\.\dms 203\.0\.113\.0/24",
        line,
    )


def test_malformed_host_is_not_repeated_into_the_log(capsys: pytest.CaptureFixture[str]) -> None:
    response = client_for(make_app()).get("/", headers={"Host": "bad_host!"})
    assert response.status_code == 400
    [line] = access_lines(capsys.readouterr().err)
    assert line["host"] == "-"
    assert line["status"] == 400


def test_host_keeps_its_port(capsys: pytest.CaptureFixture[str]) -> None:
    client_for(make_app()).get("/", headers={"Host": "pontiac.theold.town:8000"})
    [line] = access_lines(capsys.readouterr().err)
    assert line["host"] == "pontiac.theold.town:8000"


def test_path_is_escaped_and_cut() -> None:
    assert _log_path({"path": "/a\nb"}) == "/a\\nb"
    assert _log_path({"raw_path": b"/a%0Ab", "path": "/a\nb"}) == "/a%0Ab"
    long = _log_path({"raw_path": b"/" + b"x" * 1000})
    assert len(long) == 303
    assert long.endswith("...")


def test_unparseable_client_is_left_out(capsys: pytest.CaptureFixture[str]) -> None:
    TestClient(make_app()).get("/", headers={"Host": APEX})  # client "testclient"
    [line] = access_lines(capsys.readouterr().err)
    assert line["client_network"] is None


# --- Request ID ------------------------------------------------------------------


def test_every_response_has_a_new_request_id() -> None:
    client = client_for(make_app())
    ids = {client.get("/", headers={"Host": APEX}).headers["x-request-id"] for _ in range(5)}
    assert len(ids) == 5
    assert all(re.fullmatch(r"[0-9a-f]{16}", request_id) for request_id in ids)


def test_request_id_from_the_client_is_not_used() -> None:
    response = client_for(make_app()).get(
        "/", headers={"Host": APEX, "X-Request-ID": "forged\nline"}
    )
    assert response.headers["x-request-id"] != "forged\nline"


def test_lines_logged_during_a_request_carry_its_id(capsys: pytest.CaptureFixture[str]) -> None:
    app = make_app()

    @app.get("/logs-something")
    async def logs_something() -> dict[str, bool]:
        logging.getLogger("app.example").warning("something happened")
        return {"ok": True}

    response = client_for(app).get("/logs-something", headers={"Host": APEX})
    lines = json_lines(capsys.readouterr().err)
    [warning] = [line for line in lines if line["logger"] == "app.example"]
    assert warning["request_id"] == response.headers["x-request-id"]
    assert warning["level"] == "WARNING"
    logging.getLogger("app.example").warning("outside")
    [outside] = json_lines(capsys.readouterr().err)
    assert outside["request_id"] == "-"


# --- Unhandled exceptions --------------------------------------------------------


@pytest.mark.parametrize("host", [TOWN, ADMIN])
def test_unhandled_exception_gives_500_page_with_request_id_and_logs_traceback(
    capsys: pytest.CaptureFixture[str], host: str
) -> None:
    response = client_for(make_app()).get("/broken", headers={"Host": host})
    request_id = response.headers["x-request-id"]

    assert response.status_code == 500
    assert "<h1>Something went wrong</h1>" in response.text
    assert f"Reference: {request_id}" in response.text
    assert "boom" not in response.text
    assert "Traceback" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert "content-security-policy" in response.headers

    lines = json_lines(capsys.readouterr().err)
    [error] = [line for line in lines if line["level"] == "ERROR"]  # logged once
    assert error["logger"] == "app.error"
    assert error["request_id"] == request_id
    assert error["message"] == "Unhandled exception in GET /broken"
    assert "Traceback" in str(error["exception"])
    assert "RuntimeError: boom: secret detail" in str(error["exception"])
    [access] = [line for line in lines if line["logger"] == "app.access"]
    assert access["status"] == 500
    assert access["request_id"] == request_id


def test_text_format_logs_the_traceback(capsys: pytest.CaptureFixture[str]) -> None:
    response = client_for(make_app("text")).get("/broken", headers={"Host": TOWN})
    err = capsys.readouterr().err
    assert f"ERROR   app.error [{response.headers['x-request-id']}]" in err
    assert "Traceback (most recent call last)" in err
    assert err.count("RuntimeError: boom") == 1


@pytest.mark.parametrize("formatter", [JsonFormatter(), text_formatter()])
def test_database_error_in_a_chain_replaces_even_a_cached_traceback(
    formatter: logging.Formatter,
) -> None:
    marker = "private-chain@example.org"
    driver = asyncpg.PostgresError.new(
        {"C": "23505", "M": marker, "D": marker, "n": "uq_app_user_email_lower"}
    )
    statement = IntegrityError("INSERT " + marker, (marker,), driver)
    wrapper = RuntimeError(f"Could not save {marker}")
    wrapper.__cause__ = statement
    wrapper.add_note(marker)
    group = ExceptionGroup("group", [ValueError(marker), wrapper])
    record = logging.LogRecord(
        "app.error", logging.ERROR, __file__, 1, "save failed", (), (ExceptionGroup, group, None)
    )
    record.request_id = "test-request"
    # A handler installed before ours can cache the full traceback on the record.
    assert marker in logging.Formatter().format(record)
    rendered = formatter.format(record)
    assert marker not in rendered
    assert "test-request" in rendered
    assert "23505" in rendered
    assert "uq_app_user_email_lower" in rendered
    assert marker in record.exc_text  # the original record is unchanged


@pytest.mark.parametrize("log_format", ["json", "text"])
def test_database_exceptions_in_log_messages(
    log_format: str, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging(get_settings().model_copy(update={"log_format": log_format}))
    logger = logging.getLogger("app.example")
    marker = "private-message@example.org"
    driver = asyncpg.PostgresError.new({"C": "23505", "M": marker, "n": marker})
    wrapper = RuntimeError(marker)
    wrapper.__context__ = driver
    driver.__context__ = wrapper
    logger.warning("retrying: %s", wrapper)
    logger.warning("error: %(reason)r", {"reason": IntegrityError(marker, (), ValueError(marker))})
    logger.warning(asyncpg.DataError(marker), extra={"error": driver})
    err = capsys.readouterr().err
    assert marker not in err
    assert "23505" in err
    assert "IntegrityError" in err
    assert "DataError" in err


def test_500_page_falls_back_to_text(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_page(*args: object) -> None:
        raise RuntimeError("template failed")

    monkeypatch.setattr("app.errors.error_page", broken_page)
    response = client_for(make_app()).get("/broken", headers={"Host": TOWN})
    assert response.status_code == 500
    assert response.text == f"Internal Server Error\nReference: {response.headers['x-request-id']}"
    assert "content-security-policy" in response.headers


def test_failure_after_the_response_started_is_logged(capsys: pytest.CaptureFixture[str]) -> None:
    client_for(make_app()).get("/half", headers={"Host": TOWN})
    lines = json_lines(capsys.readouterr().err)
    [error] = [line for line in lines if line["level"] == "ERROR"]
    assert "failed mid-response" in str(error["exception"])
    [access] = [line for line in lines if line["logger"] == "app.access"]
    assert access["status"] == 500


# --- Setup -----------------------------------------------------------------------


def test_configure_logging_replaces_only_its_own_handler() -> None:
    root = logging.getLogger()
    other = logging.NullHandler()
    root.addHandler(other)
    try:
        configure_logging(get_settings())
        configure_logging(get_settings())
        ours = [h for h in root.handlers if getattr(h, HANDLER_MARK, False)]
        assert len(ours) == 1
        assert other in root.handlers
    finally:
        root.removeHandler(other)


def test_http_client_request_lines_are_off() -> None:
    configure_logging(get_settings())
    for name in ("httpx", "httpcore"):
        assert not logging.getLogger(name).isEnabledFor(logging.INFO)


def test_uvicorn_access_log_is_off() -> None:
    logging.getLogger("uvicorn.access").addHandler(logging.NullHandler())
    configure_logging(get_settings())
    access = logging.getLogger("uvicorn.access")
    assert access.disabled
    assert not access.handlers
    assert not access.propagate
    assert logging.getLogger("uvicorn.error").propagate


@pytest.mark.parametrize(
    ("env", "json_lines_expected"),
    [
        ({"BASE_DOMAIN": "localhost"}, False),
        ({"BASE_DOMAIN": "theold.town"}, True),
        ({"BASE_DOMAIN": "localhost", "LOG_FORMAT": "JSON"}, True),
        ({"BASE_DOMAIN": "theold.town", "LOG_FORMAT": "text"}, False),
    ],
)
def test_log_format_setting(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], json_lines_expected: bool
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert Settings().log_json is json_lines_expected  # type: ignore[call-arg]


def test_log_level_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "warning")
    settings = Settings()  # type: ignore[call-arg]
    assert settings.log_level == "WARNING"
    configure_logging(settings)
    assert logging.getLogger().level == logging.WARNING
