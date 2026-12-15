from pathlib import Path
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "tests/fixtures/bf-demo.csv"
DECODER = os.getenv("FLIGHTLOG_TEST_DECODER")


class TestCLI(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.db = self.root / "test.sqlite3"

    def run_cmd(self, *args):
        return subprocess.run([sys.executable, str(ROOT/"flightlog.py"), "--db", str(self.db), *map(str, args)],
                              cwd=self.root, capture_output=True, encoding="utf-8",
                              env={**os.environ, "PYTHONIOENCODING": "cp1252"})

    def checked(self, *args):
        p = self.run_cmd(*args)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_demo_evidence_and_dedup(self):
        r = self.checked("analyze", DEMO, "--firmware-version", "4.5.3")
        self.assertEqual((r["rows"], r["sample_rate_hz_estimate"], r["signals"]["amperageLatest"]["max"]), (8, 500, 14))
        self.assertAlmostEqual(r["signals"]["vbatLatest"]["min"], 15.3)
        self.assertEqual(r["tracking_error"]["roll"]["peak_abs_error"], 16)
        self.assertEqual(r["tracking_error"]["roll"]["peak_at_s"], 0.006)
        self.assertNotIn("pitch", r["tracking_error"])
        self.assertNotIn("GPS", json.dumps(r["signals"]))
        self.assertEqual(r["version_source"], "user_declared")
        self.assertEqual(r["cli"]["commands"], ["version", "status", "diff all"])
        self.checked("analyze", DEMO, "--firmware-version", "4.5.3")
        self.assertEqual(len(self.checked("cases")), 1)

    def test_reject_unspecified_firmware_and_unsupported(self):
        self.assertEqual(self.run_cmd("analyze", DEMO, "--firmware", "inav").returncode, 2)
        self.assertEqual(self.run_cmd("analyze", DEMO, "--firmware-version", "arbitrary shell text").returncode, 2)

    def test_unknown_and_conflicting_time(self):
        src = self.root / "bare.csv"
        src.write_text("time,gyroADC[0]\n0,12\n3,14\n", encoding="utf-8")
        self.assertEqual(self.run_cmd("analyze", src).returncode, 2)
        self.assertEqual(self.run_cmd("analyze", DEMO, "--csv-time-unit", "s").returncode, 2)
        self.assertEqual(self.checked("analyze", src, "--csv-time-unit", "ms")["duration_s"], 0.003)

    def test_knowledge_revision(self):
        note = self.root / "note.md"
        note.write_text("示例案例：测试振动", encoding="utf-8")
        argv = ("kb-add", "case.test", "测试条目", note, "--firmware", "bf", "--firmware-range", "4.5.x", "--source-id", "bf-decoder")
        self.assertEqual(self.checked(*argv)["revision"], 1)
        self.assertEqual(self.checked(*argv)["revision"], 2)
        self.assertEqual(len(self.checked("kb-search", "振动", "--firmware", "bf")), 2)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 2)

    @unittest.skipUnless(DECODER, "需要 FLIGHTLOG_TEST_DECODER 指向官方工具")
    def test_genuine_blackbox_decode_with_synthetic_frames(self):
        def varuint(n):
            b = bytearray()
            while n > 127:
                b.append((n & 127) | 128)
                n >>= 7
            return bytes(b) + bytes([n])

        src = self.root / "synthetic.bbl"
        header = (
            b"H Product:Blackbox flight data recorder by Nicholas Sherlock\n"
            b"H Data version:2\n"
            b"H Firmware type:Betaflight\n"
            b"H Firmware revision:Betaflight 4.5.3 (synthetic test)\n"
            b"H Field I name:loopIteration,time,motor[0]\n"
            b"H Field I signed:0,0,0\n"
            b"H Field I predictor:0,0,0\n"
            b"H Field I encoding:1,1,1\n"
        )
        frames = b"".join(b"I" + varuint(i) + varuint(10000+i*2000) + varuint(100+i*10) for i in range(8))
        src.write_bytes(header + frames + b"E\xffEnd of log\x00")
        result = self.checked("analyze", src, "--decoder", DECODER)
        self.assertEqual(result["parser"], "blackbox_decode")
        self.assertEqual(result["firmware_version"], "4.5.3")
        self.assertEqual(result["version_source"], "blackbox_header")
        self.assertEqual(result["rows"], 8)
        self.assertEqual(result["signals"]["motor[0]"]["max"], 170)
        self.assertEqual(self.run_cmd("analyze", src, "--decoder", DECODER, "--firmware-version", "4.5.2").returncode, 2)


if __name__ == "__main__":
    unittest.main()
