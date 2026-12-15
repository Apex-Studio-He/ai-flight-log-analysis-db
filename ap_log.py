"""ArduPilot DataFlash. Keep only numeric evidence and allowlisted firmware strings."""
from collections import defaultdict
from contextlib import closing, redirect_stdout, redirect_stderr
import math
import os
import re
import numpy as np
from pymavlink import DFReader
from signal_ai import AXES, examine, rnd

TYPES = ["MSG","VER","MODE","ARM","ERR","VIBE","RATE","BAT","PARM","ATT"]
PARAM = re.compile(r"(?:ATC_RAT_(?:RLL|PIT|YAW)_(?:P|I|D|FF|FLTT|FLTE|FLTD)|INS_(?:GYRO_FILTER|HNTCH_(?:ENABLE|FREQ|BW|MODE)))")
VERSION = re.compile(r"(ArduCopter|ArduPlane|Rover|ArduRover|ArduSub|AntennaTracker|Blimp)\s+V?([0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9.]+)?)")


def finite(*vals):
    return all(isinstance(v,(float,int)) and math.isfinite(v) for v in vals)


def read(path):
    try:
        # DFReader diagnostics may include private fields. Do not mix them into JSON.
        with open(os.devnull,"w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            with closing(DFReader.DFReader_binary(str(path))) as reader:
                return extract(reader)
    except (IndexError,KeyError,TypeError,AttributeError,ZeroDivisionError,OverflowError) as exc:
        raise ValueError("DataFlash 数据损坏或布局不支持") from exc


def extract(reader):
    rates, attitudes, events, parameters = [], [], [], {}
    vibes, clips, batteries = defaultdict(list), defaultdict(list), defaultdict(list)
    versions = set()
    first, last, skipped, count = math.inf, 0, 0, 0
    while True:
        m = reader.recv_match(type=TYPES)
        if m is None:
            break
        count += 1
        if count > 2000000:
            raise ValueError("DataFlash 选取消息超过 200 万条，请按记录分段")
        kind = m.get_type()
        if kind in ("MSG","VER"):
            version = VERSION.match(str(getattr(m,"Message",getattr(m,"FWS",""))))
            if version:
                versions.add(version.groups())
            continue
        if kind=="PARM":
            name = str(m.Name)
            if PARAM.fullmatch(name) and finite(m.Value):
                parameters[name] = rnd(m.Value,6)
            continue
        if not finite(getattr(m,"TimeUS",None)):
            skipped += 1
            continue
        time = m.TimeUS/1e6
        first,last = min(first,time),max(last,time)
        if kind == "RATE":
            vals = [getattr(m,k,None) for k in ("R","RDes","P","PDes","Y","YDes")]
            if finite(*vals):
                rates.append((time,*vals))
            else:
                skipped += 1
        elif kind == "ATT":
            vals = [getattr(m,k,None) for k in ("Roll","DesRoll","Pitch","DesPitch","Yaw","DesYaw")]
            if finite(*vals):
                attitudes.append(vals)
        elif kind == "VIBE":
            imu = int(getattr(m,"IMU",0))
            if finite(m.VibeX,m.VibeY,m.VibeZ):
                vibes[imu].append((time,m.VibeX,m.VibeY,m.VibeZ))
            if hasattr(m,"Clip"):
                clips[imu].append((time,int(m.Clip)))
            for i in range(3):
                if hasattr(m,"Clip"+str(i)):
                    clips[i].append((time,int(getattr(m,"Clip"+str(i)))))
        elif kind == "BAT" and finite(m.Volt) and m.Volt>0:
            batteries[int(getattr(m,"Inst",0))].append((time,m.Volt))
        elif kind == "ARM":
            events.append([time,"ARM",int(m.ArmState)])
        elif kind == "MODE":
            mode = getattr(m, "ModeNum", None)
            if mode is None:
                mode = getattr(m, "Mode", None)
            if finite(mode):
                events.append([time, "MODE", int(mode)])
        elif kind == "ERR":
            events.append([time,"ERR",int(m.Subsys),int(m.ECode)])
    if not math.isfinite(first) or not (rates or vibes or attitudes or batteries):
        raise ValueError("未找到可用的 AP 机载数据")
    if len(versions)>1:
        raise ValueError("一份日志包含多种固件版本，请拆分后分析")
    vehicle, version = next(iter(versions),("unknown",""))
    notes = ["时间相对首条选取的传感器或事件消息，覆盖地面记录，不代表实际在空时长。"]
    out = dict(firmware="ap",vehicle=vehicle,version=version,segment=1,duration_s=rnd(last-first),
               events=[[rnd(t-first),*data] for t,*data in sorted(events)[:200]],
               event_count=len(events),parameters=parameters,skipped=skipped,notes=notes,
               vibration={},clipping={},batteries={},signal={})
    if vehicle!="ArduCopter":
        notes.append("未识别为 Copter，仅展示通用数据，不套用 Copter 调参或跟踪判断。")
    elif len(rates)>1:
        a = np.asarray(rates)
        out["signal"] = examine(a[:,0]-first,{axis:(a[:,1+i*2],a[:,2+i*2]) for i,axis in enumerate(AXES)})
    else:
        notes.append("缺少足量 RATE，不能计算角速度跟踪误差。")
    if attitudes and vehicle=="ArduCopter":
        a = np.asarray(attitudes)
        errors = (a[:,::2]-a[:,1::2]+180)%360-180
        out["attitude_rms_deg"] = {axis:rnd(v) for axis,v in zip(AXES,np.sqrt((errors**2).mean(0)))}
    for imu,values in vibes.items():
        a = np.asarray(values)
        peak = np.unravel_index(np.argmax(a[:,1:]),a[:,1:].shape)
        out["vibration"][str(imu)] = dict(p95=[rnd(v) for v in np.percentile(a[:,1:],95,axis=0)],
                peak=rnd(a[peak[0],peak[1]+1]),axis="XYZ"[peak[1]], at=rnd(a[peak[0],0]-first), samples=len(a))
    for imu,values in clips.items():
        delta = np.diff([v for t,v in values])
        out["clipping"][str(imu)] = dict(increase=int(delta[delta>0].sum()),resets=int((delta<0).sum()),
                samples=len(values),initial=values[0][1],
                first_rise_s=next((rnd(values[i+1][0]-first) for i in np.flatnonzero(delta>0)),None))
    for instance,values in batteries.items():
        when,volts = min(values,key=lambda row:row[1])
        out["batteries"][str(instance)] = dict(min_v=rnd(volts),at=rnd(when-first))
    if not vibes:
        notes.append("缺少 VIBE，无法判断加速度计振动。")
    if len(events)>200:
        notes.append("事件过多，仅显示最早 200 条。")
    return out
