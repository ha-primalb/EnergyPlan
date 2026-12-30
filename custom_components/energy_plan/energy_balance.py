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
