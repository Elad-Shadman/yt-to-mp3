"""Tests for the update checker (uses a local fake of the GitHub API)."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

from yt2mp3_app import updater


class FakeGitHub:
    """Serves /latest (release JSON), /app.exe and /sums on localhost."""

    def __init__(self, version: str, payload: bytes, sums_hash: str | None = None, with_assets: bool = True):
        self.payload = payload
        digest = sums_hash or hashlib.sha256(payload).hexdigest()
        self.sums = f"{digest} *YT-to-MP3.exe\n{'0' * 64} *yt2mp3-cli.exe\n".encode()
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep test output quiet
                pass

            def do_GET(self):
                base = f"http://127.0.0.1:{self.server.server_address[1]}"
                if self.path == "/latest":
                    assets = [
                        {"name": "YT-to-MP3.exe", "browser_download_url": f"{base}/app.exe", "size": len(fake.payload)},
                        {"name": "SHA256SUMS.txt", "browser_download_url": f"{base}/sums"},
                    ] if with_assets else []
                    body = json.dumps({"tag_name": f"v{version}", "html_url": f"{base}/page", "body": "notes", "assets": assets}).encode()
                elif self.path == "/app.exe":
                    body = fake.payload
                elif self.path == "/sums":
                    body = fake.sums
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        self._old = os.environ.get("YT2MP3_UPDATE_URL")
        os.environ["YT2MP3_UPDATE_URL"] = f"http://127.0.0.1:{self.server.server_address[1]}/latest"
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        if self._old is None:
            os.environ.pop("YT2MP3_UPDATE_URL", None)
        else:
            os.environ["YT2MP3_UPDATE_URL"] = self._old


class VersionTests(unittest.TestCase):
    def test_parse_and_compare(self) -> None:
        self.assertEqual(updater.parse_version("v1.2.0"), (1, 2))
        self.assertEqual(updater.parse_version("1.10"), (1, 10))
        self.assertEqual(updater.parse_version("v2.0.0-beta"), (2,))
        self.assertEqual(updater.parse_version("nonsense"), ())
        self.assertTrue(updater.is_newer("1.10.0", "1.9.3"))
        self.assertTrue(updater.is_newer("v1.3.0", "1.2.0"))
        self.assertFalse(updater.is_newer("1.2.0", "1.2.0"))
        self.assertFalse(updater.is_newer("1.2", "1.2.0"))
        self.assertFalse(updater.is_newer("1.1.9", "1.2.0"))
        self.assertFalse(updater.is_newer("garbage", "1.2.0"))

    def test_expected_hash(self) -> None:
        text = f"{'a' * 64} *YT-to-MP3.exe\n{'b' * 64}  yt2mp3-cli.exe\n"
        self.assertEqual(updater._expected_hash(text, "YT-to-MP3.exe"), "a" * 64)
        self.assertEqual(updater._expected_hash(text, "yt2mp3-cli.exe"), "b" * 64)
        self.assertIsNone(updater._expected_hash(text, "other.exe"))


class CheckAndDownloadTests(unittest.TestCase):
    def test_newer_release_found_and_downloaded(self) -> None:
        payload = b"new exe bytes" * 5000
        with FakeGitHub("9.9.0", payload), tempfile.TemporaryDirectory() as tmp:
            info = updater.check_for_update("1.2.0")
            self.assertIsNotNone(info)
            self.assertEqual(info.version, "9.9.0")
            progress = []
            path = updater.download_update(info, Path(tmp), on_progress=progress.append)
            self.assertEqual(path.read_bytes(), payload)
            self.assertTrue(progress and progress[-1] == 100.0)

    def test_up_to_date(self) -> None:
        with FakeGitHub("1.2.0", b"x"):
            self.assertIsNone(updater.check_for_update("1.2.0"))
            self.assertIsNone(updater.check_for_update("1.3.0"))

    def test_bad_checksum_rejected_and_cleaned_up(self) -> None:
        with FakeGitHub("9.9.0", b"tampered", sums_hash="c" * 64), tempfile.TemporaryDirectory() as tmp:
            info = updater.check_for_update("1.2.0")
            with self.assertRaises(updater.UpdateError) as ctx:
                updater.download_update(info, Path(tmp))
            self.assertIn("checksum", str(ctx.exception))
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_release_without_assets(self) -> None:
        with FakeGitHub("9.9.0", b"x", with_assets=False), tempfile.TemporaryDirectory() as tmp:
            info = updater.check_for_update("1.2.0")
            with self.assertRaises(updater.UpdateError):
                updater.download_update(info, Path(tmp))

    def test_offline(self) -> None:
        old = os.environ.get("YT2MP3_UPDATE_URL")
        os.environ["YT2MP3_UPDATE_URL"] = "http://127.0.0.1:9/latest"  # nothing listens here
        try:
            with self.assertRaises(updater.UpdateError):
                updater.check_for_update("1.0.0")
        finally:
            if old is None:
                os.environ.pop("YT2MP3_UPDATE_URL", None)
            else:
                os.environ["YT2MP3_UPDATE_URL"] = old


class SwapTests(unittest.TestCase):
    def test_swap_replaces_and_keeps_old(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "YT to MP3.exe"
            new = Path(tmp) / ".YT-to-MP3.exe.download"
            exe.write_bytes(b"old")
            new.write_bytes(b"new")
            old = updater.swap_in(new, exe)
            self.assertEqual(exe.read_bytes(), b"new")
            self.assertEqual(old.read_bytes(), b"old")
            self.assertFalse(new.exists())

    def test_swap_restores_original_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "app.exe"
            exe.write_bytes(b"old")
            missing = Path(tmp) / "missing.download"  # can't be moved into place
            with self.assertRaises(updater.UpdateError):
                updater.swap_in(missing, exe)
            self.assertEqual(exe.read_bytes(), b"old")
            self.assertFalse((Path(tmp) / "app.exe.old").exists())

    def test_not_self_updating_from_source(self) -> None:
        self.assertFalse(updater.can_self_update())
        self.assertFalse(updater.cleanup_after_update())


if __name__ == "__main__":
    unittest.main()
