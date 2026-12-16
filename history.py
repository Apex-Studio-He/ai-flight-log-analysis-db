"""Append-only case histories. All text is local, including exports."""
import json
import re
from pathlib import Path

from recordings import resolve

KINDS = {"feedback", "chart", "prior_analysis", "proposal", "reported_change",
         "header", "counterevidence", "hypothesis", "unknown"}
STATES = {"open", "partial", "pending", "resolved"}
ID = re.compile(r"[a-zA-Z0-9._-]{1,80}")


def check(obj, required, optional=()):
    if not isinstance(obj, dict) or set(obj) - set(required) - set(optional):
        raise ValueError("记录类型或字段不正确，请对照示例")
    for field in required:
        if not isinstance(obj.get(field), str) or not obj[field].strip():
            raise ValueError(f"{field} 必须为非空文本")


def ingest(conn, item, firmwares):
    if not isinstance(item, dict):
        raise ValueError("每个案例必须是对象")
    check(item, ("id", "aircraft", "description", "firmware", "title", "status"),
          ("tags", "events"))
    key, craft, fw = item["id"], item["aircraft"], item["firmware"]
    if not ID.fullmatch(key) or not ID.fullmatch(craft) or fw not in firmwares or item["status"] not in STATES:
        raise ValueError(f"{key} 的 ID、固件或状态无效")
    tags, entries = item.get("tags"), item.get("events")
    if not isinstance(tags, list) or not tags or any(not isinstance(t, str) or not t.strip() for t in tags):
        raise ValueError("请提供非空标签列表")
    if not isinstance(entries, list) or not entries:
        raise ValueError("需要至少一条事件")
    item["tags"] = sorted(set(tags))
    conn.execute("INSERT OR IGNORE INTO aircraft VALUES (?,?)", (craft, item["description"]))
    if conn.execute("SELECT description FROM aircraft WHERE id=?", (craft,)).fetchone()[0] != item["description"]:
        raise ValueError(f"{craft} 描述不一致，请核对机体身份")
    rows = []
    for e in entries:
        check(e, ("kind", "origin", "note"), ("log", "segment"))
        if e["kind"] not in KINDS:
            raise ValueError("未知的证据类别")
        sha = segment = None
        if "log" in e:
            log = resolve(conn, e["log"], e.get("segment", 1))
            if fw != log["firmware"]:
                raise ValueError(f"{key} 引用了其他固件的日志")
            sha, segment = log["sha256"], log["segment"]
            e.update(log=sha, segment=segment)
        elif "segment" in e or e["kind"] == "header":
            raise ValueError("日志头记录或段号必须引用已索引日志")
        rows.append((e["kind"], e["origin"], e["note"], sha, segment))
    body = json.dumps(item, sort_keys=True, ensure_ascii=False)
    previous = conn.execute("SELECT revision,body,aircraft_id,firmware FROM current_history WHERE id=?", (key,)).fetchone()
    if previous:
        if tuple(previous[2:]) != (craft, fw):
            raise ValueError(f"{key} 不能更换机体或固件生态")
        if previous[1] == body:
            return "unchanged"
    revision = previous[0]+1 if previous else 1
    conn.execute("INSERT INTO investigations VALUES (?,?,?,?,?,?,?,CURRENT_TIMESTAMP)",
                 (key, revision, craft, fw, item["title"], item["status"], body))
    conn.executemany("INSERT INTO symptoms VALUES (?,?,?)", ((t,key,revision) for t in item["tags"]))
    conn.executemany("INSERT INTO events VALUES (?,?,?,?,?,?,?,?)",
                     ((key, revision, i, *row) for i,row in enumerate(rows, 1)))
    return "updated" if previous else "created"


def load_cases(conn, path, firmwares):
    summary = dict(created=0, updated=0, unchanged=0)
    seen = set()
    with path.open(encoding="utf-8-sig") as source, conn:
        conn.execute("BEGIN IMMEDIATE")
        for i, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
                result = ingest(conn, item, firmwares)
                if item["id"] in seen:
                    raise ValueError("同批次中案例 ID 重复")
                seen.add(item["id"])
                summary[result] += 1
            except ValueError as exc:
                raise ValueError(f"第 {i} 行错误：{exc}") from exc
    return summary


def similar(conn, key, limit):
    """Same ecosystem, explicit overlap, newest revisions only. No diagnosis."""
    if not 1 <= limit <= 100:
        raise ValueError("limit 应为 1–100")
    row = conn.execute("SELECT firmware,aircraft_id,revision FROM current_history WHERE id=?", (key,)).fetchone()
    if not row:
        raise ValueError("找不到该案例")
    fw, craft, rev = row
    matches = conn.execute("""
        SELECT i.id,i.title,i.status,i.aircraft_id,count(*) AS shared
          FROM symptoms a JOIN symptoms b ON a.tag=b.tag
          JOIN current_history i ON i.id=b.id AND i.revision=b.revision
         WHERE a.id=? AND a.revision=? AND i.firmware=? AND i.id<>?
         GROUP BY i.id
         ORDER BY shared DESC, (i.aircraft_id=?) DESC, i.id
         LIMIT ?
    """, (key, rev, fw, key, craft, limit))
    tags = set(json.loads(conn.execute("SELECT body FROM current_history WHERE id=?", (key,)).fetchone()[0])["tags"])
    items = []
    for other, title, status, aircraft, count in matches:
        data = json.loads(conn.execute("SELECT body FROM current_history WHERE id=?", (other,)).fetchone()[0])
        items.append(dict(id=other, title=title, status=status, same_group=craft == aircraft,
                          shared_tags=sorted(tags.intersection(data["tags"])),
                          limitations=[e["note"] for e in data["events"] if e["kind"] in ("unknown","counterevidence")]))
    return {"id": key, "firmware": fw, "matches": items,
            "note": "按相同固件生态内的标签重合数量排序，同分优先同组。请核对版本与工况，不据此迁移参数。"}


def search(conn, opts):
    if not 1 <= opts.limit <= 500 or opts.offset < 0:
        raise ValueError("limit 应为 1–500，offset 不得小于 0")
    where, args = [], []
    for k, value in (("firmware", opts.firmware), ("status", opts.status),
                     ("aircraft_id", opts.aircraft), ("id", opts.id)):
        if value:
            where.append("i."+k+"=?")
            args.append(value)
    if opts.tag:
        where.append("EXISTS (SELECT 1 FROM symptoms s WHERE s.tag=? AND s.id=i.id AND s.revision=i.revision)")
        args.append(opts.tag)
    if opts.term:
        where.append("instr(lower(i.body), lower(?))>0")
        args.append(opts.term)
    table = "investigations" if opts.all_revisions else "current_history"
    query = "SELECT revision,body FROM "+table+" i"
    if where:
        query += " WHERE "+" AND ".join(where)
    query += " ORDER BY i.id, i.revision DESC LIMIT ? OFFSET ?"
    results = []
    for rev, body in conn.execute(query, [*args, opts.limit, opts.offset]):
        rec = json.loads(body)
        rec["revision"] = rev
        for e in rec["events"]:
            if "log" not in e:
                continue
            seg = resolve(conn, e["log"], e["segment"])
            e["target"], e["version"] = seg["target"], seg["version"]
            e["files"] = [x[0] for x in conn.execute("SELECT name FROM aliases WHERE sha=? ORDER BY name", (e["log"],))]
            e["report_ids"] = [x[0] for x in conn.execute(
                "SELECT id FROM cases WHERE source_sha256=? AND segment=? AND firmware=? AND firmware_version IN ('',?)",
                (e["log"], e["segment"], rec["firmware"], seg["version"]))]
        results.append(rec)
    return results


def stats(conn):
    result = {name: conn.execute("SELECT count(*) FROM "+name).fetchone()[0]
              for name in ("aliases", "recordings", "segments", "current_history", "investigations", "cases")}
    result["segments_by_firmware"] = dict(conn.execute("SELECT firmware,count(*) FROM segments GROUP BY firmware"))
    result["history_by_status"] = dict(conn.execute("SELECT status,count(*) FROM current_history GROUP BY status"))
    result["events_by_kind"] = dict(conn.execute(
        "SELECT kind,count(*) FROM events JOIN current_history USING(id,revision) GROUP BY kind"))
    return result


def register(sub, firmwares):
    near = sub.add_parser("similar", help="查找同固件生态、标签重合的案例")
    near.add_argument("id")
    near.add_argument("--limit", default=10, type=int)
    sub.add_parser("stats", help="日志、案例、来源与复飞进度")
    sub.add_parser("history-import", help="批量导入本地 JSONL 案例").add_argument("file", type=Path)
    h = sub.add_parser("history", help="检索案例及其证据")
    h.add_argument("term", default="", nargs="?")
    h.add_argument("--firmware", choices=firmwares)
    h.add_argument("--status", choices=sorted(STATES))
    h.add_argument("--aircraft")
    h.add_argument("--tag")
    h.add_argument("--id")
    h.add_argument("--limit", type=int, default=50)
    h.add_argument("--offset", type=int, default=0)
    h.add_argument("--all-revisions", action="store_true")
