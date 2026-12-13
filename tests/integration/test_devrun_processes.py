"""The development runner starts processes and, when stopped, leaves none behind.

Each test process appends to a heartbeat file several times a second, and can start a
child of its own (as uvicorn's reloader does). A process has stopped when its file
stops growing.
"""

import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DEV_START = REPO_ROOT / "scripts" / "dev-start.py"

BEAT = textwrap.dedent(
    """
    import signal, subprocess, sys, time
    path, *flags = sys.argv[1:]
    if "ignore" in flags:
        for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), signal.SIG_IGN)
    if "spawn" in flags:
        subprocess.Popen([sys.executable, __file__, path + ".child"])
    print("beating", path, flush=True)
    while True:
        with open(path, "a") as f:
            f.write(".")
        time.sleep(0.05)
    """
)


def write_procfile(folder: Path, body: str) -> Path:
    (folder / "beat.py").write_text(BEAT, encoding="utf-8")
    procfile = folder / "Procfile.test"
    procfile.write_text(textwrap.dedent(body), encoding="utf-8")
    (folder / "empty.env").write_text("", encoding="utf-8")
    return procfile


def start_runner(folder: Path, procfile: Path, *extra: str) -> subprocess.Popen[str]:
    options: dict[str, object] = {}
    if sys.platform == "win32":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    return subprocess.Popen(  # noqa: S603
        [
            sys.executable,
            str(DEV_START),
            "-f",
            str(procfile),
            "-e",
            str(folder / "empty.env"),
            "-d",
            str(folder),
            *extra,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        **options,  # type: ignore[call-overload]
    )


def wait_for_files(*paths: Path, timeout: float = 15) -> None:
    deadline = time.monotonic() + timeout
    while not all(p.exists() and p.stat().st_size > 0 for p in paths):
        if time.monotonic() > deadline:
            pytest.fail(f"processes did not start: {[str(p) for p in paths]}")
        time.sleep(0.1)


def assert_stopped(*paths: Path) -> None:
    time.sleep(0.5)
    before = [p.stat().st_size for p in paths]
    time.sleep(0.6)
    after = [p.stat().st_size for p in paths]
    assert before == after, "a process is still running after the runner exited"


def interrupt(runner: subprocess.Popen[str]) -> None:
    """Press Ctrl+C (Ctrl+Break on Windows, where Ctrl+C cannot be sent to one process)."""
    if sys.platform == "win32":
        runner.send_signal(signal.CTRL_BREAK_EVENT)
    else:
        os.kill(runner.pid, signal.SIGINT)


def finish(runner: subprocess.Popen[str], timeout: float = 30) -> tuple[int, str]:
    try:
        output, _ = runner.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        runner.kill()
        output, _ = runner.communicate()
        pytest.fail(f"runner did not exit:\n{output}")
    return runner.returncode, output


def test_interrupt_stops_processes_and_their_children(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    procfile = write_procfile(
        tmp_path, f"one: python beat.py {a.as_posix()} spawn\ntwo: python beat.py {b.as_posix()}\n"
    )
    runner = start_runner(tmp_path, procfile)
    wait_for_files(a, Path(f"{a}.child"), b)
    interrupt(runner)
    code, output = finish(runner)
    assert code == 0, output
    assert "beating" in output
    assert_stopped(a, Path(f"{a}.child"), b)


def test_one_process_exiting_stops_the_others(tmp_path: Path) -> None:
    a = tmp_path / "a"
    procfile = write_procfile(
        tmp_path,
        f"""\
        one: python beat.py {a.as_posix()} spawn
        quits: python -c "import time; time.sleep(2); raise SystemExit(3)"
        """,
    )
    runner = start_runner(tmp_path, procfile)
    code, output = finish(runner)
    assert code == 3, output
    assert "quits exited (code 3)" in output
    assert_stopped(a, Path(f"{a}.child"))


def test_process_ignoring_the_signal_is_killed(tmp_path: Path) -> None:
    a = tmp_path / "a"
    procfile = write_procfile(tmp_path, f"stubborn: python beat.py {a.as_posix()} ignore spawn\n")
    runner = start_runner(tmp_path, procfile, "--stop-timeout", "1")
    wait_for_files(a, Path(f"{a}.child"))
    interrupt(runner)
    code, output = finish(runner)
    assert code == 0, output
    assert "did not stop" in output
    assert_stopped(a, Path(f"{a}.child"))


def test_failed_release_starts_nothing(tmp_path: Path) -> None:
    a = tmp_path / "a"
    procfile = write_procfile(
        tmp_path,
        f"""\
        release: python -c "raise SystemExit(2)"
        one: python beat.py {a.as_posix()}
        """,
    )
    code, output = finish(start_runner(tmp_path, procfile))
    assert code == 2, output
    assert "not starting the rest" in output
    assert not a.exists()


def test_release_runs_before_the_others(tmp_path: Path) -> None:
    marker, a = tmp_path / "released", tmp_path / "a"
    procfile = write_procfile(
        tmp_path,
        f"""\
        release: python -c "import pathlib; pathlib.Path('{marker.as_posix()}').touch()"
        one: python beat.py {a.as_posix()}
        """,
    )
    runner = start_runner(tmp_path, procfile)
    wait_for_files(a)
    assert marker.exists()
    interrupt(runner)
    code, output = finish(runner)
    assert code == 0, output
    assert_stopped(a)
