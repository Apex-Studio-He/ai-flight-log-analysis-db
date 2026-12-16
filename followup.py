"""Human-requested, within-aircraft comparisons only."""
def compare(a,b):
    incompatible=any(a[k]!=b[k] for k in ("firmware","version","vehicle"))
    if incompatible or a["vehicle"]=="unknown" or not a["version"]:
        return {"notice":"固件、目标板或机型不一致或未知，已跳过定量对比。"}
    if a["source_sha256"]==b["source_sha256"]:
        return {"notice":"同一文件中的不同段不作为独立复飞。"}
    x,y=a["parameters"],b["parameters"]
    changes={k:[x[k],y[k]] for k in sorted(x.keys()&y.keys()) if x[k]!=y[k]}
    rows=[]
    def add(label,u,v):
        if u is not None and v is not None:
            rows.append([label,u,v,"—" if u==0 else f"{(v/u-1)*100:+.1f}%"])
    if a["firmware"] in ("bf","inav"):
        for axis,first in a.get("quiet",{}).items():
            last=b.get("quiet",{}).get(axis)
            if not last or first["high_band"]!=last["high_band"]:
                continue
            for key in sorted(first["bins"].keys() & last["bins"].keys()):
                u,v=first["bins"][key],last["bins"][key]
                if min(u["count"],v["count"])<2 or abs(u["target"]-v["target"])>10:
                    continue
                for field,label in (("rms","跟踪误差"),("hf","滤后高频"),("d","D 项高频"),("slow","慢摆误差")):
                    add(f"{axis} · {key}–{int(key)+10}% · {label}",u.get(field),v.get(field))
        note="仅匹配同油门档、同频带且指令 RMS 接近的低指令窗口。请另核对风、载荷和模式。"
        if not rows:
            note="没有足量同油门、同频带、相近指令的窗口。仅核对配置，不给出改善百分比。"
        if a["firmware"]=="inav":
            if a.get("navigation_mixed")!=b.get("navigation_mixed"):
                return dict(before=a["file"],changes=changes,metrics=[],notice="导航介入状态不同，请按模式复核。")
            for name,servo in a.get("servos",{}).items():
                add(name+" 行程 µs",servo["travel_us"],b.get("servos",{}).get(name,{}).get("travel_us"))
    else:
        for imu,first in a.get("vibration",{}).items():
            last=b.get("vibration",{}).get(imu)
            if last:
                for i,axis in enumerate("XYZ"):
                    add(f"IMU {imu} · {axis} 振动 P95",first["p95"][i],last["p95"][i])
        note="IMU 与批次为全段。跟踪、姿态、悬停及压降按同类统计区间比较，仍需确认模式、载荷与风况。"
        for batch in a.get("gyro_batches",[]):
            if batch["stage"]!="滤后":
                continue
            other=next((z for z in b.get("gyro_batches",[]) if all(z[k]==batch[k] for k in ("sensor","stage","axis","rate"))),None)
            if other:
                add(f'IMU {batch["sensor"]} {batch["axis"]} 滤后 RMS °/s',batch["median_rms"],other["median_rms"])
        if a.get("analysis_scope")==b.get("analysis_scope"):
            u,v=a.get("primary",{}),b.get("primary",{})
            for k in u.get("attitude_rms_deg",{}):
                add(k+" 姿态 RMS °",u["attitude_rms_deg"][k],v.get("attitude_rms_deg",{}).get(k))
            for k,unit in (("hover","悬停油门"),("voltage_sag_v","压降 V")):
                add(unit,u.get(k),v.get(k))
        else:
            note+=" 解锁区间依据不同，未比较控制响应。"
    if a.get("analysis_scope")==b.get("analysis_scope"):
        for k,axis in a.get("primary",a["signal"]).get("tracking",{}).items():
            for field in ("rms","p95"):
                add(k+" "+field.upper()+" °/s",axis.get(field),b.get("primary",b["signal"]).get("tracking",{}).get(k,{}).get(field))
    return dict(before=a["file"],changes=changes,notice=note,metrics=rows)


def attach(conn,results,comparison):
    import json
    from flightlog import now
    with conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS tune_sessions(
            id INTEGER PRIMARY KEY, report_id INTEGER NOT NULL REFERENCES cases(id),
            baseline_id INTEGER REFERENCES cases(id), created_at TEXT NOT NULL,
            context_json TEXT NOT NULL)""")
        for i,r in enumerate(results):
            base=None
            if comparison and i:
                base=results[0]["report_id"]
                r["comparison"]=compare(results[0],r)
            context=json.dumps({k:r[k] for k in ("plan","comparison") if k in r},ensure_ascii=False,allow_nan=False)
            if not conn.execute("SELECT 1 FROM tune_sessions WHERE report_id=? AND baseline_id IS ? AND context_json=?",
                               (r["report_id"],base,context)).fetchone():
                conn.execute("INSERT INTO tune_sessions(report_id,baseline_id,created_at,context_json) VALUES (?,?,?,?)",
                             (r["report_id"],base,now(),context))
