"""Task 25: offline backtest of the advisory strategy (pure, no HA).

Replays the strategy's core economic decision on historical hourly data and
reports how much it would have saved, deterministically. The model mirrors
``strategy.economic_decision``: on each complete day the boost load is
shifted from the day's peak hour to its off-peak hour through the battery,
paying round-trip efficiency and degradation. Missing/partial days are
reported, never fabricated.
"""
from __future__ import annotations

from math import isfinite


def _group_by_date(prices):
    days = {}
    for t, p in prices.items():
        try:
            p = float(p)
        except (TypeError, ValueError):
            continue
        if not isfinite(p):
            continue
        if t is None or not hasattr(t, 'date'):
            continue
        days.setdefault(t.date(), {})[t] = p
    return {d: dict(sorted(h.items())) for d, h in sorted(days.items())}


def run_backtest(prices, home=None, pv=None, *, capacity_kwh=15.0,
                 efficiency=0.9, degradation=0.15, daily_boost_kwh=10.0,
                 reserve_kwh=0.0):
    """Replay the advisory strategy on historical hourly data.

    ``prices`` maps aware hourly datetime -> gross PLN/kWh (the purchase
    price the strategy would see). ``home`` and ``pv`` map aware hourly
    datetime -> kWh (net household load and PV yield); when both are given,
    the day's net PV surplus reduces the shiftable boost load.

    Deterministic and fail-closed: a day with fewer than 24 published
    prices is reported as ``partial`` (no savings), a flat day as ``flat``,
    and a day where the round-trip does not beat the price spread as
    ``no_benefit``.
    """
    home = home or {}
    pv = pv or {}
    days = _group_by_date(prices)
    results = []
    total_savings = 0.0
    total_shifted = 0.0
    try:
        capacity = float(capacity_kwh)
        eff = float(efficiency)
        degradation = float(degradation)
        boost = float(daily_boost_kwh)
        reserve = float(reserve_kwh)
        if not (capacity > 0 and 0 < eff <= 1 and degradation >= 0 and boost >= 0):
            raise ValueError('invalid battery parameters')
        usable = max(0.0, capacity - reserve)
    except (TypeError, ValueError) as exc:
        return {'status': 'invalid_input', 'reason': str(exc), 'days': [],
                'total_shifted_kwh': 0.0, 'total_savings_pln': 0.0}

    for day, hours in days.items():
        base = {'date': day.isoformat()}
        if len(hours) < 24:
            results.append({**base, 'status': 'partial', 'hours': len(hours),
                            'savings_pln': None})
            continue
        off_t = min(hours.items(), key=lambda kv: (kv[1], kv[0]))
        peak_t = max(hours.items(), key=lambda kv: (kv[1], kv[0]))
        off, peak = off_t[1], peak_t[1]
        base.update(off_peak_hour=off_t[0].hour, peak_hour=peak_t[0].hour,
                    off_peak_price=round(off, 4), peak_price=round(peak, 4))
        if peak <= off:
            results.append({**base, 'status': 'flat', 'shifted_kwh': 0.0,
                            'savings_pln': 0.0})
            continue
        covered = 0.0
        if home and pv:
            for t in hours:
                try:
                    covered += max(0.0, float(pv.get(t, 0)) - float(home.get(t, 0)))
                except (TypeError, ValueError):
                    continue
        x = min(max(0.0, boost - covered), usable)
        if x <= 0:
            results.append({**base, 'status': 'no_capacity', 'shifted_kwh': 0.0,
                            'savings_pln': 0.0})
            continue
        savings_per_kwh = peak - off / eff - degradation
        base['shifted_kwh'] = round(x, 3)
        base['savings_per_kwh'] = round(savings_per_kwh, 4)
        if savings_per_kwh <= 0:
            results.append({**base, 'status': 'no_benefit', 'savings_pln': 0.0})
            continue
        savings = x * savings_per_kwh
        total_savings += savings
        total_shifted += x
        results.append({**base, 'status': 'ok', 'savings_pln': round(savings, 2)})

    return {'status': 'ok' if results else 'no_data',
            'days': results,
            'total_shifted_kwh': round(total_shifted, 3),
            'total_savings_pln': round(total_savings, 2)}
