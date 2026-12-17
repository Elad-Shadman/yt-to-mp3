"""YT to MP3 launcher.

Double-click (or run without arguments) to open the desktop app.
Use ``--cli`` for the command-line interface, for example:

    python yt2mp3.py --cli "https://youtu.be/VIDEO_ID" -q 320
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)

    if "--cli" in args:
        from yt2mp3_app.cli import run_cli

        return run_cli([arg for arg in args if arg != "--cli"])

    if args and args[0] in ("-h", "--help"):
        from yt2mp3_app.cli import build_parser

        build_parser().print_help()
        return 0

    if args == ["--version"]:
        from yt2mp3_app import __version__

        print(f"YT to MP3 {__version__}")
        return 0

    if args:
        print(
            "Unknown option(s): " + " ".join(args) + "\n"
            "Run without arguments to open the app, or use --cli for command-line mode.\n"
            "Try --help for details.",
            file=sys.stderr,
        )
        return 2

    from yt2mp3_app.gui import main as gui_main

    gui_main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
