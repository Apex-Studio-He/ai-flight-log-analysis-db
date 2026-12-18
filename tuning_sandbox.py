"""The only exporter of model changes. Input is data, never CLI text."""
import math
import re
from decimal import Decimal
import tuning

RED="HARDWARE_STOP"
YELLOW="DIAGNOSTIC_ONLY"
GREEN="CONTROLLED_TUNING"
BF_PID=re.compile(r"(p|i|d|d_min|d_max|f)_(roll|pitch)")
BF_FILTER={"gyro_lpf2_static_hz","dterm_lpf2_static_hz","dyn_notch_count"}
AP=re.compile(r"(?:(?:ATC_RAT_(?:RLL|PIT|YAW)|Q_A_RAT_(?:RLL|PIT)|(?:RLL|PTCH)_RATE)_(?:P|I|D|FF|FLTD|FLTT)|INS_GYRO_FILTER|INS_HNTCH_(?:FREQ|BW|REF))")


def ap_allowed(r,k):
    if not AP.fullmatch(k):
        return False
    c=r["parameters"]
    if r["vehicle"]=="ArduCopter":
        return (c.get("FRAME_CLASS") in (1,2,3,4,5,12) and k.startswith(("ATC_RAT_","INS_"))
                and (not k.startswith("INS_HNTCH_") or c.get("INS_HNTCH_ENABLE")==1))
    if r["vehicle"]!="ArduPlane":
        return False
    if c.get("Q_ENABLE",0)>0:
        return r["plan"]["route"]=="vtol" and k.startswith("Q_A_RAT_")
    return r["plan"]["route"]=="wing" and k.startswith(("RLL_RATE_","PTCH_RATE_","INS_GYRO_FILTER"))
DANGER=re.compile(r"(?i)\b(?:defaults|dfu|bl|arm|motor|resource|serial|mixer|reboot|erase|save|profile\s+\d+|set\s+\w+|param\s+show)\b")


def verified(r,backup):
    if not backup:
        return None,{}
    cfg=r["parameters"]
    if r["firmware"]=="inav":
        info,_=tuning.inav_settings(backup,r)
        return (info["profile"],info["values"]) if info else (None,{})
    if r["firmware"]=="ap":
        values=tuning.ap_settings(backup)
        keep={k:v for k,v in values.items() if (ap_allowed(r,k) or k in ("FRAME_CLASS","Q_ENABLE","Q_FRAME_CLASS","INS_GYRO_FILTER"))
              and k in cfg and math.isclose(v,cfg[k],abs_tol=1e-7)}
        need={"FRAME_CLASS","INS_GYRO_FILTER","ATC_RAT_RLL_P","ATC_RAT_PIT_P"}
        if r["vehicle"]=="ArduPlane":
            need=({"Q_ENABLE","Q_FRAME_CLASS","Q_A_RAT_RLL_P","Q_A_RAT_PIT_P"} if cfg.get("Q_ENABLE",0)>0
                  else {"RLL_RATE_P","PTCH_RATE_P","INS_GYRO_FILTER"})
            if cfg.get("Q_ENABLE",0)!=values.get("Q_ENABLE",0):
                return None,{}
        return None,keep if need<=keep.keys() else {}
    profile,why=tuning.bf_settings(backup,r)
    if why:
        return None,{}
    active=None
    values={}
    for line in backup.splitlines():
        if m:=re.fullmatch(r"profile\s+([0-5])",line.strip()):
            active=int(m[1])
        if active in (None,profile) and (m:=re.fullmatch(r"set\s+(\w+)\s*=\s*(\d{1,5})",line.strip())):
            k,v=m[1],int(m[2])
            if BF_PID.fullmatch(k):
                if k.startswith("f_"):
                    ff=tuning.intlist(cfg,"ff_weight")
                    if len(ff)<2 or ff[int(k=="f_pitch")]!=v:
                        continue
                values[k]=v
            if k in BF_FILTER and cfg.get(k)==str(v):
                values[k]=v
    return profile,values


def gate(r,backup,readonly=False,expert=False):
    p=r["plan"]
    symptoms=set(p["aircraft"]["symptoms"])
    red=[]
    if symptoms & {"上冲或失控","失步","发热"}:
        red.append("有上冲、失控、撞击、失步或过热反馈")
    if r.get("low_command"):
        red.append("低油门输出触顶")
    for k,m in r.get("motors",{}).items():
        if m.get("top_pct",0)>=5:
            red.append(f"电机 {k} 触顶达到 5%")
        if m.get("erpm_zero_while_above_mid",0):
            red.append(f"电机 {k} 较高输出时零转速，需排除遥测缺失")
    if any(v.get("top_pct",0)>=5 for v in r.get("outputs",{}).values() if v.get("is_motor")):
        red.append("RCOU 电机输出触顶达到 5%，核对动力余量和输出标定")
    if any(v["increase"] for v in r.get("clipping",{}).values()):
        red.append("IMU 削波计数增长")
    if any(max(v["p95"])>=30 for v in r.get("vibration",{}).values()):
        red.append("VIBE P95 达到 30 m/s²")
    timeline=[]
    def add(t,label):
        if t is not None:
            timeline.append(dict(at_s=t,event=label))
    add(r.get("low_command",{}).get("first"),"低油门输出触顶")
    for k,m in r.get("motors",{}).items():
        add(m.get("first_top"),f"电机 {k} 首次触顶")
        add(m.get("first_zero_s"),f"电机 {k} 输出较高但 eRPM 为零")
    for k,b in r.get("batteries",{}).items():
        add(b.get("at"),f'电池 {k} 最低 {b["min_v"]} V')
    for k,v in r.get("clipping",{}).items():
        add(v.get("first_rise_s"),f"IMU {k} 首次削波增长")
    for k,v in r.get("vibration",{}).items():
        add(v.get("at"),f'IMU {k} {v.get("axis","")} 振动峰值 {v.get("peak","")} m/s²')
    r["incident_timeline"]=sorted(timeline,key=lambda x:x["at_s"])
    profile,values=verified(r,backup)
    r.update(profile=profile,verified=values)
    blocks=list(p["blocks"])
    # Eligibility for a specific offline recipe is separate from model review.
    if expert and not readonly and values and not red and r["firmware"]=="bf":
        soft=("没有明确异响或振荡反馈","没有达到单轴 D 高频复核条件","没有足够证据支持本轮改值")
        if (p["aircraft"]["symptoms"] and any(q["seconds"]>=8 for q in r.get("quiet",{}).values())
                and r["vehicle"]!="unknown"):
            blocks=[s for s in blocks if not s.startswith(soft)]
            p["blocks"]=blocks.copy()
    if expert and values and not readonly and r["firmware"] in ("ap","inav"):
        soft=("没有足够证据支持本轮改值",)
        if r["firmware"]=="ap":
            if r["vehicle"]=="ArduPlane" and p["route"] in ("wing","vtol"):
                soft+=("固定翼、垂起与直升机",)
            if r["vehicle"]=="ArduCopter" and r["parameters"].get("FRAME_CLASS") in (1,2,3,4,5,12):
                soft+=("未选择 AP 首次配置","不符合仅一个 D","该尺寸没有采用")
            if not r.get("arm_intervals"):
                blocks.append("未确认解锁时段，仅诊断。")
        blocks=[b for b in blocks if not b.startswith(soft)]
        p["blocks"]=blocks.copy()
    if readonly:
        blocks.append("已选择只读诊断")
    if not values:
        blocks.append("同机配置未核验")
    if r["duration_s"]<8 or r["signal"].get("gaps",0) or not r["signal"].get("tracking"):
        blocks.append("信号时长、跟踪或连续性不足")
    if r["firmware"]=="ap" and r.get("primary"):
        main=r["primary"]
        if main.get("observed_s",main.get("duration_s",0))<8 or not main.get("tracking"):
            blocks.append("主统计区间有效速率数据不足")
        if any(max(x)>=30 for x in main.get("vibration",{}).values()):
            red.append("主解锁段 VIBE P95 达到 30 m/s²")
    if len(r.get("arm_intervals",[]))>1:
        blocks.append("存在多次解锁，按单次飞行复核")
    if r.get("vehicle")=="unknown":
        blocks.append("板型或机型不明")
    level=RED if red else YELLOW if blocks else GREEN
    r["safety_gate"]=dict(level=level,reasons=list(dict.fromkeys(red or blocks)))
    if level!=GREEN:
        p.update(candidate=[],rollback=[],reason="",blocks=list(dict.fromkeys(red+blocks)))
    if red:
        r.pop("llm",None)
        p.update(reference={},checks=["立即停飞。断电、拆桨后检查安装方向、桨叶、电机、减震、线束与供电。异常未排除不得试飞。"])
    for b in r.get("batteries",{}).values():
        cells=p["aircraft"]["cells"]
        b["min_per_cell_v"]=round(b["min_v"]/cells,3) if cells and len(r["batteries"])==1 else None
    if level==GREEN:
        # Route existing local proposals through the very same checks.
        values_to_try=[]
        for s in p["candidate"]:
            if m:=re.fullmatch(r"(?:param )?set (\w+) (?:= )?([.0-9]+)",s):
                k=m[1]
                values_to_try.append(dict(firmware=r["firmware"],profile=profile,param=k,current_value=values.get(k),
                    proposed_value=m[2],stage="Stage 1" if k in BF_FILTER or k.endswith("FLTD") else "Stage 2",
                    reason=p["reason"],risk="升温、跟踪变差或延迟增加应停止并回退"))
        trial=validate(r,values_to_try)
        p.update(candidate=trial["candidate"],rollback=trial["rollback"])
        if trial["blocked"]:
            p["blocks"]+=trial["blocked"]
            r["safety_gate"]=dict(level=YELLOW,reasons=p["blocks"])


def number(v):
    if not re.fullmatch(r"\d{1,5}(?:\.\d{1,10})?",str(v)):
        raise ValueError("数值格式不合法")
    return Decimal(str(v))


def check(r,x,approved):
    from llm_prompts import unsafe
    if not isinstance(x,dict) or unsafe(x):
        raise ValueError("包含禁用命令或非结构化内容")
    if not all(isinstance(x.get(k),str) and x[k].strip() for k in ("param","reason","stage")) or not isinstance(x.get("risk",x.get("watch_out")),str):
        raise ValueError("缺少参数、理由、阶段或风险")
    fw,k=r["firmware"],x["param"]
    if x.get("firmware")!=fw:
        raise ValueError("跨固件建议")
    bf=fw=="bf"
    nav=fw=="inav"
    if nav:
        fixed=r["plan"]["route"]=="wing"
        allowed=(r"fw_(?:p|i|ff)_(?:roll|pitch)|gyro_main_lpf_hz" if fixed else
                 r"mc_(?:p_yaw|(?:p|i|d|cd)_(?:roll|pitch))|gyro_main_lpf_hz|dterm_lpf_hz|dynamic_gyro_notch_(?:q|min_hz)")
        if (not re.fullmatch(allowed,k) or type(x.get("profile")) is not int or x["profile"]!=r["profile"]
                or not re.fullmatch(r"[78]\.\d+\.\d+",r["version"])):
            raise ValueError("INAV 版本、控制器或配置组不匹配")
    elif bf:
        if not re.fullmatch(r"(?:4\.[45]|2025\.12|2026\.6)\.\d+",r["version"]):
            raise ValueError("固件未验证")
        if type(x.get("profile")) is not int or x["profile"]!=r["profile"]:
            raise ValueError("配置组不符")
        if k.startswith("d_max_" if r["version"].startswith("4.") else "d_min_"):
            raise ValueError("动态 D 参数不适用于此版本")
        if BF_PID.fullmatch(k) and r["parameters"].get("simplified_pids_mode")!="0":
            raise ValueError("滑块模式不能散改 PID，请在调整面板预览阻尼滑块")
        if not BF_PID.fullmatch(k) and k not in BF_FILTER:
            raise ValueError("参数不在 BF 白名单")
    elif (fw!="ap" or not ap_allowed(r,k)
          or not re.fullmatch(r"4\.[456]\.\d+",r["version"])):
        raise ValueError("未核验的 AP 参数或控制器")
    if k not in r["verified"] or number(x.get("current_value"))!=number(r["verified"][k]):
        raise ValueError("原值与已核验配置不符")
    old,new=number(x["current_value"]),number(x.get("proposed_value"))
    if old<=0 or new<=0 or old==new or ((bf or nav) and new!=int(new)):
        raise ValueError("禁止启停、无变化或非整数 BF 值")
    if fw=="ap" and "official_limits" in r:
        from flightdiag.guards import metadata
        for value in (old,new):
            metadata(r["official_limits"].get(k),value)
    ratio=abs(new-old)/old
    filt=k in tuning.INAV_FILTER or k.startswith("INS_") or k in BF_FILTER or k.endswith(("FLTD","FLTT"))
    stage=1 if filt else 3 if k.startswith(("f_","fw_ff_","mc_cd_")) or k.endswith("_FF") else 2
    if x["stage"]!="Stage "+str(stage):
        raise ValueError("阶段与参数不匹配")
    if nav and filt:
        bounds={"gyro_main_lpf_hz":(10,500),"dterm_lpf_hz":(10,250),"dynamic_gyro_notch_q":(1,1000),"dynamic_gyro_notch_min_hz":(30,250)}
        lo,hi=bounds[k]
        if not lo<=new<=hi or ratio>Decimal(".20"):
            raise ValueError("INAV 滤波超范围")
    elif fw=="ap" and filt:
        lo,hi={"INS_HNTCH_FREQ":(10,400),"INS_HNTCH_BW":(1,200),"INS_HNTCH_REF":(.01,1),
               "INS_GYRO_FILTER":(10,100)}.get(k,(5,100))
        if not Decimal(str(lo))<=new<=hi or ratio>Decimal(".20"):
            raise ValueError("AP 滤波超范围")
        if k.startswith("INS_HNTCH_"):
            c={**r["parameters"],k:float(new)}
            if not 0<c.get("INS_HNTCH_BW",0)<c.get("INS_HNTCH_FREQ",0):
                raise ValueError("陷波带宽或中心频率不合理")
            if k.endswith("_REF") and c.get("INS_HNTCH_MODE")!=1:
                raise ValueError("只核验油门模式的参考比例")
    elif k=="dyn_notch_count":
        if not 1<=new<=4 or abs(new-old)>1:
            raise ValueError("动态陷波数量越界")
    elif filt:
        if ratio>Decimal(".20") or not (10<=new<=(1000 if bf else 100)):
            raise ValueError("滤波单步超过 20% 或超出复核范围")
    elif ratio>Decimal(".15") or abs(new-old)>8 or ((bf or nav) and new>200) or (fw=="ap" and new>(Decimal(".05") if k.endswith("_D") else 2)):
        raise ValueError("增益单步超过 15%、8 个单位或超出范围")
    if k in approved:
        raise ValueError("同一参数重复")
    if bf and k.startswith("d_"):
        axis=k.rsplit("_",1)[1]
        data={**r["verified"],**approved,k:new}
        base,cap=(("d_min_","d_") if r["version"].startswith("4.") else ("d_","d_max_"))
        if not 0<data.get(base+axis,0)<=data.get(cap+axis,0):
            raise ValueError("动态 D 基础值与上限冲突")
    family=k if filt and bf else k.rsplit("_",1)[-1] if not bf else k.split("_")[0]
    if nav:
        family=k if filt else k.rsplit("_",1)[0]
    return k,new,stage,family


def validate(r,changes,advanced=False,level=None):
    approved={}
    blocked=[]
    group=None
    reasons=[]
    for i,x in enumerate(changes,1):
        try:
            if r["safety_gate"]["level"]!=GREEN or level not in (None,GREEN):
                raise ValueError("门禁禁止改值")
            k,v,stage,family=check(r,x,approved)
            if group and group!=(stage,family):
                raise ValueError("非同阶段关联参数，留待下轮核验")
            if len(approved)>=(3 if advanced else 1):
                raise ValueError("本轮参数数量已达上限")
            approved[k]=v
            reasons.append(dict(param=k,reason=x["reason"],risk=x.get("risk",x.get("watch_out")),
                                delta_pct=round((float(v)/r["verified"][k]-1)*100,2)))
            group=(stage,family)
        except (ValueError,KeyError,TypeError) as exc:
            blocked.append(f"第 {i} 项已拦截 · {exc}")
    def render(rollback):
        if not approved:
            return []
        bf=r["firmware"] in ("bf","inav")
        lines=[f'profile {r["profile"]}'] if bf else []
        if r["firmware"]=="inav":
            lines.insert(0,f'mixer_profile {r["plan"]["mixer_profile"]}')
        for k in (reversed(approved) if rollback else approved):
            v=format(number(r["verified"][k]) if rollback else approved[k],"f")
            lines+=([f"set {k} = {v}",f"get {k}"] if bf else [f"param set {k} {v}",f"param show {k}"])
        return lines+(["save"] if bf else [])
    return dict(candidate=render(False),rollback=render(True),blocked=blocked,approved=reasons)
