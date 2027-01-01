"""Single reader for Recorder counter state history (task 21).

The household demand balance is computed from the state history of five
cumulative counters. This module is the only place in the integration that
talks to the Recorder: it prefers the official history component API and
drops to raw SQL only on older builds (or when the API call fails).
Consumers (HomeForecastSensor) receive plain rows with aware local-time
stamps, shaped for `energy_balance.parse_history_states()` without a tz
argument. Nothing outside this module reads the Recorder tables.

Source hierarchy for home consumption history (documented, and enforced by
`apply_home_source_hierarchy`):

1. balance of the five counters (import/export/pv/charge/discharge) —
   primary, most accurate;
2. the single `strategy_home_energy_entity` statistic — fallback, used
   only when the balance produces no hours;
3. the LiveJournal 15-minute journal feeds the invoice, not the forecast.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime

_LOGGER = logging.getLogger(__name__)

#: Probed stamp convention per hass instance (naive UTC vs naive local).
_STAMP_CONVENTION: dict[int, bool] = {}


def source_label_for_balance(counter_counts, keys):
    """`source` label for the counter balance path.

    Per-counter reading counts are embedded (e.g.
    ``balance(import:52,export:52,pv:0,charge:52,discharge:52)``) so a
    missing or silent counter is visible directly in the sensor attribute
    instead of only in the separate ``per_source`` attribute.
    """
    parts = [f'{key}:{counter_counts.get(key, 0)}' for key in keys]
    return 'balance(' + ','.join(parts) + ')'


def apply_home_source_hierarchy(history, fallback_source, balance_label, base_reason=None):
    """Apply the home-history source hierarchy to a computed balance series.

    Returns ``(history, source_label, reason)``:

    - balance produced hours (or no fallback is configured): the series and
      the balance label are passed through unchanged;
    - balance is empty and a fallback entity is configured: ``history`` is
      ``None`` (the caller fetches the statistic), the label becomes the
      configured entity id and the reason records the fallback, so the
      sensor's ``source`` attribute always reflects the source actually
      used.
    """
    if history or not fallback_source:
        return history, balance_label, base_reason
    if base_reason:
        prefix = base_reason.rstrip()
        if not prefix.endswith(';'):
            prefix += ';'
        prefix += ' '
    else:
        prefix = 'balance empty; '
    return None, fallback_source, prefix + 'fallback to ' + fallback_source


def _recorder_session(recorder):
    """A DB session context manager, tolerating per-build API drift.

    Returns (context_manager, is_async): recent HA exposes
    `Recorder.async_async_session`, older builds `Recorder.async_session`,
    and ancient builds only the synchronous `Recorder.session`.
    """
    for name in ('async_async_session', 'async_session'):
        factory = getattr(recorder, name, None)
        if callable(factory):
            return factory(), True
    factory = getattr(recorder, 'session', None)
    if callable(factory):
        return factory(), False
    raise AttributeError('no session accessor on this recorder build')


async def _stored_timestamps_utc(hass):
    """Whether this recorder stores naive UTC (True) or naive local (False).

    HA changed this convention across releases. A recent `states` row is
    compared against both conventions and the closer one wins: the UTC
    offset difference is at least 1h, which dwarfs any row staleness.
    Cached per hass instance; on any failure UTC is assumed (the recent
    default).
    """
    from homeassistant.components.recorder import get_instance
    from homeassistant.util import dt as dt_util
    from sqlalchemy import text

    cached = _STAMP_CONVENTION.get(id(hass))
    if cached is not None:
        return cached
    tz = dt_util.get_default_time_zone()
    verdict = True
    try:
        cm, is_async = _recorder_session(get_instance(hass))
        probe = text('SELECT last_updated FROM states ORDER BY state_id DESC LIMIT 1')
        if is_async:
            async with cm as session:
                stamp = (await session.execute(probe)).scalar_one_or_none()
        else:
            with cm as session:
                stamp = session.execute(probe).scalar_one_or_none()
        if stamp is not None and stamp.tzinfo is None:
            as_utc = abs((datetime.now(UTC) - stamp.replace(tzinfo=UTC)).total_seconds())
            as_local = abs((dt_util.now() - stamp.replace(tzinfo=tz)).total_seconds())
            verdict = as_utc <= as_local
    except Exception:
        verdict = True
    _STAMP_CONVENTION[id(hass)] = verdict
    return verdict


def _field(row, name, default=None):
    if isinstance(row, dict):
        return row.get(name, default)
    return getattr(row, name, default)


def _normalize(result, entity_ids, tz):
    """Official-API rows -> plain dicts for `parse_history_states`.

    Each row becomes ``{'entity_id', 'state', 'attributes', 'last_updated'}``
    with an aware local-time stamp: naive stamps are assumed UTC (the recent
    Recorder convention) and aware stamps are converted explicitly.
    """
    out = {}
    for entity_id in entity_ids:
        rows = (result or {}).get(entity_id) or []
        norm = []
        for row in rows:
            state = _field(row, 'state')
            stamp = _field(row, 'last_changed') or _field(row, 'last_updated')
            if state in (None, '', 'unknown', 'unavailable') or stamp is None:
                continue
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=UTC)
            norm.append({
                'entity_id': entity_id,
                'state': state,
                'attributes': _field(row, 'attributes') or {},
                'last_updated': stamp.astimezone(tz),
            })
        if norm:
            out[entity_id] = norm
    return out


async def _via_history_component(hass, entity_ids, start, end):
    """Counter rows via the official history component API (preferred path).

    Positional arguments are used deliberately: the parameter names of
    `async_get_significant_states` are stable but the positional order is
    the one that survived every HA release.
    """
    from homeassistant.components.history import async_get_significant_states

    return await async_get_significant_states(
        hass, start, end, entity_ids, True)


async def _sql_counter_states(hass, entity_ids, start, end):
    """Raw SQL fallback for builds without a usable history API.

    A query against `states_changes` joined to `states` (for `entity_id`)
    and `states_attributes` (for the attribute JSON) — the same schema the
    history component reads, stable since 2018. The Recorder stores naive
    timestamps in UTC or local time depending on the build;
    `_stored_timestamps_utc()` probes the convention once. Aware window
    bounds are converted to the stored convention before the query, and
    each row stamp is converted to aware local time before returning.
    """
    from datetime import UTC as _UTC

    from homeassistant.components.recorder import get_instance
    from homeassistant.util import dt as dt_util
    from sqlalchemy import text

    tz = dt_util.get_default_time_zone()
    stored_utc = await _stored_timestamps_utc(hass)

    def to_db(stamp):
        return stamp.astimezone(_UTC if stored_utc else tz).replace(tzinfo=None)

    placeholders = ', '.join(f':e{i}' for i in range(len(entity_ids)))
    sql = (
        'SELECT st.entity_id, sc.last_updated, sc.state, sa.attributes '
        'FROM states_changes AS sc '
        'JOIN states AS st ON st.state_id = sc.state_id '
        'LEFT JOIN states_attributes AS sa ON sa.attributes_id = sc.attributes_id '
        f'WHERE st.entity_id IN ({placeholders}) '
        'AND sc.last_updated >= :start')
    params = {f'e{i}': entity_id for i, entity_id in enumerate(entity_ids)}
    params['start'] = to_db(start)
    if end is not None:
        sql += ' AND sc.last_updated <= :end'
        params['end'] = to_db(end)
    sql += ' ORDER BY sc.last_updated ASC'
    cm, is_async = _recorder_session(get_instance(hass))
    if is_async:
        async with cm as session:
            result = (await session.execute(text(sql), params)).all()
    else:
        with cm as session:
            result = session.execute(text(sql), params).all()
    state_by_entity: dict = {}
    for row in result:
        stamp = row[1]
        if stamp is None:
            continue
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=_UTC if stored_utc else tz)
        state_by_entity.setdefault(row[0], []).append(
            {'entity_id': row[0], 'state': row[2], 'attributes': row[3],
             'last_updated': stamp.astimezone(tz)})
    return state_by_entity


async def async_read_counter_states(hass, entity_ids, start, end=None):
    """Counter state-change rows from the Recorder for a window.

    Returns a dict mapping entity id to a list of plain rows, each carrying
    ``'entity_id'``, ``'state'``, ``'attributes'`` (dict or JSON string) and
    an aware local-time ``'last_updated'`` stamp — the shape
    `energy_balance.parse_history_states()` expects without a tz argument.
    The official history component API is tried first; raw SQL is used only
    when the API is unavailable or fails, so this module stays the single
    place that touches the Recorder. Raises on failure so the caller can
    report the exact reason.
    """
    from homeassistant.util import dt as dt_util

    entity_ids = [entity for entity in entity_ids if entity]
    if not entity_ids:
        return {}
    try:
        result = await _via_history_component(hass, entity_ids, start, end)
        return _normalize(result, entity_ids, dt_util.get_default_time_zone())
    except Exception as api_exc:
        _LOGGER.debug('EnergyPlan: history API path failed (%s); using SQL fallback', api_exc)
        return await _sql_counter_states(hass, entity_ids, start, end)
