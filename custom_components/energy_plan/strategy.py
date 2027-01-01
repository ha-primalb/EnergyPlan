"""Pure, fail-closed hourly strategy planner. No device commands."""
from __future__ import annotations

from math import isfinite

# --- Task 24: the single table of strategy inputs ----------------------------
# REQUIRED: the plan cannot be built without these (fail-closed; see
# docs/STRATEGY.md). Each label is exactly what `plan()` reports in
# `planner_missing` (and `planner_status` stays `missing_data`).
# OPTIONAL: their absence degrades the plan (documented per input) but never
# blocks it — the plan is still advisory, never a device command.
REQUIRED_INPUTS = {
    'soc': 'battery SOC in % (strategy_soc_entity)',
    'capacity_kwh': 'battery capacity in kWh (strategy_battery_capacity_kwh)',
    'purchase_prices': '48 h gross PLN/kWh (TGE Fixing I + sales + distribution tariff + VAT)',
    'pv_forecast': 'hourly PV yield forecast in kWh (tasks 22/23)',
    'home_forecast': 'hourly home consumption forecast in kWh (task 21)',
}
OPTIONAL_INPUTS = {
    'export_prices': 'PSE RCE tomorrow (>=24 intervals) — advisory export value; missing -> `unknown_value`',
    'weather': 'shared weather (task 22) — without it heat boost falls back to `cheapest_hours (no weather)`',
    'heat_pump': 'heat-pump sizing (loss W/K + efficiency) — without it no temperature-driven demand',
    'dynamic_cap': 'monthly MAX cap (dynamic_max_weighted_cap_net_per_kwh) — without it the effective price is the plain weighted average',
}


def planner_missing(soc, capacity_kwh, prices, pv_forecast, home_forecast):
    """Single source of truth for the fail-closed missing-input list (task 24).

    Generated from ``REQUIRED_INPUTS`` so the documented input table and the
    runtime report can never drift apart.
    """
    present = {
        'soc': soc is not None,
        'capacity_kwh': capacity_kwh is not None,
        'purchase_prices': bool(prices),
        'pv_forecast': bool(pv_forecast),
        'home_forecast': bool(home_forecast),
    }
    return [label for label in REQUIRED_INPUTS if not present[label]]


def select_boost_hours(prices, day_hours=range(6, 22), day_count=1, night_count=1):
    """prices: mapping of aware datetime -> gross PLN/kWh; returns selected timestamps."""
    day_set = set(day_hours)
    valid = [(t, float(p)) for t, p in prices.items() if p is not None and isfinite(float(p))]
    result = set()
    for is_day, count in ((True, day_count), (False, night_count)):
        if not isinstance(count, int) or count < 0 or count > 24:
            raise ValueError('Boost hour count must be 0..24')
        group = [(t, p) for t, p in valid if (t.hour in day_set) == is_day]
        result.update(t for t, _ in sorted(group, key=lambda item: (item[1], item[0]))[:count])
    return sorted(result)


def heat_boost_hours(prices, demand, day_hours=range(6, 22), day_count=1, night_count=1):
    """Boost hours for heat-pump loads, weather-aware (task 22/24).

    ``prices`` maps aware datetime -> gross PLN/kWh; ``demand`` maps aware
    datetime -> advisory heat-pump energy need in kWh (``None`` = no data).
    Returns ``(selected, model)``:
    - with usable demand: only hours with positive demand are boost
      candidates (a no-demand hour gets no boost), still the cheapest such
      hours within the configured day/night counts, model
      ``"temperature_demand"``;
    - without demand (no weather data, or heat pump not configured):
      the plain cheapest-hours behaviour, model
      ``"cheapest_hours (no weather)"``.
    """
    if not demand:
        selected = select_boost_hours(prices, day_hours=day_hours,
                                      day_count=day_count, night_count=night_count)
        return selected, "cheapest_hours (no weather)"
    demand_set = {t for t, value in demand.items()
                  if value is not None and isfinite(float(value)) and float(value) > 0}
    if not demand_set:
        return [], "temperature_demand"
    day_set = set(day_hours)
    result = set()
    for is_day, count in ((True, day_count), (False, night_count)):
        if not isinstance(count, int) or count < 0 or count > 24:
            raise ValueError('Boost hour count must be 0..24')
        group = [(t, float(prices[t])) for t in demand_set
                 if t in prices and isfinite(float(prices[t]))
                 and (t.hour in day_set) == is_day]
        result.update(t for t, _ in sorted(group, key=lambda item: (item[1], item[0]))[:count])
    return sorted(result), "temperature_demand"


def weekly_profile(previous_week, target_hours):
    """Map hourly measured home consumption to same weekday/hour one week later.

    Input keys must be timezone-aware hourly datetimes, values kWh.
    Missing history stays missing; no synthetic zeros.
    """
    from datetime import timedelta
    return {t: float(previous_week[t - timedelta(days=7)])
            for t in target_hours if t - timedelta(days=7) in previous_week
            and previous_week[t - timedelta(days=7)] is not None
            and isfinite(float(previous_week[t - timedelta(days=7)]))
            and float(previous_week[t - timedelta(days=7)]) >= 0}


def plan(prices, export_prices, pv_forecast, home_forecast, soc, capacity_kwh,
         efficiency=0.9, degradation=0.15, reserve_soc=20,
         dhw_day=1, dhw_night=1, heat_day=2, heat_night=2,
         dhw_hours=None, heat_hours=None):
    """Advisory hourly schedule. No unsafe discharge or export recommendations on missing inputs."""
    result = {'status': 'missing_data', 'automation_allowed': False,
              'battery': 'hold', 'pv': 'hold', 'heat': 'hold', 'dhw': 'hold',
              'target_soc': None, 'hours': {}, 'missing': []}
    result['missing'] = planner_missing(soc, capacity_kwh, prices,
                                        pv_forecast, home_forecast)
    if result['missing']:
        return result
    try:
        soc, capacity_kwh = float(soc), float(capacity_kwh)
        if not (0 <= soc <= 100 and capacity_kwh > 0 and 0 < efficiency <= 1 and degradation >= 0 and 0 <= reserve_soc < 100):
            raise ValueError('invalid battery limits')
        common = sorted(set(prices) & set(pv_forecast) & set(home_forecast))
        if not common:
            result['missing'].append('aligned_hourly_data')
            return result
        surplus = {t: max(0.0, float(pv_forecast[t]) - float(home_forecast[t])) for t in common}
        if any(not isfinite(float(prices[t])) or not isfinite(surplus[t]) for t in common):
            raise ValueError('nonfinite values')
        expected_surplus = sum(surplus.values())
        room_soc = min(100, 100 * expected_surplus * efficiency / capacity_kwh)
        target = max(float(reserve_soc), min(100.0, 100 - room_soc))
        if dhw_hours is not None:
            dhw = set(dhw_hours)
        else:
            dhw = set(select_boost_hours({t: prices[t] for t in common}, day_count=dhw_day, night_count=dhw_night))
        if heat_hours is not None:
            heat = set(heat_hours)
        else:
            heat = set(select_boost_hours({t: prices[t] for t in common}, day_count=heat_day, night_count=heat_night))
        # Compare delivered grid energy after round-trip losses and degradation.
        future_peak = max(float(prices[t]) for t in common)
        for t in common:
            price = float(prices[t])
            export = export_prices.get(t)
            grid_charge_profitable = price / efficiency + degradation < future_peak and soc < target
            battery = ('charge_pv' if surplus[t] > 0 and soc < 95 else
                       'charge_grid' if grid_charge_profitable else
                       'use_battery' if price > future_peak * efficiency and soc > reserve_soc else 'use_grid')
            pv = ('store' if surplus[t] > 0 and soc < 95 else
                  'export' if surplus[t] > 0 and export is not None else 'hold')
            result['hours'][t.isoformat()] = {'battery': battery, 'pv': pv,
                'dhw': 'boost' if t in dhw else 'hold',
                'heat': 'boost' if t in heat else 'hold',
                'purchase_pln_kwh': price, 'export_pln_kwh': export,
                'forecast_surplus_kwh': round(surplus[t], 3)}
        result.update(status='advisory', target_soc=round(target, 1))
        return result
    except (ValueError, TypeError, OverflowError) as exc:
        result['missing'].append(f'invalid_input:{exc}')
        return result


def effective_capped_price(prices, cap_gross_per_kwh):
    """Hourly purchase price when a monthly MAX-type cap is in force.

    The cap limits the whole month's sales cost, so the advisory per-hour
    price is the consumption-weighted average of min(price, cap); it is
    never above the uncapped prices.
    """
    if not prices or cap_gross_per_kwh is None:
        return None
    try:
        cap = float(cap_gross_per_kwh)
    except (TypeError, ValueError):
        return None
    if cap <= 0:
        return None
    weighted = sum(min(float(p), cap) * float(p) for p in prices.values())
    total = sum(float(p) for p in prices.values())
    return round(weighted / total, 6) if total else None


def economic_decision(tomorrow_prices, export_price_gross, soc_percent, *,
                      capacity_kwh, efficiency=0.9, degradation=0.15,
                      cap_gross_per_kwh=None):
    """Advisory verdict for tomorrow: charge from grid vs sell the PV surplus.

    Prices are gross PLN/kWh (effective purchase price already cap-aware).
    The export value is advisory (RCE forecast, deposit rules not modelled).
    Fails closed to 'hold' on missing or invalid inputs.
    """
    base = {'verdict': 'hold', 'grid_charge': 'hold', 'surplus': 'hold',
            'reason': '', 'purchase_weighted_gross': None,
            'effective_price_gross': None, 'export_price_gross': None,
            'off_peak_price_gross': None, 'peak_price_gross': None,
            'charge_cost_gross': None, 'discharge_value_gross': None,
            'spread_per_kwh': None, 'surplus_value_per_kwh': None}
    try:
        if not tomorrow_prices:
            base['reason'] = 'no published prices for tomorrow'
            return base
        common = sorted(t for t, p in tomorrow_prices.items() if p is not None and isfinite(float(p)))
        if not common:
            base['reason'] = 'no usable prices for tomorrow'
            return base
        values = [float(tomorrow_prices[t]) for t in common]
        weighted = sum(values) / len(values)
        effective = float(effective_capped_price(tomorrow_prices, cap_gross_per_kwh) or weighted)
        soc = 0.0 if soc_percent is None else float(soc_percent)
        if not isfinite(soc) or not 0 <= soc <= 100:
            base['reason'] = 'invalid soc'
            return base
        capacity = float(capacity_kwh)
        eff = float(efficiency)
        degradation = float(degradation)
        if capacity <= 0 or not 0 < eff <= 1 or degradation < 0:
            base['reason'] = 'invalid battery parameters'
            return base
        # Cheapest and priciest published hours of tomorrow are the natural
        # charge window (off-peak) and discharge window (peak).
        by_price = sorted(common, key=lambda t: (float(tomorrow_prices[t]), t))
        off, peak = by_price[0], by_price[-1]
        off_price, peak_price = float(tomorrow_prices[off]), float(tomorrow_prices[peak])
        # One kWh discharged costs its round-trip price plus degradation.
        charge_cost = effective / eff + degradation
        discharge_value = peak_price
        surplus_value = peak_price * eff - degradation
        export_price = float(export_price_gross) if export_price_gross is not None else None
        if export_price is not None and (not isfinite(export_price) or export_price < 0):
            export_price = None
        spread = discharge_value - charge_cost
        if export_price is None:
            surplus = 'unknown_value'
            surplus_value_per_kwh = None
        else:
            surplus_value_per_kwh = export_price - surplus_value
            surplus = 'export_surplus' if surplus_value_per_kwh > 0 else 'store_surplus'
        grid = 'charge' if spread > 0 and soc < 95 else 'hold'
        if export_price is None:
            verdict = grid
            reason = (f"charge cost {charge_cost:.3f} vs peak {discharge_value:.3f}; "
                      "export value unknown - no surplus recommendation")
        else:
            verdict = surplus
            reason = (f"export {export_price:.3f}/kWh vs battery peak value {surplus_value:.3f}/kWh; "
                      f"grid charge spread {spread:+.3f}/kWh")
        return {**base, 'verdict': verdict, 'grid_charge': grid, 'surplus': surplus,
                'reason': reason, 'purchase_weighted_gross': round(weighted, 4),
                'effective_price_gross': round(effective, 4),
                'export_price_gross': (round(export_price, 4) if export_price is not None else None),
                'off_peak_price_gross': round(off_price, 4), 'peak_price_gross': round(peak_price, 4),
                'charge_cost_gross': round(charge_cost, 4), 'discharge_value_gross': round(discharge_value, 4),
                'spread_per_kwh': round(spread, 4),
                'surplus_value_per_kwh': (round(surplus_value_per_kwh, 4) if surplus_value_per_kwh is not None else None)}
    except (TypeError, ValueError, OverflowError):
        base['reason'] = 'invalid inputs'
        return base
