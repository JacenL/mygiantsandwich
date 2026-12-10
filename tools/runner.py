"""One Terminal window that runs the bot and live checks on request.

Started once (``debug/runner.command``) and left open, perhaps minimised. It
inherits Terminal's macOS permissions (Accessibility, Screen Recording, Input
Monitoring), so later runs need no new windows: a one-line job file dropped in
``debug/jobs/`` starts them instead. Jobs (nothing else runs):

    bot [--flags]                 the bot (flags as for run.sh)
    check <name>                  python -m sandwich_bot.calibrate <name>
    probe <script> [args]         tools/<script>.py
    stop                          interrupt the running job (like Control-C)

Output goes to ``debug/out_<bot|name|probe>.txt``; ``debug/done_<...>`` is
touched when the job ends. Lines typed here (r / p / q + Return) go to the
running job.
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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEBUG = os.path.join(ROOT, "debug")
JOBS = os.path.join(DEBUG, "jobs")
PIDFILE = os.path.join(DEBUG, "runner.pid")
PY = os.path.join(ROOT, ".venv", "bin", "python")
WORD = re.compile(r"^[A-Za-z0-9_.:=+-]{1,40}$")

current: subprocess.Popen | None = None


def parse(line: str) -> tuple[str, list[str], str] | str:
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
    if kind == "probe" and args and os.path.isfile(os.path.join(ROOT, "tools", args[0] + ".py")) \
            and args[0] != "runner":
        return f"probe {args[0]}", [PY, "-u", os.path.join("tools", args[0] + ".py"), *args[1:]], "probe"
    return f"unknown job {line.strip()!r}"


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


def run(name: str, argv: list[str], out: str):
    global current
    out_path, done_path = os.path.join(DEBUG, f"out_{out}.txt"), os.path.join(DEBUG, f"done_{out}")
    for p in (out_path, done_path):
        if os.path.exists(p):
            os.remove(p)
    print(f"\n=== {time.strftime('%H:%M:%S')} starting {name}", flush=True)
    with open(out_path, "w") as f:
        current = subprocess.Popen(argv, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, bufsize=1,
                                   preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
        for line in current.stdout:
            sys.stdout.write(line)
            f.write(line)
            f.flush()
        code = current.wait()
    current = None
    open(done_path, "w").close()
    print(f"=== {time.strftime('%H:%M:%S')} {name} finished (exit {code}); waiting for the next job", flush=True)


def typed():
    """Forward what the user types here to the running job (r / p / q)."""
    for line in sys.stdin:
        job = current
        if job is not None and job.stdin and job.poll() is None:
            try:
                job.stdin.write(line)
                job.stdin.flush()
            except OSError:
                pass
        else:
            print("(nothing running)", flush=True)


def stop_current():
    job = current
    if job is not None and job.poll() is None:
        print("=== stop requested", flush=True)
        job.send_signal(signal.SIGINT)        # the bot lets go of every key and exits

        def force():
            if job.poll() is None:
                print("=== job did not stop in 10 s; terminating it", flush=True)
                job.terminate()
        t = threading.Timer(10, force)
        t.daemon = True
        t.start()


def already_running() -> bool:
    try:
        with open(PIDFILE) as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)
        r = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True)
        return "runner.py" in r.stdout
    except (OSError, ValueError):
        return False


def main():
    os.makedirs(JOBS, exist_ok=True)
    if already_running():
        print("A runner is already open; this window can be closed.")
        return
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))
    print("Sandwich bot runner: leave this window open (you can minimise it).\n"
          "Runs the bot and checks when asked; typing r / p / q + Return here\n"
          "resumes, pauses or quits the bot. Control-C closes the runner.", flush=True)
    threading.Thread(target=typed, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    worker: threading.Thread | None = None
    try:
        while True:
            busy = worker is not None and worker.is_alive()
            line = next_job(busy)
            if line:
                if line == "stop":
                    stop_current()
                else:
                    job = parse(line)
                    if isinstance(job, str):
                        print("=== " + job, flush=True)
                    else:
                        worker = threading.Thread(target=run, args=job, daemon=True)
                        worker.start()
            time.sleep(0.5)
    except KeyboardInterrupt:
        stop_current()
    finally:
        try:
            os.remove(PIDFILE)
        except OSError:
            pass


if __name__ == "__main__":
    main()
