"""Tests for tools/release_tools.py (used by the automatic yt-dlp release workflow)."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("release_tools", ROOT / "tools" / "release_tools.py")
release_tools = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release_tools)


class LockedVersionTests(unittest.TestCase):
    LOCK = (
        "imageio-ffmpeg==0.8.2 \\\n    --hash=sha256:aa\n"
        "yt-dlp==2026.12.12 \\\n    --hash=sha256:bb\n"
        "yt-dlp-ejs==0.9.0 \\\n    --hash=sha256:cc\n"
    )

    def test_finds_exact_package_not_prefix_match(self) -> None:
        self.assertEqual(release_tools.locked_version("yt-dlp", self.LOCK), "2026.12.12")
        self.assertEqual(release_tools.locked_version("yt-dlp-ejs", self.LOCK), "0.9.0")

    def test_name_normalisation(self) -> None:
        self.assertEqual(release_tools.locked_version("yt_dlp", self.LOCK), "2026.12.12")

    def test_missing_package(self) -> None:
        self.assertIsNone(release_tools.locked_version("requests", self.LOCK))

    def test_real_lockfile_pins_yt_dlp(self) -> None:
        text = (ROOT / "requirements.lock").read_text(encoding="utf-8")
        self.assertRegex(release_tools.locked_version("yt-dlp", text) or "", r"^\d{4}\.\d+\.\d+")


class IsNewerTests(unittest.TestCase):
    def test_compares_numerically_not_as_text(self) -> None:
        self.assertTrue(release_tools.is_newer("2027.1.5", "2026.12.12"))
        self.assertTrue(release_tools.is_newer("2026.12.20", "2026.12.12"))
        self.assertTrue(release_tools.is_newer("2026.12.12.1", "2026.12.12"))

    def test_zero_padding_is_ignored(self) -> None:
        self.assertFalse(release_tools.is_newer("2027.01.05", "2027.1.5"))

    def test_same_or_older_is_not_newer(self) -> None:
        self.assertFalse(release_tools.is_newer("2026.12.12", "2026.12.12"))
        self.assertFalse(release_tools.is_newer("2026.11.1", "2026.12.12"))


class BumpPatchTests(unittest.TestCase):
    def test_bumps_both_files_consistently(self) -> None:
        init_text = (ROOT / "yt2mp3_app" / "__init__.py").read_text(encoding="utf-8")
        info_text = (ROOT / "version_info.txt").read_text(encoding="utf-8")
        new, new_init, new_info = release_tools.bump_patch(init_text, info_text)

        major, minor, patch = (int(p) for p in new.split("."))
        self.assertIn(f'__version__ = "{new}"', new_init)
        tuple_text = f"({major}, {minor}, {patch}, 0)"
        self.assertIn(f"filevers={tuple_text}", new_info)
        self.assertIn(f"prodvers={tuple_text}", new_info)
        self.assertIn(f"StringStruct('FileVersion', '{new}')", new_info)
        self.assertIn(f"StringStruct('ProductVersion', '{new}')", new_info)
        # Only the version changed.
        self.assertEqual(len(new_info.splitlines()), len(info_text.splitlines()))

    def test_example(self) -> None:
        init_text = '"""x"""\n\n__version__ = "1.3.0"\n'
        info_text = (
            "filevers=(1, 3, 0, 0),\nprodvers=(1, 3, 0, 0),\n"
            "StringStruct('FileVersion', '1.3.0'),\nStringStruct('ProductVersion', '1.3.0')\n"
        )
        new, new_init, new_info = release_tools.bump_patch(init_text, info_text)
        self.assertEqual(new, "1.3.1")
        self.assertEqual(new_init, '"""x"""\n\n__version__ = "1.3.1"\n')
        self.assertNotIn("1.3.0", new_info)
        self.assertNotIn("1, 3, 0, 0", new_info)

    def test_out_of_sync_version_info_is_an_error(self) -> None:
        with self.assertRaises(ValueError):
            release_tools.bump_patch('__version__ = "1.3.0"\n', "filevers=(1, 2, 0, 0)\n")


class Sha256SumsTests(unittest.TestCase):
    def test_format_matches_updater(self) -> None:
        from yt2mp3_app import updater

        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / updater.APP_ASSET
            exe.write_bytes(b"hello")
            text = release_tools.sha256sums([exe])
        self.assertEqual(
            updater._expected_hash(text, updater.APP_ASSET),
            "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824",
        )


if __name__ == "__main__":
    unittest.main()
