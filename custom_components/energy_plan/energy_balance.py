"""Hourly household consumption from five independent energy counters."""
from math import isfinite


def calculate_hourly_home(import_kwh, export_kwh, pv_kwh, charge_kwh, discharge_kwh):
    """Return only complete, physically plausible hourly values; never invent zeroes."""
    maps = (import_kwh, export_kwh, pv_kwh, charge_kwh, discharge_kwh)
    result = {}
    for hour in set.intersection(*(set(m) for m in maps)):
        vals = [m[hour] for m in maps]
        if any(not isinstance(v, (int, float)) or not isfinite(v) or v < 0 for v in vals):
            continue
        consumption = vals[0] - vals[1] + vals[2] - vals[3] + vals[4]
        if consumption >= -0.02:
            result[hour] = max(0.0, consumption)
    return result


def hourly_from_samples(samples, start, end):
    """Hourly consumption from cumulative counter state samples.

    samples maps the five counter keys to lists of (aware datetime, cumulative
    kWh) readings sorted ascending; start and end (aware datetimes) bound the
    window. Each returned hour H is the consumption of [H, H+1) and is keyed
    by H, matching the weekly-profile convention. Counters are linearly
    interpolated at hour boundaries and never extrapolated, so a counter
    without a reading inside the needed span yields no hours. Falls through
    to calculate_hourly_home, so the same plausibility rules (negative
    deltas, gaps) apply.
    """
    from datetime import timedelta

    if len(samples) != 5:
        return {}
    hours = []
    hour = start
    while hour < end:
        hours.append(hour)
        hour += timedelta(hours=1)
    if not hours:
        return {}

    def value_at(pts, when):
        if not pts or when < pts[0][0] or when > pts[-1][0]:
            return None
        for i, (stamp, value) in enumerate(pts):
            if stamp >= when:
                if i == 0 or stamp == when:
                    return value
                t0, v0 = pts[i - 1]
                span = (stamp - t0).total_seconds()
                if span <= 0:
                    return v0
                return v0 + (value - v0) * (when - t0).total_seconds() / span
        return pts[-1][1]

    deltas = {}
    for key, pts in samples.items():
        ordered = sorted(pts, key=lambda item: item[0])
        vals = {}
        for hour in hours:
            a = value_at(ordered, hour + timedelta(hours=1))
            b = value_at(ordered, hour)
            if a is None or b is None:
                continue
            vals[hour] = a - b
        deltas[key] = vals
    if any(not vals for vals in deltas.values()):
        return {}
    return calculate_hourly_home(deltas['import'], deltas['export'], deltas['pv'],
                                 deltas['charge'], deltas['discharge'])
