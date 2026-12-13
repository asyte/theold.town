import sys
from pathlib import Path

import pytest

from devrun import Entry, ProcfileError, expand, parse_procfile, to_argv


def test_parse_procfile_skips_comments_and_blank_lines() -> None:
    text = "# comment\n\nweb: python -m uvicorn app\n  worker:  celery -A app.jobs worker  \n"
    assert parse_procfile(text) == [
        Entry("web", "python -m uvicorn app"),
        Entry("worker", "celery -A app.jobs worker"),
    ]


def test_parse_procfile_rejects_bad_line() -> None:
    with pytest.raises(ProcfileError, match="line 2"):
        parse_procfile("web: run\nthis is not an entry\n")


def test_parse_procfile_rejects_duplicate_name() -> None:
    with pytest.raises(ProcfileError, match="defined twice"):
        parse_procfile("web: a\nweb: b\n")


def test_expand_uses_value_then_default() -> None:
    assert expand("--port ${DEV_PORT:-80}", {}) == "--port 80"
    assert expand("--port ${DEV_PORT:-80}", {"DEV_PORT": "8000"}) == "--port 8000"
    assert expand("--port $DEV_PORT", {"DEV_PORT": "8000"}) == "--port 8000"


def test_expand_treats_empty_as_unset() -> None:
    assert expand("${DEV_PORT:-80}", {"DEV_PORT": ""}) == "80"


def test_expand_requires_value_without_default() -> None:
    with pytest.raises(ProcfileError, match="DEV_PORT"):
        expand("--port $DEV_PORT", {})


def test_to_argv_uses_this_python_and_splits_quotes() -> None:
    argv = to_argv('python -c "print(1)" --name "a b"', {})
    assert argv == [sys.executable, "-c", "print(1)", "--name", "a b"]


def test_to_argv_prefers_programs_next_to_this_python() -> None:
    ruff = to_argv("ruff check", {})[0]
    assert Path(ruff).parent == Path(sys.executable).parent


def test_to_argv_leaves_unknown_programs_to_the_path() -> None:
    argv = to_argv("not-a-real-program -A app", {})
    assert argv == ["not-a-real-program", "-A", "app"]
