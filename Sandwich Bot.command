#!/bin/zsh
# Double-click to open the Sandwich Bot control panel.
# This Terminal window hides itself in the Dock; it has to stay open because
# the bot uses Terminal's permissions (screen recording, keyboard and mouse).
cd "$(dirname "$0")" || exit 1
exec ./.venv/bin/python -m sandwich_bot.panel
