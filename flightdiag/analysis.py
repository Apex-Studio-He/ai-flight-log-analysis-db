"""Read-only, single-recording CLI. Persist only context-independent measurements."""

import json
import re

import auto_analysis
import recordings
import tuning
from flightlog import EVIDENCE_VERSION, FIRMWARES, MAX_INPUT, VERSION, now, sha256

from . import config, evidence, guards, online
from .profile import recognize


def run_analysis(conn, opts):
    src = opts.log
    selected = opts.firmware or ("ap" if src.suffix.lower() == ".bin" else "bf")
    if selected == "inav" and opts.log.suffix.lower() in recordings.BLACKBOX:
        import inav_log

        fw, segments = auto_analysis.identify(opts.log)
        if fw == "ap" or not 1 <= opts.segment <= len(segments):
            raise ValueError("没有对应的 INAV 片段")
        header = segments[opts.segment - 1]
        if opts.firmware_version and opts.firmware_version != header[1]:
            raise ValueError("版本与 INAV 头不符")
        return inav_log.read(opts.log, opts.segment, header, opts.inav_decoder)
    if selected not in ("bf", "ap"):
        raise ValueError(f"{FIRMWARES[selected]} 不支持该日志格式。")
    if not src.is_file() or not 0 < src.stat().st_size <= MAX_INPUT:
        raise ValueError("请输入可读的单个文件，大小 1 字节到 128 MiB。")
    digest = sha256(src)
    version = opts.firmware_version or ""
    if version and not VERSION.fullmatch(version):
        raise ValueError("--firmware-version 应是明确的版本号，例如 4.5.3。")
    if opts.csv_time_unit and src.suffix.lower() != ".csv":
        raise ValueError("--csv-time-unit 仅适用已确认时间单位的 CSV。")
    if selected == "ap":
        if opts.segment != 1 or auto_analysis.identify(src)[0] != "ap":
            raise ValueError("需要单段 DataFlash FMT 日志")
        data = evidence.read_ap(src)
        report = dict(data)
        if version and report["version"] and report["version"] != version:
            raise ValueError("版本与 DataFlash 不符")
        version_source = (
            "dataflash_version" if report["version"] else "user_declared" if version else "unknown"
        )
        version = report["version"] or version
        parsed = "pymavlink"
    else:
        if src.suffix.lower() not in recordings.BLACKBOX | {".csv"}:
            raise ValueError("Betaflight 仅支持 CSV 或 .bbl/.bfl/.txt/.log Blackbox 文件。")
        if src.suffix.lower() != ".csv":
            version_source = "blackbox_header"
            parsed = "blackbox_decode"
        else:
            version_source = "user_declared" if version else "unknown"
            parsed = "betaflight_csv"
        local_header = {"segment": opts.segment}
        data = evidence.load(opts, {"cells": None}, extended_analysis=False, local_header=local_header)
        version = data.get("version") or ""
        report = dict(
            data["metrics"]["sampling"],
            metrics=data["metrics"],
            parameters=data["parameters"],
            vehicle=data["vehicle"],
            cli={
                "status": "read_only_only",
                "commands": ["version", "status", "diff all"],
                "reason": "analyze 仅提供测量数据。改参需经 diagnose 校验。",
                "note": "仅在已确认是 Betaflight 的设备上手动执行。",
            },
        )
    ruleset = data["ruleset"]
    report.update(
        schema_version=EVIDENCE_VERSION,
        source_sha256=digest,
        ecosystem=selected,
        firmware_version=version or None,
        version_source=version_source,
        segment=opts.segment,
        parser=parsed,
        ruleset=ruleset,
        knowledge_notice="知识笔记只做可追溯参考，不作为自动执行指令。",
    )
    # Only measurements belong to a content-addressed case. Priors and backups vary between runs.
    blob = json.dumps(report, ensure_ascii=False, allow_nan=False)
    vehicle = data["vehicle"] if data["vehicle"] in ("ArduCopter", "ArduPlane") else ""
    profile = recognize(opts.craft, firmware=selected, vehicle=vehicle, conn=conn)
    evidence.check(profile, data, version)
    report["conflicts"] = profile["conflicts"]
    values = {}
    if opts.config:
        text = tuning.backup_text(opts.config)
        if selected == "ap":
            values = guards.ap_backup(text)[0]
            if guards.ap_mismatch(values, data):
                report["conflicts"].append("机载 PARM 与备份不一致")
        else:
            values = guards.bf_summary(text)
            if not values or re.search(r"(?im)^#\s*INAV", text):
                raise ValueError("需要 Betaflight diff all 或 dump all 备份")
    report["backup"] = guards.baseline(selected, values, data, bool(opts.config))
    if parsed == "blackbox_decode":
        try:
            cfg = config.read(False)
        except ValueError:
            cfg = {}
        report["header"] = online.clean(local_header, cfg)
    if profile["firmware"] != "bf" or profile["conflicts"]:
        report.pop("cli", None)
    with conn:
        conn.execute(
            """INSERT OR IGNORE INTO cases
                     (source_sha256, segment, firmware, firmware_version, version_source, ruleset, report_json, created_at)
                     VALUES (?,?,?,?,?,?,?,?)""",
            (digest, opts.segment, selected, version, version_source, ruleset, blob, now()),
        )
    return report
