"""Unit tests for URL handling and option validation (no network needed)."""

from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

from yt2mp3_app.cli import run_cli
from yt2mp3_app.core import (
    BITRATES,
    ConversionOptions,
    InvalidYouTubeURLError,
    convert_url,
    extract_link_candidates,
    link_kind,
    normalize_youtube_url,
    output_template,
    resource_path,
    validate_links,
    ConversionResult,
    expected_audio_path,
)


class UrlValidationTests(unittest.TestCase):
    def test_common_video_urls(self) -> None:
        cases = {
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "youtube.com/watch?v=dQw4w9WgXcQ": "https://youtube.com/watch?v=dQw4w9WgXcQ",
            "https://youtu.be/dQw4w9WgXcQ": "https://youtu.be/dQw4w9WgXcQ",
            "https://youtu.be/dQw4w9WgXcQ?si=abc": "https://youtu.be/dQw4w9WgXcQ?si=abc",
            "https://m.youtube.com/watch?v=dQw4w9WgXcQ&t=42s": "https://m.youtube.com/watch?v=dQw4w9WgXcQ&t=42s",
            "https://music.youtube.com/watch?v=dQw4w9WgXcQ": "https://music.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://www.youtube.com/shorts/abc123XYZ_-": "https://www.youtube.com/shorts/abc123XYZ_-",
            "https://www.youtube.com/live/abc123XYZ_-": "https://www.youtube.com/live/abc123XYZ_-",
            "https://www.youtube-nocookie.com/embed/abc123XYZ_-": "https://www.youtube-nocookie.com/embed/abc123XYZ_-",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ.": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_youtube_url(raw), expected)

    def test_rejects_non_youtube_and_malformed(self) -> None:
        bad = [
            "",
            "   ",
            "not a link",
            "https://vimeo.com/12345",
            "https://youtube.com.evil.example/watch?v=abc",
            "https://notyoutube.com/watch?v=abc",
            "ftp://youtube.com/watch?v=abc",
            "https://www.youtube.com/watch",
            "https://www.youtube.com/watch?v=",
            "https://youtu.be/",
            "https://www.youtube.com/playlist",
            "https://www.youtube.com/channel/",
            "https://www.youtube.com/feed/subscriptions",
        ]
        for raw in bad:
            with self.subTest(raw=raw):
                with self.assertRaises(InvalidYouTubeURLError):
                    normalize_youtube_url(raw)

    def test_playlists_require_opt_in(self) -> None:
        playlist = "https://www.youtube.com/playlist?list=PL123abc"
        with self.assertRaises(InvalidYouTubeURLError) as ctx:
            normalize_youtube_url(playlist)
        self.assertIn("playlist", str(ctx.exception).lower())
        self.assertEqual(link_kind(playlist, allow_playlist=True), "playlist")
        self.assertEqual(
            normalize_youtube_url(playlist, allow_playlist=True), playlist
        )

    def test_watch_link_with_list_switches_to_playlist(self) -> None:
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL123abc&index=4"
        self.assertEqual(link_kind(url), "video")
        self.assertEqual(link_kind(url, allow_playlist=True), "playlist")
        self.assertEqual(
            normalize_youtube_url(url), "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL123abc&index=4"
        )

    def test_short_links_with_list_stay_single_video(self) -> None:
        url = "https://www.youtube.com/shorts/abc123?list=PL123"
        self.assertEqual(link_kind(url, allow_playlist=True), "video")

    def test_channels_require_opt_in_and_have_id(self) -> None:
        handle = "https://www.youtube.com/@SomeChannel"
        with self.assertRaises(InvalidYouTubeURLError):
            normalize_youtube_url(handle)
        self.assertEqual(link_kind(handle, allow_playlist=True), "playlist")
        self.assertEqual(link_kind(handle + "/videos", allow_playlist=True), "playlist")
        with self.assertRaises(InvalidYouTubeURLError):
            normalize_youtube_url("https://www.youtube.com/channel/", allow_playlist=True)
        with self.assertRaises(InvalidYouTubeURLError):
            normalize_youtube_url("https://www.youtube.com/@", allow_playlist=True)

    def test_extract_candidates_from_text(self) -> None:
        text = (
            "Check these out:\n"
            "1) https://youtu.be/aaaaaaaaaaa,\n"
            "2) (https://www.youtube.com/watch?v=bbbbbbbbbbb&t=10s) and "
            "https://www.youtube.com/watch?v=aaaaaaaaaaa again."
        )
        self.assertEqual(
            extract_link_candidates(text),
            [
                "https://youtu.be/aaaaaaaaaaa",
                "https://www.youtube.com/watch?v=bbbbbbbbbbb&t=10s",
                "https://www.youtube.com/watch?v=aaaaaaaaaaa",
            ],
        )

    def test_validate_links_dedupes_and_reports_problems(self) -> None:
        text = "https://youtu.be/aaaaaaaaaaa\nhttps://youtu.be/aaaaaaaaaaa\nhttps://vimeo.com/1"
        valid, problems = validate_links(text)
        self.assertEqual(valid, ["https://youtu.be/aaaaaaaaaaa"])
        self.assertEqual(len(problems), 1)
        self.assertIn("vimeo.com", problems[0])

        valid, problems = validate_links("")
        self.assertEqual(valid, [])
        self.assertEqual(problems, ["Paste at least one YouTube link."])

        valid, problems = validate_links("no links here")
        self.assertEqual(valid, [])
        self.assertTrue(problems)

        valid, problems = validate_links("https://www.youtube.com/playlist?list=PL123")
        self.assertEqual(valid, [])
        self.assertEqual(len(problems), 1)
        self.assertIn("playlist", problems[0].lower())

        valid, problems = validate_links("https://www.youtube.com/playlist?list=PL123", allow_playlist=True)
        self.assertEqual(valid, ["https://www.youtube.com/playlist?list=PL123"])
        self.assertEqual(problems, [])


class OptionsTests(unittest.TestCase):
    def test_bitrates(self) -> None:
        self.assertEqual(BITRATES, (128, 192, 256, 320))
        self.assertEqual(ConversionOptions(Path("x"), 320).bitrate, 320)
        with self.assertRaises(ValueError):
            ConversionOptions(Path("x"), 999)

    def test_output_template(self) -> None:
        self.assertEqual(output_template(False), "%(yt2mp3_name,title)s.%(ext)s")
        self.assertEqual(
            output_template(True), "%(playlist_index)02d - %(yt2mp3_name,title)s.%(ext)s"
        )

    def test_bundled_runtime_exists(self) -> None:
        self.assertTrue(resource_path("vendor", "qjs.exe").is_file())


class ConvertUrlTests(unittest.TestCase):
    def test_invalid_url_returns_error_without_network(self) -> None:
        result = convert_url("https://example.com/video", ConversionOptions(Path("out")))
        self.assertIsInstance(result, ConversionResult)
        self.assertEqual(result.status, "error")
        self.assertEqual(result.files, [])

    def test_playlist_link_without_opt_in_returns_error(self) -> None:
        result = convert_url(
            "https://www.youtube.com/playlist?list=PL123",
            ConversionOptions(Path("out"), include_playlist=False),
        )
        self.assertEqual(result.status, "error")
        self.assertIn("playlist", (result.error or "").lower())


class SkipExistingTests(unittest.TestCase):
    def test_skip_existing_is_default(self) -> None:
        self.assertTrue(ConversionOptions(Path("x")).skip_existing)
        self.assertFalse(ConversionOptions(Path("x"), skip_existing=False).skip_existing)

    def test_expected_audio_path(self) -> None:
        self.assertEqual(expected_audio_path("C:/m/Song.webm"), Path("C:/m/Song.mp3"))
        self.assertEqual(expected_audio_path("C:/m/Song.NA"), Path("C:/m/Song.mp3"))
        self.assertEqual(expected_audio_path("C:/m/A.b c.m4a"), Path("C:/m/A.b c.mp3"))
        self.assertEqual(expected_audio_path("C:/m/01 - Song.mp3"), Path("C:/m/01 - Song.mp3"))

    def test_expected_path_matches_yt_dlp_naming(self) -> None:
        import yt_dlp

        with tempfile.TemporaryDirectory() as tmp:
            ydl = yt_dlp.YoutubeDL(
                {
                    "quiet": True,
                    "paths": {"home": tmp},
                    "outtmpl": {"default": output_template(True)},
                    "windowsfilenames": True,
                }
            )
            info = {"id": "abc", "title": "Live: A/B?", "playlist_index": 3, "ext": "webm"}
            target = expected_audio_path(ydl.prepare_filename(info))
            self.assertEqual(target.parent, Path(tmp))
            self.assertTrue(target.name.startswith("03 - "))
            self.assertEqual(target.suffix, ".mp3")


class AudioFormatTests(unittest.TestCase):
    def test_formats(self) -> None:
        self.assertEqual(ConversionOptions(Path("x")).audio_format, "mp3")
        wav = ConversionOptions(Path("x"), audio_format="WAV")
        self.assertEqual(wav.audio_format, "wav")
        self.assertEqual(wav.extension, ".wav")
        self.assertFalse(wav.supports_cover_art)
        self.assertTrue(ConversionOptions(Path("x")).supports_cover_art)
        with self.assertRaises(ValueError):
            ConversionOptions(Path("x"), audio_format="ogg")

    def test_expected_wav_path(self) -> None:
        self.assertEqual(expected_audio_path("C:/m/Song.webm", ".wav"), Path("C:/m/Song.wav"))


class CliInputFileTests(unittest.TestCase):
    def _run(self, argv: list[str]) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        code = run_cli(argv, stdout=out, stderr=err)
        return code, err.getvalue()

    def test_input_file_comments_and_bad_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            links = Path(tmp) / "links.txt"
            links.write_text("# my list\nhttps://vimeo.com/1\n", encoding="utf-8")
            code, err = self._run(["-i", str(links), "-o", tmp])
            self.assertEqual(code, 2)
            self.assertIn("vimeo.com", err)
            self.assertNotIn("my list", err)

    def test_missing_input_file(self) -> None:
        code, err = self._run(["-i", "does-not-exist.txt"])
        self.assertEqual(code, 2)
        self.assertIn("can't read", err)

    def test_requires_url_or_file(self) -> None:
        with self.assertRaises(SystemExit) as ctx:
            run_cli([], stdout=io.StringIO(), stderr=io.StringIO())
        self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
