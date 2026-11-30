#!/bin/zsh
# Double-click (or `open` it) to request the bot's macOS permissions for Terminal.
cd "$(dirname "$0")" || exit 1
./.venv/bin/python tools/request_permissions.py
