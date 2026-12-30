"""Normalize hourly PV forecast from Home Assistant sensors.

Accept only explicit timestamped energy-per-hour data. Do not interpret daily
energy totals or instantaneous power as hourly production.
"""
from __future__ import annotations
from datetime import datetime
from math import isfinite


def parse_pv_forecast(attributes, *, local_tz=None):
    """Return {aware hour: kWh} or empty mapping for unsupported schemas."""
    if not isinstance(attributes, dict):
        return {}
    # Rany2 / Open-Meteo entities can expose different attributes by version.
    # Only these explicit hourly collections are accepted.
    records = None
    for key in ('hourly', 'hourly_forecast', 'forecast', 'watts', 'wh_hours'):
        candidate = attributes.get(key)
        if isinstance(candidate, list):
            records = candidate
            break
    if records is None:
        return {}
    result = {}
    for item in records:
        if not isinstance(item, dict):
            continue
        stamp = item.get('datetime') or item.get('time') or item.get('period_start') or item.get('start')
        if not isinstance(stamp, str):
            continue
        try:
            dt = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                # An unqualified timestamp cannot be safely aligned to TGE hours.
                continue
            if local_tz is not None:
                dt = dt.astimezone(local_tz)
            if dt.minute or dt.second or dt.microsecond:
                continue
            # Explicit energy fields only; W / kW is NOT kWh.
            if item.get('kwh') is not None:
                energy = float(item['kwh'])
            elif item.get('energy_kwh') is not None:
                energy = float(item['energy_kwh'])
            elif item.get('pv_estimate') is not None:
                energy = float(item['pv_estimate'])
            elif item.get('wh') is not None:
                energy = float(item['wh']) / 1000
            elif item.get('energy_wh') is not None:
                energy = float(item['energy_wh']) / 1000
            else:
                continue
            if not isfinite(energy) or energy < 0 or dt in result:
                continue
            result[dt] = energy
        except (TypeError, ValueError, OverflowError):
            continue
    return result


def parse_soc(state):
    """SOC in percent; never silently use 0 on missing data."""
    if state is None or getattr(state, 'state', None) in (None, 'unknown', 'unavailable'):
        return None
    try:
        value = float(state.state)
        return value if isfinite(value) and 0 <= value <= 100 else None
    except (ValueError, TypeError):
        return None
