"""Run the bot and live checks as child processes, one at a time.

Used by the control panel (``python -m sandwich_bot.panel``) and by
``tools/runner.py``. Both run inside one Terminal window, so the children get
Terminal's macOS permissions (Accessibility, Screen Recording, Input
Monitoring) without opening new windows. A one-line job file dropped in
``debug/jobs/`` also starts work; only these run:

    bot [--flags]                 the bot (flags as for run.sh)
    check <name>                  python -m sandwich_bot.calibrate <name>
    probe <script> [args]         tools/<script>.py
    stop                          interrupt the running job (like Control-C)

Output goes to ``debug/out_<bot|name|probe>.txt``; ``debug/done_<...>`` is
touched when the job ends.
"""
from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time

from .config import ROOT

DEBUG = os.path.join(ROOT, "debug")
JOBS = os.path.join(DEBUG, "jobs")
PIDFILE = os.path.join(DEBUG, "runner.pid")
PY = os.path.join(ROOT, ".venv", "bin", "python")
WORD = re.compile(r"^[A-Za-z0-9_.:=+-]{1,40}$")
Job = tuple[str, list[str], str]          # (display name, argv, output name)


def parse(line: str) -> Job | str:
    """A job line -> (name, argv, out-name), or an error message."""
    try:
        parts = shlex.split(line)
    except ValueError as e:
        return f"unreadable job: {e}"
    if not parts:
        return "empty job"
    kind, args = parts[0], parts[1:]
    if not all(WORD.match(a) for a in args):
        return f"refused arguments {args!r} (plain words only)"
    if kind == "bot":
        return "bot", [PY, "-u", "-m", "sandwich_bot.bot", *args], "bot"
    if kind == "check" and len(args) == 1:
        return f"check {args[0]}", [PY, "-u", "-m", "sandwich_bot.calibrate", args[0]], args[0]
    if kind == "probe" and args and args[0] != "runner" \
            and os.path.isfile(os.path.join(ROOT, "tools", args[0] + ".py")):
        return f"probe {args[0]}", [PY, "-u", os.path.join("tools", args[0] + ".py"), *args[1:]], "probe"
    return f"unknown job {line.strip()!r}"


def bot_job() -> Job:
    """The bot with the usual flags (debug/run_bot_args.txt, else --no-rescue)."""
    try:
        with open(os.path.join(DEBUG, "run_bot_args.txt")) as f:
            args = f.read().strip()
    except OSError:
        args = "--no-rescue"
    job = parse(f"bot {args}")
    return job if not isinstance(job, str) else parse("bot --no-rescue")


def next_job(busy: bool) -> str | None:
    """The oldest job file's line (the file is consumed). While a job runs only a
    'stop' is taken; other jobs wait their turn."""
    try:
        names = sorted(n for n in os.listdir(JOBS) if n.endswith(".job"))
    except OSError:
        return None
    for n in names:
        p = os.path.join(JOBS, n)
        try:
            with open(p) as f:
                line = f.read().strip()
            if busy and line != "stop":
                continue
            os.remove(p)
            return line
        except OSError:
            continue
    return None


class JobRunner:
    """One child process at a time; its output is teed to debug/out_<name>.txt."""

    def __init__(self, on_line=None, on_exit=None):
        self.on_line = on_line            # (job name, line) from the worker thread
        self.on_exit = on_exit            # (job name, exit code)
        self.proc: subprocess.Popen | None = None
        self.name: str | None = None

    @property
    def busy(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, job: Job) -> bool:
        if self.busy:
            return False
        name, argv, out = job
        out_path, done_path = os.path.join(DEBUG, f"out_{out}.txt"), os.path.join(DEBUG, f"done_{out}")
        for p in (out_path, done_path):
            if os.path.exists(p):
                os.remove(p)
        self.name = name
        self.proc = subprocess.Popen(
            argv, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
        threading.Thread(target=self._pump, args=(self.proc, name, out_path, done_path), daemon=True).start()
        return True

    def _pump(self, proc, name, out_path, done_path):
        with open(out_path, "w") as f:
            for line in proc.stdout:
                f.write(line)
                f.flush()
                if self.on_line:
                    self.on_line(name, line.rstrip("\n"))
            code = proc.wait()
        open(done_path, "w").close()
        if self.on_exit:
            self.on_exit(name, code)

    def send(self, text: str):
        """A line for the job's stdin (the bot reads r / p / q)."""
        proc = self.proc
        if proc is not None and proc.poll() is None and proc.stdin:
            try:
                proc.stdin.write(text.rstrip("\n") + "\n")
                proc.stdin.flush()
            except OSError:
                pass

    def stop(self):
        """Like Control-C (the bot lets go of every key and exits); forced after 10 s."""
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        proc.send_signal(signal.SIGINT)

        def force():
            if proc.poll() is None:
                proc.terminate()
        t = threading.Timer(10, force)
        t.daemon = True
        t.start()


def already_running() -> bool:
    """Is a runner or panel already open (it handles the job files)?"""
    try:
        with open(PIDFILE) as f:
            pid = int(f.read().strip())
        if pid == os.getpid():
            return False
        os.kill(pid, 0)
        r = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True)
        return "runner.py" in r.stdout or "sandwich_bot.panel" in r.stdout
    except (OSError, ValueError):
        return False


def claim():
    os.makedirs(JOBS, exist_ok=True)
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))


def release():
    try:
        with open(PIDFILE) as f:
            if int(f.read().strip()) != os.getpid():
                return
        os.remove(PIDFILE)
    except (OSError, ValueError):
        pass


# text that only appears in Terminal windows this project opened: its launchers'
# command lines and its own messages
# (Terminal echoes the launch command with escaped spaces: 'my\ giant\ sandwich/...')
MARKERS = ("Sandwich Bot.command", "Sandwich\\ Bot.command", "my\\ giant\\ sandwich/debug/",
           "runner.command", "run_bot.command", "run_check.command", "run_probe.command",
           "Sandwich bot runner", "Sandwich Bot control panel")


def _own_tty() -> str | None:
    for fd in (0, 1, 2):
        try:
            tty = os.ttyname(fd)
        except OSError:
            continue
        if re.fullmatch(r"/dev/ttys\d+", tty):
            return tty
    return None


def _osascript(script: str, timeout: float = 10) -> str:
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def own_window_id() -> int | None:
    """The id of the Terminal window this process runs in (asked while it runs:
    a finished tab no longer reports its tty)."""
    tty = _own_tty()
    if not tty:
        return None
    out = _osascript('tell application "Terminal"\n'
                     '  repeat with w in windows\n'
                     '    repeat with t in tabs of w\n'
                     f'      try\n        if tty of t is "{tty}" then return id of w\n      end try\n'
                     '    end repeat\n'
                     '  end repeat\n'
                     'end tell')
    return int(out) if out.isdigit() else None


def minimise_window(win_id: int | None):
    """Tuck the Terminal window into the Dock (it must stay open)."""
    if win_id:
        subprocess.Popen(["osascript", "-e", f'tell application "Terminal" to set miniaturized of '
                          f'(every window whose id is {int(win_id)}) to true'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def close_window_after_exit(win_id: int | None):
    """Close the Terminal window a moment after this process exits (best effort)."""
    if win_id:
        script = f'tell application "Terminal" to close (every window whose id is {int(win_id)})'
        subprocess.Popen(["/bin/sh", "-c", f"sleep 1.5; osascript -e {shlex.quote(script)}"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)


def close_stale_windows() -> int:
    """Close finished Terminal windows this project left behind: nothing running
    in any tab, and one of its launchers or messages in the text. Other windows
    are never touched. Returns how many were closed."""
    cond = " or ".join(f"c contains {json_str(m)}" for m in MARKERS)
    out = _osascript('tell application "Terminal"\n'
                     '  set n to 0\n'
                     '  set ids to id of every window\n'
                     '  repeat with k from 1 to count of ids\n'
                     '    set w to window id (item k of ids)\n'
                     '    set stale to true\n'
                     '    set marked to false\n'
                     '    repeat with j from 1 to count of tabs of w\n'
                     '      if busy of tab j of w then set stale to false\n'
                     f'      set c to history of tab j of w\n      if {cond} then set marked to true\n'
                     '    end repeat\n'
                     '    if stale and marked then\n'
                     '      close w\n'
                     '      set n to n + 1\n'
                     '    end if\n'
                     '  end repeat\n'
                     '  return n\n'
                     'end tell', timeout=20)
    return int(out) if out.isdigit() else 0


def json_str(s: str) -> str:
    """An AppleScript string literal."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def log_line(text: str):
    sys.stdout.write(f"{time.strftime('%H:%M:%S')} {text}\n")
    sys.stdout.flush()
