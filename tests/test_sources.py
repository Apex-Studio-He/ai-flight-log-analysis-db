import json
import sqlite3
import unittest
from unittest.mock import patch

from flightdiag import sources


class Sources(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.cfg = dict(online=True, search_key="sentinelAuth", api_key="sentinelModel")

    @patch("flightdiag.sources.fetch")
    def test_cache_projection(self, fetch):
        fetch.return_value = {
            "web": {
                "results": [
                    dict(
                        url="https://example.org/?q=token",
                        title=self.cfg["search_key"],
                        description=self.cfg["api_key"],
                    )
                ]
            }
        }
        result = sources.cached(self.conn, "search", "private query", self.cfg)
        self.assertEqual(result[1], "network")
        self.assertNotIn("sentinel", json.dumps(result))
        self.assertNotIn("private query", str(list(self.conn.iterdump())))
        self.assertNotIn("sentinel", str(list(self.conn.iterdump())))
        self.cfg["online"] = False
        self.assertEqual(sources.cached(self.conn, "search", "private query", self.cfg)[1], "cache")
        self.conn.execute("UPDATE public_cache SET fetched=0")
        self.assertIsNone(sources.cached(self.conn, "search", "private query", self.cfg)[0])
        fetch.assert_called_once()

    @patch("flightdiag.sources.fetch", side_effect=TimeoutError)
    def test_offline_and_timeout(self, fetch):
        self.cfg["online"] = False
        sources.cached(self.conn, "params", sources.AP, self.cfg)
        fetch.assert_not_called()
        self.cfg["online"] = True
        self.assertEqual(sources.cached(self.conn, "params", sources.AP, self.cfg)[1], "unavailable")

    def test_metadata(self):
        raw = {"ATC_": {"ATC_RAT_RLL_P": {"Range": {"low": "0", "high": "0.35"}, "ReadOnly": True}}}
        self.assertEqual(sources.project(raw, "params"), raw["ATC_"])
        self.assertEqual(
            sources.project([dict(name="x.txt", type="file", sha="ab", html_url="u")], "presets")[0][
                "sha"
            ],
            "ab",
        )
