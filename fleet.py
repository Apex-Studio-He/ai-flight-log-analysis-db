"""Explicit local fleet identity. Only small numeric comparisons enter model context."""
from contextlib import closing
import json
import re
from flightlog import db_open,now


def ensure(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS fleet_events(
        id INTEGER PRIMARY KEY, aircraft_id TEXT NOT NULL REFERENCES aircraft(id),
        report_id INTEGER NOT NULL REFERENCES cases(id), created_at TEXT NOT NULL,
        kind TEXT NOT NULL, details TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS fleet_idx ON fleet_events(aircraft_id,id)")


def names(db):
    if not db.exists():
        return []
    with closing(db_open(db)) as conn:
        return [v[0] for v in conn.execute("SELECT id FROM aircraft ORDER BY id")]


def add(conn,identity,r,kind,details):
    conn.execute("INSERT INTO fleet_events(aircraft_id,report_id,created_at,kind,details) VALUES(?,?,?,?,?)",
                 (identity,r["report_id"],now(),kind,json.dumps(details,ensure_ascii=False,allow_nan=False)))


def attach(conn,r,identity):
    identity=identity.strip()
    if not identity:
        return
    if not re.fullmatch(r"[\w. -]{1,64}",identity):
        raise ValueError("机队编号限 64 个中文、字母、数字、空格或 . - _")
    with conn:
        ensure(conn)
        conn.execute("INSERT OR IGNORE INTO aircraft VALUES(?,?)",(identity,r["plan"]["aircraft"]["label"]))
        r["fleet_id"]=identity
        r["fleet_timeline"]=[]
        current=r.get("primary",r["signal"]).get("tracking",{})
        snapshot={k:m["rms"] for k,m in current.items() if "rms" in m}
        rows=conn.execute("""SELECT details FROM fleet_events f JOIN cases c ON c.id=f.report_id
                WHERE aircraft_id=? AND kind='复盘' AND firmware=? AND firmware_version=?
                AND report_id<>? ORDER BY f.id DESC LIMIT 3""",
                (identity,r["firmware"],r["version"],r["report_id"]))
        history=[json.loads(d) for d, in rows]
        for prev in history:
            if prev.get("vehicle")==r["vehicle"]:
                r["fleet_timeline"].append({k:prev[k] for k in ("changes","delta_rms_pct","rms","comparison")})
        delta={}
        changes={}
        if history and history[0]["vehicle"]==r["vehicle"]:
            prev=history[0]
            delta={k:round(100*(v/prev["rms"][k]-1),2) for k,v in snapshot.items() if prev["rms"].get(k)}
            changes={k:[prev["params"][k],v] for k,v in r["parameters"].items()
                     if k in prev["params"] and prev["params"][k]!=v}
        r["fleet_delta"]=dict(changes=changes,delta_rms_pct=delta)
        if not conn.execute("SELECT 1 FROM fleet_events WHERE aircraft_id=? AND report_id=? AND kind='复盘'",
                            (identity,r["report_id"])).fetchone():
            add(conn,identity,r,"复盘",dict(vehicle=r["vehicle"],params=r["parameters"],rms=snapshot,
                comparison=r.get("comparison",{}).get("metrics",[])[:8],**r["fleet_delta"]))


def timeline(db,name):
    with closing(db_open(db)) as conn:
        ensure(conn)
        rows=conn.execute("""SELECT created_at,report_id,kind,details FROM fleet_events
                    WHERE aircraft_id=? ORDER BY id DESC LIMIT 100""",(name,))
        for date,rid,kind,details in rows:
            item=json.loads(details)
            item.pop("params",None)
            yield f"{date} · #{rid} · {kind}\n"+json.dumps(item,ensure_ascii=False,indent=2)+"\n\n"
