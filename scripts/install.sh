#!/usr/bin/env sh
# Creates a virtual environment and installs CodePilot from https://github.com/KrishnaWalia/codepilot.git
set -eu
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e .
echo "Installed. Activate with: . .venv/bin/activate  then run: codepilot setup"
