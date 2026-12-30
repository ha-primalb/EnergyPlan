"""Pure, fail-closed hourly strategy planner. No device commands."""
from __future__ import annotations

from math import isfinite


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
         dhw_day=1, dhw_night=1, heat_day=2, heat_night=2):
    """Advisory hourly schedule. No unsafe discharge or export recommendations on missing inputs."""
    result = {'status': 'missing_data', 'automation_allowed': False,
              'battery': 'hold', 'pv': 'hold', 'heat': 'hold', 'dhw': 'hold',
              'target_soc': None, 'hours': {}, 'missing': []}
    for name, value in [('soc', soc), ('capacity_kwh', capacity_kwh)]:
        if value is None:
            result['missing'].append(name)
    if not prices:
        result['missing'].append('purchase_prices')
    if not pv_forecast:
        result['missing'].append('pv_forecast')
    if not home_forecast:
        result['missing'].append('home_forecast')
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
        dhw = set(select_boost_hours({t: prices[t] for t in common}, day_count=dhw_day, night_count=dhw_night))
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


def decide(purchase, export, battery_cost, efficiency, soc=None, pv_surplus=None, demand=None):
    """Legacy compatibility for existing StrategySensor; always advisory-only."""
    base = {'status': 'missing_prices' if purchase is None or export is None else 'missing_operational_inputs',
            'pv': 'hold', 'battery': 'hold', 'heat': 'hold', 'dhw': 'hold'}
    if purchase is None or export is None or soc is None or pv_surplus is None or demand is None:
        return base
    if not 0 <= soc <= 100 or not 0 < efficiency <= 1 or battery_cost < 0:
        return {**base, 'status': 'invalid_inputs'}
    return {**base, 'status': 'advisory', 'pv': 'charge_battery' if pv_surplus > 0 and soc < 95 else 'export_surplus' if pv_surplus > 0 else 'hold'}
