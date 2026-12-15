from contextlib import closing
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import flightlog
import auto_analysis as auto
import review_page

try:
    import numpy as np
    import ap_log
    import bf_log
    from signal_ai import examine, isolation_scores
except ImportError:
    np = None

ROOT = Path(__file__).resolve().parents[1]


class Message:
    def __init__(self,kind,t=0,**kwargs):
        self.kind=kind
        self.TimeUS=t
        self.__dict__.update(kwargs)

    def get_type(self):
        return self.kind


class Reader:
    def __init__(self,events):
        self.items=iter(events)

    def recv_match(self, type):
        return next(self.items,None)


@unittest.skipIf(np is None, "Install the analysis runtime")
class AutomaticTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir=Path(tmp.name)

    def test_frequency_gap_and_model(self):
        times=np.arange(6000)/1000.
        target=np.zeros_like(times)
        signal=5*np.sin(2*np.pi*175*times)+10*np.sin(2*np.pi*45*times)
        times[3000:]+=0.2
        result=examine(times,{"横滚":(signal,target)},{})
        self.assertEqual(result["gaps"],1)
        self.assertAlmostEqual(result["spectra"]["横滚误差"]["peak_hz"],45,delta=1)
        self.assertAlmostEqual(result["spectra"]["横滚滤后"]["peak_hz"],175,delta=1)
        self.assertAlmostEqual(result["spectra"]["横滚滤后"]["band_rms"],5/2**.5,delta=.12)
        self.assertTrue(all(w["end"]<3 or w["start"]>=3.2 for w in result["windows"]))
        x=np.zeros((32,3))
        self.assertIsNone(isolation_scores(x))
        x[7,0]=100
        self.assertEqual(isolation_scores(x).argmax(),7)
        self.assertIsNone(isolation_scores(x[:10]))

    def test_backwards_and_corrupted_scale(self):
        with self.assertRaises(ValueError):
            examine(np.array([.1,.2,.0]),{})
        with self.assertRaises(ValueError):
            examine(np.array([.1,.2]),{"test":(np.array([1,1e8]),np.zeros(2))})

    def test_bf_high_resolution(self):
        src=self.dir/"decoded.csv"
        src.write_text("time (us),gyroADC[0],setpoint[0],motor[0],rcCommand[3],GPS_coord[0]\n"
                       "0,320,120,2047,1080,9999999999\n1000,0,0,100,1050,9999999999\n")
        result=bf_log.measure(src,10,{"motorOutput":"100,2047"})
        self.assertEqual(result["signal"]["tracking"]["横滚"]["peak"],20)
        self.assertEqual(result["low_command"]["samples"],1)
        self.assertNotIn("9999999999",str(result))
        with self.assertRaises(ValueError):
            bf_log.read(src,1,("bf","4.5.2","TEST","{}"),None)

    def test_ap_instances_and_counters(self):
        msg=[Message("MSG",Message="ArduCopter V4.5.5 (test)"),
             Message("VIBE",1000,IMU=0,VibeX=5,VibeY=1,VibeZ=3,Clip=40),
             Message("VIBE",1000,IMU=1,VibeX=1,VibeY=4,VibeZ=6,Clip=100),
             Message("VIBE",2000,IMU=0,VibeX=7,VibeY=2,VibeZ=3,Clip=42),
             Message("VIBE",3000,IMU=0,VibeX=1,VibeY=1,VibeZ=6,Clip=0),
             Message("MODE",3000,ModeNum=5),
             Message("ATT",3000,Roll=0,DesRoll=0,Pitch=0,DesPitch=0,Yaw=359,DesYaw=1)]
        out=ap_log.extract(Reader(msg))
        self.assertEqual(out["clipping"]["0"]["increase"],2)
        self.assertEqual(out["clipping"]["0"]["resets"],1)
        self.assertEqual(out["vibration"]["1"]["peak"],6)
        self.assertEqual(out["attitude_rms_deg"]["偏航"],2)
        self.assertEqual(out["signal"],{})
        self.assertIn([0.002, "MODE", 5], out["events"])
        msg[0]=Message("MSG",Message="ArduPlane V4.5.5")
        self.assertNotIn("attitude_rms_deg",ap_log.extract(Reader(msg)))
        legacy=ap_log.extract(Reader([Message("VIBE",500,VibeX=1,VibeY=3,VibeZ=4,Clip0=2,Clip1=5)]))
        self.assertEqual(legacy["clipping"]["1"]["initial"],5)

    def test_no_network_by_default_and_html_escape(self):
        invalid=self.dir/"fake.BIN"
        invalid.write_bytes(b"ULog\x01abc")
        with closing(flightlog.db_open(self.dir/"db")) as c,patch("http.client.HTTPConnection") as http:
            result=auto.batch(c,[invalid],self.dir/"out")
            http.assert_not_called()
            self.assertEqual(len(result["errors"]),1)
            self.assertEqual(result["segments"],0)
        page=review_page.render(dict(results=[],errors=[dict(file="<bad>",reason="<script>bad()</script>")],
                                     duplicates=0,inputs=1))
        self.assertNotIn("<script>bad()",page)
        self.assertIn("&lt;bad&gt;",page)

    def test_ollama_payload_has_no_paths_or_identifiers(self):
        report=dict(firmware="bf",file="private.bbl",source_sha256="SENSITIVE",signal={},version="4.5.5")
        with patch("http.client.HTTPConnection") as http:
            client=http.return_value
            client.getresponse.return_value.status=200
            client.getresponse.return_value.read.return_value=b'{"response":"summary"}'
            self.assertEqual(auto.local_summary(report,"local"),"summary")
            http.assert_called_once_with("127.0.0.1",11434,timeout=90)
            self.assertNotIn("SENSITIVE",client.request.call_args.args[2])
            self.assertNotIn("private.bbl",client.request.call_args.args[2])

    @unittest.skipUnless((ROOT/".tools/tarot.bin").is_file(), "optional public AP fixture")
    def test_real_ap_and_dedup(self):
        sample=ROOT/".tools/tarot.bin"
        with closing(flightlog.db_open(self.dir/"db")) as c:
            out=auto.batch(c,[sample,sample],self.dir/"results")
            self.assertEqual((out["segments"],out["duplicates"]),(1,1))
            r=json.loads(Path(out["report"]).with_name("review.json").read_text(encoding="utf8"))["results"][0]
            self.assertEqual(r["vehicle"],"ArduCopter")
            self.assertEqual(len(r["vibration"]),3)
            self.assertEqual(r["signal"]["samples"],1420)
            self.assertNotIn("GPS",str(r))
            auto.batch(c,[sample],self.dir/"results")
            self.assertEqual(c.execute("SELECT count(*) FROM cases").fetchone()[0],1)
