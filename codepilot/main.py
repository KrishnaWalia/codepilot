"""Entry point (`codepilot`)."""
from __future__ import annotations

from .cli.app import app

__all__ = ["app"]

if __name__ == "__main__":
    app()
