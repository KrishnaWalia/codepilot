"""Allow running CodePilot via `python -m codepilot`."""
from __future__ import annotations

from .cli.app import app

if __name__ == "__main__":
    app()
