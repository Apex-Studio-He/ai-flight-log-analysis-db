"""Index selected Blackbox headers only. No frame decoding or inference."""
import hashlib
import json
import mmap
import re
from pathlib import Path

SIGNATURE = b"H Product:Blackbox flight data recorder"
BLACKBOX = {".bbl", ".bfl", ".log", ".txt"}
FIELDS = frozenset("""
pid pid_process_denom pid_sum_limit pid_sum_limit_yaw dterm dyn_notch vbat
vbatref vbat_scale vbatscale vbatcellvoltage vbat_sag_compensation vbat_max_cell_voltage
dterm_lpf1_type dterm_lpf2_type dterm_lpf1_dyn_min_hz dterm_lpf1_dyn_max_hz dterm_lpf1_dyn_expo
dterm_notch_hz dterm_notch_cutoff dterm_filter_type dterm_lpf2_hz
blackbox_high_resolution simplified_pids_mode rollPID pitchPID yawPID levelPID rates rc_rates rc_rate rc_expo rc_yaw_expo
gyro_lpf_hz dterm_lpf_hz dynamicGyroNotchQ dynamicGyroNotchMinHz
axisAccelerationLimitRollPitch axisAccelerationLimitYaw rpm_gyro_filter_enabled
tpa_breakpoint tpa_rate looptime d_max d_min d_max_advance d_max_gain
dyn_notch_count dyn_notch_q dyn_notch_min_hz dyn_notch_max_hz
gyro_lpf1_static_hz gyro_lpf2_static_hz gyro_lpf1_dyn_hz
dterm_lpf1_static_hz dterm_lpf2_static_hz dterm_lpf1_dyn_hz
dshot_bidir rpm_filter_min_hz rpm_filter_harmonics rpm_filter_q
ff_weight feedforward_boost motorOutput motor_poles motor_pwm_rate
""".split())


def headers(path, *, local_header=None):
    # A local caller can request the display fields for one segment. Never index free text.
    segment = 0
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as raw:
        start = 0
        while (start := raw.find(SIGNATURE, start)) >= 0:
            segment += 1
            fields = {}
            for line in raw[start:start+65536].split(b"\n"):
                if not line.startswith(b"H "):
                    break
                key, _, value = line[2:].decode("utf-8", "replace").partition(":")
                fields[key] = value.strip()
            start += len(SIGNATURE)
            if "Data version" not in fields:
                raise ValueError("Blackbox 段头不完整")
            match = re.fullmatch(r"(Betaflight|INAV)\s+(\d+\.\d+\.\d+(?:[-+][\w.]+)?)(?:\s+.*)?",
                                 fields.get("Firmware revision", ""), re.I)
            if not match:
                raise ValueError("固件标识不受支持，未索引该文件")
            fw = "bf" if match[1].lower() == "betaflight" else "inav"
            board = (fields.get("Board information") or fields["Firmware revision"]).split()[-1]
            if not re.fullmatch(r"[A-Z][A-Z0-9_-]{1,79}", board):
                board = None
            config = {k: v for k, v in fields.items() if k in FIELDS and
                      re.fullmatch(r"-?\d{1,10}(?:,-?\d{1,10}){0,11}", v)}
            if local_header is not None and local_header.get("segment") == segment:
                for key in ("Firmware revision", "Craft name"):
                    if key in fields:
                        local_header[key] = "".join(c for c in fields[key][:128] if c.isprintable())
            yield fw, match[2], board, json.dumps(config, sort_keys=True)


def index_one(conn, path):
    if not 0 < path.stat().st_size <= 128 * 1024**2:
        raise ValueError("文件为空或超过 128 MiB")
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    known = conn.execute("SELECT 1 FROM recordings WHERE sha=?", (digest,)).fetchone()
    if not known:
        parts = list(headers(path))
        if not parts:
            raise ValueError("未找到 Blackbox 文件头")
        conn.execute("INSERT INTO recordings VALUES (?,?,?)", (digest, path.stat().st_size, "blackbox"))
        conn.executemany("INSERT INTO segments VALUES (?,?,?,?,?,?)",
                         ((digest, n, *row) for n, row in enumerate(parts, 1)))
    conn.execute("INSERT OR IGNORE INTO aliases VALUES (?,?)", (path.name, digest))
    return digest, bool(known)


def scan(conn, folder):
    if not folder.is_dir():
        raise ValueError("请指定日志文件夹")
    result = {"new": 0, "known": 0, "skipped": [], "files": []}
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.is_symlink() or path.suffix.lower() not in BLACKBOX:
            continue
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                sha, known = index_one(conn, path)
            result["files"].append({"name": path.name, "sha256": sha})
            result["known" if known else "new"] += 1
        except (ValueError, OSError) as exc:
            result["skipped"].append({"name": path.name, "reason": str(exc)})
    return result


def resolve(conn, ref, segment=1):
    if not isinstance(ref, str) or type(segment) is not int or segment < 1:
        raise ValueError("引用需要文件名或 SHA-256 及正整数段号")
    if re.fullmatch("[0-9a-f]{64}", ref):
        sha = ref
    else:
        hits = conn.execute("SELECT sha FROM aliases WHERE name=?", (ref,)).fetchall()
        if len(hits) != 1:
            raise ValueError(f"{ref} 没有索引或同名文件不唯一，请用完整 SHA-256")
        sha = hits[0][0]
    row = conn.execute("SELECT firmware,version,target,config FROM segments WHERE sha=? AND segment=?",
                       (sha, segment)).fetchone()
    if not row:
        raise ValueError(f"没有找到 {ref} 的第 {segment} 段")
    return dict(sha256=sha, segment=segment, firmware=row[0], version=row[1],
                target=row[2], config=json.loads(row[3]))


def compare(a, b):
    if a["firmware"] != b["firmware"] or a["version"] != b["version"]:
        raise ValueError("固件或版本不同，不能直接对照字段")
    left, right = a["config"], b["config"]
    return {"same_segment": (a["sha256"], a["segment"]) == (b["sha256"], b["segment"]),
            "before": a, "after": b,
            "changed": {k: [left[k], right[k]] for k in sorted(left.keys() & right.keys())
                        if left[k] != right[k]},
            "missing_before": sorted(right.keys() - left.keys()),
            "missing_after": sorted(left.keys() - right.keys()),
            "note": "仅比较两段日志头共同记录的白名单字段。请核实同机、同工况，差异不代表因果。"}


def register(sub):
    scan_cmd = sub.add_parser("index", help="递归索引 BF 和 INAV Blackbox 日志头")
    scan_cmd.add_argument("folder", type=Path)
    diff = sub.add_parser("compare", help="比较同固件版本的日志头参数")
    for side in ("before", "after"):
        diff.add_argument(side)
        diff.add_argument("--" + side + "-segment", default=1, type=int)
