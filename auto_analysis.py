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

RULE = "flight-review@1"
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


def identify(path):
    if not path.is_file() or not 0<path.stat().st_size<=MAX_INPUT:
        raise ValueError("文件为空、不可读或超过 128 MiB")
    with path.open("rb") as f:
        h=f.read(65536)
    if h.startswith(b"\xa3\x95\x80") and h[5:8]==b"FMT":
        return "ap", [None]
    if recordings.SIGNATURE in h:
        return "bf",list(recordings.headers(path))
    raise ValueError("没有识别到 Blackbox 或 DataFlash FMT 头。遥测 tlog、PX4 ULog 不在此入口处理。")


def store_report(c,r):
    fw=r["firmware"]
    src="blackbox_header" if fw=="bf" else ("dataflash_version" if r["version"] else "unknown")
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


def batch(conn,paths,out,decoder=None,model=None,progress=None):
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
    for n,p in enumerate(inputs,1):
        if progress:
            progress(n,len(inputs),p.name)
        try:
            fw,headers=identify(p)
            digest=sha256(p)
            if digest in seen:
                duplicates+=1
                continue
            seen.add(digest)
            if fw=="bf" and any(h[0]=="bf" for h in headers):
                with conn:
                    recordings.index_one(conn,p)
        except (ValueError,OSError) as exc:
            errors.append(dict(file=p.name,reason=str(exc)))
            continue
        for segment,header in enumerate(headers,1):
            try:
                if fw=="ap":
                    import ap_log
                    r=ap_log.read(p)
                else:
                    import bf_log
                    r=bf_log.read(p,segment,header,decoder_path(decoder))
                r.update(source_sha256=digest,ruleset=RULE)
                r["report_id"]=store_report(conn,r)
                r["file"]=p.name
                if model:
                    try:
                        r["llm"]=local_summary(r,model)
                        r["model"]=model
                    except Exception:
                        r["notes"].append("本地语言模型未生成有效回答，保留实测数据及异常检测结果。")
                results.append(r)
            except Exception as exc:
                # Keep independent recordings usable even when a parser rejects a segment.
                errors.append(dict(file=p.name,segment=segment,reason=f"{type(exc).__name__} · {str(exc)[:250]}"))
    for r in results:
        r["related"]=neighbours(conn,r)
        r["history"]=[dict(id=k,title=v,status=s) for k,v,s in conn.execute(
            """SELECT DISTINCT id,title,status FROM current_history JOIN events USING(id,revision)
            WHERE sha=? AND segment=?""",(r["source_sha256"],r["segment"]))]
    payload=dict(results=results,errors=errors,duplicates=duplicates,inputs=len(inputs))
    (folder/"review.json").write_text(json.dumps(payload,ensure_ascii=False,allow_nan=False,indent=2),encoding="utf8")
    (folder/"index.html").write_text(review_page.render(payload),encoding="utf8")
    return dict(report=str((folder/"index.html").resolve()),segments=len(results),
                duplicates=duplicates,errors=errors)
