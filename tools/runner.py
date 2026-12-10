"""Plain job runner (no window of its own): runs job files from debug/jobs/.

For developers: the Sandwicher app is the normal way to run the bot; this
runs live checks and probes. Its Terminal window minimises itself. Lines typed in it
(r / p / q + Return) go to the running job. See sandwich_bot/jobs.py.
"""
from __future__ import annotations

import os
import signal
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import jobs  # noqa: E402

parse = jobs.parse          # kept for tests / callers


def main():
    if jobs.already_running():
        print("A runner or the control panel is already open; this window can be closed.")
        return
    jobs.claim()
    win = jobs.own_window_id()
    jobs.minimise_window(win)
    print("Sandwich bot runner: leave this window open (it hides in the Dock).\n"
          "Typing r / p / q + Return here resumes, pauses or quits the bot.", flush=True)
    runner = jobs.JobRunner(on_line=lambda name, line: print(line, flush=True),
                            on_exit=lambda name, code: jobs.log_line(f"=== {name} finished (exit {code})"))

    def typed():
        for line in sys.stdin:
            if runner.busy:
                runner.send(line)
            else:
                print("(nothing running)", flush=True)
    threading.Thread(target=typed, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        while True:
            line = jobs.next_job(runner.busy)
            if line == "stop":
                jobs.log_line("=== stop requested")
                runner.stop()
            elif line:
                job = jobs.parse(line)
                if isinstance(job, str):
                    jobs.log_line("=== " + job)
                else:
                    jobs.log_line(f"=== starting {job[0]}")
                    runner.start(job)
            time.sleep(0.5)
    except KeyboardInterrupt:
        runner.stop()
    finally:
        jobs.release()
        jobs.close_window_after_exit(win)


if __name__ == "__main__":
    main()
