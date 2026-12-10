#!/usr/bin/env bash
# One command on Mac/Linux: creates a virtual environment, installs, runs everything, opens the dashboard.
set -e
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python run_all.py "$@"
