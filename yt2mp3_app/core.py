"""Core conversion logic for YT to MP3."""

from __future__ import annotations

import os
import re
import shutil
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import parse_qs, unquote, urlparse, urlunparse

BITRATES = (128, 192, 256, 320)
DEFAULT_BITRATE = 192
AUDIO_FORMATS = ("mp3", "wav")
DEFAULT_FORMAT = "mp3"

YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}

_URL_CHARS = r"[^\s<>\"',]+"
_URL_RE = re.compile(
    rf"[a-z][a-z0-9+.-]*://{_URL_CHARS}|(?:[a-z0-9-]+\.)*(?:youtube\.com|youtu\.be)/{_URL_CHARS}",
    re.IGNORECASE,
)
_TRAILING_PUNCTUATION = ".,;:!?)]}>\"'"
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

EventCallback = Callable[[dict[str, Any]], None]


class InvalidYouTubeURLError(ValueError):
    """Raised when a link is not a usable YouTube video or playlist URL."""


class _CancelRequested(Exception):
    """Internal signal used to stop an in-progress yt-dlp download."""


@dataclass
class ConversionOptions:
    """Settings for converting one or more links."""

    output_dir: Path
    bitrate: int = DEFAULT_BITRATE
    audio_format: str = DEFAULT_FORMAT
    include_playlist: bool = False
    embed_thumbnail: bool = True
    embed_metadata: bool = True
    skip_existing: bool = True
    identify_songs: bool = True

    def __post_init__(self) -> None:
        self.output_dir = Path(self.output_dir).expanduser()
        if self.bitrate not in BITRATES:
            raise ValueError(f"bitrate must be one of {BITRATES}, got {self.bitrate!r}")
        self.audio_format = str(self.audio_format).lower().lstrip(".")
        if self.audio_format not in AUDIO_FORMATS:
            raise ValueError(
                f"audio_format must be one of {AUDIO_FORMATS}, got {self.audio_format!r}"
            )

    @property
    def extension(self) -> str:
        return "." + self.audio_format

    @property
    def supports_cover_art(self) -> bool:
        # yt-dlp/FFmpeg can't embed pictures in WAV files.
        return self.audio_format == "mp3"


@dataclass
class ConversionResult:
    """Outcome of converting a single input URL."""

    url: str
    status: str  # "success", "skipped", "error" or "cancelled"
    files: list[Path] = field(default_factory=list)
    skipped: list[Path] = field(default_factory=list)
    error: str | None = None
    issues: list[str] = field(default_factory=list)


def default_output_dir() -> Path:
    """Return the folder suggested on first launch."""
    return Path.home() / "Music" / "YouTube MP3"


def app_resource_root() -> Path:
    """Location of bundled resources in both source and PyInstaller builds."""
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        return Path(bundled)
    return Path(__file__).resolve().parent.parent


def resource_path(*parts: str) -> Path:
    return app_resource_root().joinpath(*parts)


def resolve_ffmpeg() -> str:
    """Find a usable FFmpeg executable (bundled copy first)."""
    override = os.environ.get("YT2MP3_FFMPEG", "").strip()
    if override and Path(override).is_file():
        return override

    # In a PyInstaller one-file build, imageio-ffmpeg's bundled binary lives here.
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        base = Path(bundled)
        for candidate in sorted(base.glob("imageio_ffmpeg/binaries/ffmpeg*.exe")):
            return str(candidate)
        for candidate in sorted(base.rglob("ffmpeg*.exe")):
            return str(candidate)

    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return str(exe)
    except Exception:
        pass

    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    raise RuntimeError(
        "FFmpeg could not be found. Please reinstall the app or run setup.bat again."
    )


def resolve_js_runtimes() -> dict[str, dict[str, str]]:
    """Return yt-dlp JavaScript runtime settings.

    Recent yt-dlp releases use a JS runtime to solve YouTube's player
    challenges. A small QuickJS binary ships with the app so no separate
    Node.js/Deno install is needed.
    """
    qjs = resource_path("vendor", "qjs.exe")
    if qjs.is_file():
        return {"quickjs": {"path": str(qjs)}}

    # Source checkout without the bundled runtime: fall back to one on PATH.
    runtimes: dict[str, dict[str, str]] = {}
    for name in ("deno", "node", "bun"):
        found = shutil.which(name)
        if found:
            runtimes[name] = {"path": found}
    return runtimes


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text or "").strip()


def _strip_trailing(value: str) -> str:
    return value.rstrip(_TRAILING_PUNCTUATION)


def extract_link_candidates(text: str) -> list[str]:
    """Pull URL-like candidates out of pasted text, preserving order."""
    candidates: list[str] = []
    for match in _URL_RE.finditer(text or ""):
        candidate = _strip_trailing(match.group(0))
        if candidate and candidate not in candidates:
            candidates.append(candidate)
    return candidates


def _classify_url(raw_url: str, *, allow_playlist: bool) -> tuple[str, str]:
    """Validate a URL and return (kind, clean_url). kind is video or playlist."""
    original = (raw_url or "").strip()
    if not original:
        raise InvalidYouTubeURLError("No link was provided.")

    match = _URL_RE.search(original)
    candidate = match.group(0) if match else original.split()[0]
    candidate = _strip_trailing(candidate)
    if not candidate:
        raise InvalidYouTubeURLError("No link was provided.")

    if "://" not in candidate:
        candidate = "https://" + candidate

    try:
        parsed = urlparse(candidate)
        host = (parsed.hostname or "").lower().rstrip(".")
    except ValueError as exc:
        raise InvalidYouTubeURLError("That doesn't look like a valid link.") from exc

    if parsed.scheme.lower() not in ("http", "https") or host not in YOUTUBE_HOSTS:
        raise InvalidYouTubeURLError("That doesn't look like a YouTube link.")

    segments = [unquote(part) for part in parsed.path.split("/") if part]
    query = parse_qs(parsed.query)
    first = segments[0].lower() if segments else ""

    kind: str
    if host in ("youtu.be", "www.youtu.be"):
        if not segments or not segments[0].strip():
            raise InvalidYouTubeURLError("That YouTube link is missing a video ID.")
        kind = "video"
    elif first == "watch":
        if not query.get("v", [""])[0].strip():
            raise InvalidYouTubeURLError("That YouTube link is missing a video ID.")
        kind = "video"
    elif first == "playlist":
        if not query.get("list", [""])[0].strip():
            raise InvalidYouTubeURLError("That YouTube playlist link is missing a playlist ID.")
        kind = "playlist"
    elif first in ("shorts", "live", "embed", "v"):
        if len(segments) < 2 or not segments[1].strip():
            raise InvalidYouTubeURLError("That YouTube link is missing a video ID.")
        kind = "video"
    elif first.startswith("@"):
        if len(first) < 2:
            raise InvalidYouTubeURLError("That channel link doesn't point to a playlist.")
        kind = "playlist"
    elif first in ("channel", "c", "user"):
        if len(segments) < 2:
            raise InvalidYouTubeURLError("That channel link doesn't point to a playlist.")
        kind = "playlist"
    else:
        raise InvalidYouTubeURLError(
            "That doesn't look like a YouTube video or playlist link."
        )

    has_list = bool(query.get("list", [""])[0].strip())
    if kind == "video" and has_list and (first == "watch" or host in ("youtu.be", "www.youtu.be")):
        # A watch link inside a playlist becomes the whole playlist only when
        # the user explicitly asked for playlists.
        if allow_playlist:
            kind = "playlist"

    if kind == "playlist" and not allow_playlist:
        raise InvalidYouTubeURLError(
            "This is a playlist link. Turn on 'Download full playlists' and try again, "
            "or paste a link to an individual video."
        )

    clean_url = urlunparse(("https", host, parsed.path or "/", "", parsed.query, ""))
    return kind, clean_url


def normalize_youtube_url(raw_url: str, *, allow_playlist: bool = False) -> str:
    """Validate and normalize a single YouTube URL."""
    return _classify_url(raw_url, allow_playlist=allow_playlist)[1]


def link_kind(url: str, *, allow_playlist: bool = False) -> str:
    """Return 'video' or 'playlist' for an accepted YouTube URL."""
    return _classify_url(url, allow_playlist=allow_playlist)[0]


def output_template(is_playlist: bool) -> str:
    """Filename template passed to yt-dlp.

    ``yt2mp3_name`` is set by song identification ("Artist - Title"); without
    it the YouTube title is used.
    """
    if is_playlist:
        return "%(playlist_index)02d - %(yt2mp3_name,title)s.%(ext)s"
    return "%(yt2mp3_name,title)s.%(ext)s"


def validate_links(text: str, *, allow_playlist: bool = False) -> tuple[list[str], list[str]]:
    """Return (valid normalized URLs, problems found in pasted text)."""
    candidates = extract_link_candidates(text)
    valid: list[str] = []
    problems: list[str] = []
    for candidate in candidates:
        try:
            normalized = normalize_youtube_url(candidate, allow_playlist=allow_playlist)
        except InvalidYouTubeURLError as exc:
            problems.append(f"{candidate} — {exc}")
            continue
        if normalized not in valid:
            valid.append(normalized)

    if not candidates:
        raw = (text or "").strip()
        if raw:
            problems.append(
                "No YouTube links found. Paste a link like https://www.youtube.com/watch?v=..."
            )
        else:
            problems.append("Paste at least one YouTube link.")
    return valid, problems


class _YdlLogger:
    """Receives yt-dlp log output without printing it to the console."""

    def __init__(self, emit: Callable[..., None]) -> None:
        self._emit = emit
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self._seen_warnings: set[str] = set()

    def debug(self, message: str) -> None:
        pass

    def info(self, message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        text = _strip_ansi(message)
        text = re.sub(r"^WARNING:\s*", "", text)
        if not text or text in self._seen_warnings:
            return
        self._seen_warnings.add(text)
        self.warnings.append(text)
        self._emit("log", level="warning", message=text)

    def error(self, message: str) -> None:
        text = _strip_ansi(message)
        text = re.sub(r"^ERROR:\s*", "", text)
        if not text:
            return
        self.errors.append(text)
        self._emit("log", level="error", message=text)


def _format_bytes(value: float | int | None) -> float | None:
    return float(value) if value is not None else None


def _match_filter(info: dict[str, Any], *, incomplete: bool = False) -> None:
    """Reject live broadcasts and upcoming premieres before downloading."""
    if incomplete:
        return None
    from yt_dlp.utils import DownloadError

    if info.get("live_status") in ("is_live", "is_upcoming") or info.get("is_live"):
        raise DownloadError(
            "Live streams and upcoming premieres can't be converted. "
            "Try again once the stream has ended."
        )
    return None


def expected_audio_path(prepared_filename: str, extension: str = ".mp3") -> Path:
    """Return the audio path yt-dlp will produce for a prepared output filename.

    At filter time the source extension may be unknown ("NA") or a video/audio
    container such as webm; either way the final file ends in ``extension``.
    """
    return Path(prepared_filename).with_suffix(extension)


def _make_callback_pp() -> type:
    from yt_dlp.postprocessor.common import PostProcessor

    class CallbackPP(PostProcessor):
        """Runs a function on each video's info before it is downloaded."""

        def __init__(self, downloader: Any, callback: Callable[[dict[str, Any]], None]) -> None:
            super().__init__(downloader)
            self._callback = callback

        def run(self, info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
            self._callback(info)
            return [], info

    return CallbackPP


def _CallbackPP(downloader: Any, callback: Callable[[dict[str, Any]], None]) -> Any:
    return _make_callback_pp()(downloader, callback)


def convert_url(
    url: str,
    options: ConversionOptions,
    on_event: EventCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> ConversionResult:
    """Download one YouTube URL and convert it to MP3 or WAV.

    Events sent to ``on_event`` are dictionaries with a ``type`` key:
    ``item_start``, ``progress``, ``stage``, ``file_done``, ``skipped`` and ``log``.
    """

    def emit(event_type: str, **payload: Any) -> None:
        if on_event is not None:
            try:
                on_event({"type": event_type, **payload})
            except Exception:
                pass

    try:
        kind, clean_url = _classify_url(url, allow_playlist=options.include_playlist)
    except InvalidYouTubeURLError as exc:
        return ConversionResult(url=url, status="error", error=str(exc))

    if cancel_event is not None and cancel_event.is_set():
        return ConversionResult(url=clean_url, status="cancelled")

    try:
        import yt_dlp
        from yt_dlp.utils import DownloadError
    except Exception as exc:  # pragma: no cover - only if installation is broken
        return ConversionResult(
            url=clean_url,
            status="error",
            error=f"yt-dlp is not installed correctly: {exc}",
        )

    try:
        ffmpeg = resolve_ffmpeg()
    except RuntimeError as exc:
        return ConversionResult(url=clean_url, status="error", error=str(exc))

    output_dir = Path(options.output_dir).expanduser()
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return ConversionResult(
            url=clean_url,
            status="error",
            error=f"Can't create the output folder: {exc}",
        )
    if not output_dir.is_dir():
        return ConversionResult(
            url=clean_url,
            status="error",
            error="The chosen output location is not a folder.",
        )

    logger = _YdlLogger(emit)
    final_ext = options.extension
    files: list[str] = []
    skipped: list[Path] = []
    ydl_ref: dict[str, Any] = {}
    partials: set[str] = set()
    state: dict[str, Any] = {
        "video_id": None,
        "last_progress": 0.0,
        "stages_seen": set(),
        "sources": set(),
    }

    def progress_hook(data: dict[str, Any]) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise _CancelRequested()

        info = data.get("info_dict") or {}
        video_id = info.get("id") or info.get("title") or "video"
        if data.get("filename"):
            state["sources"].add(str(data["filename"]))
        if state["video_id"] != video_id:
            state["video_id"] = video_id
            state["last_progress"] = 0.0
            state["stages_seen"] = set()
            playlist_count = info.get("playlist_count") or info.get("n_entries")
            emit(
                "item_start",
                title=info.get("title") or "YouTube video",
                index=info.get("playlist_index"),
                count=playlist_count,
                playlist=info.get("playlist_title") or info.get("playlist"),
            )

        status = data.get("status")
        if status == "downloading":
            tmp = data.get("tmpfilename")
            if tmp:
                partials.add(str(tmp))
            downloaded = data.get("downloaded_bytes")
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            percent: float | None = None
            if downloaded is not None and total:
                percent = max(0.0, min(100.0, downloaded / total * 100.0))
            elif data.get("_percent_str"):
                try:
                    percent = float(str(data["_percent_str"]).strip().rstrip("%"))
                except ValueError:
                    percent = None

            now = time.monotonic()
            if (
                state["last_progress"] == 0.0
                or now - state["last_progress"] >= 0.12
                or (percent is not None and percent >= 99.9)
            ):
                state["last_progress"] = now
                emit(
                    "progress",
                    percent=percent,
                    downloaded=_format_bytes(downloaded),
                    total=_format_bytes(total),
                    speed=_format_bytes(data.get("speed")),
                    eta=data.get("eta"),
                )
        elif status == "finished":
            emit(
                "progress",
                percent=100.0,
                downloaded=_format_bytes(data.get("downloaded_bytes")),
                total=_format_bytes(data.get("total_bytes") or data.get("total_bytes_estimate")),
                speed=None,
                eta=0,
            )

    def postprocessor_hook(data: dict[str, Any]) -> None:
        info = data.get("info_dict") or {}
        pp_name = data.get("postprocessor") or ""
        pp_status = data.get("status")

        if pp_status == "started":
            stage = {
                "ExtractAudio": "converting",
                "Metadata": "metadata",
                "EmbedThumbnail": "thumbnail",
            }.get(pp_name)
            if stage and stage not in state["stages_seen"]:
                # yt-dlp can invoke post-processor hooks more than once per
                # stage, so only announce the first one for each video.
                state["stages_seen"].add(stage)
                emit("stage", stage=stage)
        elif pp_status == "finished" and pp_name in (
            "ExtractAudio",
            "Metadata",
            "EmbedThumbnail",
        ):
            filepath = info.get("filepath")
            if not filepath:
                return
            source_path = Path(str(filepath))
            candidates = (
                [source_path]
                if source_path.suffix.lower() == final_ext
                else [source_path.with_suffix(final_ext)]
            )
            for candidate in candidates:
                if candidate.is_file() and candidate.stat().st_size > 0:
                    absolute = str(candidate.resolve())
                    if absolute not in files:
                        files.append(absolute)
                        emit(
                            "file_done",
                            path=absolute,
                            title=info.get("title") or candidate.stem,
                        )
                    break

    identified: dict[str, dict[str, Any]] = {}
    lookup_state = {"warned": False}

    def identify_song(info: dict[str, Any]) -> None:
        """Fill in the real song name, tags and album cover before download."""
        from .identify import LookupUnavailable, cover_exists, identify, parse_title

        video_id = str(info.get("id") or info.get("webpage_url") or "")
        if video_id in identified:
            info.update(identified[video_id])
            return
        raw_title = str(info.get("title") or "")
        uploader = info.get("artist") or info.get("uploader") or info.get("channel")
        duration = info.get("duration")
        match = None
        reachable = True
        try:
            guess, match = identify(raw_title, uploader, duration)
        except LookupUnavailable as exc:
            guess = parse_title(raw_title, uploader)
            reachable = False
            if not exc.cooldown and not lookup_state["warned"]:
                lookup_state["warned"] = True
                emit(
                    "log",
                    level="warning",
                    message=f"Song lookup unavailable: {exc}. Using cleaned-up YouTube titles.",
                )
        except Exception:
            guess = parse_title(raw_title, uploader)
            reachable = False

        updates: dict[str, Any] = {
            # Drop YouTube's description and tag list from the file's tags.
            "meta_genre": "",
            "meta_description": "",
            "meta_synopsis": "",
        }
        if match is not None:
            updates.update(
                {
                    "track": match.title,
                    "artist": match.artist,
                    "album": match.album,
                    "album_artist": match.album_artist,
                    "track_number": match.track_number,
                    "yt2mp3_name": match.display_name,
                }
            )
            if match.year:
                updates["release_year"] = int(match.year)
                updates["meta_date"] = match.year
            if embed_cover and match.cover_url and cover_exists(match.cover_url):
                # Tried first; YouTube's own thumbnails stay as the fallback.
                updates["thumbnails"] = list(info.get("thumbnails") or []) + [
                    {"id": "album_cover", "url": match.cover_url, "ext": "jpg"}
                ]
            emit(
                "identified",
                title=match.title,
                artist=match.artist,
                album=match.album,
                year=match.year,
                cover=bool(updates.get("thumbnails")),
            )
        else:
            updates.update(
                {
                    "track": guess.title,
                    "artist": guess.artist or guess.uploader_artist or uploader,
                    "yt2mp3_name": guess.display_name,
                }
            )
            emit("not_identified", name=guess.display_name, reachable=reachable)
        identified[video_id] = updates
        info.update(updates)

    template = output_template(kind == "playlist")
    extract_audio: dict[str, Any] = {
        "key": "FFmpegExtractAudio",
        "preferredcodec": options.audio_format,
    }
    if options.audio_format == "mp3":
        extract_audio["preferredquality"] = str(int(options.bitrate))
    postprocessors: list[dict[str, Any]] = [extract_audio]
    embed_cover = options.embed_thumbnail and options.supports_cover_art
    if options.embed_metadata:
        postprocessors.append({"key": "FFmpegMetadata", "add_metadata": True})
    if embed_cover:
        postprocessors.append({"key": "EmbedThumbnail"})

    def match_filter(info: dict[str, Any], *, incomplete: bool = False) -> str | None:
        _match_filter(info, incomplete=incomplete)
        if incomplete or not options.skip_existing:
            return None
        ydl = ydl_ref.get("ydl")
        if ydl is None:
            return None
        try:
            target = expected_audio_path(ydl.prepare_filename(info), final_ext)
        except Exception:
            return None
        if target.is_file() and target.stat().st_size > 0:
            resolved = target.resolve()
            if resolved not in skipped:
                skipped.append(resolved)
                emit("skipped", path=str(resolved), title=info.get("title") or target.stem)
            return f"{target.name} already exists"
        return None

    ydl_opts: dict[str, Any] = {
        "format": "bestaudio/best",
        "paths": {"home": str(output_dir)},
        # An empty playlist-thumbnail template stops yt-dlp from saving a
        # stray "00 - Channel - Videos.jpg" next to the MP3s.
        "outtmpl": {"default": template, "pl_thumbnail": ""},
        "noplaylist": kind != "playlist",
        "ignoreerrors": True,
        "quiet": True,
        "no_warnings": False,
        "noprogress": True,
        "logger": logger,
        "ffmpeg_location": ffmpeg,
        "js_runtimes": resolve_js_runtimes(),
        "windowsfilenames": True,
        "trim_file_name": 160,
        "overwrites": True,
        "retries": 3,
        "fragment_retries": 3,
        "socket_timeout": 20,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
        "match_filter": match_filter,
        "postprocessors": postprocessors,
        "writethumbnail": bool(embed_cover),
    }

    error_from_exception: str | None = None
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl_ref["ydl"] = ydl
            if options.identify_songs:
                ydl.add_post_processor(_CallbackPP(ydl, identify_song), when="pre_process")
            ydl.extract_info(clean_url, download=True)
    except _CancelRequested:
        pass
    except KeyboardInterrupt:
        if cancel_event is not None:
            cancel_event.set()
    except DownloadError as exc:
        error_from_exception = _strip_ansi(str(exc))
        error_from_exception = re.sub(r"^ERROR:\s*", "", error_from_exception)
    except Exception as exc:  # keep unexpected failures out of the GUI thread
        error_from_exception = _strip_ansi(str(exc)) or exc.__class__.__name__

    cancelled = cancel_event is not None and cancel_event.is_set()
    final_files = [Path(path) for path in files if Path(path).is_file() and Path(path).stat().st_size > 0]

    if cancelled or error_from_exception or not final_files:
        # Remove downloaded sources, cover images, and .part files left behind
        # by an interrupted, cancelled, or failed run.
        final_set = {str(path.resolve()) for path in final_files}
        leftovers: set[Path] = set()
        for partial in partials:
            p = Path(partial)
            leftovers.update((p, Path(partial + ".part"), Path(partial + ".ytdl")))
        for source in state["sources"]:
            p = Path(source)
            leftovers.add(p)
            leftovers.add(Path(str(p) + ".part"))
            leftovers.add(Path(str(p) + ".ytdl"))
            if p.suffix.lower() != final_ext:
                for image_ext in (".webp", ".jpg", ".jpeg", ".png"):
                    leftovers.add(p.with_suffix(image_ext))
        for leftover in leftovers:
            try:
                if (
                    leftover.is_file()
                    and str(leftover.resolve()) not in final_set
                    and leftover.suffix.lower() != final_ext
                ):
                    leftover.unlink()
            except OSError:
                pass

    if cancelled:
        return ConversionResult(
            url=clean_url,
            status="cancelled",
            files=final_files,
            skipped=skipped,
            issues=list(logger.errors),
        )

    if final_files:
        issues = list(logger.errors)
        if error_from_exception and error_from_exception not in issues:
            issues.append(error_from_exception)
        return ConversionResult(
            url=clean_url,
            status="success",
            files=final_files,
            skipped=skipped,
            issues=issues,
        )

    if skipped and not error_from_exception and not logger.errors:
        return ConversionResult(url=clean_url, status="skipped", skipped=skipped)

    error_message = (
        logger.errors[-1]
        if logger.errors
        else error_from_exception
        or f"No {options.audio_format.upper()} was created. The video may be unavailable, private, age-restricted, or region-locked."
    )
    return ConversionResult(
        url=clean_url,
        status="error",
        skipped=skipped,
        error=error_message,
        issues=list(logger.errors),
    )


def format_duration(seconds: float | int | None) -> str:
    """Format seconds as m:ss or h:mm:ss for CLI output."""
    if seconds is None:
        return ""
    seconds = int(seconds)
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def convert_many(
    urls: Iterable[str],
    options: ConversionOptions,
    on_event: EventCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> list[ConversionResult]:
    """Convert URLs one after another, stopping early when cancelled."""
    results: list[ConversionResult] = []
    url_list = list(urls)
    for index, url in enumerate(url_list):
        if cancel_event is not None and cancel_event.is_set():
            results.append(ConversionResult(url=url, status="cancelled"))
            continue
        if on_event is not None:
            try:
                on_event({"type": "url_start", "url": url, "index": index, "total": len(url_list)})
            except Exception:
                pass
        results.append(convert_url(url, options, on_event, cancel_event))
    return results


class LinkQueue:
    """Links for one run that can grow while the run is in progress.

    The GUI thread calls :meth:`add`; the worker thread calls :meth:`next`.
    When the worker finds the queue empty it closes it, so a link can never be
    accepted after the worker has decided to stop: :meth:`add` then returns
    ``None`` and the caller starts a new run with those links instead.
    """

    def __init__(self, urls: Iterable[str] = ()) -> None:
        self._lock = threading.Lock()
        self._pending: list[str] = []
        self._seen: set[str] = set()
        self._started = 0
        self._closed = False
        self.add(urls)

    def add(self, urls: Iterable[str]) -> list[str] | None:
        """Queue links not seen in this run. Returns the ones added, or None if closed."""
        with self._lock:
            if self._closed:
                return None
            added: list[str] = []
            for url in urls:
                if url not in self._seen:
                    self._seen.add(url)
                    self._pending.append(url)
                    added.append(url)
            return added

    def next(self) -> tuple[str, int, int] | None:
        """Return (url, 1-based index, current total), or None and close when empty."""
        with self._lock:
            if not self._pending:
                self._closed = True
                return None
            self._started += 1
            return self._pending.pop(0), self._started, self._started + len(self._pending)

    def close(self) -> list[str]:
        """Stop accepting links and return the ones that never started."""
        with self._lock:
            self._closed = True
            left, self._pending = self._pending, []
            return left

    @property
    def total(self) -> int:
        with self._lock:
            return self._started + len(self._pending)

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    def __contains__(self, url: object) -> bool:
        with self._lock:
            return url in self._seen
