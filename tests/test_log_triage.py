"""Stage C end-to-end regressions, no network or private recordings."""

import csv
import io
import json
import math
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_auto import Message, Reader, np
from test_flightpath import sample

import flightlog
from flightdiag import guards
from flightdiag.metrics import measure

DEMO = Path(__file__).parent / "fixtures/bf-demo.csv"


class Triage(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = self.root / "cases.db"
        self.csv = self.root / "wave.csv"
        self.bin = self.root / "copter.BIN"
        self.bin.write_bytes(b"\xa3\x95\x80\x80\x59FMT")

    def cli(self, *args):
        with redirect_stdout(io.StringIO()) as buf, redirect_stderr(io.StringIO()) as err:
            code = flightlog.main(["--db", str(self.db), *map(str, args)])
        self.assertEqual(code, 0, err.getvalue())
        return json.loads(buf.getvalue())

    def wave(self):
        with self.csv.open("w", newline="") as stream:
            w = csv.writer(stream)
            w.writerow(
                ["time (us)", "gyroUnfiltered[0]", "vbatLatest (V)", "setpoint[3]"]
                + [f"{k}[{i}] (deg/s)" for i in range(3) for k in ("gyroADC", "setpoint")]
                + [f"motor[{i}] (%)" for i in range(4)]
                + [f"{k}[{i}]" for k in ("rcCommand", "debug") for i in range(4)]
                + [f"axis{k}[{i}]" for k in "PIDF" for i in range(3)]
            )
            for i in range(2048):
                noise = sum(
                    (6 - j) * math.sin(2 * math.pi * f * i / 512)
                    for j, f in enumerate((100, 180, 66, 210, 32, 48))
                )
                target = 200 if 970 <= i < 1024 else 0
                actual = -40 if 1030 <= i < 1050 else target
                w.writerow(
                    [
                        round(i / 512 * 1e6),
                        noise,
                        15.6 if i >= 1536 else 16.8,
                        700 if i >= 1536 else 300,
                        actual,
                        target,
                        0,
                        0,
                        0,
                        0,
                        30,
                        30,
                        50,
                        100 if i >= 1920 else 30,
                    ]
                    + [1] * 20
                )

    def test_fft_multitone_hover_sag_motor_bias_and_release_across_blocks(self):
        self.wave()
        result = self.cli("analyze", self.csv, "--craft", "BF 5寸4S花飞")
        self.assertEqual(result["ruleset"], "bf-log-triage@2")
        for name in ("axisF[2]", "axisI[0]", "axisP[2]", "axisD[0]", "debug[3]", "rcCommand[3]"):
            self.assertEqual(result["signals"][name]["samples"], 2048)
        m = result["metrics"]
        spectrum = m["spectrum"]["roll"]
        self.assertEqual(spectrum["source"], "gyroUnfiltered[0]")
        self.assertEqual(spectrum["windows"], 4)
        self.assertEqual([round(p["hz"]) for p in spectrum["top5"]], [100, 180, 66, 210, 32])
        self.assertTrue(any(p["in_reference_band"] for p in spectrum["top5"]))
        self.assertEqual(m["estimated_cells"], 4)
        self.assertEqual(m["sag_per_cell_v"], 0.3)
        self.assertEqual(m["hover_pct"], 30)
        self.assertIn("within_prior", m["hover_comparison"])
        self.assertEqual(m["quad_balance"]["most_deviant_motor"], 3)
        self.assertEqual(m["quad_balance"]["span_pct"], 20)
        self.assertEqual(m["quad_balance"]["top_pct"], [0, 0, 0, 6.25])
        self.assertEqual(m["bounce_windows"][0]["start_s"], 2)
        self.assertEqual(m["bounce_windows"][0]["peak_deg_s"], 40)
        self.assertEqual(m["wash_windows"][0]["start_s"], 2)
        r = self.cli(
            "diagnose", "--offline", "--craft", "BF 5寸4S", "--log", self.csv, "--out", self.root
        )
        self.assertEqual(r["gate"]["level"], "HARDWARE_STOP")
        md = (Path(r["directory"]) / "report.md").read_text()
        for phrase in ("急停回弹", "参考带内", "触顶百分比"):
            self.assertIn(phrase, md)

    def test_4s_6s_conflict_gates_changes_even_at_16_8(self):
        r = self.cli("diagnose", "--offline", "--craft", "BF 5寸6S", "--log", DEMO)
        self.assertTrue(r["evidence"]["metrics"]["cell_conflict"])
        self.assertIn("4S", str(r["profile"]["conflicts"]))
        self.assertIn("6S", str(r["gate"]["reasons"]))
        self.assertFalse(r["approved"])
        self.assertNotIn("cli", r)

    def test_voltage_only_short_and_ambiguous(self):
        for voltage, expected in ((25.2, 6), (26.2, None), (0, None)):
            self.csv.write_text(f"time (ms),vbat (V)\n1,{voltage}\n")
            self.assertEqual(measure(self.csv)["estimated_cells"], expected)

    def test_verified_raw_scale_and_missing_values(self):
        self.csv.write_text("time (ms),gyroADC[0] (raw),setpoint[0],debug[3]\n0,300,100,1\n1,200,0,\n")
        self.assertEqual(
            measure(self.csv, scale=10)["sampling"]["tracking_error"]["roll"]["rms_error"], 20
        )
        self.assertEqual(measure(self.csv)["sampling"]["signals"]["debug[3]"]["samples"], 1)
        self.assertFalse(measure(self.csv)["sampling"]["tracking_error"])

    def test_raw_only_no_fabricated_angles_or_limits(self):
        self.csv.write_text(
            "time (ms),gyroADC[0],setpoint[0],motor[0],motor[1],motor[2],motor[3]\n"
            + "".join(f"{i},0,150,1200,1300,1200,1200\n" for i in range(1000))
        )
        m = measure(self.csv)
        self.assertFalse(m["sampling"]["tracking_error"])
        self.assertIsNone(m["hover_pct"])
        self.assertIsNone(m["quad_balance"]["top_pct"])
        self.assertEqual(m["quad_balance"]["scope"], "all")

    def test_gaps_do_not_create_false_windows(self):
        self.csv.write_text(
            "time (ms),gyroUnfilt[0]\n"
            + "".join(f"{i + (100 if i >= 250 else 0)},{i % 9}\n" for i in range(512))
        )
        m = measure(self.csv)
        self.assertFalse(m["spectrum"])
        self.assertEqual(m["skipped_gap_blocks"], 1)

    @unittest.skipUnless(os.getenv("FLIGHTLOG_TEST_DECODER"), "real decoder")
    def test_raw_header_console_only_and_diff_active_profile(self):
        path = self.root / "test.bfl"
        path.write_bytes(
            sample().replace(
                b"H Data version:2\n",
                b"H Data version:2\nH Craft name:PRIVATE\nH DeviceUID:hidden\nH looptime:125\nH vbatref:1680\nH dyn_notch_q:300\nH dterm_lpf1_dyn_hz:70,150\n",
            )
        )
        cfg = self.root / "diff.txt"
        cfg.write_text(
            "# Betaflight 4.5.3\nprofile 0\nset p_roll = 42\nprofile 1\nset p_roll = 40\nprofile 0\nsave\n"
        )
        r = self.cli("analyze", path, "--decoder", os.environ["FLIGHTLOG_TEST_DECODER"], "--config", cfg)
        self.assertEqual(r["backup"]["settings"]["p_roll"], "42")
        self.assertEqual(r["header"]["Craft name"], "PRIVATE")
        self.assertIn("4.5.3", r["header"]["Firmware revision"])
        self.assertNotIn("DeviceUID", r["header"])
        for k in ("rollPID", "looptime", "vbatref", "dyn_notch_q", "dterm_lpf1_dyn_hz", "dshot_bidir"):
            self.assertIn(k, r["parameters"])
        with closing(sqlite3.connect(self.db)) as db:
            blob = db.execute("select report_json from cases").fetchone()[0]
            self.assertNotIn("PRIVATE", blob)
            self.assertNotIn("backup", blob)
        r = self.cli(
            "diagnose",
            "--craft",
            "BF 5寸",
            "--offline",
            "--log",
            path,
            "--decoder",
            os.environ["FLIGHTLOG_TEST_DECODER"],
            "--out",
            self.root,
        )
        self.assertEqual(r["evidence"]["header"]["Craft name"], "PRIVATE")
        self.assertNotIn("PRIVATE", (Path(r["directory"]) / "report.json").read_text())

    def test_backup_without_log_and_strict_qgc(self):
        for name, line in (("c.param", "ATC_RAT_RLL_P,0.12"), ("c.txt", "3\t1\tATC_RAT_RLL_P\t0.12\t9")):
            path = self.root / name
            path.write_text("# Copter\n" + line + "\n")
            r = self.cli("diagnose", "--offline", "--craft", "AP 四轴", "--config", path)
            self.assertEqual(r["backup"]["settings"]["ATC_RAT_RLL_P"], "0.12")
            self.assertEqual(r["backup"]["source"], "backup")
            self.assertFalse(r["approved"])
        for text in ("A,1\nA,2", "3 1 A 3 9\n4 1 B 3 9", "A,NaN", "set p_roll = 30"):
            with self.assertRaises(ValueError):
                guards.ap_backup(text)

    def test_backup_rejects_two_competing_values_for_active_profile(self):
        with self.assertRaises(ValueError):
            guards.bf_summary("profile 0\nset p_pitch = 45\nset p_pitch = 55")

    def test_ap_missing_library_bf_still_available(self):
        with patch.dict(sys.modules, {"pymavlink": None}):
            r = self.cli("diagnose", "--craft", "AP 四轴", "--offline", "--log", self.bin)
            self.assertIn("pip install pymavlink", str(r["evidence"]["notes"]))
            self.assertFalse(r["approved"])
            self.assertEqual(self.cli("analyze", DEMO)["rows"], 8)

    @unittest.skipIf(np is None, "NumPy")
    def test_mock_dataflash_telemetry_and_backup_conflict(self):
        messages = [
            Message("MSG", Message="ArduCopter V4.5.5"),
            Message("ARM", ArmState=1),
            Message("PARM", Name=b"ATC_RAT_RLL_P\0", Value=0.12),
            Message("PARM", Name="GPS_PRIVATE", Value=1),
        ]
        for key, val in dict(
            SERVO1_FUNCTION=33,
            SERVO2_FUNCTION=34,
            SERVO3_FUNCTION=4,
            SERVO1_MIN=1000,
            SERVO1_MAX=2000,
            FRAME_CLASS=1,
        ).items():
            messages.append(Message("PARM", Name=key, Value=val))
        for i in range(12):
            t = i * 100000
            messages.extend(
                [
                    Message("VIBE", t, VibeX=1, VibeY=2, VibeZ=25 + i, Clip0=i, Clip1=5, Clip2=0),
                    Message("RATE", t, R=4, RDes=1, P=7, PDes=5, Y=0, YDes=1),
                    Message("BAT", t, Volt=16.5 - i * 0.1, Curr=i + 1),
                    Message("CTUN", t, ThO=0.35, ThH=0.36, CRt=0),
                    Message("RCOU", t, C1=2000 if i >= 6 else 1600, C2=1500, C3=1000),
                ]
            )
            messages.extend(Message(k, t, Tar=2, Act=1) for k in ("PIDR", "PIDP", "PIDY"))
        messages.extend(
            [
                Message("ARM", 1200000, ArmState=0),
                Message("BAT", 1300000, Volt=16, Curr=1),
                Message("CTUN", 1300000, ThO=0.35, ThH=0.36),
            ]
        )

        def reader(_):
            obj = Reader(messages)
            obj.close = lambda: None
            return obj

        module = SimpleNamespace(DFReader=SimpleNamespace(DFReader_binary=reader))
        with patch.dict(sys.modules, {"pymavlink": module}):
            r = self.cli("analyze", self.bin)
            cfg = self.root / "ap.param"
            cfg.write_text("ATC_RAT_RLL_P,0.15")
            diag = self.cli(
                "diagnose", "--offline", "--craft", "AP 四轴", "--log", self.bin, "--config", cfg
            )
        self.assertEqual(r["ruleset"], "ap-log-triage@1")
        self.assertNotIn("GPS_PRIVATE", str(r))
        self.assertEqual(r["backup"]["source"], "PARM")
        self.assertEqual(r["backup"]["settings"]["ATC_RAT_RLL_P"], 0.12)
        self.assertEqual(r["vibration"]["0"]["mean"], [1, 2, 30.5])
        self.assertEqual(r["vibration"]["0"]["peak_xyz"], [1, 2, 36])
        self.assertEqual(r["vibration"]["0"]["over_30_axes"], ["Z"])
        self.assertEqual(r["clipping"]["0"]["increase"], 11)
        self.assertEqual(r["clipping"]["1"]["increase"], 0)
        self.assertEqual(r["rate_tracking"]["roll"]["rms_deg_s"], 3)
        self.assertEqual(r["rate_tracking"]["pitch"]["peak_deg_s"], 2)
        for key in ("PIDR", "PIDP", "PIDY"):
            self.assertEqual(r["pid_tracking"][key]["peak_native"], 1)
        self.assertEqual(r["motor_span_pwm"], 300)
        self.assertEqual(r["outputs"]["1"]["top_pct"], 50)
        self.assertNotIn("is_motor", r["outputs"]["3"])
        self.assertEqual(r["batteries"]["0"]["hover_current_a"], 6.5)
        self.assertEqual(r["batteries"]["0"]["peak_a"], 12)
        self.assertIn("load_sag_v", r["batteries"]["0"])
        self.assertIn("PARM", str(diag["gate"]))
        self.assertFalse(diag["approved"])

    @unittest.skipIf(np is None, "NumPy")
    def test_sparse_rate_without_arm_never_assumes_hover(self):
        import ap_log

        r = ap_log.extract(Reader([Message("RATE", R=1, RDes=5), Message("BAT", Volt=22, Curr=15)]))
        self.assertEqual(r["rate_tracking"]["roll"]["peak_deg_s"], 4)
        self.assertFalse(r["signal"])
        self.assertNotIn("hover_current_a", r["batteries"]["0"])
