#!/bin/zsh
# Start the My Giant Sandwich bot. Run from Terminal.app (which needs
# Accessibility, Screen Recording and Input Monitoring permissions).
#   ./run.sh              normal run
#   ./run.sh --dry-run    100 lever pulls, never buys
#   ./run.sh --once       one delivery of each food, then exit
cd "$(dirname "$0")" || exit 1
exec ./.venv/bin/python -m sandwich_bot.bot "$@"
