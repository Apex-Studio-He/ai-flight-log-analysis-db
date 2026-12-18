"""Bounded, reversible test suggestions. Never execute a flight controller command."""
import math
import re
from aircraft import MULTI, describe, query


def intlist(config,key):
    s=config.get(key,"")
    return list(map(int,s.split(","))) if isinstance(s,str) and re.fullmatch(r"\d+(?:,\d+)*",s) else []


def backup_text(path):
    if path.stat().st_size>4*1024**2:
        raise ValueError("配置备份超过 4 MiB，请选择文本文件。")
    raw=path.read_bytes()
    return raw.decode("utf-16" if raw[:2] in (b'\xff\xfe',b'\xfe\xff') else "utf-8-sig")


def bf_settings(text,r):
    """Recognise dump all. The last profile instruction restores the selected PID profile."""
    versions=set(re.findall(r"(?im)^#\s*Betaflight\s+[^\n]*?\b(\d+\.\d+\.\d+(?:[-+][\w.]+)?)\s",text))
    boards=set(re.findall(r"(?im)^board_name\s+([\w-]+)\s*$",text))
    if versions!={r["version"]} or boards!={r["vehicle"]}:
        return None,"备份里的 BF 精确版本或 board_name 没有与日志匹配。"
    active=None
    profiles={}
    common={}
    seen=[]
    for line in text.splitlines():
        line=line.strip()
        m=re.fullmatch(r"profile\s+([0-5])",line)
        if m:
            active=int(m[1])
            seen.append(active)
            profiles.setdefault(active,{})
        m=re.fullmatch(r"set\s+([a-z0-9_]+)\s*=\s*([A-Za-z_0-9.-]+)",line)
        if m:
            target=common if active is None else profiles[active]
            if m[1] in target and target[m[1]]!=m[2]:
                return None,"备份内同一参数有相互冲突的值。"
            target[m[1]]=m[2]
    if active is None or len(seen)<2 or active not in seen[:-1] or not re.search(r"(?m)^save\s*$",text):
        return None,"没有找到 dump all 的完整配置组和恢复行，请导入完整输出。"
    values={**common,**profiles[active]}
    cfg=r["parameters"]
    modern=not r["version"].startswith("4.")
    key="d_max" if modern else "d_min"
    dlim=intlist(cfg,key)
    expected={}
    for i,(axis,field) in enumerate([("roll","rollPID"),("pitch","pitchPID")]):
        triplet=intlist(cfg,field)
        if len(triplet)<3 or len(dlim)<2:
            return None,"日志缺少 P/I/D 或动态 D 上下限。"
        expected.update({f"{letter}_{axis}":str(n) for letter,n in zip("pid",triplet)})
        expected[f"{key}_{axis}"]=str(dlim[i])
    if any(values.get(k)!=v for k,v in expected.items()):
        return None,"当前 profile 的 P/I/D 或动态 D 边界与这段日志不一致。"
    if values.get("simplified_tuning","OFF")!="OFF" or values.get("simplified_pids_mode")!="OFF" or cfg.get("simplified_pids_mode")!="0":
        return None,"简化 PID 滑块启用或状态未知。先核对阻尼滑块并预览联动，不叠加单项 D。"
    return active,""


def ap_settings(text):
    values={}
    for line in text.splitlines():
        m=re.fullmatch(r"\s*([A-Z][A-Z0-9_]+)[\s,=]+([-+.0-9eE]+)\s*",line)
        if m:
            try:
                v=float(m[2])
            except ValueError:
                continue
            if not math.isfinite(v) or (m[1] in values and values[m[1]]!=v):
                return {}
            values[m[1]]=v
    return values


def plan(r,description="",backup="",initial=False,*,aircraft_profile=None):
    p=aircraft_profile or describe(description)
    fw,kind=r["firmware"],p["kind"]
    cfg=r["parameters"]
    warnings,observations,checks=[],[],[]
    suggestions=dict(aircraft=p,observations=observations,checks=checks,blocks=warnings,
                     candidate=[],rollback=[],reason="",reference={},query=[])
    if p["firmware"] and p["firmware"]!=fw:
        warnings.append("机型描述与日志固件不符。请为每种飞机单独分析。")
    if fw=="ap":
        copter=r["vehicle"]=="ArduCopter"
        plane=r["vehicle"]=="ArduPlane"
        if plane and kind in MULTI or copter and kind in ("wing","vtol"):
            warnings.append("描述构型与 AP 日志机型不符。")
        if plane:
            kind="vtol" if cfg.get("Q_ENABLE",0)>0 or kind=="vtol" else "wing"
        elif copter:
            if cfg.get("FRAME_CLASS") in (6,11,13):
                kind="heli"
            elif kind=="unknown":
                kind="multi"
        elif not copter:
            warnings.append("AP 机型未知或不在飞行器适配范围内。")
    suggestions["route"]=kind
    suggestions["query"]=query(fw,kind,r["version"]) if not warnings else []
    if (not p["prop"] or p["kind"] not in MULTI) and not (fw in ("inav","ap") and kind in ("wing","vtol")):
        warnings.append("写入候选限明确桨径的多旋翼。其他构型按专用字段查询。")
    if set(p["symptoms"]) & {"上冲或失控","失步","发热"}:
        warnings.append("有上冲、失控或明显发热反馈，先停飞检查机械、动力及传感器。")
    if r["duration_s"]<8 or not r["signal"].get("tracking"):
        warnings.append("记录不足 8 秒或跟踪信号不完整。")
    if r["signal"].get("gaps",0)>0:
        warnings.append("存在采样缺口，需先复核数据完整性。")
    if not backup:
        warnings.append("没有同机的现行配置备份，仅提供查询与诊断。")
    if fw=="bf":
        bf_plan(r,p,suggestions,backup)
    elif fw=="inav":
        inav_plan(r,p,suggestions,backup)
    else:
        ap_plan(r,p,suggestions,backup,initial)
    if not suggestions["candidate"] and not warnings:
        warnings.append("没有足够证据支持本轮改值，保留配置。")
    return suggestions


def bf_plan(r,p,s,backup):
    cfg=r["parameters"]
    warn,obs=s["blocks"],s["observations"]
    modern=not r["version"].startswith("4.")
    key="d_max" if modern else "d_min"
    bounds=intlist(cfg,key)
    axes=[("横滚","roll","rollPID"),("俯仰","pitch","pitchPID")]
    for i,(name,axis,field) in enumerate(axes):
        v=intlist(cfg,field)
        if len(v)>=3 and len(bounds)>i:
            base,cap=(v[2],bounds[i] or v[2]) if modern else (bounds[i] or v[2],v[2])
            obs.append(f"{name} P {v[0]} / I {v[1]}，基础 D {base}，D 上限 {cap}。")
    obs.append("本版 d_roll / d_pitch 是"+("基础 D，峰值使用 d_max_*。" if modern else "峰值，动态基础值使用 d_min_*。"))
    if r.get("low_command") or any(x["top_pct"]>=5 for x in r.get("motors",{}).values()):
        warn.append("电机出现低油门触顶或较长时间限幅，先排查起降、撞击及动力状态。")
    if not r.get("motors") or len(r["motors"])!=4:
        warn.append("目前 BF 单项改值只验证了四路电机记录。")
    if p.get("kind") in ("tri","hexa","octo") or not 2<=float(p.get("prop") or 0)<=7:
        warn.append("该尺寸或构型仅提供诊断和查询。")
    if not re.fullmatch(r"(?:4\.[45]|2025\.12|2026\.6)\.\d+",r["version"]):
        warn.append("该版本不在已核对的 BF 改值范围。")
    if "异响" not in p["symptoms"] and "振荡" not in p["symptoms"]:
        warn.append("没有明确异响或振荡反馈，不自动调整 D。")
    rpm=cfg.get("dshot_bidir")=="1" and int(cfg.get("rpm_filter_harmonics","0"))>0
    obs.append("双向 DShot 和 RPM 谐波已配置，仍需核对实际转速遥测。" if rpm else
               "未确认双向 DShot 与 RPM 谐波同时启用，先核查转速来源。")
    if not r.get("pid_terms"):
        warn.append("缺少 PID 项记录。")
    if any(v.get("erpm_zero_while_above_mid",0)>0 for v in r.get("motors",{}).values()):
        warn.append("有较高指令下零转速采样，先排查遥测与动力链路。")
    s["checks"]+=["先核对桨、电机、螺丝、线束与飞控减震。明显异常或烫手时停止试飞。",
                  "同一机体、相同载荷和相近油门复核 D 项高频、低频误差与松杆回摆；跟踪变差就恢复。"]
    for name,q in r.get("quiet",{}).items():
        if q.get("persistent_hz"):
            obs.append(f"{name}多个油门档均出现的低指令窄峰约为 {q['persistent_hz']} Hz。先核查安装和转速谐波。")
    if not rpm:
        warn.append("没有确认 RPM 滤波配置。")
    if not r.get("quiet"):
        warn.append("缺少连续的低指令、稳定油门窗口，不从整段动作推算 D。")
    for name,item in r.get("releases",{}).items():
        if item["count"]>=3 and item["median_pct"]>=15:
            warn.append(f"{name}多次回中后反向误差偏大，先核对动作，不进一步减小阻尼。")
    profile=None
    if backup:
        profile,reason=bf_settings(backup,r)
        if reason:
            warn.append(reason)
    eligible=[]
    for i,(name,axis,field) in enumerate(axes):
        q=r.get("quiet",{}).get(name,{})
        if not q:
            continue
        if q["slow"]>=4:
            warn.append(f"{name}低指令时 2–10 Hz 误差较突出，先查慢摆、机架和低频跟踪。")
        if q.get("raw",0)>0 and q["hf"]/q["raw"]>.5 and q["hf"]>1:
            warn.append(f"{name}高频残留较多，先核对滤波范围、转速与实际峰位。")
        if q["seconds"]>=8 and q.get("d",0)>=4 and q.get("raw",0)>0 and q["hf"]>=.4 and q["rms"]<8:
            eligible.append((q["d"],i,axis,field,name))
    if not warn and cfg.get("dyn_notch_count")=="1":
        low=int(cfg.get("dyn_notch_min_hz","0"))
        high=int(cfg.get("dyn_notch_max_hz","0"))
        peaks=next((inside for item in r.get("quiet",{}).values()
                    if len(inside:=[f for f in item.get("persistent_hz",[]) if low<=f<=high])>=2),None)
        if peaks and 0<low<high and all(
                re.findall(r"(?m)^set "+k+r" = (\d+)\s*$",backup)==[cfg[k]]
                for k in ("dyn_notch_count","dyn_notch_min_hz","dyn_notch_max_hz")):
            s.update(candidate=["set dyn_notch_count = 2","get dyn_notch_count","save"],
                     rollback=["set dyn_notch_count = 1","get dyn_notch_count","save"],
                     reason=f"同一轴上 {peaks[0]} 和 {peaks[1]} Hz 附近窄峰跨油门档重复出现。先核对机械振动，再单独试比较 1 与 2 个动态陷波，保留原 PID。注意额外滤波延迟。")
            return
    if not eligible:
        warn.append("没有达到单轴 D 高频复核条件。保持 PID，优先核对频谱和听感时间点。")
    if warn:
        return
    d,i,axis,field,name=max(eligible)
    base=intlist(cfg,field)[2] if modern else bounds[i]
    if not 15<=base<=100 or not bounds[i] or (modern and bounds[i]<base) or (not modern and base>=intlist(cfg,field)[2]):
        warn.append("动态 D 未启用、关系异常或超出试调范围。")
        return
    param=("d_" if modern else "d_min_")+axis
    new=base-max(1,round(base*.05))
    def block(n):
        return [f"profile {profile}",f"set {param} = {n}",f"get {param}","save"]
    s.update(candidate=block(new),rollback=block(base),
             reason=f"{name}低指令 D 项高频 RMS 中位数 {d}，同时有噪声或振荡反馈。仅试降基础 D {base} → {new}，保持峰值、P、I 和滤波不变。阈值为软件启发式，不能证明 D 过高。")


def ap_plan(r,p,s,backup,initial):
    cfg=r["parameters"]
    warn,obs=s["blocks"],s["observations"]
    if s["route"] in ("wing","vtol","heli"):
        warn.append("固定翼、垂起与直升机使用专用控制器。不生成多旋翼初值。")
    if s["route"]=="vtol":
        obs.append("按 PIDR/PIDP 和 PIQR/PIQP 分别核对固定翼与垂起回路，整段统计含过渡。")
    if not r.get("gyro_batches"):
        obs.append("没有完整陀螺仪批次。低速 RATE 与 VIBE 无法替代高频滤波频谱。")
    if not r.get("vibration") or not r.get("clipping"):
        warn.append("缺少振动或削波记录。")
    for k,v in r.get("vibration",{}).items():
        if max(v["p95"])>=30:
            warn.append(f"IMU {k} 振动 P95 达 {max(v['p95'])} m/s²。先排查振动源。")
        elif v["peak"]>=30:
            warn.append(f"IMU {k} 有瞬时高振动，先核对 {v['at']} s 工况。")
    if any(x["increase"] or x["resets"] for x in r.get("clipping",{}).values()):
        warn.append("检测到削波增长或计数回退，暂缓改参。")
    if r.get("changed_in_flight") or any(x[1]=="ERR" and x[-1]!=0 for x in r.get("events",[])):
        warn.append("存在飞行中参数变化或非零事件码，需先核对。")
    s["checks"]+=["比较每组 IMU 的 VIBE P95、削波增长、原始与滤后谱。不得用低速 RATE 猜电机频率。",
                  "同机复测时分别核对各模式的目标跟踪、输出和载荷。MAVProxy 的 param set 立即生效。"]
    if r["vehicle"]!="ArduCopter" or s["route"] not in MULTI:
        return
    prop=p.get("prop") or 0
    ref=80 if prop==5 else 40 if prop==10 else 20 if prop>=20 else None
    if not ref:
        warn.append("该尺寸没有采用可直接核对的官方桨径参考点，未插值改参。")
        return
    s["reference"]=dict(INS_GYRO_FILTER=ref,ATC_RAT_RLL_FLTD=ref/2,ATC_RAT_PIT_FLTD=ref/2,
                        ATC_RAT_RLL_FLTT=ref/2,ATC_RAT_PIT_FLTT=ref/2)
    obs.append("所列 AP 数值仅为多旋翼初始设置参考。已有稳定调参不必追齐初始值。")
    if not initial:
        warn.append("未选择 AP 首次配置复核，保留已调参数。")
    if not re.fullmatch(r"4\.[456]\.\d+",r["version"]) or cfg.get("FRAME_CLASS") not in (1,2,3,4,5,12):
        warn.append("未确认支持的正式版 Copter 和多旋翼 FRAME_CLASS。")
    if p["kind"] in ("quad","hexa","octo") and cfg.get("FRAME_CLASS") not in {"quad":(1,),"hexa":(2,),"octo":(3,4)}[p["kind"]]:
        warn.append("FRAME_CLASS 和所填旋翼构型不一致。")
    values=ap_settings(backup)
    wanted=["FRAME_CLASS","INS_GYRO_FILTER","ATC_RAT_RLL_P","ATC_RAT_PIT_P",*s["reference"]]
    if backup and any(k not in cfg or k not in values or not math.isclose(values[k],cfg[k],abs_tol=1e-6) for k in wanted):
        warn.append("备份与日志中的机架、增益或滤波项不完整或不符。")
    if warn:
        return
    wrong=[k for k,v in s["reference"].items() if cfg[k]!=v]
    if len(wrong)!=1 or not wrong[0].endswith("_FLTD") or not 1<cfg[wrong[0]]/s["reference"][wrong[0]]<=1.25:
        warn.append("不符合仅一个 D 低通略高于初始参考值的条件，未自动调整。")
        return
    k=wrong[0]
    old,new=cfg[k],s["reference"][k]
    def block(v):
        return [f"param set {k} {v:.8g}",f"param show {k}"]
    s.update(candidate=block(new),rollback=block(old),
             reason=f"首次设置复核中仅 {k} 比参考点高。可单独试调 {old:g} → {new:g} Hz。更低的截止频率也会引入延迟。")


INAV_FILTER={"gyro_main_lpf_hz":"gyro_lpf_hz","dterm_lpf_hz":"dterm_lpf_hz",
             "dynamic_gyro_notch_q":"dynamicGyroNotchQ","dynamic_gyro_notch_min_hz":"dynamicGyroNotchMinHz"}


def inav_settings(text,r):
    """INAV dumps use one-based mixer/profile selectors and a final restore stanza."""
    identity=set(re.findall(r"(?im)^#\s*INAV\s*/\s*([\w-]+)\s+(\d+\.\d+\.\d+)\b",text))
    if identity!={(r["vehicle"],r["version"])} or not re.fullmatch(r"[78]\.\d+\.\d+",r["version"]):
        return None,"INAV 版本或板型与日志不一致"
    sections={"profile":{},"mixer_profile":{},"battery_profile":{}}
    selectors={k:[] for k in sections}
    common={}
    target=common
    for line in text.splitlines():
        s=line.strip()
        if m:=re.fullmatch(r"(profile|mixer_profile|battery_profile)\s+([1-9]\d*)",s):
            key,index=m[1],int(m[2])
            selectors[key].append(index)
            target=sections[key].setdefault(index,{})
        elif m:=re.fullmatch(r"set\s+(\w+)\s*=\s*(\S+)",s):
            if m[1] in target and target[m[1]]!=m[2]:
                return None,"备份存在冲突"
            target[m[1]]=m[2]
    if not re.search(r"(?m)^save\s*$",text) or any(not seq or seq[-1] not in seq[:-1]
            for seq in (selectors["profile"],selectors["mixer_profile"])):
        return None,"请导入带配置组恢复行的 INAV dump all"
    profile,mixer=selectors["profile"][-1],selectors["mixer_profile"][-1]
    if profile>3 or mixer>2:
        return None,"配置组超出已核验范围"
    values={**common,**sections["mixer_profile"][mixer],**sections["profile"][profile]}
    kind={"MULTIROTOR":"mc","AIRPLANE":"fw"}.get(values.get("platform_type"))
    if not kind or values.get("mixer_automated_switch")=="ON":
        return None,"未确认 MC/FW 或含自动构型切换"
    if kind=="mc" and values.get("ez_enabled",values.get("ez_tune"))!="OFF":
        return None,"EZ-Tune 已启用或状态未知，不能叠加手动 PID"
    if values.get("ez_enabled")=="ON":
        return None,"EZ-Tune 冲突"
    cfg=r["parameters"]
    wanted={}
    for axis in ("roll","pitch","yaw"):
        pid=intlist(cfg,axis+"PID")
        if len(pid)!=4:
            if axis=="yaw":
                continue
            return None,"缺少 INAV 四项控制器记录"
        for letter,n in zip(("p","i","d","cd" if kind=="mc" else "ff"),pid):
            k=f"{kind}_{letter}_{axis}"
            if (axis=="yaw" and (letter!="p" or kind=="fw")) or (kind=="fw" and letter=="d"):
                continue
            if values.get(k)!=str(n):
                return None,"INAV 控制器原值不符或缺失 · "+k
            wanted[k]=n
    for name,key in INAV_FILTER.items():
        if kind=="fw" and name!="gyro_main_lpf_hz":
            continue
        if key in cfg and values.get(name)==cfg[key] and cfg[key].isdigit():
            wanted[name]=int(cfg[key])
    return dict(kind=kind,profile=profile,mixer=mixer,values=wanted),""


def inav_plan(r,p,s,backup):
    fixed=p["kind"]=="wing"
    s["observations"].append("固定翼按 PIFF 与空速、配平复核。" if fixed else
                              "多旋翼按 PID 与控制导数 CD 复核，先确认 EZ-Tune 开关。")
    s["checks"].append("拆桨核对构型、配置组和混控组。评估导航干预与舵机端点，保留完整备份。")
    if r.get("navigation_mixed"):
        s["blocks"].append("导航介入，先按模式分离。")
    if p["kind"] not in MULTI|{"wing"}:
        s["blocks"].append("未知或切换构型只读。")
    if backup:
        info,why=inav_settings(backup,r)
        if why:
            s["blocks"].append(why)
        elif (info["kind"]=="fw")!=fixed:
            s["blocks"].append("描述与 INAV 备份构型不符。")
        else:
            s["mixer_profile"]=info["mixer"]
            s["observations"].append(f'已核对 {info["kind"].upper()} · 混控 {info["mixer"]} · 配置组 {info["profile"]}')
