"""Check GitHub for a newer release and install it in place.

Windows won't let a running .exe be overwritten, but it can be renamed. So an
update downloads the new exe next to the current one, checks it against the
release's SHA256SUMS.txt, renames the running exe to "<name>.old", moves the
new one into its place and starts it. The new copy deletes the .old file on
startup.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import __version__

REPO = "Elad-Shadman/yt-to-mp3"
LATEST_RELEASE_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
APP_ASSET = "YT-to-MP3.exe"
SUMS_ASSET = "SHA256SUMS.txt"
USER_AGENT = f"YT2MP3/{__version__} (+https://github.com/{REPO})"
TIMEOUT = 15


class UpdateError(Exception):
    """An update couldn't be checked, downloaded or installed."""


@dataclass
class ReleaseInfo:
    version: str
    page_url: str
    notes: str = ""
    exe_url: str | None = None
    exe_size: int | None = None
    sums_url: str | None = None


# ----------------------------------------------------------------- versions
def parse_version(text: str) -> tuple[int, ...]:
    """'v1.2.0' -> (1, 2, 0). Pre-release suffixes are ignored."""
    match = re.match(r"\s*v?(\d+(?:\.\d+)*)", text or "")
    if not match:
        return ()
    parts = [int(p) for p in match.group(1).split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_newer(candidate: str, current: str = __version__) -> bool:
    new, old = parse_version(candidate), parse_version(current)
    return bool(new) and new > old


# ------------------------------------------------------------------ network
def _api_url() -> str:
    # Override for testing against a local server.
    return os.environ.get("YT2MP3_UPDATE_URL", "").strip() or LATEST_RELEASE_API


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _open(url: str, accept: str = "*/*"):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    context = _ssl_context() if url.startswith("https:") else None
    return urllib.request.urlopen(request, timeout=TIMEOUT, context=context)


def fetch_latest() -> ReleaseInfo:
    """Return the latest published release. Raises UpdateError on failure."""
    try:
        with _open(_api_url(), "application/vnd.github+json") as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", None) or exc
        raise UpdateError(f"Couldn't check for updates ({reason}).") from exc

    tag = str(data.get("tag_name") or "")
    if not parse_version(tag):
        raise UpdateError("The latest release has no version number.")
    info = ReleaseInfo(
        version=tag.lstrip("vV"),
        page_url=str(data.get("html_url") or RELEASES_PAGE),
        notes=str(data.get("body") or ""),
    )
    for asset in data.get("assets") or []:
        name = asset.get("name")
        if name == APP_ASSET:
            info.exe_url = asset.get("browser_download_url")
            info.exe_size = asset.get("size")
        elif name == SUMS_ASSET:
            info.sums_url = asset.get("browser_download_url")
    return info


def check_for_update(current: str = __version__) -> ReleaseInfo | None:
    """Return the newer release, or None when up to date."""
    info = fetch_latest()
    return info if is_newer(info.version, current) else None


# ----------------------------------------------------------------- install
def can_self_update() -> bool:
    """True when running as the packaged exe (not from source)."""
    return bool(getattr(sys, "frozen", False)) and sys.executable.lower().endswith(".exe")


def current_exe() -> Path:
    return Path(sys.executable).resolve()


def _expected_hash(sums_text: str, filename: str) -> str | None:
    for line in sums_text.splitlines():
        match = re.match(r"\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if match and match.group(2) == filename:
            return match.group(1).lower()
    return None


def download_update(
    info: ReleaseInfo,
    target_dir: Path,
    on_progress: Callable[[float | None], None] | None = None,
) -> Path:
    """Download and verify the new exe. Returns the path of the verified file."""
    if not info.exe_url or not info.sums_url:
        raise UpdateError("This release has no app download. Get it from the releases page.")

    try:
        with _open(info.sums_url) as response:
            sums_text = response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError) as exc:
        raise UpdateError(f"Couldn't download the checksum file ({exc}).") from exc
    expected = _expected_hash(sums_text, APP_ASSET)
    if not expected:
        raise UpdateError("The release's checksum file doesn't list the app.")

    partial = target_dir / f".{APP_ASSET}.download"
    digest = hashlib.sha256()
    try:
        with _open(info.exe_url) as response, open(partial, "wb") as out:
            total = int(response.headers.get("Content-Length") or info.exe_size or 0) or None
            done = 0
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if on_progress is not None:
                    on_progress(done / total * 100 if total else None)
    except (urllib.error.URLError, OSError) as exc:
        partial.unlink(missing_ok=True)
        raise UpdateError(f"The download failed ({exc}).") from exc

    if digest.hexdigest() != expected:
        partial.unlink(missing_ok=True)
        raise UpdateError("The downloaded file was damaged (checksum mismatch). Nothing was changed.")
    return partial


def swap_in(new_file: Path, exe: Path) -> Path:
    """Put new_file where exe is. Returns the renamed old exe."""
    old = exe.with_name(exe.name + ".old")
    try:
        old.unlink(missing_ok=True)
        os.replace(exe, old)  # allowed even while exe is running
    except OSError as exc:
        new_file.unlink(missing_ok=True)
        raise UpdateError(f"Can't replace the app in {exe.parent} ({exc}).") from exc
    try:
        os.replace(new_file, exe)
    except OSError as exc:
        os.replace(old, exe)  # put the original back
        new_file.unlink(missing_ok=True)
        raise UpdateError(f"Can't install the update ({exc}). The current version was kept.") from exc
    return old


def install_and_restart(new_file: Path) -> None:
    """Swap the exe and start the new version. The caller should then exit."""
    exe = current_exe()
    swap_in(new_file, exe)
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    env = dict(os.environ)
    # PyInstaller one-file builds: make the child unpack its own copy.
    env.pop("_MEIPASS2", None)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    subprocess.Popen([str(exe)], cwd=str(exe.parent), close_fds=True, creationflags=flags, env=env)


def cleanup_after_update() -> bool:
    """Delete the previous version left by an update. True if one was removed."""
    if not can_self_update():
        return False
    old = current_exe().with_name(current_exe().name + ".old")
    leftovers = [old, current_exe().with_name(f".{APP_ASSET}.download")]
    removed = False
    for path in leftovers:
        try:
            if path.exists():
                path.unlink()
                removed = True
        except OSError:
            pass  # the old process may still be closing; try next time
    return removed
