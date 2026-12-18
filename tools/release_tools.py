"""Helpers for the automatic yt-dlp release workflow (.github/workflows/yt-dlp-release.yml).

    python tools/release_tools.py locked-version yt-dlp       # version pinned in requirements.lock
    python tools/release_tools.py latest-version yt-dlp       # newest stable version on PyPI
    python tools/release_tools.py is-newer 2026.1.5 2025.12.31  # prints true/false
    python tools/release_tools.py bump-patch                  # 1.3.0 -> 1.3.1 in __init__.py and version_info.txt
    python tools/release_tools.py sha256sums FILE...          # print a SHA256SUMS.txt for the given files

Standard library only, so it runs before any dependency is installed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCKFILE = ROOT / "requirements.lock"
INIT_FILE = ROOT / "yt2mp3_app" / "__init__.py"
VERSION_INFO = ROOT / "version_info.txt"

_INIT_RE = re.compile(r'^(__version__\s*=\s*")(\d+)\.(\d+)\.(\d+)(")', re.MULTILINE)


def locked_version(package: str, lock_text: str) -> str | None:
    """Return the version of `package` pinned in a pip/uv lockfile, or None."""
    name = "[-_.]+".join(re.escape(part) for part in re.split(r"[-_.]+", package))
    match = re.search(rf"^{name}==([^\s\\;]+)", lock_text, re.MULTILINE | re.IGNORECASE)
    return match.group(1) if match else None


def latest_pypi_version(package: str) -> str:
    """Newest non-yanked, non-pre-release version on PyPI."""
    request = urllib.request.Request(
        f"https://pypi.org/pypi/{package}/json", headers={"Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.loads(response.read().decode("utf-8"))
    return str(data["info"]["version"])


def version_key(version: str) -> tuple[int, ...]:
    """'2026.01.05' and '2026.1.5' -> (2026, 1, 5). Non-numeric suffixes are ignored."""
    parts = []
    for piece in version.strip().split("."):
        match = re.match(r"\d+", piece)
        if not match:
            break
        parts.append(int(match.group()))
    return tuple(parts)


def is_newer(candidate: str, current: str) -> bool:
    return version_key(candidate) > version_key(current)


def bump_patch(init_text: str, version_info_text: str) -> tuple[str, str, str]:
    """Return (new_version, new_init_text, new_version_info_text)."""
    match = _INIT_RE.search(init_text)
    if not match:
        raise ValueError("__version__ = \"X.Y.Z\" not found in yt2mp3_app/__init__.py")
    major, minor, patch = (int(match.group(i)) for i in (2, 3, 4))
    old = f"{major}.{minor}.{patch}"
    new = f"{major}.{minor}.{patch + 1}"
    new_init = _INIT_RE.sub(rf"\g<1>{new}\g<5>", init_text, count=1)

    old_tuple = f"({major}, {minor}, {patch}, 0)"
    new_tuple = f"({major}, {minor}, {patch + 1}, 0)"
    text = version_info_text
    for key in ("filevers", "prodvers"):
        needle = f"{key}={old_tuple}"
        if needle not in text:
            raise ValueError(f"{needle} not found in version_info.txt")
        text = text.replace(needle, f"{key}={new_tuple}")
    for key in ("FileVersion", "ProductVersion"):
        needle = f"StringStruct('{key}', '{old}')"
        if needle not in text:
            raise ValueError(f"{needle} not found in version_info.txt")
        text = text.replace(needle, f"StringStruct('{key}', '{new}')")
    return new, new_init, text


def sha256sums(paths: list[Path]) -> str:
    """Same format as the existing releases: '<hash> *<name>' per line."""
    lines = []
    for path in paths:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        lines.append(f"{digest.hexdigest()} *{path.name}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("locked-version")
    p.add_argument("package")
    p = sub.add_parser("latest-version")
    p.add_argument("package")
    p = sub.add_parser("is-newer")
    p.add_argument("candidate")
    p.add_argument("current")
    sub.add_parser("bump-patch")
    p = sub.add_parser("sha256sums")
    p.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args(argv)

    if args.command == "locked-version":
        version = locked_version(args.package, LOCKFILE.read_text(encoding="utf-8"))
        if not version:
            print(f"{args.package} is not pinned in {LOCKFILE.name}", file=sys.stderr)
            return 1
        print(version)
    elif args.command == "latest-version":
        print(latest_pypi_version(args.package))
    elif args.command == "is-newer":
        print("true" if is_newer(args.candidate, args.current) else "false")
    elif args.command == "bump-patch":
        new, init_text, info_text = bump_patch(
            INIT_FILE.read_text(encoding="utf-8"), VERSION_INFO.read_text(encoding="utf-8")
        )
        INIT_FILE.write_text(init_text, encoding="utf-8")
        VERSION_INFO.write_text(info_text, encoding="utf-8")
        print(new)
    elif args.command == "sha256sums":
        sys.stdout.write(sha256sums(args.files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
