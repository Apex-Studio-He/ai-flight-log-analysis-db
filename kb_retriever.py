"""Version-aware offline retrieval. Personal material stays on this computer."""
import json
import re
from pathlib import Path
from functools import lru_cache


@lru_cache(None)
def read(name):
    return json.loads((Path(__file__).parent/"knowledge"/(name+".json")).read_text(encoding="utf8"))


def builtin():
    return read("bf_tuning_kb")+read("ap_tuning_kb")+read("inav_tuning_kb")


def seed(conn):
    from flightlog import now
    conn.execute("CREATE TABLE IF NOT EXISTS kb_meta(id TEXT,revision INTEGER,data TEXT,PRIMARY KEY(id,revision))")
    for x in builtin():
        conn.execute("INSERT OR IGNORE INTO knowledge VALUES(?,?,?,?,?,?,NULL,?)",
                     (x["id"],x["revision"],x["ecosystem"],x["firmware_range"],x["title"],x["body"],now()))


def import_file(conn,path,firmware="bf",version="*"):
    if path.stat().st_size>262144:
        raise ValueError("笔记上限 256 KiB")
    raw=path.read_text(encoding="utf-8-sig")
    if path.suffix.lower()==".json":
        records=json.loads(raw)
        if isinstance(records,dict):
            records=[records]
    else:
        import hashlib
        records=[dict(id="local."+hashlib.sha256(raw.encode()).hexdigest()[:14],title=path.stem,
                      body=raw,ecosystem=firmware,firmware_range=version)]
    if not isinstance(records,list) or not records:
        raise ValueError("需要 JSON 条目或非空数组")
    from flightlog import now
    with conn:
        for x in records:
            if not isinstance(x,dict):
                raise ValueError("无效知识条目")
            if "firmware_scope" in x:
                x.update(ecosystem=x["firmware_scope"],title=x.get("name"),firmware_range=x.get("firmware_range","*"),
                         body=json.dumps(x,ensure_ascii=False))
            if (any(not isinstance(x.get(k),str) or not x[k].strip() for k in ("id","title","body","firmware_range"))
                    or not re.fullmatch(r"[a-zA-Z0-9._-]{1,80}",x["id"]) or x.get("ecosystem") not in ("bf","ap","inav")
                    or any(x["id"]==r["id"] for r in builtin())):
                raise ValueError("请核对 ID、适用版本、固件、标题与正文，不可覆盖内置规则")
            rev=conn.execute("SELECT coalesce(max(revision),0)+1 FROM knowledge WHERE id=?",(x["id"],)).fetchone()[0]
            conn.execute("INSERT INTO knowledge VALUES(?,?,?,?,?,?,NULL,?)",
                         (x["id"],rev,x["ecosystem"],x["firmware_range"],x["title"],x["body"],now()))
            conn.execute("INSERT INTO kb_meta VALUES(?,?,?)",(x["id"],rev,json.dumps(x,ensure_ascii=False)))
    return {"imported":len(records)}


def match(fw,route,size):
    options=[]
    for x in read("airframe_models"):
        bounds=x["prop_range_inch"]
        if x["firmware_scope"]!=fw:
            continue
        if route in ("wing","vtol","heli","flying_wing") or not bounds:
            if route==x["kind"]:
                return x
            continue
        if size and bounds[0]<=size<=bounds[1]:
            options.append(x)
    exact=next((x for x in options if x["kind"]==route),None)
    if exact or not options:
        return exact
    if fw in ("ap","inav") or (route in ("quad","multi","camera") and len(options)==1):
        return options[0]
    return None


def applicable(version,scope):
    if scope=="7.x / 8.x":
        return version.startswith(("7.","8."))
    versions=re.findall(r"\d+\.\d+(?:\.\d+)?",scope)
    if not versions:
        return True
    def parts(s):
        return tuple(map(int,re.match(r"\d+\.\d+(?:\.\d+)?",s)[0].split(".")))
    if not re.match(r"\d+\.\d+",version):
        return False
    if "+" in scope and len(versions)==1:
        return parts(version)>=parts(versions[0])
    if len(versions)==2 and re.search("[-–至~]",scope):
        return parts(versions[0])<=parts(version) and parts(version)[:len(parts(versions[1]))]<=parts(versions[1])
    return any(version==v or version.startswith(v+".") for v in versions)


def retrieve(conn,r):
    p=r["plan"]["aircraft"]
    route=r["plan"]["route"]
    model=match(r["firmware"],"flying_wing" if p.get("flying_wing") and r["firmware"]=="inav" else route,p["prop"])
    if model:
        import tuning
        cfg=r["parameters"]
        pd={}
        for i,(axis,k) in enumerate([("roll","rollPID"),("pitch","pitchPID")]):
            pid=tuning.intlist(cfg,k)
            if r["firmware"]=="ap":
                root="ATC_RAT_"+("RLL","PIT")[i]
                pid=[cfg.get(root+"_P"),0,cfg.get(root+"_D")]
            if len(pid)>=3 and route not in ("wing","vtol"):
                d=tuning.intlist(cfg,"d_min") or [0,0]
                den=d[i] if len(d)>i and d[i] else pid[2]
                if den and pid[0]:
                    pd[axis]=round(pid[0]/den,4)
        model=dict(model,observed_pd=pd,observed_filter_hz={k:v for k,v in cfg.items()
                    if k in ("gyro_lpf_hz","dterm_lpf_hz","INS_GYRO_FILTER","dterm_lpf2_static_hz","gyro_lpf2_static_hz")})
    r["airframe_model"]=model
    tags=set(p["symptoms"])
    if r.get("low_command"):
        tags.add("上冲或失控")
    if any(q.get("persistent_hz") for q in r.get("quiet",{}).values()):
        tags.add("振荡")
    if any(m.get("median_pct",0)>=15 for m in r.get("releases",{}).values()):
        tags.add("回弹")
    if any(v["increase"] for v in r.get("clipping",{}).values()):
        tags.add("振荡")
    r["trees"]=[x for x in read("symptom_trees") if x["symptom"] in tags]
    ranked=[]
    byid={x["id"]:x for x in builtin()}
    for uid,rev,scope,title,body,meta in conn.execute("""SELECT k.id,k.revision,firmware_range,title,body,data
        FROM knowledge k LEFT JOIN kb_meta USING(id,revision) WHERE ecosystem=? AND NOT EXISTS
        (SELECT 1 FROM knowledge z WHERE z.id=k.id AND z.revision>k.revision)""",(r["firmware"],)):
        if not applicable(r["version"],scope):
            continue
        x=byid.get(uid) or json.loads(meta or "{}")
        search=title+body[:1000]+str(x.get("symptom_tags",""))+str(x.get("trigger_signals",""))
        score=5*sum(t in search for t in tags)+int(r["version"] in scope)
        kinds=str(x.get("airframe_tags",""))+str(x.get("kind",""))
        score+=3*(route in kinds)+2*(bool(p["prop"]) and f'{p["prop"]:g}inch' in kinds)
        if uid not in byid:
            score+=2
        if uid.endswith((".modern",".legacy",".order",".vibe")):
            score+=4
        ranked.append(dict(id=uid,title=title,body=body[:550],score=score,source=x.get("source_note","本地笔记")))
    # Only explicitly linked logs or aircraft IDs, never board/size as aircraft identity.
    digest=r["source_sha256"]
    rows=conn.execute("""SELECT DISTINCT title,status FROM current_history JOIN events USING(id,revision)
        WHERE firmware=? AND aircraft_id IN (SELECT aircraft_id FROM current_history JOIN events USING(id,revision)
        WHERE sha=? AND segment=?) LIMIT 2""",(r["firmware"],digest,r["segment"]))
    for title,status in rows:
        ranked.append(dict(id="history",title=title,body=status,score=8,source="本机案例"))
    for (blob,) in conn.execute("""SELECT context_json FROM tune_sessions WHERE (report_id=? OR baseline_id=?)
              AND baseline_id IS NOT NULL ORDER BY id DESC LIMIT 2""",(r["report_id"],r["report_id"])):
        comp=json.loads(blob).get("comparison",{})
        if comp.get("metrics"):
            ranked.append(dict(id="comparison",title="关联复飞对比",body=str(comp["metrics"][:3]),score=8,source="本机历史"))
    r["knowledge"]=sorted(ranked,key=lambda x:-x["score"])[:10]
    # Private evidence is projected onto a fixed vocabulary before inference.
    import aircraft
    private_tags=set()
    topics=("桨洗","低通","陷波","温升","载荷","过热","重心","偏航","急停","回中","保护圈","慢摆","削波","滤波","谐波","阻尼","前馈","共振")
    for x in r["knowledge"]:
        if x["id"] in byid:
            continue
        content=x["title"]+" "+x["body"]
        private_tags.update(aircraft.describe(content)["symptoms"])
        private_tags.update(t for t in topics if t in content)
    r["local_topics"]=sorted(private_tags)
