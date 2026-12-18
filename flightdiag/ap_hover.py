"""Align BAT and CTUN without interpolating through disarms or missing telemetry."""

import math
from bisect import bisect_left
from statistics import median


def hover_current(out, first, ctun, currents):
    if out["vehicle"] != "ArduCopter" or not ctun or not out["arm_intervals"]:
        return
    times = [row[0] for row in ctun]
    if times != sorted(times):
        return
    fallback = out["parameters"].get("MOT_THST_HOVER")
    if "MOT_THST_HOVER" in out["changed_in_flight"]:
        fallback = None
    for index, rows in currents.items():
        samples = []
        for amps, _, time in rows:
            if amps <= 0:
                continue
            i = bisect_left(times, time)
            at, tho, thh, climb = min(ctun[max(0, i - 1) : i + 1], key=lambda row: abs(time - row[0]))
            ref = thh if thh is not None else fallback
            if not ref or not 0 < ref < 1 or abs(tho - ref) > 0.04 or abs(at - time) > 0.2:
                continue
            if climb is not None and (not math.isfinite(climb) or abs(climb) > 0.3):
                continue
            if any(
                p["start_s"] <= min(time, at) - first
                and (p["end_s"] is None or max(time, at) - first < p["end_s"])
                for p in out["arm_intervals"]
            ):
                samples.append(amps)
        if len(samples) >= 5:
            out["batteries"][str(index)].update(
                hover_current_a=round(median(samples), 3), hover_samples=len(samples)
            )
            out["notes"].append(
                f"电池 {index} 的悬停电流取解锁段内 CTUN 接近悬停油门时的电流中位数，不能确认无风定点。"
            )
