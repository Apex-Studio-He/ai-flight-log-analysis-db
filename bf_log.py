"""Blackbox to evidence. Read raw rotational units to avoid legacy decoder scaling."""
import csv
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from flightlog import decode_blackbox, split_name, MAX_ROWS
from windows_review import quiet,releases,energy,diagnostics
from signal_ai import AXES, examine, rnd


def read(path, segment, header, decoder):
    fw,version,target,raw = header
    config = json.loads(raw)
    if fw!="bf":
        raise ValueError("此段不是 Betaflight")
    if not re.fullmatch(r"(?:4\.[345]|2025\.12|2026\.(?:6|12))\.\d+(?:[-+][\w.]+)?",version):
        raise ValueError("该版本的 BF 角速度单位尚未核对，未生成跟踪判断")
    if version.startswith("4.3."):
        config.setdefault("blackbox_high_resolution","0")
    if config.get("blackbox_high_resolution") not in ("0","1"):
        raise ValueError("缺少 BF 高分辨率标志，无法确认角速度倍率")
    scale = 10 if config["blackbox_high_resolution"]=="1" else 1
    with TemporaryDirectory(prefix="flight-review-") as tmp:
        source,_ = decode_blackbox(path,Path(tmp),decoder,segment)
        out = measure(source,scale,config)
        from flightdiag.metrics import measure as triage
        out["metrics"] = triage(source,None,None,scale,config)
    return dict(firmware="bf", version=version, vehicle=target or "unknown", parameters=config,
                segment=segment, scale=scale, **out)


def measure(source,scale,config):
    selected = {}
    with source.open(encoding="utf-8-sig",newline="") as f:
        columns = next(csv.reader(f,skipinitialspace=True))
        for i,header in enumerate(columns):
            key,unit=split_name(header)
            key=key.replace("gyroUnfiltered[","gyroUnfilt[")
            if key=="time" and unit!="us":
                raise ValueError("解码器时间单位不是 us")
            if key=="vbatLatest" and unit!="V":
                continue
            if key in ("time","vbatLatest") or re.fullmatch(
                    r"(gyroADC|gyroUnfilt|setpoint|axisP|axisI|axisF|axisD|motor|eRPM|rcCommand)\[\d+\]",key):
                if key in selected:
                    raise ValueError("解码字段名重复")
                selected[key]=i
        data=np.loadtxt(f,delimiter=",",usecols=tuple(selected.values()),ndmin=2,
                        max_rows=MAX_ROWS+1,comments=None)
    if not 2<=len(data)<=MAX_ROWS or "time" not in selected or not np.isfinite(data).all():
        raise ValueError("解码无有效时间序列、包含无效值或超过 200 万行")
    return measure_values(dict(zip(selected,data.T)),scale,config)


def measure_values(values,scale,config):
    t=(values["time"]-values["time"][0])/1e6
    pairs,channels={},{}
    for j,axis in enumerate(AXES):
        actual,goal=f"gyroADC[{j}]",f"setpoint[{j}]"
        if actual in values and goal in values:
            pairs[axis]=(values[actual]/scale,values[goal]/scale)
            if f"gyroUnfilt[{j}]" in values:
                channels[axis+"滤前"]=values[f"gyroUnfilt[{j}]"]/scale
            if f"axisD[{j}]" in values:
                channels[axis+"D项"]=values[f"axisD[{j}]"]
    notes=["时间相对本段第一帧，包含起降与地面记录。频谱主峰不能单独证明共振或失步。"]
    if not pairs:
        notes.append("缺少对应的 gyroADC 或 setpoint 列，跳过跟踪和窗口检测。")
    result=dict(duration_s=rnd(t[-1],5),notes=notes,signal=examine(t,pairs,channels),
                motors={},batteries={},events=[])
    result["pid_terms"]={axis:{k:energy(values[f"axis{k}[{i}]"]) for k in "PIDF" if f"axis{k}[{i}]" in values} for i,axis in enumerate(AXES)}
    result["releases"]=releases(t,pairs)
    if "vbatLatest" in values:
        voltage=values["vbatLatest"]
        pos=np.flatnonzero(voltage>0)
        if len(pos):
            idx=pos[np.argmin(voltage[pos])]
            result["batteries"]["0"]=dict(min_v=rnd(voltage[idx]),at=rnd(t[idx]))
    bounds=config.get("motorOutput","").split(",")
    if len(bounds)==2 and int(bounds[1])>int(bounds[0]):
        low,high=map(int,bounds)
        for key,v in values.items():
            if not key.startswith("motor["):
                continue
            motor=int(key[6:-1])+1
            at_top=v>=high
            hits=np.flatnonzero(at_top)
            rec={"min":int(v.min()),"max":int(v.max()),"upper":high,
                 "top_pct":rnd(100*at_top.mean()),"first_top":rnd(t[hits[0]]) if len(hits) else None}
            speed=values.get(f"eRPM[{motor-1}]")
            if speed is not None:
                zero=np.flatnonzero((speed==0)&(v>(low+high)/2))
                rec["erpm_zero_while_above_mid"]=len(zero)
                rec["first_zero_s"]=rnd(t[zero[0]]) if len(zero) else None
            result["motors"][str(motor)]=rec
        result["quiet"]=quiet(t,pairs,channels,values.get("setpoint[3]"),
                [v for k,v in values.items() if k.startswith("motor[")],high)
        if result["motors"]:
            notes.append("电机编号从 1 开始。触顶指指令达到日志头上限，电气转速零值也可能是遥测缺失。")
            cmd=values.get("rcCommand[3]")
            if cmd is not None:
                touched=np.logical_or.reduce([v>=high for k,v in values.items() if k.startswith("motor[")])
                if 800<=cmd.min()<=cmd.max()<=2200:
                    pos=np.flatnonzero(touched & (cmd<=1200))
                    if len(pos):
                        result["low_command"]=dict(first=rnd(t[pos[0]],4),samples=len(pos),
                                                   command=int(cmd[pos[0]]))
    result.update(diagnostics(t,pairs,channels,values,config,high if result["motors"] else 0,result.get("quiet",{})))
    if not result["motors"]:
        notes.append("缺少电机范围或输出，未判断指令触顶。")
    return result
