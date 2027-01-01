"""Task 25: strategy verifiability — shadow log and forecast vs measurement.

The shadow log records, once per local hour, what the advisory strategy
recommended together with the exact inputs it used, so the recommendation
can be compared afterwards with what actually happened (boost hour vs real
heat-pump runtime, PV forecast vs measured yield, ...). Forecast accuracy
compares those logged forecast values with measured counter/statistics data
for the latest full day. Missing measurements are reported as "no
evaluation" — never as a zero error.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from math import isfinite

from homeassistant.helpers.storage import Store

_LOGGER = logging.getLogger(__name__)

RETENTION_DAYS = 30


def _hour_date(key):
    try:
        return datetime.fromisoformat(key).date()
    except (TypeError, ValueError):
        return None


def _iso_keys(series):
    """Normalize a series (aware-datetime or ISO keys) to ISO-string keys."""
    out = {}
    for stamp, value in (series or {}).items():
        out[stamp.isoformat() if hasattr(stamp, 'isoformat') else str(stamp)] = value
    return out


def evaluate_day(shadow_rows, pv_measured, home_measured, day=None):
    """Evaluate one full day's forecast against measurement (task 25).

    ``shadow_rows`` is the ShadowLog dict; only the hours of ``day`` (a
    ``datetime.date``; defaults to the newest day present in the rows) are
    used. ``pv_measured`` / ``home_measured`` are mappings hour -> kWh with
    aware-datetime or ISO keys. A day with usable forecast but no usable
    measurement pair is 'no_measurement' (a real gap, not an error); a day
    with no usable forecast at all is 'no_evaluation' — never a zero MAE.
    """
    if day is None:
        dates = [d for d in (_hour_date(k) for k in (shadow_rows or {})) if d is not None]
        day = max(dates) if dates else None
    if day is None:
        return {'status': 'no_evaluation', 'date': None,
                'pv': {'mae_kwh': None, 'hours': 0, 'coverage': '0/0'},
                'home': {'mae_kwh': None, 'hours': 0, 'coverage': '0/0'},
                'reason': 'shadow log is empty'}
    pv_forecast, home_forecast = {}, {}
    for key, row in (shadow_rows or {}).items():
        if not isinstance(row, dict) or _hour_date(key) != day:
            continue
        pv_forecast[key] = row.get('pv_forecast_kwh')
        home_forecast[key] = row.get('home_forecast_kwh')
    pv_total = len([v for v in pv_forecast.values() if v is not None])
    home_total = len([v for v in home_forecast.values() if v is not None])
    if not pv_forecast and not home_forecast:
        return {'status': 'no_evaluation', 'date': day.isoformat(),
                'pv': {'mae_kwh': None, 'hours': 0, 'coverage': '0/0'},
                'home': {'mae_kwh': None, 'hours': 0, 'coverage': '0/0'},
                'reason': 'no shadow records for the day'}
    pv = forecast_mae(pv_forecast, _iso_keys(pv_measured)) if pv_total else None
    home = forecast_mae(home_forecast, _iso_keys(home_measured)) if home_total else None
    if pv is None and home is None:
        return {'status': 'no_measurement', 'date': day.isoformat(),
                'pv': {'mae_kwh': None, 'hours': 0, 'coverage': f'0/{pv_total}'},
                'home': {'mae_kwh': None, 'hours': 0, 'coverage': f'0/{home_total}'},
                'reason': 'forecast present but no usable measurement'}
    return {'status': 'ok' if pv is not None and home is not None else 'partial',
            'date': day.isoformat(),
            'pv': pv if pv is not None else {'mae_kwh': None, 'hours': 0, 'coverage': f'0/{pv_total}'},
            'home': home if home is not None else {'mae_kwh': None, 'hours': 0, 'coverage': f'0/{home_total}'},
            'reason': None}


def forecast_mae(forecast, measured):
    """Mean absolute error between a forecast series and a measured series.

    Both are mappings ``hour (ISO string) -> kWh (or None)``. Only hours
    present in BOTH series with finite values are compared. No usable pairs
    (no measurement at all, or forecast all ``None``) -> ``None``: missing
    data is "no evaluation", never a fabricated zero.
    """
    if not forecast or not measured:
        return None
    pairs = []
    for hour, value in forecast.items():
        other = measured.get(hour)
        if value is None or other is None:
            continue
        try:
            value, other = float(value), float(other)
        except (TypeError, ValueError):
            continue
        if not (isfinite(value) and isfinite(other)):
            continue
        pairs.append(abs(value - other))
    if not pairs:
        return None
    return {'mae_kwh': round(sum(pairs) / len(pairs), 4),
            'hours': len(pairs),
            'coverage': f'{len(pairs)}/{len(forecast)}'}


class ShadowLog:
    """Hourly strategy recommendations, persisted for after-the-fact checks.

    One record per local hour; the same hour is never overwritten (the first
    recommendation of the hour wins, which is the one automations/dashboard
    saw). Retention is ``RETENTION_DAYS`` days, rotated on every insert.
    """

    def __init__(self, hass, entry, store=None):
        self.store = store if store is not None else Store(
            hass, 1, f'energy_plan_{entry.entry_id}_shadow')
        self.rows = {}
        self.loaded = False

    async def async_load(self):
        """Load the persisted log; survives restarts (rotation applied)."""
        self.rows = (await self.store.async_load() or {}).get('rows', {})
        self.loaded = True

    def record(self, hour, payload):
        """Store one hourly record. Returns True when a NEW record was added.

        ``hour`` is an aware datetime (or ISO string). Idempotent per hour:
        the key is truncated to the hour, so any timestamp inside the same
        local hour maps to the same record.
        """
        if hasattr(hour, 'isoformat'):
            key = hour.replace(minute=0, second=0, microsecond=0).isoformat()
        else:
            key = str(hour)[:13] + ':00:00'
        if key in self.rows:
            return False
        self.rows[key] = payload
        # Retention is anchored to the NEWEST record: anything older than
        # RETENTION_DAYS before it is dropped (an out-of-order late write must
        # not extend the window and resurrect stale data).
        dates = [d for d in (_hour_date(k) for k in self.rows) if d is not None]
        if dates:
            cutoff = max(dates) - timedelta(days=RETENTION_DAYS)
            for old in [k for k in self.rows
                        if (d := _hour_date(k)) is not None and d < cutoff]:
                del self.rows[old]
        return True

    async def async_flush(self):
        if not self.loaded:
            return
        await self.store.async_save({'rows': self.rows})

    def tail(self, count=48):
        """Newest records, oldest -> newest, for the dashboard attribute."""
        items = sorted(self.rows.items())[-count:]
        return [{'x': key, **value} for key, value in items]
