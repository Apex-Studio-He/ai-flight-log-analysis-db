"""Generate commands only from typed local values, never model-supplied text."""

import json
import re
from datetime import datetime
from decimal import Decimal

import tuning_sandbox as sandbox

from . import guards, llm, sources

CHECKS = [
    "断电卸桨，备份原配置，核对同一机体、固件、配置组、模式和电机方向。仅在地面逐行检查差异。",
    "先排除松动、受损、过热及供电异常。未解决停飞项时禁止试飞。",
    "确认安全后在空旷合法场地短时低风险试飞，固定翼按专用试飞流程。出现异响、振荡或失控迹象立即安全降落。",
    "停桨断电后测电机温度，避免触碰高温部件。温升或跟踪变差即回滚并复核读回值。",
    "相同载荷和动作复录日志，对比目标误差、频谱、电机输出和温升，每次仅变更一项。",
]


def impact(key, old, new):
    if key == "motor_poles":
        return "极数决定电气转速到机械转速的换算。错误极数会使 RPM 陷波偏离谐波，必须对照实物磁极数。"
    if key == "dyn_notch_count":
        return "增加动态陷波器以覆盖多个重复窄峰，可能增加相位延迟和处理器负担。"
    up = Decimal(new) > Decimal(old)
    term = key.split("_")[0] if key.islower() else key.split("_")[-1]
    effects = {
        "P": ("加大瞬时误差修正，可能加快跟踪并诱发振荡", "减弱瞬时修正，可能缓和振荡并增加跟踪误差"),
        "I": ("增强持续扰动补偿，可能增加慢摆", "减小积分累积，可能加大持续偏差"),
        "D": ("增强阻尼，可能减轻回摆并放大高频噪声和温升", "减小微分噪声放大，可能降低温升并增加回弹"),
        "FF": ("加快对目标变化的响应，可能增加超调", "缓和杆量突变响应，可能降低跟手性"),
    }
    if key.startswith("INS_HNTCH_"):
        return "改变陷波目标或带宽，可能偏离电机谐波，需对照动态转速与滤前频谱"
    return effects.get(
        "FF" if term == "f" else term.upper(),
        ("提高低通截止频率，减小延迟但保留更多噪声", "降低低通截止频率，减少高频噪声但增加延迟"),
    )[not up]


def review(r, state, changes, dictionary, types, args):
    fw = r["firmware"]

    def ordered(name, choices):
        return [choices[key] for key in dict.fromkeys([*r.pop(name, []), *choices])]

    hardware = ordered("hardware_priority", llm.HARDWARE)
    # Safety order is local and invariant even if the model puts flight before bench.
    r.pop("verification_priority", None)
    verify = CHECKS.copy()
    if fw == "bf" and "漂移" not in r["profile"]["symptoms"]:
        hardware = [line for line in hardware if line != llm.HARDWARE["position"]]
    if fw == "bf":
        verify.append(
            "复录 Blackbox 的 gyroADC、滤前陀螺仪、setpoint、PID、电机、eRPM 与电压，记录实际采样率。"
        )
    elif fw == "ap":
        verify.append(
            "复录 DataFlash 的 ARM、PARM、VIBE、RATE、PID、BAT、CTUN 与 RCOU，比较同一解锁阶段。"
        )
    r.update(
        approved=[],
        rejected=[],
        rejected_changes=[],
        checklist=verify,
        hardware_checks_first=hardware,
        verification_plan=verify,
    )
    if r["model_status"] == "failed_local_only":
        r["rejected_changes"].append(
            dict(param=None, reason="模型请求或严格 JSON 校验失败，未采纳任何模型改值")
        )
    p = r["profile"]
    r["craft_summary"] = {
        k: p[k]
        for k in (
            "model",
            "prop",
            "cells",
            "kv",
            "layout",
            "payload",
            "firmware",
            "vehicle",
            "label",
            "class_id",
            "matched_alias",
            "confidence",
            "spec_sources",
            "modifiers",
        )
    }
    r["consistency_checks"] = list(
        dict.fromkeys(
            p["conflicts"]
            + r["gate"]["reasons"]
            + [x for x in p["tips"] if x.startswith("描述中的品牌")]
        )
    )
    r["root_cause_analysis"] = dict(
        measured={k: v for k, v in r["facts"].items() if not llm.prior(k)},
        prior={k: v for k, v in r["facts"].items() if llm.prior(k)},
        hypothesis=r["diagnosis"],
    )
    r["parameter_changes"] = r["approved"]
    if r["firmware"] == "dji":
        r["checklist"] = ["按原厂指引排查，异常未消除前停飞。"]
        r["hardware_checks_first"] = r["checklist"]
        r["verification_plan"] = r["checklist"]
    for i, change in enumerate(changes, 1):
        try:
            if "error" in change:
                raise ValueError(change["error"])
            if r["gate"]["level"] != sandbox.GREEN:
                raise ValueError("门禁禁止改值，" + "、".join(r["gate"]["reasons"]))
            if sum(c["param"] == change["param"] for c in changes) > 1:
                raise ValueError("同一参数重复提案")
            key, old, new = guards.validate(state, change, dictionary, types, args.allow_hardware_params)
            if r["approved"]:
                raise ValueError("每次只验证一项")
            why = change.get("local_reason")
            if not why:
                refs = change["refs"]
                if not 1 <= len(refs) <= 5 or not any(
                    k.startswith(
                        (
                            "quiet",
                            "rate",
                            "tracking",
                            "fft",
                            "vibe",
                            "wash",
                            "bounce",
                            "motor_poles",
                            "quad_balance",
                        )
                    )
                    for k in refs
                ):
                    raise ValueError("缺少实测依据")
                if change["cause"] not in r["profile"]["symptoms"] or change["cause"] in (
                    "漂移",
                    "果冻",
                ):
                    raise ValueError("原因与问题不匹配或缺少专项证据")
                axis = next(
                    (
                        label
                        for tag, label in [
                            ("ROLL", "横滚"),
                            ("RLL", "横滚"),
                            ("PITCH", "俯仰"),
                            ("PIT", "俯仰"),
                            ("PTCH", "俯仰"),
                            ("YAW", "偏航"),
                        ]
                        if tag in key.upper()
                    ),
                    None,
                )
                if axis and not any(
                    k in refs
                    for k in (
                        "rate" + axis,
                        "tracking" + {"横滚": "roll", "俯仰": "pitch", "偏航": "yaw"}[axis],
                        "quiet" + axis,
                        "fft" + ("roll" if axis == "横滚" else "pitch" if axis == "俯仰" else "yaw"),
                    )
                ):
                    raise ValueError("缺少同轴跟踪或频谱证据")
                why = (
                    "、".join(r["facts"][k] for k in refs if not k.startswith("kb"))
                    + "。针对"
                    + change["cause"]
                    + "做单项对照"
                )
            entry = dict(
                param=key,
                old=old,
                new=new,
                reason=why,
                impact=impact(key, old, new),
                rollback=f"异常时停飞，将 {key} 恢复至 {old} 并读回核对",
            )
            spec = dictionary.get(key, {}) if fw == "ap" else {}
            entry.update(
                old_value=old,
                new_value=new,
                unit=spec.get("Units")
                or ("Hz" if key.endswith(("FLTD", "FLTT", "FILTER")) else "原生单位"),
                expected_effect=entry["impact"],
                rollback_hint=entry["rollback"],
                risk_level="medium",
                reboot_required=guards.reboot_required(spec),
                delta_pct=round((float(new) / float(old) - 1) * 100, 2),
            )
            r["approved"].append(entry)
            if r["firmware"] == "ap":
                entry["metadata"] = dictionary[key]
            else:

                def block(value, key=key):
                    return [
                        f"profile {state['profile']}",
                        f"set {key} = {value}",
                        f"get {key}",
                        "save" if args.include_save else "# save",
                    ]

                r["cli"] = dict(candidate=block(new), rollback=block(old))
        except ValueError as exc:
            label = change["param"]
            reboot = fw == "ap" and guards.reboot_required(dictionary.get(label))
            r["rejected_changes"].append(
                dict(index=i, param=label, reason=str(exc), reboot_required=reboot)
            )
            r["rejected"].append(
                f"第 {i} 项 {label} 已拦截，{exc}" + ("，该参数需要重启" if reboot else "")
            )


def files(r, values, types, system):
    if not r["approved"]:
        return {}
    if r["firmware"] == "bf":
        label = re.sub(r"[^\w .+/-]", "", r["profile"]["model"] or r["profile"]["label"])[:90]
        header = [
            f"# {label} · Betaflight {r['version']}",
            "# 断电卸桨，先用 diff all 保存同机原始配置，核实活动 profile。",
        ]
        return {
            "bf_cli": header + ["# 单项试调"] + r["cli"]["candidate"],
            "bf_rollback": header + ["# 恢复原值"] + r["cli"]["rollback"],
        }
    item = r["approved"][0]
    k, old, new = (item[x] for x in ("param", "old", "new"))
    reboot = (
        "# 需要重启，卸桨重启后重新连接并读回" if item["reboot_required"] else "# 官方字典未标记需要重启"
    )
    origin = (
        "用户备份" if r["backup"]["supplied"] else "机载 PARM 快照，仅含已记录且可导出的参数，可能不完整"
    )
    header = [f"# {r['profile']['vehicle']} {r['version']} · 基线来自{origin}"]
    comments = [
        f"# {k} {old} → {new}",
        reboot,
        "# 依据 " + item["reason"],
        "# 预期 " + item["impact"],
        "# " + item["rollback"],
    ]
    result = {}
    for qgc in (False, True):
        suffix = "_qgc" if qgc else ""

        def line(key, val, qgc=qgc):
            return f"{system}\t1\t{key}\t{val}\t{types.get(key, '9')}" if qgc else f"{key},{val}"

        result["ap_patch" + suffix] = header + comments + [line(k, new)]
        result["ap_rollback" + suffix] = [
            *header,
            f"# 回滚 {k} {new} → {old}",
            reboot,
            "# " + item["rollback"],
            line(k, old),
        ]
        if values and (not qgc or types):
            result["ap_merged" + suffix] = (
                header
                + ["# 仅供 Compare Params 核对，优先导入增量。"]
                + [line(name, val) for name, val in values.items() if name != k]
                + comments
                + [line(k, new)]
            )
    return result


def plain(value):
    return re.sub(r"[^\w .，、。！%+/-]", " ", str(value))


def write(r, args, cfg, values, types, system):
    r = sources.clean(r, cfg)
    if r["firmware"] == "ap":
        r["qgc_system_id"] = int(system)
    from pathlib import Path

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    folder = args.out_dir or (args.out or Path("reports")) / ("diagnosis_" + stamp)
    folder.mkdir(parents=True, exist_ok=bool(args.out_dir))
    paths = {}
    for name, lines in files(r, values, types, system).items():
        prefix = "bf_tune" if name == "bf_cli" else name
        ext = "cli.txt" if name.startswith("bf_") else "txt"
        path = folder / f"{prefix}_{stamp}.{ext}"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        paths[name] = path.name
    p = r["profile"]
    levels = {sandbox.RED: "停飞排查", sandbox.YELLOW: "仅诊断", sandbox.GREEN: "允许审核单项试调"}
    fw = {"bf": "Betaflight", "ap": "ArduPilot", "inav": "INAV", "dji": "DJI"}.get(
        r["firmware"], "生态待确认"
    )
    label = p["model"] or p["label"]
    version = r["version"] or "版本未确认"
    specs = [
        f"{p[k]:g} {unit}"
        for k, unit in (("prop", "寸"), ("cells", "S"), ("kv", "KV"), ("grams", "g"))
        if p[k]
    ]
    confidence = {
        "official_spec": "厂商规格",
        "community_typical": "社区常用配置",
        "archetype_baseline": "品类基线",
    }.get(p["confidence"], "待确认")
    basis = {"model": "目录别名", "archetype_synthesized": "按描述匹配品类"}.get(
        p["match_type"], "未匹配"
    )
    baseline = {"backup": "当前备份", "PARM": "日志 PARM", "none": "未提供"}[r["backup"]["source"]]
    text = [
        f"# {plain(label)} · 飞行诊断",
        "",
        " · ".join([fw, version, *specs, *p["modifiers"]]),
        "",
        "**" + levels[r["gate"]["level"]] + "**",
        "",
    ]
    if p["assumed"] and r["firmware"] == "bf":
        text += ["生态由用途或目录推测，请按实机核对。", ""]
    if r["issue"]:
        text += ["反馈　" + plain(r["issue"]), ""]
    text += [
        f"识别依据　{basis} · {plain(p['matched_alias'] or p['label'])} · {confidence}",
        "",
        f"配置基准　{baseline}，解析 {r['backup']['count']} 项",
        "",
        "## 一致性检查与改参限制",
        "",
    ]
    text += ["- " + line for line in r["consistency_checks"]] or ["- 已通过本轮机型、版本及配置门禁。"]
    text += ["", "## 优先排查硬件", ""] + ["- [ ] " + line for line in r["hardware_checks_first"]]
    text += ["", "## 判断依据", ""]
    for k, v in r["facts"].items():
        if k in ("airframe", "params", "search", "presets"):
            continue
        if k.startswith("kb"):
            hit = r["knowledge"][int(k[2:])]
            text.append(f"- **本地知识库**　{plain(v)}。{plain(hit.get('body', ''))[:200]}")
        else:
            text.append(f"- **{'机型先验对照' if k == 'prior' else '日志'}**　{v}")
    text += ["- " + line for line in r.get("observations", []) + r["evidence"].get("notes", [])]
    metrics = r["evidence"].get("metrics", {})
    if metrics:
        text += ["- " + line for line in metrics["sampling"]["notes"] + [metrics["limits"]]]
    if not r["root_cause_analysis"]["measured"]:
        text.append("本轮仅有机型或问题描述，没有可匹配的实测信号。")
    text += ["", "## 待复核的根因假设", ""] + ["- " + x for x in r["diagnosis"]]
    if p["hover_prior_pct"]:
        lo, hi = p["hover_prior_pct"]
        start, end = p["resonance_search_hz"]
        text += [
            "",
            f"品类参考的悬停油门为 {lo}–{hi}%，频谱搜索窗为 {start}–{end} Hz。",
            p["limits"],
            *[x for x in p["tips"] if x not in r["diagnosis"] + r["consistency_checks"]],
        ]
    if r["sources"]:
        names = {"params": "AP 官方参数字典", "search": "联网搜索", "presets": "BF 官方预设"}
        states = {
            "network": "联网获取",
            "cache": "命中缓存",
            "offline": "离线，未命中缓存",
            "unavailable": "暂时不可用",
            "no_search_key": "未配置搜索密钥",
            "builtin": "使用内置精简字典，仅供参考",
            "missing_url": "未配置 SearXNG 地址",
        }
        text += ["", "## 资料状态", ""]
        for k, v in r["sources"].items():
            count = f" · {v['count']} 条" if "count" in v else ""
            link = f"[{names[k]}]({v['url']})" if v["url"] else names[k]
            text.append(f"- {link}　{states[v['status']]}{count}")
            if k == "search":
                from urllib.parse import quote

                for hit in v.get("items", []):
                    url = quote(hit["url"], safe=":/%._-")
                    text.append(f"  - [{plain(hit['title'])}]({url}) · 搜索线索，尚未核实")
            if k == "presets" and v.get("items"):
                text.append("  - " + v["note"])
                for ref in v["items"]:
                    text.append(
                        f"  - [{ref['category']}]({ref['url']})　{ref['upstream_status']}，参考片段见同次 JSON 报告"
                    )
    if "config_warning" in r:
        text += ["", r["config_warning"]]
    if r["model_status"] == "failed_local_only":
        text += ["", "模型服务或回答校验失败，保留本地诊断。"]
    if r.get("model_review"):
        text += ["", "## 模型提出的待核实原因", ""]
        for item in r["model_review"]:
            refs = "、".join(r["facts"][k] for k in item["evidence"])
            kind = {"measured": "日志实测", "prior": "资料先验", "hypothesis": "待复核假设"}[
                item["kind"]
            ]
            text.append(f"- **{kind}**　{refs}。{item['hypothesis']}")
    for item in r["approved"]:
        text += [
            "",
            f"## {item['param']}　{item['old']} → {item['new']}",
            f"变动 {item['delta_pct']:+g}% · {item['unit']} · 单项复测",
            item["reason"],
            item["impact"],
            item["rollback"],
            "需要重启，卸桨完成重启并读回。" if item["reboot_required"] else "",
        ]
    for title, key in (("试调", "candidate"), ("回滚", "rollback")):
        if "cli" in r:
            text += ["", "## " + title, "~~~", *r["cli"][key], "~~~"]
    if r["firmware"] == "ap" and r["approved"]:
        origin = "用户备份" if r["backup"]["supplied"] else "机载 PARM，部分参数可能未记录，敏感项已排除"
        text += [
            f"QGC 系统号 {system}，组件 1。导入前核对系统号。优先只导入增量。合并版基于{origin}，共 {len(values)} 项。"
        ]
    if "cli" in r and not args.include_save:
        text += ["脚本末尾的 # save 是注释。试调和回滚分开执行，逐项核实读回值后再手动保存。"]
    if not r["approved"]:
        text += ["", "本轮无通过校验的修改。"]
    if r["rejected_changes"]:
        text += ["", "## 拦截记录", ""] + [
            "- " + x for x in r["rejected"] or [r["rejected_changes"][0]["reason"]]
        ]
    text += ["", "## 首飞验证与复录", ""] + [
        "- [ ] " + x for x in dict.fromkeys(r["checklist"] + r["verification_plan"])
    ]
    report = "report_" + stamp + ".md"
    payload = "\n".join(text) + "\n"
    (folder / report).write_text(payload, encoding="utf-8")
    if not args.out_dir:
        (folder / "report.md").write_text(payload, encoding="utf-8")
    r.update(directory=str(folder.resolve()), files=paths, report=report)
    (folder / (f"report_{stamp}.json" if args.out_dir else "report.json")).write_text(
        json.dumps(r, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
    )
    return r
