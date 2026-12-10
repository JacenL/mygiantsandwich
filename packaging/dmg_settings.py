# dmgbuild settings for the Sandwicher installer -- used by packaging/build.sh
import os

defines = globals().get("defines", {})     # given by dmgbuild (-D key=value)
app = defines["app"]
HERE = defines["here"]
format = "ULFO"                            # lzfse: small, macOS 10.11+
filesystem = "APFS"
files = [app]
symlinks = {"Applications": "/Applications"}
icon = defines["icon"]                     # the volume icon
background = os.path.join(HERE, "dmg_background.png")
window_rect = ((240, 160), (600, 400))
icon_size = 112
text_size = 13
icon_locations = {os.path.basename(app): (150, 190), "Applications": (450, 190)}
show_status_bar = False
show_tab_view = False
show_toolbar = False
show_pathbar = False
show_sidebar = False
default_view = "icon-view"
include_icon_view_settings = True
