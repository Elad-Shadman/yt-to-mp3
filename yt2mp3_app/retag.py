"""Fix the name and tags of songs that weren't found on MusicBrainz.

When identification finds no match the file keeps a cleaned-up YouTube title.
The user can correct the artist, title and album afterwards; the tags are then
rewritten in place with FFmpeg (audio and cover art are copied untouched) and
the file can be renamed to "Artist - Title".

Each correction is also remembered by YouTube video id, so downloading the
same video again uses the corrected name (and "skip existing" finds the
renamed file instead of downloading it a second time).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class UnidentifiedSong:
    """A saved file whose song wasn't found, with the tags it got."""

    path: Path
    video_id: str
    title: str
    artist: str | None = None
    album: str | None = None
    youtube_title: str = ""
    playlist_index: int | None = None  # set when the file name has a "NN - " prefix

    @property
    def display_name(self) -> str:
        return song_display_name(self.title, self.artist)


@dataclass
class RetagOutcome:
    song: UnidentifiedSong
    path: Path | None = None  # the file after saving (may be renamed)
    error: str | None = None
    renamed: bool = False


def song_display_name(title: str, artist: str | None) -> str:
    """The "Artist - Title" name used for files (just "Title" without artist)."""
    title = " ".join((title or "").split())
    artist = " ".join((artist or "").split())
    return f"{artist} - {title}" if artist else title


# ------------------------------------------------------------ corrections
def data_dir() -> Path:
    """Per-user folder for settings and remembered corrections."""
    base = os.environ.get("APPDATA")
    root = Path(base) if base else Path.home() / ".config"
    return root / "YT2MP3"


def corrections_file() -> Path:
    return data_dir() / "corrections.json"


_store_lock = threading.Lock()


def load_corrections() -> dict[str, dict[str, Any]]:
    """Return {video_id: {"title", "artist", "album", "name"}}."""
    try:
        data = json.loads(corrections_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, dict) and v.get("title")}


def remember_correction(
    video_id: str, *, title: str, artist: str | None, album: str | None, name: str
) -> None:
    if not video_id:
        return
    with _store_lock:
        data = load_corrections()
        data[video_id] = {"title": title, "artist": artist or None, "album": album or None, "name": name}
        try:
            path = corrections_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass


# ---------------------------------------------------------------- retagging
def _clean(value: str | None) -> str:
    return " ".join((value or "").replace("\0", "").split())


def target_path(song: UnidentifiedSong, name: str) -> Path:
    """Where yt-dlp would have saved this song under ``name``.

    Uses yt-dlp's own file naming (same template and Windows-safe characters)
    so "skip existing" recognises the renamed file on the next run.
    """
    import yt_dlp

    from .core import expected_audio_path, output_template

    ext = song.path.suffix
    ydl = yt_dlp.YoutubeDL(
        {
            "quiet": True,
            "no_warnings": True,
            "paths": {"home": str(song.path.parent)},
            "outtmpl": {"default": output_template(song.playlist_index is not None)},
            "windowsfilenames": True,
            "trim_file_name": 160,
        }
    )
    info = {
        "id": song.video_id or "x",
        "title": name,
        "yt2mp3_name": name,
        "playlist_index": song.playlist_index,
        "ext": ext.lstrip(".") or "mp3",
    }
    return expected_audio_path(ydl.prepare_filename(info), ext)


def _free_path(path: Path, current: Path) -> Path:
    """``path``, or "name (2).mp3" etc. when another file already has it."""
    candidate = path
    number = 2
    while candidate.exists() and not _same_file(candidate, current):
        candidate = path.with_name(f"{path.stem} ({number}){path.suffix}")
        number += 1
    return candidate


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.samefile(b)
    except OSError:
        return False


def ffmpeg_tag_args(source: Path, dest: Path, *, title: str, artist: str, album: str) -> list[str]:
    """FFmpeg options that copy the audio and cover and replace three tags."""
    args = [
        "-y", "-nostdin", "-loglevel", "error",
        "-i", str(source),
        "-map", "0", "-c", "copy", "-map_metadata", "0",
        "-metadata", f"title={title}",
        "-metadata", f"artist={artist}",
        "-metadata", f"album={album}",
    ]
    if source.suffix.lower() == ".mp3":
        # Same tag versions yt-dlp writes (Windows Explorer reads ID3v2.3).
        args += ["-id3v2_version", "3", "-write_id3v1", "1"]
    args.append(str(dest))
    return args


def write_tags(path: Path, *, title: str, artist: str, album: str, ffmpeg: str | None = None) -> None:
    """Rewrite the title, artist and album tags of ``path`` in place."""
    if ffmpeg is None:
        from .core import resolve_ffmpeg

        ffmpeg = resolve_ffmpeg()
    temp = path.with_name(f"{path.stem}.retag{path.suffix}")
    command = [ffmpeg, *ffmpeg_tag_args(path, temp, title=title, artist=artist, album=album)]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if completed.returncode != 0 or not temp.is_file() or temp.stat().st_size == 0:
            detail = (completed.stderr or "").strip().splitlines()
            raise RuntimeError(detail[-1] if detail else f"FFmpeg exited with code {completed.returncode}")
        os.replace(temp, path)
    finally:
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass


def retag_song(
    song: UnidentifiedSong,
    *,
    title: str,
    artist: str | None,
    album: str | None,
    rename: bool = True,
    ffmpeg: str | None = None,
) -> RetagOutcome:
    """Apply the user's correction to one file. Never raises."""
    title, artist_s, album_s = _clean(title), _clean(artist), _clean(album)
    if not title:
        return RetagOutcome(song, error="The title can't be empty.")
    if not song.path.is_file():
        return RetagOutcome(song, error="The file is no longer in the folder.")
    try:
        write_tags(song.path, title=title, artist=artist_s, album=album_s, ffmpeg=ffmpeg)
    except PermissionError:
        return RetagOutcome(song, error="The file is in use (close it in your music player and try again).")
    except (OSError, RuntimeError) as exc:
        return RetagOutcome(song, error=f"Couldn't write the tags: {exc}")

    new_path = song.path
    renamed = False
    name = song_display_name(title, artist_s)
    if rename:
        try:
            wanted = _free_path(target_path(song, name), song.path)
            if wanted != song.path:
                os.replace(song.path, wanted)
                new_path, renamed = wanted, True
        except PermissionError:
            return RetagOutcome(song, path=song.path, error="Tags saved, but the file is in use and wasn't renamed.")
        except OSError as exc:
            return RetagOutcome(song, path=song.path, error=f"Tags saved, but the file wasn't renamed: {exc}")

    # Remember it so the same video gets these tags (and file name) next time.
    stem = new_path.stem
    if song.playlist_index is not None:
        stem = re.sub(r"^\d+ - ", "", stem, count=1)
    remember_correction(song.video_id, title=title, artist=artist_s, album=album_s, name=stem)

    song.path = new_path
    song.title, song.artist, song.album = title, artist_s or None, album_s or None
    return RetagOutcome(song, path=new_path, renamed=renamed)
