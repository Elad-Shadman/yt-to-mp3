"""Tests for song identification (offline: MusicBrainz responses are faked)."""

from __future__ import annotations

import unittest
import urllib.error

from yt2mp3_app import identify as ident
from yt2mp3_app.identify import (
    LookupUnavailable,
    MusicBrainzClient,
    choose_match,
    identify,
    parse_title,
)


def rec(title, artists, *, length=None, score=100, disambiguation="", releases=None, first=None):
    credits = []
    for i, name in enumerate(artists):
        credits.append({"name": name, "artist": {"name": name, "sort-name": name}, "joinphrase": " & " if i < len(artists) - 1 else ""})
    return {
        "id": f"id-{title}-{artists[0]}",
        "title": title,
        "score": score,
        "length": length,
        "disambiguation": disambiguation,
        "artist-credit": credits,
        "first-release-date": first,
        "releases": releases or [],
    }


def release(title, *, kind="Album", secondary=(), date="2000", status="Official", group_title=None, rg="rg1"):
    return {
        "title": title,
        "status": status,
        "date": date,
        "release-group": {"id": rg, "title": group_title or title, "primary-type": kind, "secondary-types": list(secondary)},
        "media": [{"track": [{"number": "3"}]}],
    }


class ParseTitleTests(unittest.TestCase):
    def check(self, raw, artist, title, uploader=None):
        guess = parse_title(raw, uploader)
        self.assertEqual((guess.artist, guess.title), (artist, title), raw)

    def test_common_decorations(self) -> None:
        self.check("Rick Astley - Never Gonna Give You Up (Official Video) (4K Remaster)", "Rick Astley", "Never Gonna Give You Up")
        self.check("Queen – Bohemian Rhapsody (Official Video Remastered)", "Queen", "Bohemian Rhapsody")
        self.check("Ed Sheeran - Shape of You [Official Video] | Lyrics", "Ed Sheeran", "Shape of You")
        self.check("Imagine Dragons - Believer (Official Music Video)", "Imagine Dragons", "Believer")
        self.check("Artist - Song - Official Video", "Artist", "Song")
        self.check("Artist - Song (Lyrics)", "Artist", "Song")
        self.check("Artist - Song [HD]", "Artist", "Song")

    def test_features_removed(self) -> None:
        self.check("Luis Fonsi - Despacito ft. Daddy Yankee", "Luis Fonsi", "Despacito")
        self.check("Daft Punk - Get Lucky (Official Audio) ft. Pharrell Williams, Nile Rodgers", "Daft Punk", "Get Lucky")
        self.check("A - B (feat. C)", "A", "B")

    def test_versions_kept(self) -> None:
        self.check("Nirvana - Smells Like Teen Spirit (Live at Reading 1992)", "Nirvana", "Smells Like Teen Spirit (Live at Reading 1992)")
        self.check("Artist - Song (Acoustic)", "Artist", "Song (Acoustic)")

    def test_no_artist_in_title(self) -> None:
        guess = parse_title("Never Gonna Give You Up", "Rick Astley - Topic")
        self.assertIsNone(guess.artist)
        self.assertEqual(guess.uploader_artist, "Rick Astley")
        self.assertEqual(guess.display_name, "Never Gonna Give You Up")
        self.assertEqual(parse_title("x", "ImagineDragonsVEVO").uploader_artist, "ImagineDragons")

    def test_hebrew(self) -> None:
        self.check("עומר אדם - תגידו לה (Official Video)", "עומר אדם", "תגידו לה")


class ChooseMatchTests(unittest.TestCase):
    def choose(self, recordings, title="Despacito", artist="Luis Fonsi", duration=229, raw=None):
        return choose_match(recordings, title=title, artist=artist, duration=duration, raw_title=raw or f"{artist} - {title}")

    def test_picks_original_album(self) -> None:
        recs = [
            rec("Never Gonna Give You Up", ["Rick Astley"], length=213000, first="2009",
                releases=[release("Top Hits of the 80s", secondary=["Compilation"], date="2009", rg="comp")]),
            rec("Never Gonna Give You Up", ["Rick Astley"], length=213000, first="1987",
                releases=[release("Whenever You Need Somebody", date="1987", rg="orig")]),
        ]
        m = self.choose(recs, title="Never Gonna Give You Up", artist="Rick Astley", duration=213)
        self.assertEqual((m.album, m.year, m.release_group_id), ("Whenever You Need Somebody", "1987", "orig"))
        self.assertEqual(m.display_name, "Rick Astley - Never Gonna Give You Up")
        self.assertTrue(m.cover_url.endswith("/release-group/orig/front-500"))

    def test_rejects_sequel_parody_and_remix(self) -> None:
        recs = [
            rec("Despacito 2", ["Luis Fonsi"], length=229000),
            rec("Despacito", ["SiIvaGunner", "Luis Fonsi"], length=229000),
            rec("Despacito (Crude Intentions Bootleg)", ["Luis Fonsi"], length=229000),
            rec("Despacito", ["Luis Fonsi"], length=229000, disambiguation="remix"),
        ]
        self.assertIsNone(self.choose(recs))

    def test_feat_in_candidate_and_long_video_ok(self) -> None:
        recs = [rec("Despacito (feat. Daddy Yankee)", ["Luis Fonsi", "Daddy Yankee"], length=229000,
                    releases=[release("VIDA")])]
        m = self.choose(recs, duration=282)  # music video is ~50s longer
        self.assertIsNotNone(m)
        self.assertEqual(m.artist, "Luis Fonsi & Daddy Yankee")

    def test_length_too_different(self) -> None:
        recs = [rec("Despacito", ["Luis Fonsi"], length=229000)]
        self.assertIsNone(self.choose(recs, duration=600))

    def test_live_only_when_asked(self) -> None:
        recs = [
            rec("Smells Like Teen Spirit", ["Nirvana"], length=280000, disambiguation="live, Reading 1992", releases=[release("Live at Reading", secondary=["Live"], rg="live")]),
            rec("Smells Like Teen Spirit", ["Nirvana"], length=301000, releases=[release("Nevermind", rg="studio")]),
        ]
        studio = self.choose(recs, title="Smells Like Teen Spirit", artist="Nirvana", duration=300)
        self.assertEqual(studio.album, "Nevermind")
        live = self.choose(recs, title="Smells Like Teen Spirit (Live at Reading 1992)", artist="Nirvana",
                           duration=280, raw="Nirvana - Smells Like Teen Spirit (Live at Reading 1992)")
        self.assertEqual(live.album, "Live at Reading")

    def test_album_uses_release_group_title(self) -> None:
        recs = [rec("bad guy", ["Billie Eilish"], length=194000,
                    releases=[release("ホエン・ウィー・オール", group_title="WHEN WE ALL FALL ASLEEP, WHERE DO WE GO?")])]
        m = self.choose(recs, title="bad guy", artist="Billie Eilish", duration=200)
        self.assertEqual(m.album, "WHEN WE ALL FALL ASLEEP, WHERE DO WE GO?")


class FakeClient(MusicBrainzClient):
    def __init__(self, results):
        super().__init__(opener=lambda url: {})
        self.results = results
        self.queries = []

    def search_recordings(self, title, artist):
        self.queries.append((title, artist))
        return self.results.get((title, artist), [])


class IdentifyFlowTests(unittest.TestCase):
    def test_uses_channel_when_title_has_no_artist(self) -> None:
        client = FakeClient({("Never Gonna Give You Up", "Rick Astley"): [rec("Never Gonna Give You Up", ["Rick Astley"], length=213000)]})
        guess, match = identify("Never Gonna Give You Up", "Rick Astley - Topic", 213, client)
        self.assertEqual(match.display_name, "Rick Astley - Never Gonna Give You Up")

    def test_swapped_title(self) -> None:
        client = FakeClient({("Believer", "Imagine Dragons"): [rec("Believer", ["Imagine Dragons"], length=204000)]})
        _, match = identify("Believer - Imagine Dragons", "Some Lyrics Channel", 204, client)
        self.assertEqual(match.display_name, "Imagine Dragons - Believer")

    def test_not_found_keeps_clean_title(self) -> None:
        guess, match = identify("Me at the zoo", "jawed", 19, FakeClient({}))
        self.assertIsNone(match)
        self.assertEqual(guess.display_name, "Me at the zoo")

    def test_server_busy_raises_lookup_unavailable_and_cools_down(self) -> None:
        calls = []

        def busy(url):
            calls.append(url)
            raise urllib.error.HTTPError(url, 503, "busy", {}, None)

        client = MusicBrainzClient()
        client._fetch_json_once = busy  # type: ignore[method-assign]
        old = MusicBrainzClient._unavailable_until
        try:
            MusicBrainzClient._unavailable_until = 0.0
            with self.assertRaises(LookupUnavailable):
                identify("A - B", None, None, client)
            with self.assertRaises(LookupUnavailable):
                identify("C - D", None, None, client)
            self.assertEqual(len(calls), 1)  # second song didn't hit the server
        finally:
            MusicBrainzClient._unavailable_until = old

    def test_query_escaping(self) -> None:
        self.assertEqual(ident._quote('AC/DC "x"'), '"AC\\/DC \\"x\\""')


if __name__ == "__main__":
    unittest.main()
