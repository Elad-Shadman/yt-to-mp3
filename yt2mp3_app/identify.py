"""Identify songs by their YouTube title using the MusicBrainz database.

The YouTube title ("Rick Astley - Never Gonna Give You Up (Official Video) (4K
Remaster)") is cleaned up and split into artist and title, then looked up on
MusicBrainz. A match is accepted only when the title and artist clearly agree
(and the length is close), so an unknown video keeps a cleaned-up version of
its own title rather than getting someone else's song name.
"""

from __future__ import annotations

import json
import re
import ssl
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Callable

from . import __version__

MUSICBRAINZ_URL = "https://musicbrainz.org/ws/2/recording"
COVER_ART_URL = "https://coverartarchive.org/release-group/{id}/front-500"
USER_AGENT = f"YT2MP3/{__version__} ( https://github.com/Elad-Shadman/yt-to-mp3 )"
REQUEST_TIMEOUT = 10
MIN_INTERVAL = 1.1  # MusicBrainz allows one request per second per client
MAX_LENGTH_DIFF = 90  # seconds; music videos often have an intro/outro or skit
COOLDOWN_AFTER_FAILURE = 60  # seconds to stop asking after MusicBrainz is unreachable


class LookupUnavailable(Exception):
    """MusicBrainz couldn't be reached (offline, busy, or cooling down)."""

    def __init__(self, message: str, *, cooldown: bool = False) -> None:
        super().__init__(message)
        self.cooldown = cooldown  # True = skipped because of an earlier failure

# Words that mark a bracketed part, or a "| ..." part, as YouTube decoration.
_JUNK_WORDS = (
    r"official|video|audio|lyrics?|lyric video|visuali[sz]er|music video|mv|m/v|"
    r"hd|hq|4k|8k|1080p|720p|remaster(?:ed)?|clip|explicit|clean|color coded|"
    r"full song|full version|high quality|with lyrics|subtitulado|letra|"
    r"out now|premiere|stream|download|free download|prod\..*"
)
_BRACKETS = re.compile(r"\s*[\(\[\{【「『]([^\)\]\}】」』]*)[\)\]\}】」』]")
_JUNK_RE = re.compile(rf"^\s*(?:{_JUNK_WORDS})\b", re.IGNORECASE)
_JUNK_ANYWHERE = re.compile(rf"\b(?:{_JUNK_WORDS})\b", re.IGNORECASE)
_FEAT_RE = re.compile(r"\s+(?:\(|\[)?\s*(?:feat\.?|ft\.?|featuring)\s+[^\)\]]*[\)\]]?", re.IGNORECASE)
_SEPARATORS = re.compile(r"\s+[-–—~]{1,2}\s+|\s*[–—]\s*")
_CHANNEL_NOISE = re.compile(r"\s*(?:-\s*topic|vevo|official|music|\bTV\b)\s*$", re.IGNORECASE)
_VERSION_WORDS = (
    "live", "remix", "acoustic", "cover", "instrumental", "karaoke", "demo", "edit", "mix",
    "version", "unplugged", "sped up", "slowed", "bootleg", "rework", "mashup", "extended",
    "reprise", "dub", "vip", "flip", "rerecorded", "re-recorded", "nightcore", "8d",
)


@dataclass
class TitleGuess:
    """What the YouTube title says, cleaned up."""

    title: str
    artist: str | None  # from "Artist - Title"; None if the title had no artist
    uploader_artist: str | None  # channel name, cleaned (fallback artist)

    @property
    def display_name(self) -> str:
        artist = self.artist
        return f"{artist} - {self.title}" if artist else self.title


@dataclass
class SongMatch:
    """A recording found on MusicBrainz."""

    title: str
    artist: str
    album: str | None = None
    album_artist: str | None = None
    year: str | None = None
    track_number: int | None = None
    recording_id: str | None = None
    release_group_id: str | None = None

    @property
    def display_name(self) -> str:
        return f"{self.artist} - {self.title}"

    @property
    def cover_url(self) -> str | None:
        if not self.release_group_id:
            return None
        return COVER_ART_URL.format(id=self.release_group_id)


# ------------------------------------------------------------------ titles
def _strip_junk_brackets(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        inner = match.group(1)
        if _JUNK_RE.search(inner) or (_JUNK_ANYWHERE.search(inner) and not _has_version_word(inner)):
            return ""
        return match.group(0)

    previous = None
    while previous != text:
        previous, text = text, _BRACKETS.sub(replace, text)
    return text


def _has_version_word(text: str) -> bool:
    lowered = text.lower()
    return any(re.search(rf"\b{re.escape(word)}\b", lowered) for word in _VERSION_WORDS)


def _tidy(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^[\s\-–—|:~\"'“”]+|[\s\-–—|:~\"'“”]+$", "", text)
    return text.strip()


def clean_channel_name(uploader: str | None) -> str | None:
    if not uploader:
        return None
    name = _CHANNEL_NOISE.sub("", uploader.strip())
    name = re.sub(r"(?i)vevo$", "", name).strip()
    return name or None


def parse_title(raw_title: str, uploader: str | None = None) -> TitleGuess:
    """Split a YouTube title into (artist, title) and drop decoration."""
    text = unicodedata.normalize("NFKC", raw_title or "").strip()
    text = _strip_junk_brackets(text)

    # "Artist - Song | Official Video" / "Song | Artist Records"
    if "|" in text:
        parts = [p for p in text.split("|")]
        kept = [p for p in parts if not _JUNK_ANYWHERE.search(p) or _SEPARATORS.search(p)]
        text = (kept or parts)[0]

    # Trailing decoration without brackets: "Song - Official Video"
    text = re.sub(rf"\s+[-–—]\s+(?:{_JUNK_WORDS})(?:\s+\w+)?\s*$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"(?i)\s+(?:official\s+)?(?:music\s+)?video\s*$", "", text)

    artist: str | None = None
    pieces = _SEPARATORS.split(text, maxsplit=1)
    if len(pieces) == 2 and pieces[0].strip() and pieces[1].strip():
        artist, text = pieces[0], pieces[1]

    title = _tidy(_FEAT_RE.sub("", text))
    if artist is not None:
        artist = _tidy(_FEAT_RE.sub("", artist)) or None
    title = title.strip("\"'“”") or _tidy(raw_title or "")
    return TitleGuess(title=title, artist=artist, uploader_artist=clean_channel_name(uploader))


# --------------------------------------------------------------- matching
def normalize(text: str | None) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower().replace("’", "'").replace("&", " and ")
    text = re.sub(r"\bthe\b", " ", text)
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _similar(a: str | None, b: str | None) -> float:
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    return SequenceMatcher(None, na, nb).ratio()


def base_title(text: str) -> str:
    """Title without "(feat. X)", brackets or "- Remastered" style suffixes."""
    text = _FEAT_RE.sub("", text or "")
    text = _BRACKETS.sub("", text)
    text = re.sub(r"\s+[-–—]\s+.*$", "", text)
    return normalize(text)


def _title_matches(guess: str, candidate: str) -> bool:
    # Exact after normalising, so "Despacito" never matches "Despacito 2".
    a, b = base_title(guess), base_title(candidate)
    return bool(a) and a == b


_HARMLESS_BRACKET = re.compile(
    r"^\s*(?:(?:\d{4}\s+)?(?:digital(?:ly)?\s+)?remaster(?:ed)?(?:\s+\d{4})?(?:\s+version)?|"
    r"mono|stereo|single version|album version|original(?: mix| version)?|explicit|clean|"
    r"feat\.?.*|ft\.?.*|featuring.*|with .*)\s*$",
    re.IGNORECASE,
)


def _extra_brackets(candidate: str, raw_title: str) -> bool:
    """True if the candidate has a bracketed part the YouTube title lacks."""
    raw = normalize(raw_title)
    for inner in _BRACKETS.findall(candidate or ""):
        if _HARMLESS_BRACKET.match(inner):
            continue
        if normalize(inner) and normalize(inner) not in raw:
            return True
    return False


def version_words(text: str) -> set[str]:
    lowered = (text or "").lower()
    return {w for w in _VERSION_WORDS if re.search(rf"\b{re.escape(w)}\b", lowered)}


def _artist_names(recording: dict[str, Any]) -> list[str]:
    names = []
    for credit in recording.get("artist-credit") or []:
        artist = credit.get("artist") or {}
        for value in (credit.get("name"), artist.get("name"), artist.get("sort-name")):
            if value:
                names.append(value)
    return names


def _credit_string(recording: dict[str, Any]) -> str:
    parts = []
    for credit in recording.get("artist-credit") or []:
        parts.append((credit.get("name") or (credit.get("artist") or {}).get("name") or "") + (credit.get("joinphrase") or ""))
    return "".join(parts).strip()


def _split_artists(text: str) -> list[str]:
    return [p for p in re.split(r"\s*(?:,|&|\band\b|\bx\b|\bvs\.?|/|\+)\s*", text, flags=re.IGNORECASE) if p.strip()]


def _artist_matches(guess: str, recording: dict[str, Any]) -> bool:
    credit = _credit_string(recording)
    if _similar(guess, credit) >= 0.9:
        return True
    credits = recording.get("artist-credit") or []
    wanted = _split_artists(guess)
    if not credits or not wanted:
        return False
    first = credits[0]
    first_names = [first.get("name"), (first.get("artist") or {}).get("name"), (first.get("artist") or {}).get("sort-name")]
    # The main artist must be the one the title names first, so a parody
    # channel that credits the original artist last doesn't match.
    if not any(_similar(wanted[0], n) >= 0.85 for n in first_names if n):
        return False
    names = _artist_names(recording)
    return all(any(_similar(w, n) >= 0.85 for n in names) for w in wanted)


def _release_rank(release: dict[str, Any]) -> tuple[int, int, int, str]:
    group = release.get("release-group") or {}
    primary = (group.get("primary-type") or "").lower()
    secondary = [s.lower() for s in group.get("secondary-types") or []]
    official = 0 if (release.get("status") or "").lower() == "official" else 1
    type_rank = {"album": 0, "ep": 1, "single": 2}.get(primary, 3)
    extra = 1 if secondary else 0  # compilations, live albums, soundtracks
    return (extra, official, type_rank, release.get("date") or "9999")


def _pick_release(recording: dict[str, Any]) -> dict[str, Any] | None:
    releases = recording.get("releases") or []
    return min(releases, key=_release_rank) if releases else None


def _track_number(release: dict[str, Any]) -> int | None:
    for medium in release.get("media") or []:
        for track in medium.get("track") or []:
            try:
                return int(str(track.get("number")).strip())
            except (TypeError, ValueError):
                return None
    return None


def choose_match(
    recordings: list[dict[str, Any]],
    *,
    title: str,
    artist: str,
    duration: float | None,
    raw_title: str = "",
) -> SongMatch | None:
    """Pick the best recording that clearly matches, or None."""
    wanted_versions = version_words(raw_title or title)
    best: tuple[tuple[Any, ...], dict[str, Any]] | None = None
    for rec in recordings:
        if int(rec.get("score") or 0) < 60:
            continue
        if not _title_matches(title, rec.get("title") or ""):
            continue
        if not _artist_matches(artist, rec):
            continue
        length_ms = rec.get("length")
        diff = abs(length_ms / 1000 - duration) if (length_ms and duration) else None
        if diff is not None and diff > MAX_LENGTH_DIFF:
            continue
        # A remix/live/cover only matches when the YouTube title asks for one.
        if _extra_brackets(rec.get("title") or "", raw_title or title):
            continue
        found_versions = version_words(f"{rec.get('title')} {rec.get('disambiguation')}")
        if found_versions != wanted_versions and not (wanted_versions and wanted_versions & found_versions):
            continue
        release = _pick_release(rec)
        rank = (
            0 if release is not None else 1,
            _release_rank(release)[:3] if release else (9, 9, 9),
            (rec.get("first-release-date") or "9999")[:4],
            round(diff / 5) if diff is not None else 3,
        )
        if best is None or rank < best[0]:
            best = (rank, rec)

    if best is None:
        return None
    rec = best[1]
    release = _pick_release(rec)
    group = (release or {}).get("release-group") or {}
    year = (rec.get("first-release-date") or (release or {}).get("date") or "")[:4] or None
    # The release-group title is the album's main name; a release title can be
    # a regional edition (e.g. a Japanese-script title).
    album = (group.get("title") or (release or {}).get("title")) if release else None
    return SongMatch(
        title=rec.get("title") or title,
        artist=_credit_string(rec) or artist,
        album=album,
        album_artist=_credit_string(release) if release and release.get("artist-credit") else None,
        year=year if year and year.isdigit() else None,
        track_number=_track_number(release) if release else None,
        recording_id=rec.get("id"),
        release_group_id=group.get("id"),
    )


# ---------------------------------------------------------------- network
_LUCENE_SPECIAL = re.compile(r'([+\-!(){}\[\]^"~*?:\\/]|&&|\|\|)')


def _quote(text: str) -> str:
    return '"' + _LUCENE_SPECIAL.sub(r"\\\1", text) + '"'


class MusicBrainzClient:
    """Tiny, rate-limited MusicBrainz search client (no API key needed)."""

    _lock = threading.Lock()
    _last_request = 0.0
    _unavailable_until = 0.0

    def __init__(self, opener: Callable[[str], dict[str, Any]] | None = None) -> None:
        self._opener = opener or self._fetch_json

    @staticmethod
    def _ssl_context() -> ssl.SSLContext:
        try:
            import certifi

            return ssl.create_default_context(cafile=certifi.where())
        except Exception:
            return ssl.create_default_context()

    def _fetch_json(self, url: str) -> dict[str, Any]:
        if time.monotonic() < MusicBrainzClient._unavailable_until:
            raise LookupUnavailable("MusicBrainz is busy; skipping lookups for a minute", cooldown=True)
        try:
            return self._fetch_json_once(url)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            MusicBrainzClient._unavailable_until = time.monotonic() + COOLDOWN_AFTER_FAILURE
            reason = getattr(exc, "reason", None) or exc
            raise LookupUnavailable(f"couldn't reach MusicBrainz ({reason})") from exc

    def _fetch_json_once(self, url: str) -> dict[str, Any]:
        with MusicBrainzClient._lock:
            wait = MusicBrainzClient._last_request + MIN_INTERVAL - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            MusicBrainzClient._last_request = time.monotonic()
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        delays = (1.5, 3)
        for attempt in range(len(delays) + 1):
            try:
                with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=self._ssl_context()) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                # 503 = "slow down" (or server busy): back off and retry.
                if exc.code in (502, 503, 504) and attempt < len(delays):
                    time.sleep(delays[attempt])
                    continue
                raise
        return {}

    def search_recordings(self, title: str, artist: str) -> list[dict[str, Any]]:
        query = f"recording:{_quote(title)} AND artist:{_quote(artist)}"
        url = f"{MUSICBRAINZ_URL}?{urllib.parse.urlencode({'query': query, 'fmt': 'json', 'limit': 100})}"
        data = self._opener(url)
        return list(data.get("recordings") or [])


def cover_exists(url: str) -> bool:
    """Check that the Cover Art Archive really has a front cover."""
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(
            request, timeout=REQUEST_TIMEOUT, context=MusicBrainzClient._ssl_context()
        ) as response:
            return 200 <= response.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def identify(
    raw_title: str,
    uploader: str | None,
    duration: float | None,
    client: MusicBrainzClient | None = None,
) -> tuple[TitleGuess, SongMatch | None]:
    """Return the cleaned title guess and, if found, the MusicBrainz match.

    Raises LookupUnavailable when MusicBrainz can't be reached; "not found"
    returns None.
    """
    guess = parse_title(raw_title, uploader)
    client = client or MusicBrainzClient()

    attempts: list[tuple[str, str]] = []
    if guess.artist:
        attempts.append((guess.title, guess.artist))
        attempts.append((guess.artist, guess.title))  # "Song - Artist" titles
    if guess.uploader_artist and (
        not guess.artist or normalize(guess.uploader_artist) != normalize(guess.artist)
    ):
        attempts.append((guess.title, guess.uploader_artist))

    for title, artist in attempts:
        if not title or not artist:
            continue
        recordings = client.search_recordings(_tidy(_BRACKETS.sub("", title)) or title, artist)
        match = choose_match(recordings, title=title, artist=artist, duration=duration, raw_title=raw_title)
        if match is not None:
            return guess, match
    return guess, None
