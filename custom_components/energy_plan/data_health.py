"""Task 20: single, category-level view of data source health.

Every status in this module is *aggregated* from the existing per-source
sensors/coordinators; nothing is re-fetched here. The functions are pure
(they take already-extracted primitives or duck-typed cache objects) so they
can be unit-tested without a Home Assistant instance.

The sensor (``sensor.energyplan_data_health``) wires these together. The
result answers, per data category, *what is complete, what has gaps, and
what it means* (e.g. invoice provisional, strategy waiting_for_prices).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

_LOGGER = logging.getLogger(__name__)

# Lazy so this module can be imported standalone in unit tests (no HA).
_const_module = None


def _const():
    global _const_module
    if _const_module is None:
        try:
            from . import const
            _const_module = const
        except ImportError:
            # Standalone import (unit tests): load const.py next to this file.
            import importlib.util
            from pathlib import Path
            path = Path(__file__).with_name('const.py')
            spec = importlib.util.spec_from_file_location(
                'energy_plan_const', path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            _const_module = module
    return _const_module


# ---------------------------------------------------------------------------
# Per-source status primitives (pure; duck-typed inputs)
# ---------------------------------------------------------------------------
def meter_status(entity, state):
    """Availability of a configured meter entity.

    Mirrors ``SourceSensor`` so the two never disagree. Returns one of
    ``ok`` / ``missing`` / ``unavailable`` / ``invalid_unit`` /
    ``invalid_value`` / ``not_configured``.
    """
    if not entity:
        return "not_configured"
    if state is None:
        return "missing"
    if getattr(state, "state", None) in ("unknown", "unavailable"):
        return "unavailable"
    attrs = getattr(state, "attributes", None) or {}
    if attrs.get("unit_of_measurement") not in ("kWh", "Wh", "MWh"):
        return "invalid_unit"
    try:
        float(state.state)
    except (TypeError, ValueError):
        return "invalid_value"
    return "ok"


def tge_status(tge, now):
    """``ok`` when today's Fixing I is cached, else ``unavailable``."""
    today = now.date().isoformat()
    return "ok" if (tge is not None and tge.cache.get(today)) else "unavailable"


def rce_status(rce, now):
    """``ok`` when a recent RCE point exists, ``stale`` otherwise, ``missing``
    when there is no cache at all."""
    if rce is None:
        return "missing"
    prices = rce.prices or {}
    if not prices:
        return "missing"
    # Fresh = at least one point inside the current UTC day.
    day = now.astimezone(_utc()).date()
    for stamp in prices:
        try:
            instant = datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            continue
        if instant.astimezone(_utc()).date() == day:
            return "ok"
    return "stale"


def coverage_48h(tge, now):
    """How many of the next 48 local hours have a TGE Fixing I value.

    This is the binding coverage signal for the strategy: a fixed tariff
    still needs market prices to plan boost windows, so we report the raw
    exchange availability rather than a fabricated 48/48.
    """
    if tge is None:
        return "0/48"
    tz = now.tzinfo
    count = 0
    for i in range(48):
        when = (now + timedelta(hours=i)).replace(minute=0, second=0, microsecond=0)
        prices = tge.cache.get(when.date().isoformat()) or {}
        if prices.get(str(when.hour + 1)) is not None:
            count += 1
    return f"{count}/48"


def pv_status(pv):
    """Mirror of ``OpenMeteoPVSensor`` status: ok / stale / unavailable."""
    if pv is None:
        return "unavailable"
    if pv.last_success and not pv.last_error:
        return "ok"
    if pv.cached:
        return "stale"
    return "unavailable"


def detect_gap(versions):
    """First gap (in months) between consecutive immutable tariff versions.

    ``versions`` is a list of dicts with ISO ``valid_from`` / ``valid_to``
    (already sorted, no overlaps — that invariant is enforced by
    ``tariff_versions``). Returns a human label such as ``"2027-01"`` or
    ``None`` when the versions are contiguous.
    """
    if not versions:
        return None
    for a, b in zip(versions, versions[1:]):
        a_end = a.get("valid_to")
        b_start = b.get("valid_from")
        if not a_end or not b_start:
            continue
        if a_end < b_start:
            return _month_label(b_start)
    return None


def _month_label(iso_date):
    """``2027-02-01`` -> ``2027-01`` (the month that has no version)."""
    try:
        day = datetime.fromisoformat(iso_date)
    except (TypeError, ValueError):
        return iso_date
    return (day - timedelta(days=1)).strftime("%Y-%m")


def heat_pump_configured(config):
    """A heat pump is considered configured when any sizing parameter is set."""
    const = _const()
    return any(config.get(k) not in (None, "", 0, 0.0)
               for k in (const.CONF_HEAT_PUMP_POWER_KW, const.CONF_HEAT_LOSS_W_K))


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------
def _category_status(*items):
    """ok if every item is ok, missing if none is usable, else degraded."""
    usable = [i for i in items if i in ("ok", "fallback")]
    if not usable:
        return "missing"
    if all(i == "ok" for i in items if i != "not_configured"):
        return "ok"
    return "degraded"


def build_data_health(
    *,
    import_status,
    export_status,
    home_history,
    tge_status_=None,
    rce_status_=None,
    coverage_48h_=None,
    sales_ok,
    distribution_ok,
    valid_window,
    tariff_gap,
    fee_valid_to_=None,
    pv_status_=None,
    config=None,
    home_forecast_status=None,
    weather_status_=None,
):
    """Assemble the per-category health report plus the impact notes.

    All ``*_status`` arguments are pre-computed primitives (see the
    functions above); the config is only used for the heat-pump check.
    """
    config = config or {}
    consumption = {
        "status": _category_status(import_status, export_status, home_history),
        "import": import_status,
        "export": export_status,
        "home_history": home_history,
    }
    prices = {
        "status": _category_status(tge_status_ or "missing", rce_status_ or "missing"),
        "tge": tge_status_ or "unavailable",
        "rce": rce_status_ or "missing",
        "coverage_48h": coverage_48h_ or "0/48",
    }
    tariffs = {
        "status": _category_status(
            "ok" if sales_ok else "missing",
            "ok" if distribution_ok else "missing"),
        "sales": "ok" if sales_ok else "missing",
        "distribution": "ok" if distribution_ok else "missing",
        "valid_window": valid_window,
        "gap": tariff_gap,
        # Task 27: the latest verified date of any fee component (e.g. the
        # 2026 quality fee). When the current month passes this date, the
        # invoice preview reports a fees gap instead of silently dropping the
        # fee (see the invoice sensor attributes `fees_gap` / `fee_gaps`).
        "fees_valid_to": fee_valid_to_,
    }
    heat = "ok" if heat_pump_configured(config) else "not_configured"
    weather = weather_status_ or "unavailable"
    # The heat pump is an optional device: not configured is not a data
    # degradation, it just means heat-specific advice cannot be computed
    # (see impacts). The forecast category aggregates the essential inputs:
    # PV forecast, shared weather data and the home history.
    forecast = {
        "status": _category_status(pv_status_ or "unavailable", weather,
                                   home_forecast_status or "not_configured"),
        "pv": pv_status_ or "unavailable",
        "weather": weather,
        "heat_pump": heat,
        "home": home_forecast_status or "not_configured",
    }

    impacts = _impacts(consumption, prices, tariffs, forecast)
    overall = _category_status(
        consumption["status"], prices["status"], tariffs["status"],
        forecast["status"])
    return {
        "overall": overall,
        "consumption": consumption,
        "prices": prices,
        "tariffs": tariffs,
        "forecast": forecast,
        "impacts": impacts,
    }


def _impacts(consumption, prices, tariffs, forecast):
    """Translate degraded categories into plain-language consequences."""
    impacts = []
    if consumption["import"] != "ok" or consumption["export"] != "ok":
        impacts.append("settlement: missing meters — daily import/export unavailable")
    if consumption["home_history"] == "not_configured":
        impacts.append("home forecast: no balance meters — profile only")
    elif consumption["home_history"] == "fallback":
        impacts.append("home forecast: using single-counter fallback, not full balance")
    if prices["tge"] == "unavailable":
        impacts.append("strategy: waiting_for_prices (TGE Fixing I missing)")
    if prices["rce"] in ("missing", "stale"):
        impacts.append("export valuation: RCE unavailable/stale")
    if tariffs["sales"] == "missing" or tariffs["distribution"] == "missing":
        impacts.append("tariffs: invoice not calculable")
    if tariffs["gap"]:
        impacts.append(f"tariffs: gap {tariffs['gap']} — version missing")
    if tariffs["fees_valid_to"]:
        # The invoice month that already outlives every known fee window.
        from datetime import date
        today = date.today()
        if today.isoformat() > tariffs["fees_valid_to"]:
            impacts.append(
                f"tariffs: fees valid only to {tariffs['fees_valid_to']} — "
                "invoice months after that report a fees gap")
    if forecast["pv"] in ("unavailable", "stale"):
        impacts.append("strategy: PV forecast unavailable/stale")
    if forecast["weather"] in ("unavailable", "stale"):
        impacts.append("forecast: weather unavailable/stale — PV and heat-pump forecast degraded")
    if forecast["heat_pump"] == "not_configured":
        impacts.append("strategy: missing heat_pump sizing")
    return impacts


def _utc():
    from datetime import timezone
    return timezone.utc
