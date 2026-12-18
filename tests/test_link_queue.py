"""Tests for LinkQueue, which lets the GUI add links while a run is in progress."""

from __future__ import annotations

import threading
import unittest

from yt2mp3_app.core import LinkQueue

A = "https://youtu.be/aaaaaaaaaaa"
B = "https://youtu.be/bbbbbbbbbbb"
C = "https://youtu.be/ccccccccccc"


class LinkQueueTests(unittest.TestCase):
    def test_links_added_mid_run_are_processed_in_order(self) -> None:
        links = LinkQueue([A])
        self.assertEqual(links.next(), (A, 1, 1))
        self.assertEqual(links.add([B, C]), [B, C])
        self.assertEqual(links.next(), (B, 2, 3))
        self.assertEqual(links.next(), (C, 3, 3))
        self.assertIsNone(links.next())
        self.assertEqual(links.total, 3)

    def test_duplicates_in_the_same_run_are_ignored(self) -> None:
        links = LinkQueue([A, A, B])
        self.assertEqual(links.total, 2)
        links.next()
        self.assertEqual(links.add([A, B, C]), [C])
        self.assertIn(A, links)
        self.assertNotIn("https://youtu.be/ddddddddddd", links)

    def test_empty_queue_closes_and_refuses_late_links(self) -> None:
        links = LinkQueue([A])
        links.next()
        self.assertIsNone(links.next())
        self.assertTrue(links.closed)
        self.assertIsNone(links.add([B]))
        self.assertNotIn(B, links)

    def test_close_returns_links_that_never_started(self) -> None:
        links = LinkQueue([A, B, C])
        links.next()
        self.assertEqual(links.close(), [B, C])
        self.assertIsNone(links.next())
        self.assertIsNone(links.add(["https://youtu.be/ddddddddddd"]))
        self.assertEqual(links.total, 1)

    def test_no_link_is_lost_when_adding_races_with_the_worker(self) -> None:
        for _ in range(50):
            links = LinkQueue([A])
            taken: list[str] = []
            refused: list[str] = []
            urls = [f"https://youtu.be/{i:011d}" for i in range(200)]

            def worker() -> None:
                while (item := links.next()) is not None:
                    taken.append(item[0])

            thread = threading.Thread(target=worker)
            thread.start()
            for url in urls:
                if links.add([url]) is None:
                    refused.append(url)
            thread.join()
            self.assertEqual(sorted(taken[1:] + refused), sorted(urls))


if __name__ == "__main__":
    unittest.main()
