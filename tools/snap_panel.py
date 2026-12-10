"""Save an image of the control panel window only (nothing else on screen)."""
import os
import sys

import Quartz

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
pid = int(open(os.path.join(ROOT, "debug", "runner.pid")).read().strip())
wins = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID)
mine = [w for w in wins if w.get("kCGWindowOwnerPID") == pid and w.get("kCGWindowLayer") == 0
        and w.get("kCGWindowBounds", {}).get("Height", 0) > 100]
if not mine:
    sys.exit("panel window not found")
wid = mine[0]["kCGWindowNumber"]
img = Quartz.CGWindowListCreateImage(Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, wid,
                                     Quartz.kCGWindowImageBoundsIgnoreFraming)
url = Quartz.CFURLCreateWithFileSystemPath(None, os.path.join(ROOT, "debug", "panel.png"),
                                           Quartz.kCFURLPOSIXPathStyle, False)
dest = Quartz.CGImageDestinationCreateWithURL(url, "public.png", 1, None)
Quartz.CGImageDestinationAddImage(dest, img, None)
Quartz.CGImageDestinationFinalize(dest)
print("saved", Quartz.CGImageGetWidth(img), "x", Quartz.CGImageGetHeight(img), mine[0].get("kCGWindowName"))
