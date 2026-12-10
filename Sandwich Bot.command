#!/bin/zsh
# Double-click to open Sandwicher from the source folder (developers). It runs
# with Terminal's permissions; the packaged Sandwicher.app has its own.
cd "$(dirname "$0")" || exit 1
exec ./.venv/bin/python -m sandwich_bot.app "$@"
