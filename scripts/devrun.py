"""A small Procfile runner for development, used by `dev-start.py`.

It replaces honcho, which on Windows stops only the shell around each process and
leaves uvicorn (and its reload worker) running and holding the port.

Procfile format, one process per line: `name: command`. Blank lines and lines
starting with `#` are ignored. In a command:

- `python` as the first word means the Python running this script (the `.venv` one),
  and other programs are looked for next to it first (`celery` is the `.venv` one);
- `${NAME:-default}` and `$NAME` are read from the environment, then from `.env`;
- arguments are split like a POSIX shell would, but no shell runs the command, so
  use forward slashes in paths and no pipes or redirections.

A process named `release` runs first, to completion (for example database
migrations); the others start only if it succeeds. Output is prefixed with each
process name. Ctrl+C stops everything: each process gets Ctrl+Break on Windows or
SIGINT elsewhere, and whatever is still running after a few seconds is killed,
child processes included. If one process exits by itself, the others are stopped
too.
"""

from __future__ import annotations

import contextlib
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import FrameType
from typing import IO

from dotenv import dotenv_values

RELEASE = "release"
STOP_TIMEOUT = 10.0
POLL_INTERVAL = 0.2

_ENTRY = re.compile(r"^([A-Za-z0-9_-]+):\s*(.+)$")
_VARIABLE = re.compile(r"\$\{(\w+)(?::-([^}]*))?\}|\$(\w+)")


class ProcfileError(Exception):
    """The Procfile cannot be read; the message says where."""


@dataclass(frozen=True)
class Entry:
    name: str
    command: str


def parse_procfile(text: str) -> list[Entry]:
    entries: list[Entry] = []
    seen: set[str] = set()
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _ENTRY.match(line)
        if match is None:
            raise ProcfileError(f"line {number}: expected 'name: command', got {line!r}")
        name, command = match.groups()
        if name in seen:
            raise ProcfileError(f"line {number}: {name!r} is defined twice")
        seen.add(name)
        entries.append(Entry(name, command.strip()))
    return entries


def expand(command: str, env: Mapping[str, str | None]) -> str:
    """Replace `${NAME:-default}` and `$NAME`; an unset name without a default is an error."""

    def replace(match: re.Match[str]) -> str:
        name = match.group(1) or match.group(3)
        value = env.get(name)
        if value:
            return value
        if match.group(2) is not None:
            return match.group(2)
        raise ProcfileError(f"{name} is not set and has no default in {command!r}")

    return _VARIABLE.sub(replace, command)


def to_argv(command: str, env: Mapping[str, str | None]) -> list[str]:
    argv = shlex.split(expand(command, env))
    if not argv:
        raise ProcfileError(f"empty command: {command!r}")
    if argv[0] == "python":
        argv[0] = sys.executable
    else:
        argv[0] = shutil.which(argv[0], path=str(Path(sys.executable).parent)) or argv[0]
    return argv


def load_env(env_file: Path) -> dict[str, str | None]:
    """Variables for expansion: `.env` values, overridden by the real environment."""
    values: dict[str, str | None] = dict(dotenv_values(env_file)) if env_file.exists() else {}
    values.update(os.environ)
    return values


# --- Windows: a Job Object holds every process we start ----------------------
#
# Killing a job kills every process in it, including the children a process
# starts later (uvicorn's reload worker). The job is also closed by Windows if
# this runner dies, so nothing is left behind even when the terminal is closed.

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _BasicLimits(ctypes.Structure):
        _fields_ = (
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        )

    class _IoCounters(ctypes.Structure):
        _fields_ = tuple((name, ctypes.c_uint64) for name in ("r", "w", "o", "rb", "wb", "ob"))

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = (
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        )

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    _PROCESS_TERMINATE = 0x0001
    _PROCESS_SET_QUOTA = 0x0100

    class _Job:
        def __init__(self) -> None:
            self._handle = _kernel32.CreateJobObjectW(None, None)
            if not self._handle:
                raise ctypes.WinError(ctypes.get_last_error())
            limits = _ExtendedLimits()
            limits.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not _kernel32.SetInformationJobObject(
                wintypes.HANDLE(self._handle),
                _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(limits),
                ctypes.sizeof(limits),
            ):
                raise ctypes.WinError(ctypes.get_last_error())

        def add(self, pid: int) -> None:
            process = _kernel32.OpenProcess(_PROCESS_TERMINATE | _PROCESS_SET_QUOTA, False, pid)
            if not process:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if not _kernel32.AssignProcessToJobObject(
                    wintypes.HANDLE(self._handle), wintypes.HANDLE(process)
                ):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                _kernel32.CloseHandle(wintypes.HANDLE(process))

        def kill_all(self) -> None:
            _kernel32.TerminateJobObject(wintypes.HANDLE(self._handle), 1)


# --- Running -------------------------------------------------------------------


@dataclass
class _Running:
    name: str
    process: subprocess.Popen[str]
    reader: threading.Thread = field(init=False)


class Runner:
    def __init__(
        self,
        entries: list[Entry],
        env: Mapping[str, str | None],
        cwd: Path,
        stop_timeout: float = STOP_TIMEOUT,
    ) -> None:
        self._entries = entries
        self._env = env
        self._cwd = cwd
        self._stop_timeout = stop_timeout
        self._width = max(len("system"), *(len(e.name) for e in entries))
        self._print_lock = threading.Lock()
        self._running: list[_Running] = []
        if sys.platform == "win32":
            self._job = _Job()

    def run(self) -> int:
        """Run until Ctrl+C or until a process exits. Returns an exit code."""
        stopping = False

        def interrupt(signum: int, frame: FrameType | None) -> None:
            raise KeyboardInterrupt

        if sys.platform == "win32":
            signal.signal(signal.SIGBREAK, interrupt)
        else:
            signal.signal(signal.SIGTERM, interrupt)

        try:
            release = [e for e in self._entries if e.name == RELEASE]
            if release:
                release_code = self._run_release(release[0])
                if release_code != 0:
                    self._say(f"{RELEASE} failed (exit code {release_code}); not starting the rest")
                    return release_code
            for entry in self._entries:
                if entry.name != RELEASE:
                    self._start(entry)
            while True:
                for item in self._running:
                    code = item.process.poll()
                    if code is not None:
                        self._say(f"{item.name} exited (code {code}); stopping the others")
                        stopping = True
                        self.stop()
                        return code or 1
                time.sleep(POLL_INTERVAL)
        except KeyboardInterrupt:
            if not stopping:
                self._say("stopping (press Ctrl+C again to kill now)")
                try:
                    self.stop()
                except KeyboardInterrupt:
                    self.kill()
            return 0
        finally:
            self.kill()

    def _run_release(self, entry: Entry) -> int:
        item = self._start(entry)
        code = item.process.wait()
        item.reader.join()
        self._running.remove(item)
        return code

    def _start(self, entry: Entry) -> _Running:
        argv = to_argv(entry.command, self._env)
        child_env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        options: dict[str, object] = {}
        if sys.platform == "win32":
            options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            options["start_new_session"] = True
        process = subprocess.Popen(  # noqa: S603 (commands come from the developer's Procfile)
            argv,
            cwd=self._cwd,
            env=child_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            **options,  # type: ignore[call-overload]
        )
        if sys.platform == "win32":
            self._job.add(process.pid)
        item = _Running(entry.name, process)
        item.reader = threading.Thread(
            target=self._copy_output, args=(entry.name, process.stdout), daemon=True
        )
        item.reader.start()
        self._running.append(item)
        self._say(f"{entry.name} started (pid {process.pid})")
        return item

    def stop(self) -> None:
        """Ask every process to stop, wait a little, then kill what is left."""
        for item in self._running:
            if item.process.poll() is None:
                self._signal(item.process)
        deadline = time.monotonic() + self._stop_timeout
        for item in self._running:
            remaining = max(0.0, deadline - time.monotonic())
            try:
                item.process.wait(remaining)
            except subprocess.TimeoutExpired:
                self._say(f"{item.name} did not stop in {self._stop_timeout:g}s; killing it")
        self.kill()

    def kill(self) -> None:
        """Kill every process we started and everything they started."""
        if sys.platform == "win32":
            self._job.kill_all()
        else:
            for item in self._running:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(item.process.pid, signal.SIGKILL)
        for item in self._running:
            item.process.wait()
            item.reader.join(timeout=2)

    def _signal(self, process: subprocess.Popen[str]) -> None:
        try:
            if sys.platform == "win32":
                process.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                os.killpg(process.pid, signal.SIGINT)
        except (OSError, ProcessLookupError):
            pass

    def _copy_output(self, name: str, stream: IO[str] | None) -> None:
        if stream is None:
            return
        for line in stream:
            self._print(name, line.rstrip("\r\n"))

    def _say(self, message: str) -> None:
        self._print("system", message)

    def _print(self, name: str, line: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        with self._print_lock:
            print(f"{stamp} {name:<{self._width}} | {line}", flush=True)


def main(argv: list[str] | None = None) -> int:
    import argparse

    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Start the development processes.")
    parser.add_argument(
        "-f", "--procfile", type=Path, default=repo_root / "Procfile.dev", help="Procfile to run"
    )
    parser.add_argument(
        "-e", "--env-file", type=Path, default=repo_root / ".env", help="file of variables"
    )
    parser.add_argument("-d", "--directory", type=Path, default=repo_root, help="working folder")
    parser.add_argument(
        "--stop-timeout",
        type=float,
        default=STOP_TIMEOUT,
        help="seconds to wait after Ctrl+C before killing (default: %(default)s)",
    )
    args = parser.parse_args(argv)
    try:
        entries = parse_procfile(args.procfile.read_text(encoding="utf-8"))
        if not entries:
            raise ProcfileError(f"{args.procfile} lists no processes")
        runner = Runner(entries, load_env(args.env_file), args.directory, args.stop_timeout)
        return runner.run()
    except (OSError, ProcfileError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
