"""Batch processing for Betaflight Blackbox and ArduPilot DataFlash."""
import http.client
import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path
import recordings
from flightlog import ROOT, MAX_INPUT, now, sha256

RULE = "flight-review@4"
RUNTIME = ROOT / ".tools/runtime"
if RUNTIME.exists():
    sys.path.insert(0,str(RUNTIME))


def local_summary(report,model):
    """Opt-in only. Only numeric measurements sent to a loopback Ollama server."""
    if not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,100}",model) or "cloud" in model.lower():
        raise ValueError("请使用本机本地模型名")
    data = {k:report[k] for k in ("firmware","version","duration_s","clipping","vibration",
                                  "low_command","motors","batteries") if k in report}
    data["tracking_deg_s"] = report["signal"].get("tracking",{})
    data["windows"] = report["signal"].get("windows",[])
    data["peaks_hz"] = {k:s["peak_hz"] for k,s in report["signal"].get("spectra",{}).items()}
    if "plan" in report:
        p=report["plan"]
        data["aircraft"]=p["aircraft"]
        data["measured_pid"]=report.get("pid_terms",{})
        data["steady"]={k:{field:v.get(field) for field in ("seconds","rms","slow","hf","d")} for k,v in report.get("quiet",{}).items()}
        data["limitations"]=p["blocks"]
        data["gyro_batches"]=report.get("gyro_batches",[])
    prompt = ("用中文写不超过180字的复盘。只依据所给观测，引用两个有单位的数据，说明还欠缺的证据。"
              "不推断具体部件损坏，不给修改参数或解锁操作。异常窗口是相对排名，指令变化也会入选。"
              "时间为段内秒数，VIBE 为 m/s²。缺少的字段不作判断。\n"+json.dumps(data,ensure_ascii=False))
    conn=http.client.HTTPConnection("127.0.0.1",11434,timeout=90)
    try:
        body=json.dumps(dict(model=model,stream=False,prompt=prompt,think=False,
                             options=dict(temperature=0,num_predict=450)))
        conn.request("POST","/api/generate",body,{"Content-Type":"application/json"})
        resp=conn.getresponse()
        if resp.status!=200:
            raise ValueError("Ollama 未返回有效结果")
        text=json.loads(resp.read(65536))["response"].strip()
        if not text or re.search(r"(?im)^\s*(set |save\b|param set |defaults\b)",text):
            raise ValueError("模型回答未通过检查")
        return text[:1200]
    finally:
        conn.close()


def decoder_path(custom=None):
    if custom:
        return str(Path(custom).resolve()) if Path(custom).is_file() else custom
    for name in ("blackbox_decode.exe","betaflight/obj/blackbox_decode"):
        p=ROOT/".tools"/name
        if p.is_file():
            return str(p)
    return "blackbox_decode"


def identify(path, *, local_header=None):
    if not path.is_file() or not 0<path.stat().st_size<=MAX_INPUT:
        raise ValueError("文件为空、不可读或超过 128 MiB")
    with path.open("rb") as f:
        h=f.read(65536)
    if h.startswith(b"\xa3\x95\x80") and h[5:8]==b"FMT":
        return "ap", [None]
    if recordings.SIGNATURE in h:
        return "bf",list(recordings.headers(path,local_header=local_header))
    raise ValueError("没有识别到 Blackbox 或 DataFlash FMT 头。遥测 tlog、PX4 ULog 不在此入口处理。")


def store_report(c,r):
    fw=r["firmware"]
    src="blackbox_header" if fw in ("bf","inav") else ("dataflash_version" if r["version"] else "unknown")
    params=(r["source_sha256"],r["segment"],fw,r["version"],src,RULE)
    with c:
        c.execute("""INSERT OR IGNORE INTO cases
        (source_sha256,segment,firmware,firmware_version,version_source,ruleset,report_json,created_at)
        VALUES (?,?,?,?,?,?,?,?)""",(*params,json.dumps(r,ensure_ascii=False,allow_nan=False),now()))
    return c.execute("""SELECT id FROM cases WHERE source_sha256=? AND segment=? AND firmware=?
        AND firmware_version=? AND version_source=? AND ruleset=?""",params).fetchone()[0]


def neighbours(c,r):
    """Retrieve earlier measurements only from the same firmware, target and version."""
    reference = r["signal"].get("tracking",{})
    if not reference or r["vehicle"]=="unknown" or not r["version"]:
        return []
    items=[]
    rows=c.execute("""SELECT id,source_sha256,segment,report_json FROM cases
        WHERE firmware=? AND firmware_version=? AND ruleset=? AND source_sha256<>?""",
        (r["firmware"],r["version"],RULE,r["source_sha256"]))
    for uid,sha,segment,blob in rows:
        other=json.loads(blob)
        comparison=other["signal"].get("tracking",{})
        if other["vehicle"]!=r["vehicle"] or comparison.keys()!=reference.keys():
            continue
        delta=[math.log1p(reference[a][k])-math.log1p(comparison[a][k]) for a in reference for k in ("rms","p95")]
        labels=[x[0] for x in c.execute("""SELECT DISTINCT title FROM events JOIN current_history
                USING(id,revision) WHERE sha=? AND segment=?""",(sha,segment))]
        items.append(dict(report_id=uid,distance=round(math.sqrt(sum(x*x for x in delta)/len(delta)),4),
                          history=labels,segment=segment,sha=sha[:12]))
    return sorted(items,key=lambda item:item["distance"])[:3]


def batch(conn,paths,out,decoder=None,model=None,progress=None,*,description="",config=None,initial=False,comparison=False,ai=None,retain=None,inav_decoder=None,fleet_id=""):
    import tuning_sandbox, kb_retriever, llm_prompts, llm_providers, llm_settings
    ai=ai or llm_settings.load("offline")
    if ai["provider"]=="offline" and model and ai.get("force_offline"):
        raise ValueError("明确离线时不可同时指定 Ollama 模型")
    import tuning,followup,fleet
    backup=tuning.backup_text(config) if config else ""
    import review_page
    folder=out/datetime.now().strftime("review-%Y%m%d-%H%M%S-%f")
    folder.mkdir(parents=True,exist_ok=False)
    results,errors,seen=[],[],set()
    duplicates=0
    inputs=[]
    for p in paths:
        if p.is_dir():
            inputs += [q for q in sorted(p.rglob("*")) if q.is_file() and not q.is_symlink()
                       and q.suffix.lower() in recordings.BLACKBOX | {".bin"}]
        else:
            inputs.append(p)
    if not inputs:
        raise ValueError("没有找到待分析日志")
    if comparison and (len(inputs)!=2 or len(paths)!=2 or any(p.is_dir() for p in paths)):
        raise ValueError("对比模式请按先后顺序只选两份同机日志，先基准，后复飞。")
    if config and len(inputs)>1 and not comparison:
        raise ValueError("一份配置只对应一台飞机。请选择单份日志，或启用两份同机复飞对比。")
    for n,p in enumerate(inputs,1):
        if progress:
            progress(n,len(inputs),p.name)
        try:
            if config and config.resolve()==p.resolve():
                continue
            fw,headers=identify(p)
            digest=sha256(p)
            if digest in seen:
                duplicates+=1
                continue
            seen.add(digest)
            if fw=="bf":
                with conn:
                    recordings.index_one(conn,p)
        except (ValueError,OSError) as exc:
            errors.append(dict(file=p.name,reason=str(exc)))
            continue
        for segment,header in enumerate(headers,1):
            try:
                if fw=="ap":
                    from flightdiag.evidence import read_ap
                    r=read_ap(p)
                elif header[0]=="inav":
                    import inav_log
                    r=inav_log.read(p,segment,header,inav_decoder)
                else:
                    import bf_log
                    r=bf_log.read(p,segment,header,decoder_path(decoder))
                r["triage_ruleset"]=r.get("ruleset",r.get("metrics",{}).get("ruleset"))
                r.update(source_sha256=digest,ruleset=RULE)
                r["report_id"]=store_report(conn,r)
                r["file"]=p.name
                use_backup=backup if len(inputs)==1 or (comparison and n==2) else ""
                r["plan"]=tuning.plan(r,description,use_backup if len(headers)==1 else "",initial)
                if description and r["firmware"] in ("bf","ap"):
                    from flightdiag.profile import recognize
                    from flightdiag.evidence import check
                    profile=recognize(description,firmware=r["firmware"],
                        vehicle=r["vehicle"] if r["vehicle"] in ("ArduCopter","ArduPlane") else "",conn=conn)
                    check(profile,r,"")
                    r["plan"]["blocks"].extend(profile["conflicts"])
                    if profile["firmware"]!=r["firmware"]:
                        r["plan"].update(candidate=[],rollback=[],reference={})
                if comparison and n==1:
                    r["plan"]["blocks"].append("基准记录仅用于对照。")
                results.append(r)
            except Exception as exc:
                # Keep independent recordings usable even when a parser rejects a segment.
                errors.append(dict(file=p.name,segment=segment,reason=f"{type(exc).__name__} · {str(exc)[:250]}"))
    for r in results:
        r["related"]=neighbours(conn,r)
        r["history"]=[dict(id=k,title=v,status=s) for k,v,s in conn.execute(
            """SELECT DISTINCT id,title,status FROM current_history JOIN events USING(id,revision)
            WHERE sha=? AND segment=?""",(r["source_sha256"],r["segment"]))]
    if comparison and (len(results)!=2 or errors or results[0]["source_sha256"]==results[-1]["source_sha256"]):
        errors.append(dict(file="复飞对比",reason="需要两份不同的单段日志，未完成对比。"))
        comparison=False
    if comparison and ((results[0]["version"],results[0]["vehicle"],results[0]["firmware"]) !=
                        (results[1]["version"],results[1]["vehicle"],results[1]["firmware"])):
        results[1]["plan"].update(candidate=[],rollback=[],reason="")
        results[1]["plan"]["blocks"].append("两次日志的固件版本、板型或控制器不一致。")
    if not comparison and len(paths)>1 and config:
        for entry in results:
            entry["plan"].update(candidate=[],rollback=[],reason="")
            entry["plan"]["blocks"].append("两份记录不满足复飞对照条件。")
    for j,r in enumerate(results):
        paired=not comparison or j==1
        use=backup if paired and (len(inputs)==1 and len(results)==1 or comparison) and not errors else ""
        if r["firmware"]=="ap":
            from flightdiag.sources import cached, AP
            vehicle = r["vehicle"]
            metadata = {}
            if vehicle in ("ArduPlane","ArduCopter"):
                metadata = cached(conn,"params",AP.format(vehicle),{"online":False})[0] or {}
            r["official_limits"] = {k:metadata[k] for k in r["parameters"]
                                    if k in metadata and tuning_sandbox.AP.fullmatch(k)}
            if not r["official_limits"]:
                r["plan"]["blocks"].append("缺少官方参数字典。用 diagnose --online 获取对应载具字典后复核。")
        tuning_sandbox.gate(r,use,ai["readonly"] or not paired,ai["provider"]!="offline")
        if model and ai["provider"]=="offline" and r["safety_gate"]["level"]!=tuning_sandbox.RED:
            try:
                r["llm"]=local_summary(r,model)
                r["model"]=model
            except Exception:
                r["notes"].append("本地语言模型未生成有效回答，保留实测数据及异常检测结果。")
    followup.attach(conn,results,comparison)
    for r in results:
        fleet.attach(conn,r,fleet_id)
        kb_retriever.retrieve(conn,r)
        if ai["provider"]!="offline":
            try:
                r["expert"]=llm_prompts.ask(r,ai)
                expert=r["expert"]
                if expert.get("candidate"):
                    r["plan"].update(candidate=expert["candidate"],rollback=expert["rollback"],
                                     reason="AI 草案已通过本地范围与原值核查。不能保证实机安全。")
            except llm_providers.Failure as exc:
                if retain is not None:
                    r["_ui_error"]=str(exc)
                r["notes"].append("模型请求或格式校验失败，保留离线报告。")
            except Exception:
                r["notes"].append("AI 处理失败，保留离线判断。")
    if retain is not None:
        retain.extend(dict(r) for r in results)
        for r in results:
            r.pop("_ui_error",None)
    for i,r in enumerate(results,1):
        s=r["plan"]
        for label,field in (("查询","query"),("试调","candidate"),("回退","rollback")):
            if s[field]:
                (folder/f"{i:02d}-{label}.txt").write_text("\n".join(s[field])+"\n",encoding="utf-8")
    payload=dict(results=results,errors=errors,duplicates=duplicates,inputs=len(inputs))
    (folder/"review.json").write_text(json.dumps(payload,ensure_ascii=False,allow_nan=False,indent=2),encoding="utf8")
    (folder/"index.html").write_text(review_page.render(payload),encoding="utf8")
    return dict(report=str((folder/"index.html").resolve()),segments=len(results),
                duplicates=duplicates,errors=errors)
