"""Read hourly energy statistics from HA Recorder for weekly demand forecasts.

The statistic ID must measure *total household consumption*, not grid import.
No SQL or direct Recorder database access is used.
"""
from __future__ import annotations
from datetime import datetime, timedelta
from math import isfinite
from functools import partial


def normalize_hourly_statistics(rows, *, unit='kWh', tz=None):
    """Convert Recorder change-per-hour rows to kWh keyed by local-aware datetimes.

    Reject incomplete, negative, nonfinite and duplicate hours. DST fold is preserved.
    """
    from datetime import datetime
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
            from datetime import timezone
            stamp = datetime.fromtimestamp(float(start), tz=timezone.utc).astimezone(tz) if tz else datetime.fromtimestamp(float(start), tz=timezone.utc)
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


async def async_read_hourly_consumption(hass, statistic_id, start, end):
    """Fetch per-hour total household consumption using supported Recorder statistics API.

    Returns a mapping of aware local timestamps to kWh. Empty result means missing data.
    """
    if not statistic_id:
        return {}
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import statistics_during_period
    from homeassistant.util import dt as dt_util

    def _read():
        return statistics_during_period(
            hass, start, end, {statistic_id}, 'hour', types={'change'})

    data = await get_instance(hass).async_add_executor_job(_read)
    rows = data.get(statistic_id, [])
    # Caller must supply a statistic in kWh; no implicit unit guessing.
    from zoneinfo import ZoneInfo
    return normalize_hourly_statistics(rows, unit='kWh', tz=ZoneInfo(hass.config.time_zone))
