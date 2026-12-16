import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import flightlog
import history
import overview
import recordings


def log(fw="INAV", value=17):
    return (f"H Product:Blackbox flight data recorder by test\nH Data version:2\n"
            f"H Firmware revision:{fw} 7.1.2 (test) DEMO\n"
            f"H DeviceUID:12345\nH Craft name:PRIVATE\nH GPS:111\n"
            f"H rollPID:25,40,{value}\nI\0E\xffEnd of log\0").encode("latin1")


class HistoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / "tmp.db"
        self.conn = flightlog.db_open(self.db)
        self.addCleanup(self.conn.close)
        self.sample = json.loads((Path(__file__).parent / "fixtures/history.jsonl").read_text(encoding="utf8"))

    def load(self, *items):
        f = self.dir / "test.jsonl"
        f.write_text("\n".join(json.dumps(i) for i in items), encoding="utf8")
        return history.load_cases(self.conn, f, flightlog.FIRMWARES)

    def test_aliases_and_segments(self):
        for name in ("demo.TXT", "copy.BBL"):
            (self.dir / name).write_bytes(log()+log(value=30))
        (self.dir / "other.bfl").write_bytes(b"invalid")
        index = recordings.scan(self.conn, self.dir)
        self.assertEqual((index["new"], index["known"], len(index["skipped"])), (1, 1, 1))
        self.assertEqual(history.stats(self.conn)["segments"], 2)
        a = recordings.resolve(self.conn, "demo.TXT")
        b = recordings.resolve(self.conn, "copy.BBL", 2)
        self.assertEqual(a["config"], {"rollPID": "25,40,17"})
        self.assertEqual(recordings.compare(a,b)["changed"]["rollPID"], ["25,40,17", "25,40,30"])
        self.assertNotIn("PRIVATE", str(a))
        self.assertNotIn("12345", str(a))
        (self.dir / "demo.TXT").write_bytes(log("Betaflight"))
        recordings.scan(self.conn, self.dir)
        with self.assertRaises(ValueError):
            recordings.resolve(self.conn, "demo.TXT")
        self.assertEqual(recordings.resolve(self.conn, a["sha256"]), a)
        with self.assertRaises(ValueError):
            recordings.compare(a, dict(b, version="8.0.0"))

    def test_import_revision_and_rollback(self):
        obj = self.sample
        invalid = dict(obj, id="bad", events=[dict(obj["events"][0], kind="header")])
        with self.assertRaises(ValueError):
            self.load(obj, invalid)
        self.assertEqual(history.stats(self.conn)["current_history"], 0)
        self.assertEqual(self.load(obj)["created"], 1)
        self.assertEqual(self.load(obj)["unchanged"], 1)
        obj["status"] = "partial"
        self.assertEqual(self.load(obj)["updated"], 1)
        stats = history.stats(self.conn)
        self.assertEqual(stats["history_by_status"], {"partial": 1})
        self.assertEqual(stats["investigations"], 2)
        with self.assertRaises(ValueError):
            self.load(dict(obj, aircraft="other"))

    def test_similarity_isolated_and_current(self):
        case = self.sample
        other = dict(case, id="second", tags=["悬停"])
        self.load(case, other, dict(case, id="bf.test", firmware="bf"))
        found = history.similar(self.conn, case["id"], 5)["matches"]
        self.assertEqual([r["id"] for r in found], ["second"])
        self.assertEqual(found[0]["shared_tags"], ["悬停"])
        self.load(dict(other, tags=["回弹"]))
        self.assertEqual(history.similar(self.conn, case["id"], 5)["matches"], [])

    def test_link_and_html(self):
        (self.dir / "a.bbl").write_bytes(log())
        recordings.scan(self.conn, self.dir)
        obj = self.sample
        obj["events"].append(dict(kind="header", origin="local", note="<script>bad()</script>", log="a.bbl"))
        with self.assertRaises(ValueError):
            self.load(dict(obj,firmware="bf"))
        self.load(obj)
        dst = self.dir / "report.html"
        overview.report(self.conn,dst)
        html = dst.read_text(encoding="utf8")
        self.assertIn("a.bbl", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>bad()", html)
        with self.assertRaises(FileExistsError):
            overview.report(self.conn,dst)

    def test_upgrade_existing_database(self):
        legacy = self.dir / "legacy.db"
        with closing(sqlite3.connect(legacy)) as c:
            c.executescript("""
              CREATE TABLE sources (id TEXT PRIMARY KEY, ecosystem, title, url, license, verified_at);
              CREATE TABLE knowledge (id,revision,ecosystem,firmware_range,title,body,source_id,created_at,
                                      PRIMARY KEY(id,revision));
              CREATE TABLE cases (id INTEGER PRIMARY KEY,source_sha256,segment,firmware,firmware_version,
                                  version_source,ruleset,report_json,created_at);
              INSERT INTO cases (id, report_json) VALUES (1,'{"demo":true}');
              PRAGMA user_version=1;
            """)
        with closing(flightlog.db_open(legacy)) as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0],2)
            self.assertEqual(c.execute("SELECT report_json FROM cases").fetchone()[0], '{"demo":true}')
            self.assertEqual(history.stats(c)["current_history"],0)
