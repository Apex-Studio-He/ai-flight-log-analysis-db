import csv
import math
import tempfile
import unittest
from pathlib import Path

from test_auto import Message, Reader, np

from flightdiag.metrics import measure


class Measurements(unittest.TestCase):
    def test_fft_sag_hover_and_wash(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "demo.csv"
            with f.open("w", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(
                    ["time (s)", "vbatLatest (V)", "setpoint[3]"]
                    + [f"{k}[{i}] (deg/s)" for i in range(3) for k in ("gyroADC", "setpoint")]
                    + [f"motor[{i}]" for i in range(4)]
                )
                for i in range(1536):
                    v = math.sin(2 * math.pi * 64 * i / 512) * (40 if i >= 1024 else 5)
                    writer.writerow(
                        [
                            i / 512,
                            15 if 512 <= i < 1024 else 16,
                            700 if 512 <= i < 1024 else 300,
                            v,
                            0,
                            0,
                            0,
                            0,
                            0,
                            300,
                            310,
                            320,
                            330,
                        ]
                    )
            out = measure(f, None, 4)
            self.assertEqual(out["peaks"]["roll"]["hz"], 64)
            self.assertEqual(out["sag_per_cell_v"], 0.25)
            self.assertEqual(out["hover_pct"], 30)
            self.assertEqual(out["quad_balance"]["span"], 30)
            self.assertEqual(out["wash_windows"][0]["start_s"], 2)

    @unittest.skipIf(np is None, "pymavlink")
    def test_ap_current_and_motors(self):
        import ap_log

        events = [
            Message("MSG", Message="ArduCopter V4.5.5"),
            Message("PIDR", Tar=1.2, Act=0.8),
            Message("RCOU", C1=1900, C2=1700),
        ]
        for k, v in dict(
            SERVO1_MIN=1000, SERVO1_MAX=1900, SERVO1_FUNCTION=33, SERVO2_FUNCTION=34
        ).items():
            events.append(Message("PARM", Name=k, Value=v))
        events += [Message("BAT", i * 100000, Volt=16 - i * 0.1, Curr=i) for i in range(10)]
        r = ap_log.extract(Reader(events))
        self.assertEqual(r["outputs"]["1"]["top_pct"], 100)
        self.assertEqual(r["motor_span_pwm"], 200)
        self.assertEqual(r["pid_tracking"]["PIDR"]["rms_native"], 0.4)
        self.assertAlmostEqual(r["batteries"]["0"]["load_sag_v"], 0.8)
