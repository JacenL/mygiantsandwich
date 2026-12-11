"""Entry point of the packaged Sandwicher.app (PyInstaller).

    Sandwicher                  the app (window, overlay, hotkeys)
    Sandwicher --bot ...        the bot itself (started by the app as a child process)
    Sandwicher --selftest       check the bundle: imports, templates, OCR (prints OK)
"""
import sys


def selftest() -> int:
    import importlib

    import cv2
    import numpy as np

    for mod in ("sandwich_bot.bot", "sandwich_bot.game", "sandwich_bot.app.main"):
        importlib.import_module(mod)            # the imports are part of the test
    from sandwich_bot import vision
    from sandwich_bot.ocr import ocr
    img = np.full((160, 900, 3), 255, np.uint8)
    cv2.putText(img, "Pull Lever", (30, 110), cv2.FONT_HERSHEY_SIMPLEX, 3, (0, 0, 0), 6)
    words = " ".join(b.text for b in ocr(img))
    from sandwich_bot import sysmon
    mb, free = sysmon.footprint_mb(), sysmon.free_memory_percent()
    ok = "lever" in words.lower() and vision._E_KEY is not None and bool(mb) and free is not None
    print(f"selftest: ocr={words!r} templates={'ok' if vision._E_KEY is not None else 'missing'} "
          f"memory={mb and round(mb)} MB mac_free={free}% -> {'OK' if ok else 'FAIL'}")
    return 0 if ok else 1


def main():
    argv = sys.argv[1:]
    if argv[:1] == ["--bot"]:
        from sandwich_bot.bot import main as bot_main
        bot_main(argv[1:])
    elif argv[:1] == ["--selftest"]:
        sys.exit(selftest())
    else:
        from sandwich_bot.app.main import run
        run(argv)


if __name__ == "__main__":
    main()
