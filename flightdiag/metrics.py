"""Bounded BF measurements. Raw gyro units suffice for frequencies, never for rate errors."""

import cmath
import csv
import itertools
import math
import statistics as stats

from flightlog import RULESET, numeric, split_name, summarize

AXES = ("roll", "pitch", "yaw")


def fft(values):
    """Cooley–Tukey radix 2 on a power-of-two window."""
    n = len(values)
    if not n or n & (n - 1):
        raise ValueError("FFT 窗长必须为 2 的整数次幂")
    if n == 1:
        return values
    even, odd = fft(values[::2]), fft(values[1::2])
    tmp = [x * cmath.exp(-2j * math.pi * k / n) for k, x in enumerate(odd)]
    return [a + b for a, b in zip(even, tmp, strict=True)] + [
        a - b for a, b in zip(even, tmp, strict=True)
    ]


class Spectrum:
    """Average Hann-windowed power over a bounded sample of continuous windows."""

    def __init__(self, n, rate):
        self.hz = rate / n
        self.window = [0.5 - 0.5 * math.cos(2 * math.pi * i / (n - 1)) for i in range(n)]
        self.power = [0.0] * (n // 2 + 1)
        self.best = [(0.0, 0.0)] * len(self.power)
        self.count = 0

    def add(self, values, at):
        mean = stats.fmean(values)
        freq = fft([(v - mean) * w for v, w in zip(values, self.window, strict=True)])
        for i in range(len(self.power)):
            power = abs(freq[i]) ** 2
            self.power[i] += power
            if power > self.best[i][0]:
                self.best[i] = (power, at)
        self.count += 1

    def peaks(self):
        p = self.power
        cutoff = max(1e-12, max(p) * 1e-6)
        maxima = [
            i
            for i in range(1, len(p) - 1)
            if i * self.hz >= 15 and p[i] > cutoff and p[i - 1] < p[i] >= p[i + 1]
        ]
        chosen = []
        for i in sorted(maxima, key=p.__getitem__, reverse=True):
            if all(abs(i - j) > 2 for j in chosen):
                chosen.append(i)
                if len(chosen) == 5:
                    break
        return [
            dict(
                hz=round(self.hz * i, 2),
                resolution_hz=round(self.hz, 3),
                at_s=self.best[i][1],
                relative_db=round(10 * math.log10(p[i] / p[chosen[0]]), 2),
            )
            for i in chosen
        ]


def compare(out, cells=None, profile=None):
    """Apply priors after measurement. Never use the claimed count to estimate the logged count."""
    v = out.get("pack_max_v")
    if v:
        candidates = [n for n in range(1, 13) if 3.7 <= v / n <= 4.4]
        # A partially discharged pack may have no high-charge candidate.
        if not candidates:
            candidates = [n for n in range(1, 13) if 3.3 <= v / n <= 4.4]
        estimate = candidates[0] if len(candidates) == 1 else None
        conflict = bool(
            cells
            and (
                not round(2.8 * cells, 2) < v <= 4.5 * cells
                or (estimate and abs(estimate - cells) >= 2 and v / cells < 3.0)
            )
        )
        out.update(
            cell_candidates=candidates,
            estimated_cells=estimate,
            declared_cells=cells,
            cell_conflict=conflict,
        )
        use = cells if cells and not conflict else estimate
        out["sag_per_cell_v"] = round(out["sag_v"] / use, 3) if use and "sag_v" in out else None
        out["cells_for_sag"] = use
    if not profile:
        return
    if (prior := profile.get("hover_prior_pct")) and out["hover_pct"] is not None:
        out["hover_comparison"] = dict(
            prior_pct=prior, within_prior=prior[0] <= out["hover_pct"] <= prior[1]
        )
    if band := profile.get("resonance_search_hz"):
        out["resonance_search_hz"] = band
        for axis in out["spectrum"].values():
            for item in axis["top5"]:
                item["in_reference_band"] = band[0] <= item["hz"] <= band[1]


def throttle(series, fields):
    for key in ("setpoint[3]", "rcCommand[3]"):
        values = series(key)
        if not values:
            continue
        unit = fields[key][1].lower()
        if unit == "%":
            values = [10 * x for x in values]
        elif key == "rcCommand[3]" and unit in ("us", "µs", "μs", "未标注", "raw"):
            values = [x - 1000 for x in values]
        elif unit not in ("未标注", "raw"):
            continue
        if 0 <= min(values) <= max(values) <= 1000:
            return values
    return []


def track(out, axis, state, times, target, actual, thr, rate):
    """Follow a fast stick release across FFT block boundaries and isolate low-command errors."""
    errors = [a - t for a, t in zip(actual, target, strict=True)]
    for t, cmd, error in zip(times, target, errors, strict=True):
        if abs(cmd) >= 100:
            state.clear()
            state.update(high=t, sign=math.copysign(1, cmd))
        elif abs(cmd) > 20:
            state.pop("release", None)
            state.pop("event", None)
        elif "high" in state:
            if t - state["high"] <= 0.10:
                state["release"] = t
            state.pop("high")
        if "release" not in state or t - state["release"] > 0.2 or error * state["sign"] >= -15:
            continue
        if "event" not in state:
            if len(out["bounce_windows"]) >= 12:
                continue
            state["event"] = dict(axis=axis, start_s=round(state["release"], 4), peak_deg_s=0)
            out["bounce_windows"].append(state["event"])
        event = state["event"]
        event["end_s"] = round(t, 4)
        if abs(error) > event["peak_deg_s"]:
            event.update(peak_deg_s=round(abs(error), 2), peak_s=round(t, 4))
    size = max(4, round(rate * 0.125))
    for i in range(0, len(errors) - size + 1, size):
        if (
            not thr
            or max(map(abs, target[i : i + size])) > 40
            or not 50 < stats.median(thr[i : i + size]) < 350
        ):
            continue
        rms = math.sqrt(stats.fmean(x * x for x in errors[i : i + size]))
        if rms > 15 and len(out["wash_windows"]) < 12:
            out["wash_windows"].append(
                dict(
                    axis=axis,
                    start_s=round(times[i], 4),
                    end_s=round(times[i + size - 1], 4),
                    rms_deg_s=round(rms, 2),
                )
            )
    return max(map(abs, target)) <= 40 and stats.fmean(x * x for x in errors) <= 225


def measure(path, unit=None, cells=None, scale=None, config=None):
    summary = summarize(path, unit, rotation_scale=scale)
    rate = summary["sample_rate_hz_estimate"]
    out = dict(
        ruleset=RULESET,
        sampling=summary,
        peaks={},
        spectrum={},
        wash_windows=[],
        bounce_windows=[],
        hover_pct=None,
        quad_balance=None,
        sag_per_cell_v=None,
        estimated_cells=None,
        limits="低指令稳油门仅代理悬停，低油门跟踪误差和急停反向误差是候选窗口。串数基于最高电压，压降取高低负载电压中位数之差。",
    )
    for name in ("vbatLatest", "vbat"):
        signal = summary["signals"].get(name)
        if signal and signal["unit"].lower() == "v" and signal["max"] > 0:
            out["pack_max_v"] = signal["max"]
            break
    compare(out, cells)
    if (
        not rate
        or rate < 40
        or rate > 64000
        or summary["duplicate_timestamps"]
        or summary["skipped_bad_rows"]
    ):
        summary["notes"].append("时间轴或采样率不满足要求，跳过窗口分析。")
        return out
    n = min(2048, 2 ** int(math.log2(min(rate, max(32, summary["rows"])))))
    stride = max(1, math.ceil(summary["rows"] / n / 24))
    low, high, hover, motors, steady_motors = [], [], [], [], []
    top = [0] * 4
    motor_count = 0
    spectra = {}
    states = {a: {} for a in AXES}
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, skipinitialspace=True)
        fields = {name: (i, u) for i, h in enumerate(next(reader)) for name, u in [split_name(h)]}
        ti, tu = fields.get("time") or fields["timestamp"]
        factor = {"us": 1e-6, "ms": 1e-3, "s": 1}[unit or tu.lower().replace("µ", "u").replace("μ", "u")]
        start = last = None
        motor_keys = [f"motor[{j}]" for j in range(4)]
        quad = set(k for k in fields if k.startswith("motor[")) == set(motor_keys)
        quad = quad and len({fields[k][1] for k in motor_keys}) == 1
        bounds = (config or {}).get("motorOutput", "").split(",")
        limits = None
        if quad and all(fields[k][1] == "%" for k in motor_keys):
            limits = (0, 100)
        elif (
            quad
            and len(bounds) == 2
            and all(x.isdigit() for x in bounds)
            and int(bounds[1]) > int(bounds[0])
        ):
            limits = tuple(map(int, bounds))
        sources = {
            axis: next(
                (
                    k
                    for key in ("gyroUnfiltered", "gyroUnfilt", "gyroADC")
                    if (k := f"{key}[{i}]") in summary["signals"]
                ),
                None,
            )
            for i, axis in enumerate(AXES)
        }

        def series(key, units=None):
            if key not in fields:
                return []
            idx, u = fields[key]
            if units and u.lower() not in units:
                return []
            vals = [numeric(row[idx]) for row in rows]
            return vals if all(v is not None and abs(v) < 1e10 for v in vals) else []

        def angles(key):
            if scale and fields.get(key, (None, ""))[1].lower() in ("raw", "未标注"):
                return [x / scale for x in series(key)]
            if values := series(key, {"rad/s"}):
                return [math.degrees(x) for x in values]
            return series(key, {"deg/s", "°/s"})

        for b in itertools.count():
            rows = list(itertools.islice(reader, n))
            if not rows:
                break
            if start is None:
                start = float(rows[0][ti])
            times = [(float(x[ti]) - start) * factor for x in rows]
            channels = [series(k) for k in motor_keys] if quad else []
            if channels and all(channels):
                motors.append([sum(x) for x in channels])
                motor_count += len(rows)
                if limits:
                    for j, x in enumerate(channels):
                        top[j] += sum(y >= limits[1] for y in x)
            else:
                channels = []
            previous = ([last] if last is not None else []) + times
            last = times[-1]
            if any(abs((y - x) * rate - 1) > 0.2 for x, y in zip(previous, previous[1:], strict=False)):
                for state in states.values():
                    state.clear()
                out["skipped_gap_blocks"] = out.get("skipped_gap_blocks", 0) + 1
                continue
            thr = throttle(series, fields)
            volts = series("vbatLatest", {"v"}) or series("vbat", {"v"})
            if thr and volts:
                for level, v in zip(thr, volts, strict=True):
                    if v > 0:
                        if 100 <= level < 350:
                            low.append(v)
                        elif level >= 650:
                            high.append(v)
            level = stats.median(thr) / 10 if thr else None
            steady = (
                level is not None
                and len(rows) >= rate * 0.25
                and 10 <= level < 65
                and max(thr) - min(thr) <= 80
            )
            for i, axis in enumerate(AXES):
                if len(rows) == n and n >= 32 and b % stride == 0 and (wave := series(sources[axis])):
                    if axis not in spectra:
                        spectra[axis] = Spectrum(n, rate)
                    spectra[axis].add(wave, round(times[0], 4))
                actual, target = angles(f"gyroADC[{i}]"), angles(f"setpoint[{i}]")
                if not actual or not target:
                    steady = False
                    states[axis].clear()
                elif not track(out, axis, states[axis], times, target, actual, thr, rate):
                    steady = False
            if steady:
                hover.append(level)
                if channels:
                    steady_motors.append([stats.fmean(a) for a in channels])
    for axis, spec in spectra.items():
        peaks = spec.peaks()
        out["spectrum"][axis] = dict(source=sources[axis], windows=spec.count, top5=peaks)
        if peaks:
            out["peaks"][axis] = peaks[0]
    if hover:
        out["hover_pct"] = round(stats.median(hover), 2)
    if motor_count:
        if steady_motors:
            means = [stats.fmean(a) for a in zip(*steady_motors, strict=True)]
        else:
            means = [sum(a) / motor_count for a in zip(*motors, strict=True)]
        span = max(means) - min(means)
        median = stats.median(means)
        deviations = [abs(v - median) for v in means]
        idx = deviations.index(max(deviations))
        out["quad_balance"] = dict(
            means=[round(v, 2) for v in means],
            span=round(span, 2),
            windows=len(steady_motors),
            scope="steady" if steady_motors else "all",
            most_deviant_motor=idx + 1 if deviations.count(deviations[idx]) == 1 else None,
            span_pct=round(100 * span / (limits[1] - limits[0]), 2) if limits else None,
            samples=motor_count,
            upper_limit=limits[1] if limits else None,
            top_pct=[round(100 * v / motor_count, 3) for v in top] if limits else None,
        )
    if min(len(low), len(high)) >= 3:
        out["sag_v"] = round(stats.median(low) - stats.median(high), 3)
        compare(out, cells)
    return out
