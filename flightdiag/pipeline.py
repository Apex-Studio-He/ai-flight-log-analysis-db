import json
import re
from pathlib import Path

import flightlog
import kb_retriever
import llm_settings
import tuning

from . import evidence, export, fusion, guards, sources
from .profile import recognize


def register(sub):
    p = sub.add_parser("diagnose", help="机型识别、证据诊断和可回滚补丁")
    net = p.add_mutually_exclusive_group()
    net.add_argument("--online", action="store_true", default=None)
    net.add_argument("--offline", dest="online", action="store_false")
    p.add_argument("--search", action="store_true", help="同时检索已知市售型号")
    llm_settings.flags(p)
    output = p.add_mutually_exclusive_group()
    output.add_argument("--out", type=Path, help="在指定目录新建本次诊断子目录")
    output.add_argument("--out-dir", type=Path, help="直接在指定目录写入带时间戳的产物")
    p.add_argument("--include-save", action="store_true", help="在两个 BF 脚本末尾启用 save")
    p.add_argument(
        "--allow-hardware-params", action="store_true", help="允许复核有实物规格依据的 BF 硬件项"
    )
    p.add_argument("--mode", choices=["conservative"], default="conservative")
    p.add_argument("--config", type=Path)
    p.add_argument("--initial", action="store_true", help="复核 Copter 首次配置")
    p.add_argument("--sysid", type=int, help="QGC 系统号，默认 1")
    p.add_argument("--log", type=Path)
    p.add_argument("--segment", type=int, default=1)
    p.add_argument("--csv-time-unit", choices=("us", "ms", "s"))
    p.add_argument("--decoder")
    p.add_argument("--inav-decoder")
    p.add_argument("--craft", required=True)
    p.add_argument("--problem", "--issue", default="")
    p.add_argument("--firmware", choices=("bf", "ap", "inav", "dji"))
    vehicles = {"copter": "ArduCopter", "plane": "ArduPlane", "rover": "Rover"}
    vehicles.update({v.lower(): v for v in sources.VEHICLES})
    p.add_argument("--vehicle", type=lambda v: vehicles.get(v.lower(), v), choices=sources.VEHICLES)
    p.add_argument("--firmware-version", default="")


def run(conn, args):
    cfg = sources.settings(args)
    if args.sysid is not None and not 1 <= args.sysid <= 255:
        raise ValueError("系统号必须在 1–255")
    if args.firmware_version and not re.fullmatch(r"\d+\.\d+(?:\.\d+)?", args.firmware_version):
        raise ValueError("版本应为数字版本号")
    text = tuning.backup_text(args.config) if args.config else ""
    bf = re.search(r"(?im)^#\s*Betaflight\s+[^\n]*?\b(\d+\.\d+\.\d+)\b", text)
    family = (
        "bf"
        if bf
        else "inav"
        if re.search(r"(?im)^#\s*INAV", text)
        else "ap"
        if re.search(r"(?m)^(?:\d+\s+1\s+)?(?:ATC_RAT_|RLL_RATE_|FRAME_CLASS|INS_GYRO_FILTER)", text)
        else None
    )
    if bf and not args.firmware_version:
        args.firmware_version = bf[1]
    p = recognize(args.craft, args.problem, args.firmware or family, args.vehicle, conn=conn)
    local_header = {"segment": args.segment}
    snapshot = {}
    data = (
        evidence.load(args, p, local_header=local_header, snapshot=snapshot if not args.config else None)
        if p["firmware"] != "dji"
        else {}
    )
    if data and (p["assumed"] or p["firmware"] == "unknown"):
        vehicle = data.get("vehicle") if data["firmware"] == "ap" else ""
        p = recognize(args.craft, args.problem, data["firmware"], vehicle, conn=conn)
    if (
        data.get("firmware") == "ap"
        and not p["vehicle"]
        and not args.vehicle
        and data.get("vehicle") in sources.VEHICLES
    ):
        p = recognize(
            args.craft, args.problem, args.firmware or family or "ap", data["vehicle"], conn=conn
        )
    if bf and args.firmware_version != bf[1]:
        p["conflicts"].append("BF 备份与指定固件版本不一致")
    if family and family != p["firmware"]:
        p["conflicts"].append("配置备份与机型生态不同")
    evidence.check(p, data, args.firmware_version)
    same = data.get("firmware") == p["firmware"]
    r = dict(
        profile=p,
        issue=sources.redact(args.problem, cfg)[:500],
        mode=args.mode,
        firmware=p["firmware"],
        version=(data.get("version") if same else "") or args.firmware_version,
        parameters=data.get("parameters", {}) if same else {},
        evidence=data,
        plan=dict(aircraft=p, route=p["kind"]),
        segment=args.segment,
        report_id=None,
        source_sha256=flightlog.sha256(args.log) if data else "",
    )
    import followup

    followup.attach(conn, [], False)
    kb_retriever.retrieve(conn, r)
    del r["plan"]
    if cfg.get("invalid"):
        r["config_warning"] = "配置无效，已降级为离线模式。请运行 config check。"
    options = fusion.provider(args, cfg)
    if options:
        cfg["provider_key"] = options["key"]
    dictionary = sources.enrich(conn, r, args, cfg)
    state, values, types, system = guards.guard(r, args, text, dictionary, bool(options))
    if (args.readonly_ai or options and options["readonly"] and not args.provider) and r["gate"][
        "level"
    ] == "CONTROLLED_TUNING":
        r["gate"] = dict(level="DIAGNOSTIC_ONLY", reasons=["已选择只读"])
    if not args.config and same and p["firmware"] == "ap":
        values = snapshot or {k: str(v) for k, v in data.get("parameters", {}).items()}
    changes = fusion.diagnose(r, state, args, cfg, options)
    export.review(r, state, changes, dictionary, types, args)
    result = export.write(r, args, cfg, values, types, system)
    if data:
        # Keep only an audit summary. No descriptions, backups, command text or model bodies.
        with conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS diagnostic_runs(
                id INTEGER PRIMARY KEY, sha TEXT, segment INTEGER, firmware TEXT,
                version TEXT, model TEXT, gate TEXT, approved TEXT, created_at TEXT)""")
            conn.execute(
                "INSERT INTO diagnostic_runs VALUES(NULL,?,?,?,?,?,?,?,?)",
                (
                    result["source_sha256"],
                    args.segment,
                    data["firmware"],
                    data.get("version", ""),
                    p["model"],
                    r["gate"]["level"],
                    json.dumps([x["param"] for x in r["approved"]]),
                    flightlog.now(),
                ),
            )
    if data.get("firmware") == "bf" and "Firmware revision" in local_header:
        # Only the local console sees the free-text header, never model context or report files.
        result["evidence"]["header"] = sources.clean(local_header, cfg)
    return result
