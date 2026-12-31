"""Read hourly energy statistics from HA Recorder for weekly demand forecasts.

The statistic ID must measure *total household consumption*, not grid import.
No SQL or direct Recorder database access is used.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from math import isfinite


def normalize_hourly_statistics(rows, *, unit='kWh', tz=None):
    """Convert Recorder change-per-hour rows to kWh keyed by local-aware datetimes.

    Reject incomplete, negative, nonfinite and duplicate hours. DST fold is preserved.
    """
    result = {}
    factor = {'Wh': .001, 'kWh': 1.0, 'MWh': 1000.0}.get(unit)
    if factor is None:
        raise ValueError(f'Unsupported energy unit: {unit}')
    for row in rows:
        change = row.get('change')
        start = row.get('start')
        if change is None or start is None:
            continue
        try:
            value = float(change) * factor
            if not isfinite(value) or value < 0:
                continue
            stamp = datetime.fromtimestamp(float(start), tz=UTC).astimezone(tz) if tz else datetime.fromtimestamp(float(start), tz=UTC)
            stamp = stamp.replace(minute=0, second=0, microsecond=0)
            if stamp in result:
                raise ValueError('Duplicate hourly statistic')
            result[stamp] = value
        except (TypeError, OverflowError, OSError):
            continue
    return result


def shift_weekly_profile(history, target_hours):
    """Match the same weekday and wall-clock hour one week earlier, DST-aware."""
    return {hour: history[hour - timedelta(days=7)]
            for hour in target_hours if hour - timedelta(days=7) in history}


def _candidate_statistic_ids(identifier):
    """A configured value may be a statistic or the entity behind its auto-statistic."""
    candidates = [identifier]
    for suffix in ('.total', '.energy', '.sum'):
        candidates.append(identifier + suffix)
    return candidates


def _statistic_tail_kwargs(statistics_during_period):
    """Extra keyword arguments for `statistics_during_period`, mirrored from its live signature.

    Across HA releases the tail of the call changed: recent versions expose
    optional `units` / `statistic_types`, while at least one version declares
    required positional `units` and `types`. Passing `None` is accepted by both
    (it means "no filtering"); omitting a required argument is a TypeError.
    """
    import inspect
    tail = list(inspect.signature(statistics_during_period).parameters)[5:]
    return {name: None for name in tail if name in ('units', 'statistic_types', 'types')}


async def async_read_hourly_consumption(hass, statistic_id, start, end):
    """Fetch per-hour total household consumption using supported Recorder statistics API.

    Returns a mapping of aware local timestamps to kWh. Empty result means missing data.
    """
    if not statistic_id:
        return {}
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import statistics_during_period

    ids = _candidate_statistic_ids(statistic_id)

    def _read():
        # Mirror the live signature (see _statistic_tail_kwargs) so the call
        # works on every HA release. The normalizer below already requires a
        # 'change' value (produced by total/total_increasing statistics);
        # anything else yields no usable rows and is treated as missing data.
        return statistics_during_period(hass, start, end, set(ids), 'hour',
                                        **_statistic_tail_kwargs(statistics_during_period))

    data = await get_instance(hass).async_add_executor_job(_read) or {}
    rows = []
    for identifier in ids:
        # statistics_during_period reports missing statistics as None, not [];
        # both a None value and a None result must read as "no data".
        rows.extend(data.get(identifier) or [])
        if rows:
            break
    # Caller must supply a statistic in kWh; no implicit unit guessing.
    from zoneinfo import ZoneInfo
    return normalize_hourly_statistics(rows, unit='kWh', tz=ZoneInfo(hass.config.time_zone))
