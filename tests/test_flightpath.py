"""Exercise the actual Blackbox decoder, FFT, gate and TXT serializer together."""

import io
import json
import math
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from test_auto import np
from test_coach import backup

import flightlog


def varint(n):
    result = bytearray()
    while n > 127:
        result.append(128 | n & 127)
        n >>= 7
    return result + bytes([n])


def sample():
    fields = ["loopIteration", "time"] + [f"motor[{i}]" for i in range(4)]
    fields += [f"gyroADC[{i}]" for i in range(3)] + [f"setpoint[{i}]" for i in range(4)]
    fields += ["gyroUnfilt[0]", "axisD[0]"]
    enc = ["1"] * 6 + ["0"] * 9
    header = [
        "Product:Blackbox flight data recorder by Nicholas Sherlock",
        "Data version:2",
        "Firmware type:Betaflight",
        "Firmware revision:Betaflight 4.5.3 (synthetic) TESTBOARD",
        "Board information:TEST TESTBOARD",
        "gyro_scale:0x3f800000",
        "motorOutput:1000,2000",
        "blackbox_high_resolution:0",
        "rollPID:42,77,40",
        "pitchPID:45,79,45",
        "d_min:30,36,0",
        "simplified_pids_mode:0",
        "dshot_bidir:1",
        "rpm_filter_harmonics:3",
        "Field I name:" + ",".join(fields),
        "Field I signed:" + ",".join(["0"] * 6 + ["1"] * 9),
        "Field I predictor:" + ",".join(["0"] * 15),
        "Field I encoding:" + ",".join(enc),
    ]
    data = bytearray("".join("H " + s + "\n" for s in header).encode())
    for i in range(6500):
        wave = math.sin(2 * math.pi * 100 * i / 500)
        vals = [
            i,
            10000 + i * 2000,
            1350,
            1350,
            1350,
            1350,
            round(2 * wave),
            0,
            0,
            0,
            0,
            0,
            350,
            round(15 * wave),
            round(10 * wave),
        ]
        data.extend(b"I")
        for v, mode in zip(vals, enc, strict=True):
            data.extend(varint(v if mode == "1" else (v << 1) ^ (v >> 31)))
    return data + b"E\xffEnd of log\x00"


class FlightPath(unittest.TestCase):
    @unittest.skipUnless(os.getenv("FLIGHTLOG_TEST_DECODER") and np is not None, "decoder + NumPy")
    def test_bbl_to_txt(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "demo.bbl"
            f.write_bytes(sample())
            cfg = f.with_suffix(".txt")
            cfg.write_text(backup(True))
            with redirect_stdout(io.StringIO()) as buf:
                self.assertEqual(
                    flightlog.main(
                        [
                            "--db",
                            ":memory:",
                            "diagnose",
                            "--offline",
                            "--craft",
                            "BF 5寸花飞",
                            "--problem",
                            "异响",
                            "--log",
                            str(f),
                            "--config",
                            str(cfg),
                            "--decoder",
                            os.environ["FLIGHTLOG_TEST_DECODER"],
                            "--out",
                            d,
                        ]
                    ),
                    0,
                )
            r = json.loads(buf.getvalue())
            self.assertTrue(r["approved"], r["gate"])
            self.assertIn(
                "set d_min_roll = 28", (Path(r["directory"]) / r["files"]["bf_cli"]).read_text()
            )
            self.assertAlmostEqual(r["evidence"]["metrics"]["peaks"]["roll"]["hz"], 100, delta=2)
