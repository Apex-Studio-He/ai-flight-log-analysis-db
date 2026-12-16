"""INAV 7/8 Blackbox. The pinned decoder uses raw integer deg/s and numeric BOX flags."""
import csv
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np

from bf_log import measure_values
from flightlog import ROOT, MAX_ROWS, decode_blackbox, split_name
from signal_ai import AXES, rnd, spectrum

MODES=((18,"失控保护"),(8,"RTH"),(19,"航点"),(9,"定点"),(44,"巡航"),(35,"航向保持"),
       (14,"弹射"),(10,"手动"),(3,"定高"),(1,"自稳"),(2,"地平线"))


def read(path,segment,header,decoder=None):
    fw,version,board,raw=header
    if fw!="inav" or not re.fullmatch(r"[78]\.\d+\.\d+(?:[-+][\w.]+)?",version):
        raise ValueError("仅支持核验过单位的 INAV 7/8")
    decoder=decoder or ROOT/".tools/inav_blackbox_decode.exe"
    with TemporaryDirectory(prefix="flight-inav-") as tmp:
        source,_=decode_blackbox(path,Path(tmp),str(decoder),segment,inav=True)
        cfg=json.loads(raw)
        result=measure(source,cfg,native=True)
    return dict(firmware=fw,version=version,vehicle=board or "unknown",parameters=cfg,segment=segment,**result)


def measure(source,cfg,native=False):
    selected={}
    with source.open(encoding="utf-8-sig",newline="") as f:
        for i,col in enumerate(next(csv.reader(f,skipinitialspace=True))):
            key,unit=split_name(col)
            if key=="time" and unit!="us":
                raise ValueError("INAV 时间单位不是 us")
            if key=="vbat" and unit=="V":
                key="vbatLatest"
            elif re.fullmatch(r"(gyroADC|gyroRaw|axisRate|setpoint)\[[0-2]\]",key):
                if unit not in ("deg/s","°/s") and not (native and unit=="未标注"):
                    continue
                key=key.replace("gyroRaw","gyroUnfilt").replace("axisRate","setpoint")
            elif key not in ("time","navState","flightModeFlags") and not re.fullmatch(
                    r"(axis[PIFD]|motor|servo|rcCommand|rcData|eRPM)\[\d+\]",key):
                continue
            if key in selected:
                raise ValueError("重复的 INAV 解码字段")
            selected[key]=i
        convert={selected[k]:lambda s:float(s.strip() or -1) for k in ("flightModeFlags","navState") if k in selected}
        data=np.loadtxt(f,delimiter=",",usecols=tuple(selected.values()),ndmin=2,converters=convert,
                           comments=None,max_rows=MAX_ROWS+1)
    if "time" not in selected or not 2<=len(data)<=MAX_ROWS:
        raise ValueError("缺少 INAV 时间或帧数不合规")
    values=dict(zip(selected,data.T))
    flags=values.pop("flightModeFlags",None)
    states=values.pop("navState",None)
    if not all(np.isfinite(v).all() for v in values.values()):
        raise ValueError("存在缺失的核心信号")
    t=(values["time"]-values["time"][0])/1e6
    # rcCommand is constrained by motor limits. Only rcData is a pilot throttle input.
    throttle=values.pop("rcData[3]",None)
    values.pop("rcCommand[3]",None)
    if throttle is not None and 750<=min(throttle)<=max(throttle)<=2250:
        values["rcCommand[3]"]=throttle
        values["setpoint[3]"]=np.clip(throttle-1000,0,1000)
    result=measure_values(values,1,cfg)
    result["notes"][0]="INAV 角速度使用 °/s。目标来自控制器，导航模式下不能直接解释为手动打杆。"
    if not result["signal"]["tracking"]:
        result["notes"].append("缺少单位可核验的目标或陀螺，跳过闭环判断。")
    for i,axis in enumerate(AXES):
        for name,label in (("gyroADC","滤后"),("gyroUnfilt","滤前")):
            x=values.get(f"{name}[{i}]")
            if x is not None and axis+label not in result["signal"]["spectra"]:
                spec=spectrum(t,x,np.median(np.diff(t)))
                if spec:
                    result["signal"]["spectra"][axis+label]=spec
    servos={}
    for k,v in values.items():
        if not k.startswith("servo[") or not 500<=v.min()<=v.max()<=2500:
            continue
        servos[k]=dict(min_us=int(min(v)),max_us=int(max(v)),travel_us=int(np.ptp(v)),
                       median_offset_us=rnd(np.median(v)-1500),
                       nominal_limit_pct=rnd(100*np.mean((v<=1000)|(v>=2000))))
    result["servos"]=servos
    if servos:
        result["notes"].append("舵机按 1500 µs 和 1000–2000 µs 名义范围统计，需核对输出映射及实际端点。")
    modes=[]
    if flags is not None or states is not None:
        flags=np.nan_to_num(flags,nan=-1).astype(np.int64) if flags is not None else np.full(len(t),-1)
        state=np.nan_to_num(states,nan=-1).astype(int) if states is not None else np.full(len(t),-1)
        indices=np.r_[0,1+np.flatnonzero((np.diff(flags)!=0)|(np.diff(state)!=0)),len(t)]
        for a,b in zip(indices,indices[1:]):
            mode=next((s for bit,s in MODES if flags[a]>=0 and flags[a]&(1<<bit)),
                      "未标注" if flags[a]<0 else "速率或其他")
            modes.append(dict(mode=mode,nav_state=int(state[a]),start_s=rnd(t[a]),end_s=rnd(t[b-1])))
        result["mode_count"]=len(modes)
    result["mode_intervals"]=modes[:200]
    result["navigation_mixed"]=any(x["mode"] in ("RTH","巡航","定点","航点","航向保持","失控保护","弹射")
                                   or x["nav_state"]>1 for x in modes)
    if result["navigation_mixed"]:
        result["notes"].append("含导航纠偏，整段指标仅作参考。请用相同模式的独立日志复核。")
    return result
