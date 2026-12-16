#!/usr/bin/env python3
"""Offline, evidence-first flight log triage for civil FPV hobby/sport."""
import argparse
import csv
import hashlib
import json
import math
import re
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import history
import overview
import recordings

ROOT = Path(__file__).resolve().parent
DB = Path("data/flightlog.sqlite3")
BUILD = "0.6.0"
MAX_INPUT = 128 * 1024**2
MAX_OUTPUT = 384 * 1024**2
MAX_ROWS = 2_000_000
FIRMWARES = {"bf": "Betaflight", "inav": "INAV", "ap": "ArduPilot", "px4": "PX4"}
EVIDENCE_VERSION = 1
RULESET = "bf-log-triage@2"
UNIT = re.compile(r"\s*\(([^()]*)\)\s*$")
VERSION = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-+][a-zA-Z0-9.]+)?$")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def db_open(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        with conn:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 3000")
            v = conn.execute("PRAGMA user_version").fetchone()[0]
            if v not in (0, 1, 2):
                raise ValueError("数据库版本不受本程序支持")
            if not v:
                conn.executescript("""
                CREATE TABLE IF NOT EXISTS sources (
                  id TEXT PRIMARY KEY, ecosystem TEXT NOT NULL, title TEXT NOT NULL,
                  url TEXT NOT NULL, license TEXT, verified_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS knowledge (
                  id TEXT NOT NULL, revision INTEGER NOT NULL, ecosystem TEXT NOT NULL,
                  firmware_range TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
                  source_id TEXT REFERENCES sources(id), created_at TEXT NOT NULL,
                  PRIMARY KEY(id, revision)
                );
                CREATE TABLE IF NOT EXISTS cases (
                  id INTEGER PRIMARY KEY, source_sha256 TEXT NOT NULL, segment INTEGER NOT NULL,
                  firmware TEXT NOT NULL, firmware_version TEXT NOT NULL, version_source TEXT NOT NULL,
                  ruleset TEXT NOT NULL, report_json TEXT NOT NULL, created_at TEXT NOT NULL,
                  UNIQUE(source_sha256, segment, firmware, firmware_version, version_source, ruleset)
                );
                PRAGMA user_version=1;
                """)
            if v < 2:
                migration = (ROOT / "history.sql").read_text(encoding="utf-8")
                conn.executescript("BEGIN IMMEDIATE;\n" + migration)
            seed = json.loads((ROOT / "knowledge" / "builtins.json").read_text(encoding="utf-8"))
            import kb_retriever
            kb_retriever.seed(conn)
            for r in seed["sources"]:
                conn.execute("INSERT OR IGNORE INTO sources VALUES (?,?,?,?,?,?)",
                             tuple(r[k] for k in ("id", "ecosystem", "title", "url", "license", "verified_at")))
            for r in seed["knowledge"]:
                conn.execute("INSERT OR IGNORE INTO knowledge VALUES (?,?,?,?,?,?,?,?)",
                             (*[r[k] for k in ("id", "revision", "ecosystem", "firmware_range", "title", "body", "source_id")], now()))
    except Exception:
        conn.close()
        raise
    return conn


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def numeric(value):
    try:
        x = float(value)
    except (ValueError, TypeError):
        return None
    return x if math.isfinite(x) else None


def split_name(name):
    m = UNIT.search(name)
    return (name[:m.start()].strip(), m.group(1).strip()) if m else (name.strip(), "未标注")


def decode_blackbox(raw, dest, decoder, index, *, inav=False):
    # Trust only an explicitly installed local executable, not anything in the log or repository.
    binary = shutil.which(decoder)
    if not binary:
        raise ValueError("找不到 blackbox_decode。请按 README 安装，或先用 Blackbox Explorer 导出 CSV。")
    if inav and Path(binary).name.lower() in ("blackbox_decode","blackbox_decode.exe"):
        raise ValueError("请使用专用 INAV 解码器，不能混用 BF 解码器")
    archive = dest / "log.TXT"
    shutil.copyfile(raw, archive)
    args = [str(Path(binary).resolve()), "--index", str(index),
            "--unit-frame-time", "us", "--unit-rotation", "raw",
            "--unit-vbat", "V", "--unit-amperage", "A", str(archive)]
    if inav:
        args[1:1]=["--unit-flags","raw"]
    # This decoder may produce GPS sidecars. Stay in the temporary directory and never ingest them.
    try:
        result = subprocess.run(args, cwd=dest, timeout=120, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    except subprocess.TimeoutExpired as exc:
        raise ValueError("官方解码器超时（120 秒）；请尝试用 Explorer 分段导出。") from exc
    emitted = [f for f in dest.glob("log.*.csv") if re.fullmatch(r"log\.\d+\.csv", f.name)]
    if result.returncode or len(emitted) != 1 or not emitted[0].is_file() or not emitted[0].stat().st_size:
        raise ValueError(f"blackbox_decode 未返回唯一 CSV（退出码 {result.returncode}）；核对日志格式、解码器版本和 --segment。")
    if emitted[0].stat().st_size > MAX_OUTPUT:
        raise ValueError("解码结果超过首版上限，请用 Explorer 截取待诊断片段。")
    return emitted[0], "blackbox_decode"


def summarize(source, explicit_time_unit=None):
    axes = ("roll", "pitch", "yaw")
    with source.open(encoding="utf-8-sig", newline="") as fh:
        rows = csv.reader(fh, skipinitialspace=True)
        header = next(rows, None)
        if not header:
            raise ValueError("CSV 为空。")
        fields = {}
        for i, value in enumerate(header):
            name, unit = split_name(value)
            if name in fields:
                raise ValueError(f"CSV 表头不明确，重复字段 {name!r}")
            fields[name] = (i, unit)
        if "time" not in fields:
            fields["time"] = fields.get("timestamp")
        if not fields.get("time"):
            raise ValueError("CSV 缺少 time 或 timestamp。")
        time_unit = fields["time"][1].lower().replace("µ", "u").replace("μ", "u")
        if explicit_time_unit and time_unit not in ("未标注", explicit_time_unit):
            raise ValueError("指定时间单位与 CSV 表头不一致。")
        time_scale = {"us": 1e-6, "s": 1, "ms": 1e-3}.get(explicit_time_unit or time_unit)
        if time_scale is None:
            raise ValueError("无法确认时间单位，表头须为 time (us)、time (ms) 或 time (s)。")
        signal_names = [
            k for k in fields if re.match(r"^(gyroADC|setpoint|motor)\[\d+\]$", k)
            or k in ("vbatLatest", "amperageLatest", "vbat", "amperage")
        ]
        if not signal_names:
            raise ValueError("未找到首版支持的 Betaflight 信号列，请核对 CSV 类型。")
        signals = {k: {"samples": 0, "min": math.inf, "max": -math.inf, "max_at_s": None} for k in signal_names}
        pairs = {}
        for i, axis in enumerate(axes):
            g, s = fields.get(f"gyroADC[{i}]"), fields.get(f"setpoint[{i}]")
            # Never subtract numerically similar but undefined/mismatched units.
            if g and s and g[1].lower() == s[1].lower() and g[1].lower() in ("deg/s", "°/s", "rad/s"):
                pairs[axis] = [g[0], s[0], g[1], 0, 0.0, 0.0, None]
        num_rows = skipped = backward = duplicates = 0
        intervals = []
        start = last = None
        for row in rows:
            num_rows += 1
            if num_rows > MAX_ROWS:
                raise ValueError("记录过长；请将日志导出为不超过 200 万行的片段。")
            if len(row) != len(header):
                skipped += 1
                continue
            t = numeric(row[fields["time"][0]])
            if t is None or abs(t) > 1e15:
                skipped += 1
                continue
            if start is None:
                start = t
            elif t < last:
                backward += 1
            elif t == last:
                duplicates += 1
            elif len(intervals) < 20_000:
                intervals.append((t-last)*time_scale)
            last = t
            offset = round((t-start)*time_scale, 6)
            for k, acc in signals.items():
                value = numeric(row[fields[k][0]])
                if value is None:
                    continue
                acc["samples"] += 1
                acc["min"] = min(acc["min"], value)
                if value > acc["max"]:
                    acc["max"] = value
                    acc["max_at_s"] = offset
            for r in pairs.values():
                actual, expected = (numeric(row[r[j]]) for j in (0, 1))
                if actual is None or expected is None:
                    continue
                error = abs(actual-expected)
                if not math.isfinite(error) or error > 1e9:
                    continue
                r[3] += 1
                r[4] += error**2
                if error >= r[5]:
                    r[5], r[6] = error, offset
        if start is None or not any(r["samples"] for r in signals.values()):
            raise ValueError("CSV 未包含有效信号采样。")
    dt = statistics.median(intervals) if intervals else None
    notes = ["以下为采样证据，不把峰值或跟踪误差直接认定为机械、ESC 或 PID 故障。"]
    if backward or duplicates or skipped:
        notes.append("日志有跳时、重复或坏行；事件时刻和采样率只能用于初筛。时间倒退时请先按单段拆分。")
    if not any(r[3] for r in pairs.values()):
        notes.append("无同单位的 gyroADC/setpoint 成对数据，不能计算跟踪误差。")
    for k in list(signals):
        if not signals[k]["samples"]:
            del signals[k]
        else:
            signals[k]["unit"] = fields[k][1]
    out_pairs = {
        a: {"unit": r[2], "samples": r[3], "rms_error": round(math.sqrt(r[4]/r[3]), 6),
            "peak_abs_error": round(r[5], 6), "peak_at_s": r[6]}
        for a, r in pairs.items() if r[3]
    }
    return {
        "rows": num_rows, "skipped_bad_rows": skipped, "backward_timestamps": backward,
        "duplicate_timestamps": duplicates, "duration_s": round((last-start)*time_scale, 6) if not backward else None,
        "sample_rate_hz_estimate": round(1/dt, 2) if dt and not backward else None,
        "sample_rate_interval_count": len(intervals), "signals": signals, "tracking_error": out_pairs,
        "notes": notes
    }


def run_analysis(conn, opts):
    selected = opts.firmware
    if selected=="inav" and opts.log.suffix.lower() in recordings.BLACKBOX:
        import auto_analysis
        import inav_log
        fw,segments=auto_analysis.identify(opts.log)
        if fw=="ap" or not 1<=opts.segment<=len(segments):
            raise ValueError("没有对应的 INAV 片段")
        header=segments[opts.segment-1]
        if opts.firmware_version and opts.firmware_version!=header[1]:
            raise ValueError("版本与 INAV 头不符")
        return inav_log.read(opts.log,opts.segment,header,opts.inav_decoder)
    if selected != "bf":
        raise ValueError(f"{FIRMWARES[selected]} 暂未实现解码与诊断；没有按 Betaflight 的规则假装分析。")
    src = opts.log
    if not src.is_file() or not 0 < src.stat().st_size <= MAX_INPUT:
        raise ValueError("请输入可读的单个文件，大小 1 字节到 128 MiB。")
    digest = sha256(src)
    version = opts.firmware_version or ""
    version_source = "user_declared" if version else "unknown"
    if version and not VERSION.fullmatch(version):
        raise ValueError("--firmware-version 应是明确的版本号，例如 4.5.3（不要把固件目标名放这里）。")
    if src.suffix.lower() == ".csv":
        if opts.segment != 1:
            raise ValueError("CSV 代表单个已导出片段，不支持指定别的 segment。")
        parsed, report = "betaflight_csv", summarize(src, opts.csv_time_unit)
    else:
        if opts.csv_time_unit:
            raise ValueError("--csv-time-unit 仅适用已确认时间单位的 CSV。")
        if src.suffix.lower() not in (".bbl", ".bfl", ".txt", ".log"):
            raise ValueError("Betaflight 仅支持 CSV 或 .bbl/.bfl/.txt/.log Blackbox 文件。")
        parts = list(recordings.headers(src))
        if not 1 <= opts.segment <= len(parts):
            raise ValueError("未找到指定 Blackbox 段。")
        firmware, hdr, _, _ = parts[opts.segment - 1]
        if firmware != selected:
            raise ValueError("该段日志不是 Betaflight。")
        if hdr:
            if version and version != hdr:
                raise ValueError(f"给定版本 {version} 与日志头 {hdr} 不一致。")
            version, version_source = hdr, "blackbox_header"
        with tempfile.TemporaryDirectory(prefix="flightlog-") as tmp:
            csv_file, parsed = decode_blackbox(src, Path(tmp), opts.decoder, opts.segment)
            report = summarize(csv_file)
            report["notes"].append("基础分析保留角速度原始值。用 auto 按固件和高分辨率标志换算并分析。")
    advice = {
        "status": "read_only_only", "reason": "首版没有可审计的固件版本、目标板、配置快照与参数白名单联动，不输出 set 或 save。",
        "commands": ["version", "status", "diff all"],
        "note": "仅在已确认是 Betaflight 的设备上手动执行。返回的配置请脱敏，不执行写入。"
    }
    report.update({"schema_version": EVIDENCE_VERSION, "source_sha256": digest, "ecosystem": selected,
                   "firmware_version": version or None, "version_source": version_source, "segment": opts.segment,
                   "parser": parsed, "ruleset": RULESET, "cli": advice,
                   "knowledge_notice": "知识笔记只做可追溯参考，不作为自动执行指令。"})
    blob = json.dumps(report, ensure_ascii=False, allow_nan=False)
    with conn:
        conn.execute("""INSERT OR IGNORE INTO cases
                     (source_sha256, segment, firmware, firmware_version, version_source, ruleset, report_json, created_at)
                     VALUES (?,?,?,?,?,?,?,?)""",
                     (digest, opts.segment, selected, version, version_source, RULESET, blob, now()))
    return report


def knowledge_add(conn, args):
    import kb_retriever
    if args.id in {k["id"] for k in kb_retriever.builtin()}:
        raise ValueError("请勿覆盖内置规则，请使用个人笔记 ID")
    if not re.fullmatch("[a-zA-Z0-9_.-]{1,80}", args.id):
        raise ValueError("知识条目 ID 只允许字母、数字、下划线、点、短横线。")
    if args.file.stat().st_size > 256*1024 or not args.title.strip() or not args.firmware_range.strip():
        raise ValueError("正文上限 256 KiB；标题和适用版本不能为空。")
    body = args.file.read_text(encoding="utf-8").strip()
    if not body:
        raise ValueError("不要录入空笔记。")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if args.source_id and not conn.execute("SELECT 1 FROM sources WHERE id=? AND ecosystem=?", (args.source_id, args.firmware)).fetchone():
            raise ValueError("来源 ID 不存在或生态不匹配；用 sources 列出来源。")
        rev = conn.execute("SELECT coalesce(max(revision),0)+1 FROM knowledge WHERE id=?", (args.id,)).fetchone()[0]
        conn.execute("INSERT INTO knowledge VALUES (?,?,?,?,?,?,?,?)",
                     (args.id, rev, args.firmware, args.firmware_range, args.title, body, args.source_id, now()))
    return {"id": args.id, "revision": rev}


def compact(text):
    return json.dumps(text, ensure_ascii=False, indent=2, allow_nan=False)


def main(argv=None):
    p = argparse.ArgumentParser(description="离线飞行日志分析与案例数据库")
    p.add_argument("--db", type=Path, default=DB, help="SQLite 路径；默认 data/flightlog.sqlite3")
    sub = p.add_subparsers(dest="action", required=True)
    auto = sub.add_parser("auto", help="BF / AP 自动诊断，生成本地 HTML 和 JSON")
    auto.add_argument("paths", nargs="+", type=Path)
    auto.add_argument("--out", type=Path, default=Path("reports"))
    auto.add_argument("--decoder")
    import llm_settings
    llm_settings.flags(auto)
    auto.add_argument("--inav-decoder")
    auto.add_argument("--fleet",default="")
    auto.add_argument("--model", help="可选，本机 Ollama 已安装的模型名")
    auto.add_argument("--craft",default="",help="机型和现象，例如 BF 5寸花飞 有杂音")
    auto.add_argument("--config",type=Path,help="BF dump all 或 MAVProxy param save 文件")
    auto.add_argument("--initial",action="store_true",help="AP 首次配置复核")
    auto.add_argument("--compare",action="store_true",help="比较两份同机单段记录，先旧后新")
    sub.add_parser("prepare",help="按机型生成只读核对命令").add_argument("craft")
    history.register(sub, FIRMWARES)
    recordings.register(sub)
    sub.add_parser("overview", help="导出可搜索的本地 HTML 快照").add_argument("file", type=Path)
    sub.add_parser("init", help="初始化数据库")
    sub.add_parser("sources", help="列出官方来源")
    sub.add_parser("status", help="列出生态支持状态")
    sub.add_parser("cases", help="列出已为本库分析的日志摘要 ID")
    analyze = sub.add_parser("analyze", help="解析单份日志及保存报告")
    analyze.add_argument("log", type=Path)
    analyze.add_argument("--firmware", choices=FIRMWARES, default="bf")
    analyze.add_argument("--firmware-version")
    analyze.add_argument("--csv-time-unit", choices=("us", "ms", "s"), help="仅在核对导出来源后为未标注时间列指定单位")
    analyze.add_argument("--segment", type=int, default=1)
    analyze.add_argument("--inav-decoder")
    analyze.add_argument("--decoder", default="blackbox_decode")
    k = sub.add_parser("kb-search", help="离线按关键字查询知识库")
    k.add_argument("term")
    k.add_argument("--firmware", choices=FIRMWARES)
    k = sub.add_parser("kb-add", help="从本地 Markdown／文本新增知识修订")
    k.add_argument("id")
    k.add_argument("title",nargs="?")
    k.add_argument("file", type=Path,nargs="?")
    k.add_argument("--firmware", choices=FIRMWARES)
    k.add_argument("--firmware-range")
    k.add_argument("--source-id")
    args = p.parse_args(argv)
    try:
        with closing(db_open(args.db)) as conn:
            if args.action == "prepare":
                import aircraft
                print(aircraft.guide(args.craft))
                return 0
            if args.action == "auto":
                import auto_analysis
                result = auto_analysis.batch(conn, args.paths, args.out, args.decoder, args.model, description=args.craft,config=args.config,initial=args.initial,comparison=args.compare,ai=llm_settings.options(args),fleet_id=args.fleet,inav_decoder=args.inav_decoder)
                print(compact(result))
                return 2 if result["errors"] else 0
            elif args.action == "init":
                result = {"schema": 2, "version": BUILD}
            elif args.action == "index":
                result = recordings.scan(conn, args.folder)
            elif args.action == "compare":
                result = recordings.compare(recordings.resolve(conn, args.before, args.before_segment),
                                            recordings.resolve(conn, args.after, args.after_segment))
            elif args.action == "history-import":
                result = history.load_cases(conn, args.file, FIRMWARES)
            elif args.action == "history":
                result = history.search(conn, args)
            elif args.action == "similar":
                result = history.similar(conn, args.id, args.limit)
            elif args.action == "overview":
                result = overview.report(conn, args.file)
            elif args.action == "stats":
                result = history.stats(conn)
            elif args.action == "status":
                result = {"bf": "auto 支持 Blackbox 多段分析、频谱、跟踪和窗口检测。",
                          "inav": "auto 支持 INAV 7/8 专用解码及诊断。", "ap": "auto 支持机载 DataFlash BIN，RATE 跟踪针对 Copter。",
                          "px4": "仅案例，未解码 ULog。"}
            elif args.action == "sources":
                conn.row_factory = sqlite3.Row
                result = [dict(x) for x in conn.execute("SELECT * FROM sources ORDER BY id")]
            elif args.action == "analyze":
                if not 1 <= args.segment <= 999:
                    raise ValueError("--segment 必须在 1 到 999 之间。")
                result = run_analysis(conn, args)
            elif args.action == "cases":
                conn.row_factory = sqlite3.Row
                result = [dict(x) for x in conn.execute(
                    "SELECT id, firmware, firmware_version, segment, ruleset, created_at FROM cases ORDER BY id DESC LIMIT 100")]
            elif args.action == "kb-add":
                if not args.file and not args.title and args.id.lower().endswith(".json"):
                    import kb_retriever
                    result=kb_retriever.import_file(conn,Path(args.id))
                elif all((args.title,args.file,args.firmware,args.firmware_range)):
                    result = knowledge_add(conn, args)
                else:
                    raise ValueError("请传入 JSON 文件或完整的笔记信息。")
            else:
                values = (f"%{args.term}%",)*2
                extra = " AND ecosystem=?" if args.firmware else ""
                conn.row_factory = sqlite3.Row
                query = "SELECT * FROM knowledge WHERE (title LIKE ? OR body LIKE ?)" + extra + " ORDER BY id,revision DESC LIMIT 50"
                result = [dict(x) for x in conn.execute(query, values + ((args.firmware,) if args.firmware else ()))]
        print(compact(result))
    except (ValueError, OSError, sqlite3.Error, csv.Error) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    # Keep the CLI's JSON and diagnostics UTF-8, including Windows pipes.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    raise SystemExit(main())
