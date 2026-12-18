"""Command-line interface for YT to MP3."""

from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path
from typing import Any, TextIO

from . import __version__
from .core import (
    AUDIO_FORMATS,
    BITRATES,
    DEFAULT_BITRATE,
    DEFAULT_FORMAT,
    ConversionOptions,
    ConversionResult,
    convert_url,
    default_output_dir,
    validate_links,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="yt2mp3 --cli",
        description="Convert YouTube videos or playlists to MP3 or WAV files.",
        epilog=(
            "Examples:\n"
            "  yt2mp3 --cli https://youtu.be/VIDEO_ID\n"
            "  yt2mp3 --cli URL1 URL2 -q 320 -o C:\\Music\n"
            "  yt2mp3 --cli -f wav https://youtu.be/VIDEO_ID\n"
            "  yt2mp3 --cli --playlist https://www.youtube.com/playlist?list=PL...\n"
            "  yt2mp3 --cli -i links.txt            (one link per line; # starts a comment)"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("urls", nargs="*", metavar="URL", help="YouTube video or playlist URL(s)")
    parser.add_argument(
        "-i",
        "--input-file",
        type=Path,
        metavar="FILE",
        help="read links from a text file (use - for standard input)",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=default_output_dir(),
        help="output folder (default: %(default)s)",
    )
    parser.add_argument(
        "-q",
        "--quality",
        type=int,
        choices=BITRATES,
        default=DEFAULT_BITRATE,
        help="MP3 bitrate in kbps (default: %(default)s; ignored for WAV)",
    )
    parser.add_argument(
        "-f",
        "--format",
        type=str.lower,
        choices=AUDIO_FORMATS,
        default=DEFAULT_FORMAT,
        help="audio format: mp3, or wav for lossless audio (default: %(default)s)",
    )
    parser.add_argument(
        "--playlist",
        action="store_true",
        help="download every video when a link points to a playlist or channel",
    )
    parser.add_argument(
        "--no-thumbnail", action="store_true", help="don't embed cover art"
    )
    parser.add_argument(
        "--no-metadata", action="store_true", help="don't embed title/artist metadata"
    )
    parser.add_argument(
        "--no-identify",
        action="store_true",
        help="keep YouTube's title and tags instead of looking the song up on MusicBrainz",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="re-download songs even when the file is already in the output folder",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def run_cli(
    argv: list[str] | None = None,
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    # Avoid UnicodeEncodeError when titles contain Hebrew, emoji, etc. and
    # output is redirected (Windows otherwise defaults to a legacy code page).
    for stream in (out, err):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    parser = build_parser()
    args = parser.parse_args(argv)

    def write(text: str = "") -> None:
        print(text, file=out, flush=True)

    link_text = "\n".join(args.urls)
    if args.input_file is not None:
        try:
            if str(args.input_file) == "-":
                file_text = sys.stdin.read()
            else:
                file_text = Path(args.input_file).expanduser().read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            print(f"Error: can't read {args.input_file}: {exc}", file=err)
            return 2
        lines = [line for line in file_text.splitlines() if not line.lstrip().startswith("#")]
        link_text = "\n".join([link_text, *lines]).strip()
    elif not args.urls:
        parser.error("give at least one URL, or --input-file FILE")

    urls, problems = validate_links(link_text, allow_playlist=args.playlist)
    if problems:
        for problem in problems:
            print(f"Error: {problem}", file=err)
        if not args.playlist and any("playlist" in p.lower() for p in problems):
            print("Hint: add --playlist to download a full playlist or channel.", file=err)
        return 2

    output_dir = Path(args.output).expanduser()
    try:
        options = ConversionOptions(
            output_dir=output_dir,
            bitrate=args.quality,
            audio_format=args.format,
            include_playlist=args.playlist,
            embed_thumbnail=not args.no_thumbnail,
            embed_metadata=not args.no_metadata,
            skip_existing=not args.overwrite,
            identify_songs=not args.no_identify,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=err)
        return 2

    write(f"YT to MP3 {__version__} - {len(urls)} link(s) -> {output_dir}")
    fmt = options.audio_format.upper()
    quality = f"MP3 {options.bitrate} kbps" if fmt == "MP3" else "WAV (lossless, no cover art)"
    write(f"Format: {quality}" + (" - full playlists enabled" if args.playlist else ""))

    cancel_event = threading.Event()
    results: list[ConversionResult] = []
    progress_state = {"bucket": -1, "in_item": False}

    def on_event(event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "item_start":
            progress_state["bucket"] = -1
            progress_state["in_item"] = True
            label = event.get("title") or "YouTube video"
            index, count = event.get("index"), event.get("count")
            suffix = f" ({index}/{count})" if index and count else ""
            write(f"  Downloading: {label}{suffix}")
        elif kind == "progress":
            percent = event.get("percent")
            if percent is None or not progress_state["in_item"]:
                return
            bucket = min(4, int(percent // 20))
            if bucket > progress_state["bucket"] and percent < 100.0:
                progress_state["bucket"] = bucket
                write(f"  Downloading... {int(percent)}%")
        elif kind == "stage":
            stage = event.get("stage")
            if stage == "converting":
                detail = f" ({options.bitrate} kbps)" if fmt == "MP3" else ""
                write(f"  Converting to {fmt}{detail}...")
        elif kind == "identified":
            extra = ", ".join(str(v) for v in (event.get("album"), event.get("year")) if v)
            label = "Using your corrected name" if event.get("manual") else "Identified"
            write(f"  {label}: {event.get('artist')} - {event.get('title')}" + (f" ({extra})" if extra else ""))
        elif kind == "not_identified":
            reason = "Not found on MusicBrainz" if event.get("reachable", True) else "Lookup skipped"
            write(f"  {reason}, saving as: {event.get('name')}")
        elif kind == "skipped":
            write(f"  Skipped (already saved): {event.get('path')}")
        elif kind == "file_done":
            progress_state["in_item"] = False
            write(f"  Saved: {event.get('path')}")
        elif kind == "log":
            level = event.get("level")
            message = event.get("message") or ""
            if level == "warning":
                write(f"  Warning: {message}")
            elif level == "error":
                write(f"  Error: {message}")

    write("")
    try:
        for index, url in enumerate(urls, start=1):
            if cancel_event.is_set():
                break
            write(f"[{index}/{len(urls)}] {url}")
            result = convert_url(url, options, on_event=on_event, cancel_event=cancel_event)
            results.append(result)
            if result.status == "success":
                extra = f" ({len(result.issues)} warning(s))" if result.issues else ""
                skipped_note = f", {len(result.skipped)} already saved" if result.skipped else ""
                write(f"  Done: {len(result.files)} {fmt} file(s) saved{skipped_note}{extra}.")
            elif result.status == "skipped":
                write(f"  Nothing new: {len(result.skipped)} {fmt} file(s) already saved.")
            elif result.status == "cancelled":
                write("  Cancelled.")
            else:
                write(f"  Failed: {result.error}")
            write("")
    except KeyboardInterrupt:
        cancel_event.set()
        write("")
        write("Cancelled by user.")
        return 130

    ok = sum(1 for r in results if r.status in ("success", "skipped"))
    total_skipped = sum(len(r.skipped) for r in results)
    failed = sum(1 for r in results if r.status == "error")
    cancelled = sum(1 for r in results if r.status == "cancelled") + (len(urls) - len(results))
    total_files = sum(len(r.files) for r in results if r.status == "success")

    if ok == 0 and cancelled == 0:
        write(f"Finished: {failed} link(s) failed. No {fmt} files were created.")
    elif cancelled:
        write(f"Cancelled: {ok} link(s) completed before stopping.")
    else:
        skipped_note = f", {total_skipped} already saved" if total_skipped else ""
        write(
            f"Finished: {ok} link(s) done, {total_files} {fmt} file(s) saved"
            f"{skipped_note}, {failed} failed."
        )
    if any(r.files or r.skipped for r in results):
        write(f"Output folder: {output_dir}")

    if cancelled:
        return 130
    if failed or ok == 0:
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    return run_cli(argv)
