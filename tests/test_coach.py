from copy import deepcopy
import unittest
import aircraft
import followup
import tuning


def bf_record(old=False):
    cfg={"rollPID":"42,77,40","pitchPID":"45,79,45","dshot_bidir":"1",
         "rpm_filter_harmonics":"3","simplified_pids_mode":"0"}
    cfg["d_min" if old else "d_max"]="30,36,0" if old else "48,56,0"
    return dict(firmware="bf",version="4.5.3" if old else "2026.6.2",vehicle="TESTBOARD",segment=1,
                parameters=cfg, duration_s=30,signal={"tracking":{"横滚":{}}, "gaps":0},pid_terms={"横滚":{"D":12}},
                motors={i:dict(top_pct=0) for i in range(4)},
                quiet={"横滚":{"seconds":14,"slow":1,"raw":12,"d":8,"hf":1,"rms":4,
                           "bins":{"30":{"count":4,"target":7,"hf":1,"rms":4}},"high_band":[60,600]}},
                source_sha256="a"*64,file="A.bbl")


def backup(old=False):
    limits=("d_min",30,36) if old else ("d_max",48,56)
    return f"""# Betaflight / STM32F405 (S405) {bf_record(old)['version']} Jan 1 2026
board_name TESTBOARD
profile 0
set p_roll = 1
profile 1
set simplified_pids_mode = OFF
set p_roll = 42
set i_roll = 77
set d_roll = 40
set p_pitch = 45
set i_pitch = 79
set d_pitch = 45
set {limits[0]}_roll = {limits[1]}
set {limits[0]}_pitch = {limits[2]}
profile 1
save
"""


class Coach(unittest.TestCase):
    def test_description(self):
        p=aircraft.describe("BF 3.5寸圈圈机 6S 2150KV 0.43kg 有杂音")
        self.assertEqual((p["prop"],p["kv"],p["grams"],p["kind"],p["cells"]),(3.5,2150,430,"cine",6))
        self.assertEqual(aircraft.describe("AP 轴距1050mm 二十四寸六轴")["prop"],24)
        self.assertIsNone(aircraft.describe("75mm whoop 1S")["prop"])
        self.assertIsNone(aircraft.describe("固定翼 32寸 翼展 900mm")["prop"])
        self.assertEqual(aircraft.describe("BF 五寸花飞 没有振动")["symptoms"],[])
        for text,kind in [("AP quadplane","vtol"),("AP 直升机","heli"),("AP八轴","octo"),
                          ("1.6寸whoop","whoop"),("七寸远航","long"),("5寸竞速","race"),("飞翼","wing")]:
            self.assertEqual(aircraft.describe(text)["kind"],kind)
        self.assertIn("Q_A_RAT",aircraft.guide("AP 垂起"))
        self.assertNotIn("ATC_RAT",aircraft.guide("AP 固定翼"))
        self.assertIn("get ez_enabled",aircraft.guide("INAV"))
        self.assertIn("dump all",aircraft.guide("INAV"))

    def test_bf_mapping(self):
        for old,cmd,restore in [(False,"set d_roll = 38","set d_roll = 40"),
                                (True,"set d_min_roll = 28","set d_min_roll = 30")]:
            r=tuning.plan(bf_record(old),"BF 五寸四轴 有杂音",backup(old))
            self.assertEqual(r["blocks"],[])
            self.assertEqual(r["candidate"][:2],["profile 1",cmd])
            self.assertIn(restore,r["rollback"])

    def test_bf_blocks(self):
        for wrong in ["",backup().replace("TESTBOARD","B"),backup().replace("2026.6.2","4.5.2"),
                      backup().replace("profile 1\nsave","profile 0\nsave"),backup().replace("OFF","ON"),
                      backup().replace("set p_pitch = 45","set p_pitch = 53"),backup()[:-5]]:
            self.assertFalse(tuning.plan(bf_record(),"BF 5寸花飞杂音",wrong)["candidate"])
        for text in ("AP 5寸四轴杂音","BF 5寸四轴 无杂音","BF 5寸四轴杂音 起飞上冲","BF 8寸花飞异响",
                     "BF 5寸六轴有异响","BF 5寸花飞异响 发热"):
            self.assertFalse(tuning.plan(bf_record(),text,backup())["candidate"],text)
        for change in ({"low_command":{"first":1}},{"duration_s":1},{"quiet":{}},{"motors":{}}):
            self.assertFalse(tuning.plan(dict(bf_record(),**change),"BF 五寸四轴 有异响",backup())["candidate"])

    def test_copter_anchors_and_limits(self):
        cfg={"ATC_RAT_RLL_P":.15,"ATC_RAT_PIT_P":.15,"FRAME_CLASS":1,"INS_GYRO_FILTER":20,
             "ATC_RAT_RLL_FLTD":12,"ATC_RAT_RLL_FLTT":10,"ATC_RAT_PIT_FLTD":10,"ATC_RAT_PIT_FLTT":10}
        data=dict(firmware="ap",vehicle="ArduCopter",version="4.5.5",parameters=cfg,duration_s=30,
                  signal={"tracking":{"横滚":{}}},vibration={"0":{"peak":12,"p95":[3,4,7]}},
                  clipping={"0":{"increase":0,"resets":0}})
        text="\n".join(f"{k} {v}" for k,v in cfg.items())
        result=tuning.plan(data,"AP 24寸四轴",text,True)
        self.assertIn("param set ATC_RAT_RLL_FLTD 10",result["candidate"])
        self.assertIn("param set ATC_RAT_RLL_FLTD 12",result["rollback"])
        self.assertFalse(tuning.plan(data,"AP 24寸四轴",text)["candidate"])
        for desc in ["AP 24寸直升机","AP 24寸六轴","AP 7寸四轴","AP 24寸四轴失控","AP 垂起"]:
            self.assertFalse(tuning.plan(data,desc,text,True)["candidate"])
        data["clipping"]["0"]["increase"]=1
        self.assertFalse(tuning.plan(data,"AP 24寸四轴",text,True)["candidate"])

    def test_narrow_lines(self):
        r=bf_record()
        r["parameters"].update(dyn_notch_min_hz="100",dyn_notch_max_hz="450",dyn_notch_count="1")
        r["quiet"]["横滚"].update(persistent_hz=[173,220],d=1)
        config=backup().replace("profile 0","set dyn_notch_count = 1\nset dyn_notch_min_hz = 100\nset dyn_notch_max_hz = 450\nprofile 0")
        result=tuning.plan(r,"BF 3.5寸圈圈机 震动",config)
        self.assertIn("set dyn_notch_count = 2",result["candidate"])
        self.assertIn("set dyn_notch_count = 1",result["rollback"])
        r["quiet"]["横滚"]["persistent_hz"]=[173]
        self.assertFalse(tuning.plan(r,"BF 3.5寸圈圈机 震动",config)["candidate"])

    def test_followup(self):
        a=bf_record()
        b=deepcopy(a)
        self.assertNotIn("metrics",followup.compare(a,b))
        b["source_sha256"]="b"*64
        b["quiet"]["横滚"]["bins"]["30"]["hf"]=.8
        self.assertIn("-20.0%",str(followup.compare(a,b)["metrics"]))
        b["quiet"]["横滚"]["bins"]["30"]["count"]=1
        self.assertEqual(followup.compare(a,b)["metrics"],[])
        b["vehicle"]="other"
        self.assertNotIn("metrics",followup.compare(a,b))
