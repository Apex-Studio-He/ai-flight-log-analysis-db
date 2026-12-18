"""ArduPilot DataFlash. Keep only numeric evidence and allowlisted firmware strings."""
from collections import defaultdict
from contextlib import closing, redirect_stdout, redirect_stderr
import math
import os
import re
import numpy as np
from windows_review import Batches,energy
from signal_ai import AXES, examine, rnd

TYPES = ["MSG","VER","MODE","ARM","ERR","VIBE","RATE","BAT","PARM","ATT","PIDR","PIDP","PIDY","PIQR","PIQP","PIQY","ISBH","ISBD","IMU","RCOU"]
EXTRA={"ESC":("RPM","Curr","Temp"),"FTN1":("PkAvg","BwAvg","SnX","SnY","SnZ"),
       "FTN2":("PkX","PkY","PkZ","EnX","EnY","EnZ"),"ARSP":("Airspeed","AirSpeed"),
       "PM":("Load","MaxT","NLon","NL"),"CTUN":("ThO","ThH")}
TYPES+=list(EXTRA)+[f"ESC{i}" for i in range(1,5)]
PARAM = re.compile(r"(?:MOT_(?:THST_HOVER|THST_EXPO|SPIN_MIN|SPIN_ARM|PWM_MIN|PWM_MAX)|FRAME_TYPE|ATC_ANG_(?:RLL|PIT|YAW)_P|INS_ACCEL_FILTER|ATC_ACCEL_(?:R|P|Y)_MAX|(?:AUTOTUNE|PSC|ARSP)_[A-Z0-9_]+|SCHED_LOOP_RATE|Q_M_THST_HOVER|INS_HNTCH_FM_RAT|(?:(?:ATC_RAT|Q_A_RAT)_(?:RLL|PIT|YAW)|(?:RLL|PTCH|YAW)_RATE)_(?:P|I|D|FF|FLTT|FLTE|FLTD|SMAX)|INS_(?:GYRO_FILTER|LOG_BAT_(?:MASK|OPT)|RAW_LOG_OPT|(?:HNTCH|HNTC2)_(?:ENABLE|FREQ|BW|MODE|HMNCS|REF|ATT|OPTS))|FRAME_CLASS|Q_FRAME_CLASS|Q_ENABLE|SERVO(?:[1-9]|1[0-6])_(?:FUNCTION|MIN|MAX))")
VERSION = re.compile(r"(ArduCopter|ArduPlane|Rover|ArduRover|ArduSub|AntennaTracker|Blimp)\s+V?([0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9.]+)?)")


def finite(*vals):
    return all(isinstance(v,(float,int)) and math.isfinite(v) for v in vals)


def read(path,*,snapshot=None):
    from pymavlink import DFReader
    try:
        # DFReader diagnostics may include private fields. Do not mix them into JSON.
        with open(os.devnull,"w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            with closing(DFReader.DFReader_binary(str(path))) as reader:
                return extract(reader,snapshot=snapshot)
    except (IndexError,KeyError,TypeError,AttributeError,ZeroDivisionError,OverflowError) as exc:
        raise ValueError("DataFlash 数据损坏或布局不支持") from exc


def extract(reader,*,snapshot=None):
    extra=defaultdict(list)
    rates, attitudes, events, parameters = [], [], [], {}
    vibes, clips, batteries = defaultdict(list), defaultdict(list), defaultdict(list)
    versions = set()
    pid=defaultdict(lambda:defaultdict(list))
    channels=defaultdict(list)
    currents=defaultdict(list)
    pid_errors=defaultdict(list)
    rate_errors=defaultdict(list)
    hover_samples=[]
    batches=Batches()
    changed=set()
    first, last, skipped, count = math.inf, 0, 0, 0
    while True:
        m = reader.recv_match(type=TYPES)
        if m is None:
            break
        count += 1
        if count > 2000000:
            raise ValueError("DataFlash 选取消息超过 200 万条，请按记录分段")
        kind = m.get_type()
        if kind in ("ISBH","ISBD","IMU"):
            batches.consume(m)
            continue
        if kind in EXTRA or kind.startswith("ESC"):
            if kind=="CTUN" and finite(getattr(m,"TimeUS",None),getattr(m,"ThO",None)):
                hover_samples.append((m.TimeUS/1e6,m.ThO,getattr(m,"ThH",None),getattr(m,"CRt",None)))
            group="ESC" if kind.startswith("ESC") else kind
            if finite(getattr(m,"TimeUS",None)):
                tag=group
                if group=="ESC":
                    tag+=str(int(m.I) if hasattr(m,"I") else int(kind[3:] or 1)-1)
                if group=="FTN2":
                    tag+="_"+str(int(getattr(m,"Id",0)))
                for field in EXTRA[group]:
                    value=getattr(m,field,None)
                    if finite(value):
                        extra[tag+"."+field].append((m.TimeUS/1e6,value))
            continue
        if kind in ("PIDR","PIDP","PIDY","PIQR","PIQP","PIQY"):
            if finite(getattr(m,"TimeUS",None)):
                first,last=min(first,m.TimeUS/1e6),max(last,m.TimeUS/1e6)
            target, actual = getattr(m,"Tar",None), getattr(m,"Act",None)
            if finite(target,actual):
                pid_errors[kind].append(target-actual)
            for field in ("P","I","D","FF","Err","Dmod","SRate","Flags"):
                value=getattr(m,field,None)
                if finite(value):
                    pid[kind][field].append(value)
            continue
        if kind=="RCOU":
            for i in range(1,17):
                value=getattr(m,"C"+str(i),None)
                if finite(value) and value>0:
                    channels[i].append(value)
            continue
        if kind in ("MSG","VER"):
            version = VERSION.match(str(getattr(m,"Message",getattr(m,"FWS",""))))
            if version:
                versions.add(version.groups())
            continue
        if kind=="PARM":
            name = (m.Name.decode("ascii","replace") if isinstance(m.Name,bytes) else str(m.Name)).rstrip("\0 ")
            # Full PARM is an ephemeral local export input, never evidence, prompt or database content.
            if (snapshot is not None and finite(m.Value) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,15}",name)
                    and not re.search(r"KEY|PASS|TOKEN|SECRET|CREDENTIAL|_LAT$|_LNG$|_LON$", name)):
                snapshot[name]=str(m.Value)
            if PARAM.fullmatch(name) and finite(m.Value):
                if name in parameters and parameters[name]!=rnd(m.Value,8):
                    changed.add(name)
                parameters[name] = rnd(m.Value,8)
            continue
        if not finite(getattr(m,"TimeUS",None)):
            skipped += 1
            continue
        time = m.TimeUS/1e6
        first,last = min(first,time),max(last,time)
        if kind == "RATE":
            vals = [getattr(m,k,None) for k in ("R","RDes","P","PDes","Y","YDes")]
            for i,axis in enumerate(("roll","pitch","yaw")):
                actual,target=vals[2*i:2*i+2]
                if finite(actual,target):
                    rate_errors[axis].append(target-actual)
            if finite(*vals):
                rates.append((time,*vals))
            else:
                skipped += 1
        elif kind == "ATT":
            vals = [getattr(m,k,None) for k in ("Roll","DesRoll","Pitch","DesPitch","Yaw","DesYaw")]
            if finite(*vals):
                attitudes.append((time,*vals))
        elif kind == "VIBE":
            imu = int(getattr(m,"IMU",0))
            if finite(*(getattr(m,"Vibe"+k,None) for k in "XYZ")):
                vibes[imu].append((time,m.VibeX,m.VibeY,m.VibeZ))
            if finite(getattr(m,"Clip",None)):
                clips[imu].append((time,int(m.Clip)))
            for i in range(3):
                if finite(getattr(m,"Clip"+str(i),None)):
                    clips[i].append((time,int(getattr(m,"Clip"+str(i)))))
        elif kind == "BAT" and finite(m.Volt) and m.Volt>0:
            index = int(getattr(m,"Inst",0))
            batteries[index].append((time,m.Volt))
            if finite(getattr(m,"Curr",None)):
                currents[index].append((m.Curr,m.Volt,time))
        elif kind == "ARM":
            events.append([time,"ARM",int(m.ArmState)])
        elif kind == "MODE":
            events.append([time,"MODE",int(getattr(m,"ModeNum",getattr(m,"Mode",-1)))])
        elif kind == "ERR":
            events.append([time,"ERR",int(m.Subsys),int(m.ECode)])
    if not math.isfinite(first) and (parameters or channels):
        first=last=0
    if not math.isfinite(first) or not (rate_errors or pid_errors or vibes or attitudes or batteries or parameters or channels or clips):
        raise ValueError("未找到可用的 AP 机载数据")
    if len(versions)>1:
        raise ValueError("一份日志包含多种固件版本，请拆分后分析")
    vehicle, version = next(iter(versions),("unknown",""))
    notes = ["时间相对首条选取的传感器或事件消息，覆盖地面记录，不代表实际在空时长。"]
    out = dict(firmware="ap",ruleset="ap-log-triage@1",vehicle=vehicle,version=version,segment=1,duration_s=rnd(last-first),
               events=[[rnd(t-first),*data] for t,*data in sorted(events)[:200]],
               event_count=len(events),parameters=parameters,skipped=skipped,notes=notes,
               vibration={},clipping={},batteries={},signal={})
    out["pid_terms"]={name:{k:energy(np.array(v)) for k,v in group.items() if k in ("P","I","D","FF","Err")} for name,group in pid.items()}
    out["gyro_batches"]=batches.finish(parameters)
    out["dropped_batches"]=batches.invalid+int(batches.active is not None)
    out["changed_in_flight"]=sorted(changed)
    out["outputs"]={str(i):dict(function=parameters.get(f"SERVO{i}_FUNCTION"),min=min(v),max=max(v),mean_pwm=rnd(np.mean(v)),
            span95=rnd(np.percentile(v,95)-np.percentile(v,5),1)) for i,v in channels.items()}
    if vehicle not in ("ArduCopter","ArduPlane"):
        notes.append("仅展示通用数据，不套用航空器调参或跟踪判断。")
    elif len(rates)>1:
        a = np.asarray(rates)
        out["signal"] = examine(a[:,0]-first,{axis:(a[:,1+i*2],a[:,2+i*2]) for i,axis in enumerate(AXES)})
    else:
        notes.append("连续三轴 RATE 不足，仅统计可用轴，无法分析跟踪时间窗。")
    if attitudes and vehicle in ("ArduCopter","ArduPlane"):
        a = np.asarray(attitudes)[:,1:]
        errors = (a[:,::2]-a[:,1::2]+180)%360-180
        if vehicle=="ArduPlane":
            errors=errors[:,:2]
            notes.append("固定翼仅比较横滚和俯仰姿态。垂起、转换和巡航若混合，整段均值不能代表单一阶段。")
        out["attitude_rms_deg"] = {axis:rnd(v) for axis,v in zip(AXES,np.sqrt((errors**2).mean(0)))}
    for imu,values in vibes.items():
        a = np.asarray(values)
        peak = np.unravel_index(np.argmax(a[:,1:]),a[:,1:].shape)
        out["vibration"][str(imu)] = dict(mean=list(map(rnd,a[:,1:].mean(axis=0))),
                peak_xyz=list(map(rnd,a[:,1:].max(axis=0))),
                over_30_axes=[axis for axis,v in zip("XYZ",a[:,1:].max(axis=0)) if v>30],
                p95=[rnd(v) for v in np.percentile(a[:,1:],95,axis=0)],
                peak=rnd(a[peak[0],peak[1]+1]),axis="XYZ"[peak[1]], at=rnd(a[peak[0],0]-first), samples=len(a))
    for imu,values in clips.items():
        delta = np.diff([v for t,v in values])
        out["clipping"][str(imu)] = dict(increase=int(delta[delta>0].sum()),resets=int((delta<0).sum()),
                samples=len(values),initial=values[0][1],final=values[-1][1],
                first_rise_s=next((rnd(values[i+1][0]-first) for i in np.flatnonzero(delta>0)),None))
    for instance,values in batteries.items():
        when,volts = min(values,key=lambda row:row[1])
        out["batteries"][str(instance)] = dict(min_v=rnd(volts),max_v=rnd(max(v for _,v in values)),at=rnd(when-first),span_v=rnd(max(v for _,v in values)-volts))
    for index, pairs in currents.items():
        a = np.asarray(pairs)
        current, voltage, _ = a.T
        lo, hi = np.percentile(current,[20,80])
        item = out["batteries"][str(index)]
        item.update(mean_a=rnd(current.mean()),peak_a=rnd(current.max()))
        if hi > lo and len(current) >= 10:
            item["load_sag_v"] = rnd(np.median(voltage[current<=lo])-np.median(voltage[current>=hi]))
    out["rate_tracking"] = {k:dict(samples=len(v),rms_deg_s=rnd(np.sqrt(np.mean(np.square(v))),6),
                                     peak_deg_s=rnd(max(map(abs,v)),6)) for k,v in rate_errors.items()}
    out["pid_tracking"] = {k:dict(samples=len(v),peak_native=rnd(max(map(abs,v)),6),rms_native=rnd(np.sqrt(np.mean(np.square(v))),6))
                           for k,v in pid_errors.items()}
    motor_means = []
    for i, samples in channels.items():
        item = out["outputs"][str(i)]
        if item["function"] not in range(33,41) and item["function"] not in range(82,86):
            continue
        values = np.asarray(samples)
        item["is_motor"] = True
        motor_means.append(item["mean_pwm"])
        lo,hi = (parameters.get(f"SERVO{i}_{key}") for key in ("MIN","MAX"))
        if vehicle=="ArduCopter" and parameters.get("MOT_PWM_MAX",0)>parameters.get("MOT_PWM_MIN",0)>0:
            lo,hi=parameters["MOT_PWM_MIN"],parameters["MOT_PWM_MAX"]
        if lo and hi and hi>lo:
            item.update(lower_pwm=lo,upper_pwm=hi)
            item["top_pct"] = rnd(100*np.mean(values>=hi))
            item["bottom_pct"] = rnd(100*np.mean(values<=lo))
    if len(motor_means)>1:
        out["motor_span_pwm"] = rnd(max(motor_means)-min(motor_means))
        notes.append("电机均值覆盖全段。触顶按已记录的通道上下限估算，需核对输出协议和解锁时段。")
    if not vibes:
        notes.append("缺少 VIBE，无法判断加速度计振动。")
    if len(events)>200:
        notes.append("事件过多，仅显示最早 200 条。")
    assess(out,events,first)
    from ap_metrics import enrich
    from flightdiag.ap_hover import hover_current
    hover_current(out,first,hover_samples,currents)
    enrich(out,first,last,rates,attitudes,vibes,batteries,pid,extra)
    return out


def assess(out,events,first):
    intervals=[]
    start=None
    for t,kind,state,*_ in sorted(events):
        if kind!="ARM":
            continue
        if state==1 and start is None:
            start=t
        if state==0 and start is not None:
            intervals.append(dict(start_s=rnd(start-first),end_s=rnd(t-first),duration_s=rnd(t-start)))
            start=None
    if start is not None:
        intervals.append(dict(start_s=rnd(start-first),end_s=None,duration_s=None))
    out["arm_intervals"]=intervals
    c=out["parameters"]
    freq,bw,mode,mask=[c.get("INS_HNTCH_"+s) for s in ("FREQ","BW","MODE","HMNCS")]
    def coverage(band):
        if not c.get("INS_HNTCH_ENABLE") or not freq or not bw or mode is None or not mask:
            return "未启用或信息不全"
        if mode!=0:
            return "动态跟踪，需同步中心频率"
        lo,hi=map(float,band.split("–"))
        for j in range(1,17):
            if int(mask)&(1<<(j-1)) and lo<=j*(freq+bw/2) and hi>=j*(freq-bw/2):
                return f"与第 {j} 次谐波名义带相交"
        return "未重合"
    out["notch_review"]=[dict(sensor=b["sensor"],axis=b["axis"],stage=b["stage"],band=b["peak_band"],
        mode=mode,freq=freq,bw=bw,gyro_filter=c.get("INS_GYRO_FILTER"),coverage=coverage(b["peak_band"]))
        for b in out["gyro_batches"]]
    out["autotune_checks"]={
        "Copter 机型":out["vehicle"]=="ArduCopter",
        "各 IMU 振动 P95 低于 30":bool(out["vibration"]) and all(max(v["p95"])<30 for v in out["vibration"].values()),
        "削波计数稳定":bool(out["clipping"]) and all(v["samples"]>1 and not (v["increase"] or v["resets"]) for v in out["clipping"].values()),
        "滤前和滤后均有批次":{"滤前","滤后"}<={v["stage"] for v in out["gyro_batches"]},
        "机械、重心、稳定悬停与动力余量需人工确认":None}
