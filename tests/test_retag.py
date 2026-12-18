"""Tests for fixing the name and tags of unidentified songs (uses the bundled FFmpeg)."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yt2mp3_app import retag
from yt2mp3_app.core import resolve_ffmpeg
from yt2mp3_app.retag import UnidentifiedSong, retag_song, song_display_name, target_path


def _make_audio(path: Path, *, title: str, artist: str, cover: bool = True) -> None:
    ffmpeg = resolve_ffmpeg()
    args = [ffmpeg, "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1"]
    if cover and path.suffix == ".mp3":
        args += ["-f", "lavfi", "-i", "color=c=red:s=32x32:d=1", "-frames:v", "1",
                 "-map", "0:a", "-map", "1:v", "-c:v", "mjpeg", "-disposition:v", "attached_pic"]
    args += ["-metadata", f"title={title}", "-metadata", f"artist={artist}"]
    if path.suffix == ".mp3":
        args += ["-c:a", "libmp3lame", "-id3v2_version", "3"]
    args.append(str(path))
    subprocess.run(args, check=True, capture_output=True)


def _read(path: Path) -> tuple[dict[str, str], str]:
    """Return (global tags, ffmpeg's stream listing) for ``path``."""
    out = subprocess.run(
        [resolve_ffmpeg(), "-hide_banner", "-i", str(path), "-f", "ffmetadata", "-"],
        capture_output=True, text=True, encoding="utf-8",
    )
    tags = {}
    for line in out.stdout.splitlines():
        if "=" in line and not line.startswith(";"):
            key, _, value = line.partition("=")
            tags[key.lower()] = value
    return tags, out.stderr


class RetagTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        appdata = self.dir / "appdata"
        self._env = mock.patch.dict(os.environ, {"APPDATA": str(appdata)})
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def song(self, name: str, **kwargs) -> UnidentifiedSong:
        path = self.dir / name
        _make_audio(path, title=kwargs.get("title", "Some Video"), artist=kwargs.get("artist", "Channel"))
        return UnidentifiedSong(
            path=path,
            video_id=kwargs.get("video_id", "vid123"),
            title=kwargs.get("title", "Some Video"),
            artist=kwargs.get("artist", "Channel"),
            youtube_title="Channel - Some Video (Official)",
            playlist_index=kwargs.get("playlist_index"),
        )

    def test_rewrites_tags_keeps_cover_and_renames(self) -> None:
        song = self.song("Channel - Some Video.mp3")
        outcome = retag_song(song, title="Real Song", artist="Real Artist", album="Real Album")
        self.assertIsNone(outcome.error)
        self.assertTrue(outcome.renamed)
        self.assertEqual(outcome.path, self.dir / "Real Artist - Real Song.mp3")
        self.assertFalse((self.dir / "Channel - Some Video.mp3").exists())
        tags, streams = _read(outcome.path)
        self.assertEqual(tags.get("title"), "Real Song")
        self.assertEqual(tags.get("artist"), "Real Artist")
        self.assertEqual(tags.get("album"), "Real Album")
        self.assertIn("attached pic", streams)
        self.assertEqual(sorted(p.name for p in self.dir.glob("*.mp3")), ["Real Artist - Real Song.mp3"])
        # The song object follows the file.
        self.assertEqual(song.path, outcome.path)
        self.assertEqual(song.display_name, "Real Artist - Real Song")

    def test_remembers_correction_by_video_id(self) -> None:
        song = self.song("Channel - Some Video.mp3", video_id="abcDEF12345")
        retag_song(song, title="Real Song", artist="Real Artist", album="")
        saved = retag.load_corrections()["abcDEF12345"]
        self.assertEqual(saved, {"title": "Real Song", "artist": "Real Artist", "album": None,
                                 "name": "Real Artist - Real Song"})

    def test_without_rename_keeps_file_name(self) -> None:
        song = self.song("Channel - Some Video.mp3")
        outcome = retag_song(song, title="Real Song", artist="Real Artist", album=None, rename=False)
        self.assertIsNone(outcome.error)
        self.assertFalse(outcome.renamed)
        self.assertEqual(outcome.path, self.dir / "Channel - Some Video.mp3")
        self.assertEqual(_read(outcome.path)[0].get("title"), "Real Song")
        self.assertEqual(retag.load_corrections()["vid123"]["name"], "Channel - Some Video")

    def test_playlist_prefix_kept_and_unsafe_characters_replaced(self) -> None:
        song = self.song("04 - Channel - Some Video.mp3", playlist_index=4)
        outcome = retag_song(song, title="Back: In Black?", artist="AC/DC", album=None)
        self.assertIsNone(outcome.error)
        self.assertTrue(outcome.path.name.startswith("04 - AC"))
        self.assertNotIn("/", outcome.path.name)
        self.assertNotIn("?", outcome.path.name)
        self.assertEqual(outcome.path, target_path(song, "AC/DC - Back: In Black?"))
        self.assertEqual(retag.load_corrections()["vid123"]["name"], outcome.path.stem[5:])

    def test_name_taken_by_another_file(self) -> None:
        (self.dir / "Real Artist - Real Song.mp3").write_bytes(b"other")
        song = self.song("Channel - Some Video.mp3")
        outcome = retag_song(song, title="Real Song", artist="Real Artist", album=None)
        self.assertEqual(outcome.path, self.dir / "Real Artist - Real Song (2).mp3")
        self.assertEqual((self.dir / "Real Artist - Real Song.mp3").read_bytes(), b"other")

    def test_wav(self) -> None:
        path = self.dir / "Some Video.wav"
        _make_audio(path, title="Some Video", artist="")
        song = UnidentifiedSong(path=path, video_id="w1", title="Some Video")
        outcome = retag_song(song, title="Tune", artist="Band", album="LP")
        self.assertIsNone(outcome.error)
        self.assertEqual(outcome.path, self.dir / "Band - Tune.wav")
        self.assertEqual(_read(outcome.path)[0].get("title"), "Tune")

    def test_errors_do_not_raise(self) -> None:
        song = self.song("Channel - Some Video.mp3")
        self.assertIsNotNone(retag_song(song, title="  ", artist="A", album=None).error)
        song.path.unlink()
        self.assertIsNotNone(retag_song(song, title="T", artist="A", album=None).error)
        self.assertEqual(retag.load_corrections(), {})

    def test_display_name(self) -> None:
        self.assertEqual(song_display_name(" Song ", None), "Song")
        self.assertEqual(song_display_name("Song", "  The  Band "), "The Band - Song")


from yt_dlp import YoutubeDL as _RealYoutubeDL  # noqa: E402


class FakeYoutubeDL:
    """Stands in for yt-dlp: runs the pre-process step, filter and hooks on one video."""

    video = {"id": "vidXYZ", "title": "Some Channel - Weird Track (Official Video)",
             "uploader": "Some Channel", "duration": 60, "ext": "webm"}

    def __init__(self, opts) -> None:
        self.opts = opts
        self.pps = []
        self._naming = _RealYoutubeDL({k: opts[k] for k in ("paths", "outtmpl", "windowsfilenames", "trim_file_name")} | {"quiet": True})

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None

    def add_post_processor(self, pp, when) -> None:
        self.pps.append(pp)

    def prepare_filename(self, info):
        return self._naming.prepare_filename(info)

    def extract_info(self, url, download=True):
        info = dict(self.video)
        for pp in self.pps:
            pp._callback(info)  # what CallbackPP.run does
        if self.opts["match_filter"](info) is not None:
            return info
        path = Path(self.prepare_filename(info)).with_suffix(".mp3")
        _make_audio(path, title=info.get("track") or info["title"], artist=info.get("artist") or "")
        for hook in self.opts["postprocessor_hooks"]:
            hook({"status": "finished", "postprocessor": "ExtractAudio", "info_dict": {**info, "filepath": str(path)}})
        return info


class ConvertUrlUnidentifiedTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self._patches = [
            mock.patch.dict(os.environ, {"APPDATA": str(self.dir / "appdata")}),
            mock.patch("yt_dlp.YoutubeDL", FakeYoutubeDL),
        ]
        for patch in self._patches:
            patch.start()

    def tearDown(self) -> None:
        for patch in reversed(self._patches):
            patch.stop()
        self._tmp.cleanup()

    def convert(self, lookup):
        from yt2mp3_app.core import ConversionOptions, convert_url

        options = ConversionOptions(self.dir / "out", embed_thumbnail=False)
        with mock.patch("yt2mp3_app.identify.identify", lookup):
            return convert_url("https://www.youtube.com/watch?v=vidXYZ1234", options)

    def test_unidentified_song_reported_then_correction_reused(self) -> None:
        from yt2mp3_app.identify import parse_title

        not_found = mock.Mock(side_effect=lambda title, uploader, duration: (parse_title(title, uploader), None))
        result = self.convert(not_found)
        self.assertEqual(result.status, "success")
        self.assertEqual(len(result.unidentified), 1)
        song = result.unidentified[0]
        self.assertEqual((song.video_id, song.artist, song.title), ("vidXYZ", "Some Channel", "Weird Track"))
        self.assertEqual(song.path, result.files[0])
        self.assertEqual(song.path.name, "Some Channel - Weird Track.mp3")
        self.assertEqual(song.youtube_title, FakeYoutubeDL.video["title"])

        outcome = retag_song(song, title="Real Track", artist="Real Band", album="Debut")
        self.assertIsNone(outcome.error)

        # Same video again: the corrected name is used without asking
        # MusicBrainz, so "skip existing" finds the renamed file.
        not_found.reset_mock()
        again = self.convert(not_found)
        not_found.assert_not_called()
        self.assertEqual(again.status, "skipped")
        self.assertEqual(again.skipped, [outcome.path.resolve()])
        self.assertEqual(again.unidentified, [])


if __name__ == "__main__":
    unittest.main()
