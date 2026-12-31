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


def parse_history_states(state_by_entity, *, tz=None):
    """Normalize raw Recorder history rows into cumulative kWh samples.

    state_by_entity maps an entity id to the rows returned by
    history.async_get_significant_states. A row may be a dict or an ORM object
    and carries 'state', 'attributes' (a JSON string as stored by the Recorder,
    or an already-decoded dict) and a 'last_changed' timestamp that may be
    naive UTC or aware. The result maps each entity id to a list of
    (aware local datetime, cumulative kWh) tuples sorted ascending. Unavailable,
    non-numeric, non-finite or negative rows are dropped; a missing or
    unrecognized unit_of_measurement is treated as kWh (cumulative energy
    counters). Entities with no usable row are omitted.
    """
    import json

    def field(row, name, default=None):
        if isinstance(row, dict):
            return row.get(name, default)
        return getattr(row, name, default)

    factors = {'Wh': .001, 'kWh': 1.0, 'MWh': 1000.0}
    result = {}
    for entity_id, rows in (state_by_entity or {}).items():
        samples = []
        for row in rows or []:
            if row is None:
                continue
            state = field(row, 'state')
            if state in (None, '', 'unknown', 'unavailable'):
                continue
            attrs = field(row, 'attributes')
            if isinstance(attrs, str):
                try:
                    attrs = json.loads(attrs) if attrs else {}
                except (TypeError, ValueError):
                    attrs = {}
            if not isinstance(attrs, dict):
                attrs = {}
            unit = attrs.get('unit_of_measurement')
            try:
                value = float(state) * factors.get(unit, 1.0)
            except (TypeError, ValueError):
                continue
            if not isfinite(value) or value < 0:
                continue
            stamp = field(row, 'last_changed') or field(row, 'last_updated')
            if stamp is None:
                continue
            if tz is not None:
                # The Recorder stores naive datetimes in HA's local time;
                # aware timestamps (future HA) are converted explicitly.
                stamp = stamp.replace(tzinfo=tz) if stamp.tzinfo is None else stamp.astimezone(tz)
            samples.append((stamp, value))
        samples.sort(key=lambda item: item[0])
        if samples:
            result[entity_id] = samples
    return result


def hourly_from_samples(samples, start, end):
    """Hourly consumption from cumulative counter state samples.

    samples maps counter keys to lists of (aware datetime, cumulative kWh)
    readings sorted ascending; start and end (aware datetimes) bound the
    window. Each returned hour H is the consumption of [H, H+1) and is keyed
    by H, matching the weekly-profile convention. Counters are linearly
    interpolated at hour boundaries and never extrapolated, so a counter
    without a reading inside the needed span yields no hours. The full
    five-counter balance (import/export/pv/charge/discharge) falls through
    to calculate_hourly_home; a single key (e.g. a demand statistic series)
    yields its hourly values directly, with negative deltas dropped.
    """
    from datetime import timedelta

    if len(samples) not in (1, 5):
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
    if len(deltas) == 1:
        (vals,) = deltas.values()
        return {hour: max(0.0, value) for hour, value in vals.items() if value >= -0.02}
    return calculate_hourly_home(deltas['import'], deltas['export'], deltas['pv'],
                                 deltas['charge'], deltas['discharge'])
