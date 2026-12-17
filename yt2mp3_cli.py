"""Console entry point used for the standalone yt2mp3-cli.exe build."""

from __future__ import annotations

import sys

from yt2mp3_app.cli import run_cli

if __name__ == "__main__":
    raise SystemExit(run_cli())
