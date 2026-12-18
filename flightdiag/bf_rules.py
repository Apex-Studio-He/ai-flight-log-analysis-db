"""BF CLI vocabulary, separate from the narrower set of evidence-backed edits.

Names checked against src/main/cli/settings.c and fc/parameter_names.h in
Betaflight 4.4.3, 4.5.3 and 2025.12.1. Individual builds can omit features.
"""

import re
from decimal import Decimal

from tuning_sandbox import BF_PID, number

COMMON = {
    "simplified": """simplified_pids_mode simplified_master_multiplier simplified_d_gain simplified_i_gain
 simplified_pi_gain simplified_dterm_filter simplified_dterm_filter_multiplier simplified_feedforward_gain
 simplified_gyro_filter simplified_gyro_filter_multiplier simplified_pitch_d_gain simplified_pitch_pi_gain""",
    "filter": " ".join(
        f"{prefix}_lpf{suffix}"
        for prefix in ("gyro", "dterm")
        for suffix in (
            "1_dyn_expo",
            "1_dyn_min_hz",
            "1_dyn_max_hz",
            "1_static_hz",
            "2_static_hz",
            "1_type",
            "2_type",
        )
    ),
    "notch": "dyn_notch_count dyn_notch_q dyn_notch_min_hz dyn_notch_max_hz",
    "rpm": "rpm_filter_q rpm_filter_min_hz rpm_filter_harmonics rpm_filter_lpf_hz rpm_filter_fade_range_hz",
    "integral": "iterm_relax iterm_relax_cutoff iterm_relax_type",
    "gravity": "anti_gravity_gain anti_gravity_cutoff_hz anti_gravity_p_gain",
    "feedforward": """feedforward_averaging feedforward_boost feedforward_jitter_factor feedforward_max_rate_limit
 feedforward_smooth_factor feedforward_transition""",
    "blackbox": """debug_mode blackbox_device blackbox_mode blackbox_sample_rate blackbox_high_resolution
 blackbox_disable_acc blackbox_disable_alt blackbox_disable_bat blackbox_disable_debug blackbox_disable_gps
 blackbox_disable_gyro blackbox_disable_mag blackbox_disable_motors blackbox_disable_pids
 blackbox_disable_rc blackbox_disable_rssi blackbox_disable_setpoint""",
    "pid": "d_max_gain d_max_advance",
    "hardware": "motor_poles failsafe_delay failsafe_procedure failsafe_recovery_delay failsafe_stick_threshold failsafe_switch_mode failsafe_throttle failsafe_throttle_low_delay",
}


def dictionary(version):
    if not re.fullmatch(r"(?:4\.[45]|2025\.12)\.\d+", version):
        raise ValueError("未核验的 BF 版本")
    out = {k: group for group, keys in COMMON.items() for k in keys.split()}
    modern = version.startswith("2025.")
    for axis in ("roll", "pitch", "yaw"):
        for term in ("p", "i", "d", "f", "d_max" if modern else "d_min"):
            out[f"{term}_{axis}"] = "pid"
    out["simplified_d_max_gain" if modern else "simplified_dmax_gain"] = "simplified"
    out["failsafe_landing_time" if modern else "failsafe_off_delay"] = "hardware"
    if not version.startswith("4.4."):
        out.update(
            rpm_filter_weights="rpm",
            blackbox_disable_gyrounfilt="blackbox",
            blackbox_disable_rpm="blackbox",
        )
    if modern:
        out.update(
            blackbox_disable_attitude="blackbox",
            blackbox_disable_servos="blackbox",
            feedforward_yaw_hold_gain="feedforward",
            feedforward_yaw_hold_time="feedforward",
        )
    return out


def add_hardware(state, values, args):
    """Physical pole count must be supplied by the owner, never estimated by a model."""
    if not args.allow_hardware_params:
        return
    matches = set(re.findall(r"(?<!\d)(\d{1,2})\s*(?:磁极|极电机|poles?\b)", args.craft, re.I))
    old = values.get("motor_poles")
    if (
        len(matches) == 1
        and old
        and old.isdecimal()
        and old == state["parameters"].get("motor_poles")
        and state["parameters"].get("dshot_bidir") == "1"
    ):
        target = int(matches.pop())
        if all(2 <= n <= 36 and n % 2 == 0 for n in (target, int(old))):
            state["pole_target"] = target
            state["editable"]["motor_poles"] = int(old)


def precheck(state, change, allow):
    key = change["param"]
    family = dictionary(state["version"]).get(key)
    if family == "hardware" or key.startswith(
        ("align_gyro", "resource", "serial", "failsafe", "motor_")
    ):
        if not allow:
            raise ValueError("底盘关键项默认禁止，未启用 --allow-hardware-params")
        if key != "motor_poles" or "pole_target" not in state:
            raise ValueError(
                "硬件复核未通过，需可验证的实物规格、日志头与同机备份。禁止生成资源或串口命令"
            )
        if change["new"] != state["pole_target"]:
            raise ValueError("建议极数与实物声明不一致")
        return
    if not family:
        raise ValueError("参数名不在对应 BF 版本字典中")
    if family == "pid" and state["parameters"].get("simplified_pids_mode") != "0":
        raise ValueError("simplified_pids_mode 未明确关闭，禁止手改 PID")
    if key.startswith("d_") or key == "simplified_master_multiplier":
        old, new = number(change["old"]), number(change["new"])
        if new > old * Decimal("1.10") or new - old > 5:
            raise ValueError("conservative 模式下 D 或主倍率单次增幅不得超过 10% 或 5 个单位")
    if key == "dyn_notch_count":
        if not change.get("local_reason"):
            raise ValueError("动态陷波需本地确认多个油门档存在重复窄峰")
    elif not BF_PID.fullmatch(key):
        raise ValueError(f"BF {family} 参数名有效，缺少联动或构建选项核验，仅供人工复核")
