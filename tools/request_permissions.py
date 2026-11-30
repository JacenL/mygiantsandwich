"""Ask macOS for the three permissions the bot needs, for whichever app runs this
(Terminal when started via request_permissions.command).

Each missing permission triggers macOS's own prompt (which adds the app to the
list in System Settings) and opens the matching settings page so you can
switch it on.
"""
import subprocess
import time

import Quartz

PANES = {
    "Accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "Screen Recording": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    "Input Monitoring": "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent",
}


def status():
    return {
        "Accessibility": bool(Quartz.CGPreflightPostEventAccess()),
        "Screen Recording": bool(Quartz.CGPreflightScreenCaptureAccess()),
        "Input Monitoring": bool(Quartz.CGPreflightListenEventAccess()),
    }


def main():
    import json
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "--status-file":
        with open(sys.argv[2], "w") as f:
            json.dump({**status(), "checked_at": time.time()}, f)
        print("permission status written; you can close this window.")
        return
    st = status()
    print("Current permissions for this app:")
    for k, v in st.items():
        print(f"  {k:17s} {'ON' if v else 'off'}")
    if all(st.values()):
        print("\nAll three are on. Nothing to do.")
        return
    requests = {
        "Accessibility": Quartz.CGRequestPostEventAccess,
        "Screen Recording": Quartz.CGRequestScreenCaptureAccess,
        "Input Monitoring": Quartz.CGRequestListenEventAccess,
    }
    for name, ok in st.items():
        if ok:
            continue
        print(f"\n-> Requesting {name}: a macOS prompt may appear; then switch the app ON in the settings page.")
        requests[name]()
        time.sleep(1.0)
        subprocess.run(["open", PANES[name]])
        input("   Press Return here once it is switched on (or to skip)... ")
    print("\nDone. Quit this app completely (Cmd+Q) and reopen it so the permissions take effect.")


if __name__ == "__main__":
    main()
