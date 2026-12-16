import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from contextlib import closing
from urllib.error import HTTPError

import auto_analysis
import flightlog
import kb_retriever as kb
import llm_settings as settings
import llm_providers as providers
import llm_prompts as prompts
import tuning
import tuning_sandbox as box
import coach_page
import review_page
from test_coach import bf_record,backup

try:
    import numpy as np
    from signal_ai import step_response
    import ap_log
except ImportError:
    np=None


def record(old=False,readonly=False):
    r=bf_record(old)
    r["plan"]=tuning.plan(r,"BF 5寸四轴 杂音",backup(old))
    box.gate(r,backup(old),readonly)
    return r


def change(k="d_roll",current=40,value=38):
    return dict(stage="Stage 2",firmware="bf",profile=1,param=k,current_value=current,
                proposed_value=value,reason="噪声",risk="跟踪变化")


def response():
    return dict(summary="先核对实测",confidence="medium",safety_gate_ack=box.GREEN,
        evidence_chain=[dict(metric="duration",value_with_unit="30 s",time_or_window="全段",interpretation="足够")],
        diagnosis_ranked=[],filter_and_noise_analysis="无",step_response_and_pid_analysis="无",
        tuning_roadmap=[],proposed_changes=[change()],next_flight_test_plan=[],missing_evidence=[])


class Protocols(unittest.TestCase):
    def test_build_and_parse(self):
        for name,path,reply in [
            ("DeepSeek","/chat/completions",{"choices":[{"message":{"reasoning_content":"hidden","content":"ok"}}]}),
            ("Claude","/messages",{"content":[{"type":"thinking","thinking":"hidden"},{"type":"text","text":"ok"}]}),
            ("Gemini",":generateContent",{"candidates":[{"content":{"parts":[{"text":"ok"},{"thought":True,"text":"hidden"}]}}]}),
            ("Ollama","/api/generate",{"response":"ok","thinking":"hidden"})]:
            cfg=dict(settings.load(name),key="secret-example",model="deepseek-reasoner")
            url,h,body=providers.build(cfg,"role","hello")
            self.assertTrue(url.endswith(path))
            self.assertNotIn("secret-example",url+str(body))
            self.assertEqual(providers.decode(reply)[:2],("ok",True))
            if name=="DeepSeek":
                self.assertNotIn("temperature",body)
                self.assertEqual(body["messages"][0]["role"],"user")
            if name=="Claude":
                self.assertEqual(h["x-api-key"],cfg["key"])
        self.assertTrue(providers.build(settings.load("Ollama"),listing=True)[0].endswith("/api/tags"))

    def test_stream(self):
        for pieces in [
            [dict(choices=[dict(delta=dict(content="abc"))]),dict(usage=dict(prompt_tokens=5))],
            [dict(delta=dict(type="text_delta",text="abc"))],
            [dict(candidates=[dict(content=dict(parts=[dict(text="abc")]))])],
            [dict(response="abc")]]:
            raw=b"".join(b"data: "+json.dumps(p).encode()+b"\n" for p in pieces)+b"data: [DONE]\n"
            self.assertEqual(providers.read(io.BytesIO(raw),True,False,None)[0],"abc")

    def test_retries_and_auth(self):
        cfg=settings.load("OpenAI")
        with patch("llm_providers.http.build_opener") as build,patch("llm_providers.time.sleep") as sleep:
            client=build.return_value
            client.open.side_effect=[HTTPError("x",429,"",{},None),HTTPError("x",401,"",{},None)]
            with self.assertRaisesRegex(providers.Failure,"鉴权"):
                providers.request(cfg)
            self.assertEqual(sleep.call_count,1)
        with self.assertRaises(ValueError):
            settings.effective(dict(cfg,url="http://example.com"))
        with self.assertRaises(ValueError):
            settings.effective(dict(cfg,url="https://example.com?key=example"))

    @unittest.skipUnless(os.name=="nt","Windows secrets")
    def test_dpapi(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(settings,"SETTINGS",Path(folder)/"profile.json"):
            cfg=dict(settings.load("OpenAI"),key="FAKE_KEY_123",headers={"X-App":"MyFakeSecret"})
            settings.save(cfg)
            raw=settings.SETTINGS.read_text(encoding="utf8")
            self.assertNotIn(cfg["key"],raw)
            self.assertNotIn("MyFakeSecret",raw)
            self.assertEqual(settings.load(),cfg)
            self.assertFalse(settings.load("Claude")["key"])

    def test_private_payload_repair_and_html(self):
        r=record()
        r.update(file="private.bbl",report_id=1,knowledge=[dict(id="mine",body="PRIVATE",title="mine",source="local")])
        cfg=dict(settings.load("OpenAI"),readonly=False,key="MY_FAKE_KEY")
        reply=dict(response(),summary="MY_FAKE_KEY <img onerror=x>")
        data=json.dumps({"choices":[{"message":{"content":json.dumps(reply)}}]}).encode()
        with patch("llm_providers.http.build_opener") as build:
            client=build.return_value
            client.open.side_effect=[io.BytesIO(b'{"choices":[{"message":{"content":"bad"}}]}'),io.BytesIO(data)]
            r["expert"]=prompts.ask(r,cfg)
            self.assertTrue(r["expert"]["candidate"])
            self.assertEqual(client.open.call_count,2)
            body=client.open.call_args.args[0].data.decode()
            for needle in ("private.bbl","PRIVATE","MY_FAKE_KEY","TESTBOARD",r["source_sha256"]):
                self.assertNotIn(needle,body)
            page=coach_page.advanced(r,review_page.table)
            self.assertNotIn("MY_FAKE_KEY",str(r)+page)
            self.assertNotIn("<img onerror",page)

    def test_json_wrappers(self):
        wrap=chr(96)*3
        value="<think>hidden</think>"+wrap+"json\n"+json.dumps(response())+"\n"+wrap
        self.assertEqual(prompts.parse(value,box.GREEN)["confidence"],"medium")
        with self.assertRaises(ValueError):
            prompts.parse(json.dumps(dict(response(),summary="param set BAD 3")),box.GREEN)


class Safety(unittest.TestCase):
    def test_limits_and_versions(self):
        for old in (True,False):
            r=record(old)
            self.assertEqual(r["safety_gate"]["level"],box.GREEN)
            self.assertTrue(r["plan"]["candidate"])
            for bad in [change("d_max_roll" if old else "d_min_roll"),change("defaults"),change(value=80),
                        change(value="42\nsave"),change(current=41),dict(change(),firmware="ap"),
                        dict(change(),reason="dfu"),dict(change(),profile=0),change("d_max_roll",48,39)]:
                draft=box.validate(r,[bad])
                self.assertTrue(draft["blocked"])
                self.assertFalse(draft["candidate"] or draft["rollback"])
            new=box.validate(r,[change(),change("d_pitch",45,43)],True)
            self.assertEqual(len(new["candidate"]),6)
            self.assertIn("set d_roll = 40",new["rollback"])
            self.assertEqual(len(box.validate(r,[change(),change("d_pitch",45,43)])["blocked"]),1)
        r["parameters"]["simplified_pids_mode"]="1"
        self.assertFalse(box.validate(r,[change()])["candidate"])

    def test_hardware(self):
        for data in [dict(low_command={"samples":1}),dict(vibration={"0":{"p95":[30,0,0]}}),
                     dict(clipping={"1":{"increase":1}}),dict(motors={"1":{"top_pct":5}}),
                     dict(motors={"1":{"erpm_zero_while_above_mid":1}})]:
            r=dict(record(),**data)
            box.gate(r,backup())
            self.assertEqual(r["safety_gate"]["level"],box.RED)
            self.assertFalse(r["plan"]["candidate"])
            with patch("llm_providers.request") as api:
                api.return_value=json.dumps(dict(response(),safety_gate_ack=box.RED)),{}
                result=prompts.ask(r,settings.load("OpenAI"))
                api.assert_called_once()
                self.assertIn("FORENSIC_STOP",api.call_args.args[2])
                self.assertFalse(result["candidate"] or result["rollback"] or result["next_flight_test_plan"])
        r=record(readonly=True)
        self.assertFalse(box.validate(r,[change()])["candidate"])
        self.assertFalse(r["plan"]["rollback"])

    def test_retrieval(self):
        with tempfile.TemporaryDirectory() as folder,closing(flightlog.db_open(Path(folder)/"db")) as c:
            import followup
            f=Path(folder)/"private.json"
            f.write_text(json.dumps(dict(id="local.cine",title="异响",body="异响",ecosystem="bf",firmware_range="4.5.x")))
            kb.import_file(c,f)
            followup.attach(c,[],False)
            for old in (False,True):
                r=record(old)
                r["report_id"]=1
                kb.retrieve(c,r)
                keys={x["id"] for x in r["knowledge"]}
                self.assertEqual(old,"local.cine" in keys)
                self.assertEqual(old,"bf.guide.legacy" in keys)
                self.assertTrue(8<=len(keys)<=12)
            self.assertEqual(kb.match("bf","cine",3.5)["id"],"bf_cinewhoop_25_35")
            self.assertEqual(kb.match("ap","vtol",None)["id"],"ap_quadplane_vtol")


@unittest.skipIf(np is None,"analysis runtime")
class Signals(unittest.TestCase):
    def test_step(self):
        t=np.arange(5000)/1000
        u=(np.floor(t*2)%2)*150
        y=np.zeros_like(t)
        for i in range(5,len(t)):
            y[i]=y[i-1]+(1-np.exp(-.1))*(u[i-5]-y[i-1])
        m=step_response(t,y,u)
        self.assertAlmostEqual(m["rise_time_ms"],22,delta=1)
        self.assertAlmostEqual(m["response_delay_ms"],5,delta=1)
        self.assertAlmostEqual(m["steady_gain"],1,delta=.01)
        self.assertEqual(step_response(t,y,u*0)["status"],"insufficient_excitation")

    def test_noise_bias_sag(self):
        import windows_review as wr
        t=np.arange(16000)/1000
        u=t*0
        x=3*np.sin(2*np.pi*125*t)
        thr=np.where(t<7,300,700)
        vals={"setpoint[3]":thr,"vbatLatest":np.where(t<7,24,22),**{f"motor[{i}]":u+400+20*i for i in range(4)}}
        result=wr.diagnostics(t,{k:(x,u) for k in ("X","Y","Z")},{},vals,{},2047,{"X":dict(raw=4,hf=2,d=4)})
        self.assertEqual(result["voltage_sag_v"],2)
        self.assertEqual(result["motor_balance"]["span"],60)
        item=result["noise_sources"]["X"]
        self.assertAlmostEqual(item["pre_to_post_attenuation_db"],6.02,places=2)
        self.assertEqual(item["bands"][0]["label"],"疑似固定共振")

    def test_ap_intervals(self):
        data=dict(gyro_batches=[],parameters={},vehicle="ArduCopter",clipping={},vibration={})
        ap_log.assess(data,[(1,"ARM",1),(4,"ARM",0),(5,"ARM",1)],1)
        self.assertEqual(data["arm_intervals"][0]["duration_s"],3)
        self.assertIsNone(data["arm_intervals"][1]["duration_s"])
