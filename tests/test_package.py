"""Smoke tests for the package itself: imports and version metadata."""

from __future__ import annotations

import importlib
import re
import unittest
from pathlib import Path

import yt2mp3_app

ROOT = Path(__file__).resolve().parent.parent


class PackageSmokeTests(unittest.TestCase):
    def test_modules_import(self) -> None:
        for name in ("core", "cli", "identify", "updater"):
            with self.subTest(module=name):
                importlib.import_module(f"yt2mp3_app.{name}")

    def test_gui_imports_when_tkinter_is_available(self) -> None:
        try:
            import tkinter  # noqa: F401
        except ImportError:
            self.skipTest("tkinter is not installed")
        importlib.import_module("yt2mp3_app.gui")

    def test_version_info_matches_package_version(self) -> None:
        """build.ps1 stamps the exe from version_info.txt, so it must match __version__."""
        version = yt2mp3_app.__version__
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        text = (ROOT / "version_info.txt").read_text(encoding="utf-8")
        parts = tuple(int(p) for p in version.split("."))
        tuple_text = "({}, {}, {}, 0)".format(*parts)
        self.assertIn(f"filevers={tuple_text}", text)
        self.assertIn(f"prodvers={tuple_text}", text)
        for key in ("FileVersion", "ProductVersion"):
            match = re.search(rf"StringStruct\('{key}', '([^']+)'\)", text)
            if match:
                with self.subTest(key=key):
                    self.assertEqual(match.group(1), version)


if __name__ == "__main__":
    unittest.main()
