"""Structural checks before, and metadata checks after, the shared flight gate."""

import math
import re
from decimal import Decimal, InvalidOperation

import tuning
import tuning_sandbox as sandbox

from . import bf_rules


def ap_backup(text):
    """Reject partial or ambiguous parses. Identity/type columns belong to one autopilot."""
    values, types = {}, {}
    system = None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        parts = re.split(r"\s*[,=]\s*|\s+", line)
        if len(parts) == 5:
            sysid, component, key, val, typ = parts
            if (
                not sysid.isdecimal()
                or not 1 <= int(sysid) <= 255
                or component != "1"
                or system not in (None, sysid)
                or typ not in ("1", "2", "3", "4", "5", "6", "9")
            ):
                raise ValueError("QGC 备份含混合机号、组件或未知参数类型")
            system = sysid
            types[key] = typ
        elif len(parts) == 2:
            key, val = parts
        else:
            raise ValueError("备份行格式不明确，禁止生成不完整合并文件")
        if (
            not re.fullmatch("[A-Z][A-Z0-9_]{0,15}", key)
            or key in values
            or not re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d{1,3})?", val)
            or not math.isfinite(float(val))
        ):
            raise ValueError("AP 备份含重复参数、非法名称或数值")
        values[key] = val
    if not values or types and len(types) != len(values):
        raise ValueError("AP 备份为空或混用格式")
    return values, types, system


def reboot_required(spec):
    return isinstance(spec, dict) and str(spec.get("RebootRequired", False)).lower() in ("true", "1")


def metadata(spec, val, *, allow_reboot=False):
    if not isinstance(spec, dict):
        raise ValueError("官方字典缺少该参数")
    for flag in ("ReadOnly", "RebootRequired"):
        if flag == "RebootRequired" and allow_reboot and reboot_required(spec):
            continue
        if str(spec.get(flag, False)).lower() not in ("false", "0"):
            raise ValueError(f"官方字典 {flag} 限制，本轮禁止自动修改")
    try:
        number = Decimal(str(val))
        dtype = str(spec.get("Type", "float")).strip().lower().removeprefix("ap_param_")
        if dtype not in ("float", "double", "real32", "real64"):
            match = re.fullmatch(r"(u?)int(8|16|32)?(?:_t)?", dtype)
            if not match:
                raise ValueError("未知参数类型")
            bits = int(match[2] or 32)
            bound = 2 ** (bits if match[1] else bits - 1)
            if number != number.to_integral_value() or not (0 if match[1] else -bound) <= number < bound:
                raise ValueError("整型数值不合法")
        if not number.is_finite():
            raise ValueError
        if not any(k in spec for k in ("Range", "Values", "Bitmask")):
            raise ValueError
        if "Range" in spec:
            bounds = spec["Range"]
            if isinstance(bounds, str):
                lo, hi = bounds.split()
            else:
                lo, hi = bounds["low"], bounds["high"]
            low, high = Decimal(str(lo)), Decimal(str(hi))
            if not (low.is_finite() and high.is_finite() and low <= number <= high):
                raise ValueError
        if "Values" in spec:
            if not isinstance(spec["Values"], dict) or number not in [
                Decimal(k) for k in spec["Values"]
            ]:
                raise ValueError
        if "Bitmask" in spec:
            mask = 0
            for bit in spec["Bitmask"].keys():
                if not 0 <= int(bit) < 32:
                    raise ValueError
                mask |= 1 << int(bit)
            if not mask or int(number) != number or number < 0 or int(number) & ~mask:
                raise ValueError
    except (InvalidOperation, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        raise ValueError("官方 Range、Type、枚举或位掩码不符，或元数据无法验证") from None


def bf_summary(text):
    active, sections = None, {None: {}}
    for line in text.splitlines():
        if m := re.fullmatch(r"profile\s+(\d+)", line.strip()):
            active = int(m[1])
            sections.setdefault(active, {})
        elif m := re.fullmatch(r"set\s+(\w+)\s*=\s*(\w+)", line.strip()):
            if m[1] in sections[active] and sections[active][m[1]] != m[2]:
                raise ValueError("同一配置组的备份值冲突")
            sections[active][m[1]] = m[2]
    return {**sections[None], **sections[active]}


def bf_backup(text, log):
    """Use measured triplets as cross-check anchors for sparse diff all only.
    An absent key never becomes an editable key.
    """
    sections, active = {None: {}}, None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("profile "):
            if not re.fullmatch(r"profile [0-2]", line):
                raise ValueError("BF profile 超出已验证范围")
            active = int(line[-1])
            sections.setdefault(active, {})
        match = re.fullmatch(r"set\s+(\w+)\s*=\s*(.+)", line)
        if match:
            k, v = match.groups()
            if k in sections[active] and sections[active][k] != v:
                raise ValueError("同一配置组的备份值冲突")
            sections[active][k] = v
    if active is None or any(k in sections[None] for k in sections[active]):
        raise ValueError("备份缺少活动配置组或包含重叠参数")
    explicit = {**sections[None], **sections[active]}
    if (
        explicit.get("simplified_tuning", "OFF") != "OFF"
        or explicit.get("simplified_pids_mode") != "OFF"
        or log["parameters"].get("simplified_pids_mode") != "0"
    ):
        raise ValueError("simplified_tuning 或 simplified_pids_mode 已启用或状态未知，禁止散改 PID")
    dkey = "d_min" if log["version"].startswith("4.") else "d_max"
    anchors = {}
    for i, axis in enumerate(("roll", "pitch")):
        triplet = tuning.intlist(log["parameters"], axis + "PID")
        bounds = tuning.intlist(log["parameters"], dkey)
        if len(triplet) < 3 or len(bounds) < 2:
            raise ValueError("日志缺少 PID 或动态 D 边界")
        anchors.update({f"{k}_{axis}": v for k, v in zip("pid", triplet[:3], strict=True)})
        anchors[dkey + "_" + axis] = bounds[i]
    missing = [f"set {k} = {v}" for k, v in anchors.items() if k not in explicit]
    if missing:
        text = re.sub(r"(?m)^save\s*\Z", "\n".join(missing) + "\nsave\n", text)
    return text, explicit


def guard(report, args, text, dictionary, expert):
    p, log = report["profile"], report["evidence"]
    fw = p["firmware"]
    blocked = list(p["conflicts"])
    red = set(p["symptoms"]) & {"发热", "失步", "上冲或失控"}
    if red:
        blocked.append("立即停飞，先排查过热、动力或失控风险")
    if (
        any(x.get("increase") for x in log.get("clipping", {}).values())
        or any(max(x["p95"]) >= 30 for x in log.get("vibration", {}).values())
        or any(
            x.get("top_pct", 0) >= 5 or x.get("erpm_zero_while_above_mid")
            for x in log.get("motors", {}).values()
        )
        or max((log.get("metrics", {}).get("quad_balance") or {}).get("top_pct") or [0]) >= 5
        or any(x.get("top_pct", 0) >= 5 for x in log.get("outputs", {}).values() if x.get("is_motor"))
        or log.get("low_command")
    ):
        blocked.append("日志有高振动、削波增长、动力饱和或转速异常，停飞核查")
        red = True
    if fw not in ("bf", "ap"):
        blocked.append("闭源或未开放补丁的生态，仅诊断")
    if not log.get("signal"):
        blocked.append("缺少带版本和配置快照的连续日志，无法核实改值")
    values, types, system = {}, {}, None
    if fw == "ap":
        if p.get("vehicle") not in ("ArduCopter", "ArduPlane") or p.get("vehicle") != log.get("vehicle"):
            blocked.append("AP 载具未通过航空控制器匹配，Rover 仅提供独立字典查询")
        if not log.get("arm_intervals"):
            blocked.append("没有确认 AP 解锁区间")
        expected = {"quad": (1,), "hexa": (2,), "octo": (3, 4)}.get(p["kind"])
        if (
            expected
            and log.get("vehicle") == "ArduCopter"
            and log.get("parameters", {}).get("FRAME_CLASS") not in expected
        ):
            blocked.append("FRAME_CLASS 与声明构型不符或缺失")
        if not dictionary:
            blocked.append("未取得有效的官方 AP 载具参数字典")
        if any(x.get("top_pct", 0) >= 5 for x in log.get("outputs", {}).values()):
            blocked.append("电机输出长时间触顶，先核对动力余量")
        if log.get("vehicle") == "ArduPlane" and log.get("parameters", {}).get("Q_ENABLE", 0) > 0:
            blocked.append("垂起与巡航阶段尚未分离，仅诊断")
    if fw == "bf" and not re.fullmatch(r"(?:4\.[45]|2025\.12)\.\d+", report["version"]):
        blocked.append("需从日志和备份确认 BF 4.4、4.5 或 2025.12 的确切正式版本")
    try:
        if args.config and not text.strip():
            raise ValueError("配置备份为空")
        if fw == "ap" and text:
            values, types, system = ap_backup(text)
            if system and args.sysid and int(system) != args.sysid:
                raise ValueError("系统号与 QGC 备份冲突")
            if ap_mismatch(values, log):
                raise ValueError("机载 PARM 与备份不一致")
            text = "\n".join(f"{k} {v}" for k, v in values.items())
        elif fw == "ap" and log.get("firmware") == "ap" and log.get("parameters"):
            text = "\n".join(f"{k} {v}" for k, v in log["parameters"].items())
        elif fw == "bf" and text and (not log.get("signal") or blocked):
            values = bf_summary(text)
        elif fw == "bf" and text and log.get("signal") and not blocked:
            text, values = bf_backup(text, log)
    except ValueError as exc:
        blocked.append(str(exc))
    report["backup"] = baseline(fw, values, log, bool(args.config))
    state = dict(log)
    if not blocked:
        state["plan"] = tuning.plan(state, backup=text, initial=args.initial, aircraft_profile=p)
        sandbox.gate(state, text, expert=expert)
        report["observations"] = state["plan"]["observations"]
        if state["safety_gate"]["level"] != sandbox.GREEN:
            blocked.extend(state["safety_gate"]["reasons"])
        if state["safety_gate"]["level"] == sandbox.RED:
            red = True
        if fw == "bf":
            state["editable"] = {k: v for k, v in state["verified"].items() if k in values}
            bf_rules.add_hardware(state, values, args)
        else:
            state["editable"] = {
                k: v
                for k, v in state["verified"].items()
                if sandbox.ap_allowed(state, k) and k in dictionary
            }
    report["gate"] = dict(
        level=sandbox.RED if red else sandbox.YELLOW if blocked else sandbox.GREEN, reasons=blocked
    )
    return state, values, types, system or str(args.sysid or 1)


def validate(state, change, dictionary, types, allow_hardware=False):
    k = change["param"]
    if change["firmware"] != state["firmware"] or change["profile"] != state["profile"]:
        raise ValueError("生态或当前配置组不匹配")
    if state["firmware"] == "bf":
        bf_rules.precheck(state, change, allow_hardware)
    else:
        spec = dictionary.get(k)
        for value in (change["old"], change["new"]):
            metadata(spec, value, allow_reboot=True)
        if types and types.get(k) != "9":
            raise ValueError("增益或滤波参数的 QGC 类型不匹配")
        if str(spec.get("Type", "float")).lower().removeprefix("ap_param_") not in ("real32", "float"):
            raise ValueError("当前增益或滤波参数与 QGC REAL32 类型不符")
        if spec.get("Units") and change.get("unit", spec["Units"]) != spec["Units"]:
            raise ValueError("单位与官方字典不一致")
        if k.startswith("INS_HNTCH_"):
            raise ValueError("未核实动态谐波源与采样覆盖，禁止自动调整谐波陷波")
    if change.get("risk_level") == "high":
        raise ValueError("高风险提案仅供人工复核")
    if k not in state.get("editable", {}):
        raise ValueError("参数未核实或不在白名单")
    if state["firmware"] == "bf" and k == "motor_poles":
        if (
            change["old"] != state["editable"][k]
            or change["new"] == change["old"]
            or change["stage"] != 1
        ):
            raise ValueError("电机极数原值、阶段或目标不符")
        return k, str(state["editable"][k]), str(state["pole_target"])
    # Keep generated text independent of the model, including comments.
    x = dict(
        firmware=change["firmware"],
        profile=change["profile"],
        param=k,
        current_value=change["old"],
        proposed_value=change["new"],
        stage="Stage " + str(change["stage"]),
        reason="对照实测",
        risk="跟踪与温升",
    )
    key, new, _, _ = sandbox.check(state, x, {})
    old = state["editable"][key]
    return key, str(old), str(int(new)) if state["firmware"] == "bf" else format(new, "f")


def baseline(fw, values, log, supplied):
    source = (
        "backup"
        if supplied
        else "PARM"
        if fw == "ap" and log.get("firmware") == "ap" and log.get("parameters")
        else "none"
    )
    if source == "PARM":
        values = log["parameters"]
    safe = {
        key: value
        for key, value in values.items()
        if (
            fw == "ap"
            and (sandbox.AP.fullmatch(key) or key in ("FRAME_CLASS", "Q_ENABLE", "Q_FRAME_CLASS"))
        )
        or (
            fw == "bf"
            and (
                sandbox.BF_PID.fullmatch(key)
                or key in sandbox.BF_FILTER
                or key in ("simplified_pids_mode", "simplified_tuning")
            )
            and re.fullmatch(r"OFF|ON|RPY?|[0-9]{1,5}", value)
        )
    }
    return dict(count=len(values), supplied=supplied, settings=safe, source=source)


def ap_mismatch(values, log):
    return any(
        k in log.get("parameters", {})
        and not math.isclose(float(v), log["parameters"][k], abs_tol=1e-7, rel_tol=1e-6)
        for k, v in values.items()
    )
