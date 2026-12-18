"""Decode only the selected segment. Never infer firmware from an extension alone."""

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

import auto_analysis
import flightlog

from .metrics import compare, measure


class MissingDataFlashDependency(ValueError):
    """Missing optional runtime, separate from malformed logs."""


def read_ap(path, snapshot=None):
    try:
        import ap_log

        return ap_log.read(path, snapshot=snapshot)
    except ImportError as exc:
        raise MissingDataFlashDependency(
            "DataFlash 需要可选依赖，请运行 pip install pymavlink numpy"
        ) from exc


def load(args, profile, *, extended_analysis=True, local_header=None, snapshot=None):
    path = args.log
    if not path:
        return {}
    if not 0 < path.stat().st_size <= flightlog.MAX_INPUT or not 1 <= args.segment <= 999:
        raise ValueError("核对日志大小和段号")
    if path.suffix.lower() == ".csv":
        if args.segment != 1:
            raise ValueError("CSV 只能分析单段")
        return dict(
            firmware="bf",
            ruleset=flightlog.RULESET,
            version=args.firmware_version,
            vehicle="unknown",
            parameters={},
            format="csv",
            metrics=measure(path, args.csv_time_unit, profile["cells"]),
        )
    family, segments = auto_analysis.identify(path, local_header=local_header)
    if not 1 <= args.segment <= len(segments):
        raise ValueError("无此段号")
    if not extended_analysis:
        if family == "ap" or segments[args.segment - 1][0] != "bf":
            raise ValueError("未找到指定 Betaflight 段")
        if args.firmware_version and args.firmware_version != segments[args.segment - 1][1]:
            raise ValueError("版本与 Blackbox 头不符")
    try:
        if family == "ap":
            try:
                return read_ap(path, snapshot)
            except MissingDataFlashDependency as exc:
                return dict(firmware="ap", notes=[str(exc)])
        header = segments[args.segment - 1]
        fw, version, board, raw = header
        if fw == "inav":
            import inav_log

            return inav_log.read(path, args.segment, header, args.inav_decoder)
        config = json.loads(raw)
        scale = {"0": 1, "1": 10}.get(config.get("blackbox_high_resolution"))
        if not re.fullmatch(r"(?:4\.[45]|2025\.12)\.\d+", version):
            scale = None
        result = dict(
            firmware=fw,
            ruleset=flightlog.RULESET,
            version=version,
            vehicle=board or "unknown",
            parameters=config,
        )
        if local_header is not None:
            local_header.update(config)
        with TemporaryDirectory() as tmp:
            csv, _ = flightlog.decode_blackbox(
                path, Path(tmp), auto_analysis.decoder_path(args.decoder), args.segment
            )
            result["metrics"] = measure(csv, None, profile["cells"], scale, config)
            if extended_analysis and scale:
                try:
                    from bf_log import measure as extended

                    result.update(extended(csv, scale, config))
                except ImportError:
                    result["notes"] = ["缺少 NumPy，仅提供标准库统计"]
                except ValueError:
                    result["notes"] = [
                        "高级分析未通过数据质量检查，仅提供标准库统计，核对时间轴、列值和倍率。"
                    ]
        return result
    except ImportError:
        return dict(
            firmware=family if family == "ap" else segments[args.segment - 1][0],
            notes=["请安装 requirements.txt 中的可选分析依赖，日志未解码"],
        )


def check(p, evidence, version):
    if not evidence:
        return
    issues = p["conflicts"]
    if evidence["firmware"] != p["firmware"]:
        issues.append("日志与机型固件不一致")
    if evidence.get("version") and version and evidence["version"] != version:
        issues.append("日志与声明版本不一致")
    if p["vehicle"] and evidence.get("vehicle") != p["vehicle"]:
        issues.append("日志与声明载具不一致")
    if p["cells"] and evidence["firmware"] == "ap" and len(evidence.get("batteries", {})) == 1:
        pack = next(iter(evidence["batteries"].values()))
        if pack.get("max_v") and not round(2.8 * p["cells"], 2) < pack["max_v"] <= 4.5 * p["cells"]:
            issues.append("电压与电芯串数不符，核对多电池拓扑和电压标定")
        else:
            pack["min_per_cell_v"] = round(pack["min_v"] / p["cells"], 3)
            if "load_sag_v" in pack:
                pack["sag_per_cell_v"] = round(pack["load_sag_v"] / p["cells"], 3)
    if evidence.get("metrics") and evidence["firmware"] == p["firmware"] == "bf":
        metrics = evidence["metrics"]
        compare(metrics, p["cells"], p)
        if metrics.get("cell_conflict"):
            estimate = metrics.get("estimated_cells")
            hint = f"，估计 {estimate}S" if estimate else ""
            issues.append(
                f"日志最高电压 {metrics['pack_max_v']} V{hint}，与机型 {p['cells']}S 不符，核对电池及电压标定"
            )
    motors = evidence.get("motors", {})
    expected = {"tri": 3, "hexa": 6, "octo": 8, "quad": 4}.get(p["kind"])
    if motors and expected and len(motors) != expected:
        issues.append("电机数量与构型不符")
