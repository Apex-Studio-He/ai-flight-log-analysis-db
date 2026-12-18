import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from contextlib import closing

import auto_analysis
import aircraft
import flightlog
import fleet
import followup
import kb_retriever as kb
import llm_settings as settings
import llm_prompts as prompts
import llm_providers as providers
import tuning
import tuning_sandbox as box
from test_workstation import response,record
from test_auto import Message,Reader
try:
    import numpy as np
    import ap_log,ap_metrics,inav_log
except ImportError:
    np=None

ROOT=Path(__file__).resolve().parents[1]


def fake_log(fw="INAV 7.1.2",segments=1):
    def encode(n):
        a=bytearray()
        while n>127:
            a.append((n&127)|128)
            n>>=7
        return bytes(a)+bytes([n])
    header=("H Product:Blackbox flight data recorder by Nicholas Sherlock\n"
            "H Data version:2\nH Firmware type:Cleanflight\n"
            f"H Firmware revision:{fw} (synthetic) TESTBOARD\n"
            "H motorOutput:1000,2000\nH gyro_scale:0x3f800000\n"
            "H Field I name:loopIteration,time,motor[0],gyroADC[0],axisRate[0]\n"
            "H Field I signed:0,0,0,1,1\nH Field I predictor:0,0,0,0,0\n"
            "H Field I encoding:1,1,1,0,0\n").encode()
    frames=b"".join(b"I"+encode(i)+encode(10000+i*2000)+encode(1150)+encode(12)+encode(8) for i in range(600))
    return (header+frames+b"E\xffEnd of log\x00")*segments


def inav(fixed=False):
    pref="fw" if fixed else "mc"
    c={"rollPID":"30,20,12,40","pitchPID":"30,20,12,40","gyro_lpf_hz":"80"}
    text="# INAV/TESTBOARD 7.1.2 build\nset gyro_main_lpf_hz = 80\nset ez_enabled = OFF\n"
    text+="mixer_profile 1\nset platform_type = "+("AIRPLANE" if fixed else "MULTIROTOR")+"\nprofile 1\n"
    for axis in ("roll","pitch"):
        for f,v in zip(("p","i","d","ff" if fixed else "cd"),(30,20,12,40)):
            text+=f"set {pref}_{f}_{axis} = {v}\n"
    text+="mixer_profile 1\nprofile 1\nbattery_profile 1\nsave\n"
    r=dict(firmware="inav",version="7.1.2",parameters=c,vehicle="TESTBOARD",duration_s=12,signal={"tracking":{"横滚":{}}})
    r["plan"]=tuning.plan(r,"INAV 飞翼" if fixed else "INAV 7寸远航",text)
    box.gate(r,text,expert=True)
    return r,text


def propose(r,name,old,new,stage=2):
    x=dict(firmware=r["firmware"],profile=r["profile"],stage="Stage "+str(stage),param=name,
           current_value=old,proposed_value=new,reason="日志对照",risk="回摆")
    return box.validate(r,[x])


class Guards(unittest.TestCase):
    def test_inav_backup(self):
        for fixed in (True,False):
            r,text=inav(fixed)
            self.assertEqual(r["safety_gate"]["level"],box.GREEN)
            k="fw_p_roll" if fixed else "mc_p_roll"
            result=propose(r,k,30,32)
            self.assertIn("set "+k+" = 30",result["rollback"])
            self.assertFalse(propose(r,k,30,39)["candidate"])
            self.assertFalse(propose(r,"mc_d_roll" if fixed else "fw_ff_roll",12,13)["candidate"])
            self.assertFalse(propose(r,"d_roll",30,32)["candidate"])
            self.assertIsNone(tuning.inav_settings(text.replace("7.1.2","8.0.1"),r)[0])
            self.assertIsNone(tuning.inav_settings(text.replace("OFF","ON"),r)[0])
            self.assertIsNone(tuning.inav_settings(text.replace("TESTBOARD","FAKE"),r)[0])

    def test_ap_plane_quad(self):
        for vt in (False,True):
            c={"RLL_RATE_P":.3,"PTCH_RATE_P":.3,"Q_ENABLE":int(vt),"Q_FRAME_CLASS":1,
               "Q_A_RAT_RLL_P":.15,"Q_A_RAT_PIT_P":.15,"INS_GYRO_FILTER":40}
            r=dict(firmware="ap",version="4.5.5",parameters=c,vehicle="ArduPlane",duration_s=30,
              signal={"tracking":{"横滚":{}}},arm_intervals=[dict(start_s=0,end_s=30)],
              vibration={"0":{"p95":[1,2,3],"peak":4}},clipping={"0":{"increase":0,"resets":0}})
            txt="\n".join(f"{k} {v}" for k,v in c.items())
            r["plan"]=tuning.plan(r,"AP 垂起" if vt else "AP 固定翼",txt)
            box.gate(r,txt,expert=True)
            self.assertEqual(r["safety_gate"]["level"],box.GREEN)
            self.assertEqual(bool(propose(r,"RLL_RATE_P",.3,.32)["candidate"]),not vt)
            self.assertEqual(bool(propose(r,"Q_A_RAT_RLL_P",.15,.16)["candidate"]),vt)
            self.assertFalse(propose(r,"ATC_RAT_YAW_P",.15,.16)["candidate"])

    def test_json_and_commands(self):
        for content in ("ARM 后 5.2 s","motor 1 触顶","INS_HNTCH_MODE = 3","请检查 save 记录"):
            raw="好的 <think>xxx</think> "+json.dumps(dict(response(),summary=content))+" 完成"
            self.assertEqual(prompts.parse(raw,box.GREEN)["summary"],content)
        for line in ("set d_roll = 99","defaults","param set X 1","motor 1 1500","检查\nsave"):
            with self.assertRaises(ValueError):
                prompts.parse(json.dumps(dict(response(),summary=line)),box.GREEN)

    def test_streamed_chat(self):
        def send(*args,**opts):
            for t in ["<thi","nk>private\n</think>ARM 后 3 s。","se","t d_roll = 50\n","检查机械。"]:
                opts["on_text"](t)
            return "",{}
        parts=[]
        with patch("llm_providers.request",send):
            result=prompts.converse(record(),settings.load("OpenAI"),["怎么查看"],None,parts.append)
        self.assertIn("ARM 后",result)
        self.assertNotIn("private",result)
        self.assertNotIn("d_roll",result)
        self.assertGreater(len(parts),1)

    def test_http_message(self):
        c=dict(settings.load("OpenAI"),key="privateTOKEN")
        error=HTTPError("x",400,"",{},io.BytesIO(b'{"error":{"message":"unknown model privateTOKEN"}}'))
        with patch("llm_providers.http.build_opener") as opener:
            opener.return_value.open.side_effect=error
            with self.assertRaises(providers.Failure) as raised:
                providers.request(c)
        self.assertIn("unknown model",str(raised.exception))
        self.assertNotIn("privateTOKEN",str(raised.exception))

    @unittest.skipUnless(os.name=="nt","DPAPI")
    def test_profiles(self):
        with tempfile.TemporaryDirectory() as d,patch.object(settings,"SETTINGS",Path(d)/"file.json"):
            a=dict(settings.load("Kimi"),key="FAKE123")
            settings.save(a)
            old=json.loads(settings.SETTINGS.read_text(encoding="utf8"))["profiles"]["Kimi"]
            settings.SETTINGS.write_text(json.dumps(dict(old,provider="Kimi")),encoding="utf8")
            settings.save(dict(settings.load("Claude"),key="FAKE456"))
            settings.save(settings.load("offline"))
            self.assertEqual(settings.load("Kimi")["key"],"FAKE123")
            self.assertEqual(settings.load("Claude")["key"],"FAKE456")
            self.assertNotIn("FAKE",settings.SETTINGS.read_text(encoding="utf8"))

    def test_knowledge(self):
        self.assertGreaterEqual(len(kb.builtin()),65)
        self.assertGreaterEqual(len(kb.read("airframe_models")),16)
        for x in kb.builtin():
            self.assertTrue(x["source_note"].startswith("https://") and x["trigger_signals"] and x["side_effects"])
        for x in kb.read("airframe_models"):
            self.assertNotIn(None,x.values())
        self.assertEqual(kb.match("inav","flying_wing",None)["id"],"inav_flying_wing")

    def test_comparison(self):
        row=dict(firmware="ap",version="4.5.5",vehicle="ArduCopter",source_sha256="a",parameters={},file="old",
            signal={},primary={"tracking":{"横滚":{"rms":5,"p95":8}},"hover":.3,"voltage_sag_v":1})
        after=dict(row,source_sha256="b",primary={"tracking":{"横滚":{"rms":4,"p95":6}},"hover":.29,"voltage_sag_v":.9})
        self.assertEqual(len(followup.compare(row,after)["metrics"]),4)


@unittest.skipIf(np is None,"analysis runtime")
class Measurements(unittest.TestCase):
    @unittest.skipUnless((ROOT/".tools/blackbox_decode.exe").exists(),"BF decoder")
    def test_bf43_readonly(self):
        with tempfile.TemporaryDirectory() as d,closing(flightlog.db_open(Path(d)/"db")) as db:
            p=Path(d)/"legacy.bbl"
            p.write_bytes(fake_log("Betaflight 4.3.2").replace(b"axisRate",b"setpoint"))
            records=[]
            result=auto_analysis.batch(db,[p],Path(d),retain=records)
            self.assertFalse(result["errors"],result["errors"])
            self.assertEqual(records[0]["scale"],1)
            self.assertEqual(records[0]["safety_gate"]["level"],box.YELLOW)

    def test_ap_periods(self):
        events=[Message("VIBE",0,VibeX=80,VibeY=0,VibeZ=0),Message("ARM",1000000,ArmState=1),
            Message("VIBE",1200000,VibeX=3,VibeY=0,VibeZ=0),Message("ARM",4000000,ArmState=0),
            Message("ARM",5000000,ArmState=1),Message("BAT",5500000,Volt=23),Message("ARM",6000000,ArmState=0)]
        out=ap_log.extract(Reader(events))
        self.assertEqual(out["primary"]["vibration"]["0"][0],3)
        self.assertEqual(len(out["armed_stats"]),2)
        self.assertGreater(out["vibration"]["0"]["p95"][0],30)

    def test_lag_and_db(self):
        x=np.random.default_rng(9).normal(0,20,600)
        self.assertEqual(ap_metrics.lag(np.roll(x,3),x,.02)["lag_ms"],60)
        a=dict(sensor=0,axis="横滚",stage="滤前",curve=[[20,2],[25,4]])
        b=dict(a,stage="滤后",curve=[[20,1],[25,2]])
        self.assertAlmostEqual(ap_metrics.attenuation([a,b])[0]["attenuation_db"],6.02,places=2)
        self.assertFalse(ap_metrics.attenuation([a,dict(b,sensor=1)]))

    def test_csv_and_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"synthetic.csv"
            p.write_text("time (us),gyroADC[0] (deg/s),axisRate[0] (deg/s),axisF[0],servo[0],flightModeFlags,vbat (V)\n"+
                         "\n".join(f"{i*1000},10,8,12,1530,256,16" for i in range(1000)))
            r=inav_log.measure(p,{})
            self.assertTrue(r["navigation_mixed"])
            self.assertEqual(r["servos"]["servo[0]"]["median_offset_us"],30)
            self.assertEqual(r["pid_terms"]["横滚"]["F"],12)
            p.write_text(p.read_text().replace("axisRate","missing"))
            self.assertFalse(inav_log.measure(p,{})["signal"]["tracking"])

    @unittest.skipUnless((ROOT/".tools/inav_blackbox_decode.exe").exists(),"INAV decoder")
    def test_native_inav_and_fleet(self):
        with tempfile.TemporaryDirectory() as d,closing(flightlog.db_open(Path(d)/"db")) as db:
            p=Path(d)/"nav.TXT"
            p.write_bytes(fake_log(segments=2))
            records=[]
            with patch("llm_providers.http.build_opener") as network:
                result=auto_analysis.batch(db,[p],Path(d),description="INAV 7寸远航",fleet_id="MyPlane",retain=records)
                network.assert_not_called()
            self.assertFalse(result["errors"],result["errors"])
            self.assertEqual(len(records),2)
            self.assertEqual(records[0]["firmware"],"inav")
            self.assertEqual(len(records[1]["fleet_timeline"]),1)
            self.assertNotIn("MyPlane",json.dumps(prompts.evidence(records[1])))
