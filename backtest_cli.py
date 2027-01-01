"""Task 25: offline backtest of the EnergyPlan strategy (shadow log vs measurement).

Runs WITHOUT a Home Assistant instance: it loads the pure functions from
``shadow.py`` / ``strategy.py`` (HA modules stubbed, same pattern as the
tests), reads the shadow log written by the integration
(``sensor.energyplan_strategy_schedule``) plus a measurement file, and
reports the MAE of the advisory forecast per day and per source. With
``--what-if`` it shows how the boost windows would have changed under an
alternative price forecast. Nothing here affects the installation.

Usage:
    python backtest_cli.py --shadow shadow.json --measured measured.json
                           [--what-if whatif.json] [--days N]

File formats (plain JSON, hours keyed by ISO-8601, kWh, PLN/kWh):
    shadow.json   (as written by ShadowLog.async_flush):
        {"rows": {"2026-12-31T10:00:00+01:00": {"pv_forecast_kwh": 2.1,
                                                "home_forecast_kwh": 1.3,
                                                "prices_used": {"hour": 0.58,
                                                                "coverage": "48/48"},
                                                "verdict": "hold", ...},
                  ...}}
    measured.json:
        {"pv":   {"2026-12-31T10:00:00": 2.4, ...},
         "home": {"2026-12-31T10:00:00": 1.1, ...}}
    whatif.json (optional):
        {"prices": {"2026-12-31T10:00:00": 0.60, ...}}

Missing measurement is reported as a gap (no_measurement), never as a
zero error.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import types
from datetime import datetime
from math import isfinite
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EP = ROOT / 'custom_components' / 'energy_plan'


def _stub_homeassistant():
    """Minimal HA stubs so shadow.py (Store) imports outside HA."""
    if 'homeassistant' in sys.modules:
        return
    storage = types.ModuleType('homeassistant.helpers.storage')

    class Store:
        def __init__(self, *args, **kwargs):
            self.data = None

    storage.Store = Store
    for name in ('homeassistant', 'homeassistant.helpers',
                 'homeassistant.helpers.storage'):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules['homeassistant.helpers.storage'] = storage


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _num(value):
    if isinstance(value, (int, float)) and isfinite(float(value)):
        return float(value)
    return None


def _hour_date(key):
    try:
        return datetime.fromisoformat(key).date()
    except (TypeError, ValueError):
        return None


def load_shadow(path):
    """ShadowLog JSON -> rows dict (ISO key -> record)."""
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    rows = data.get('rows') if isinstance(data, dict) else data
    if not isinstance(rows, dict):
        raise ValueError(f'{path}: expected {{"rows": {{...}}}}')
    return rows


def load_measured(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError(f'{path}: expected {{"pv": {{...}}, "home": {{...}}}}')
    return {kind: {k: _num(v) for k, v in series.items() if v is not None}
            for kind, series in data.items() if isinstance(series, dict)}


def days_in_rows(rows):
    dates = {d for d in (_hour_date(k) for k in rows) if d is not None}
    return sorted(dates, reverse=True)


def _day_series(rows, day, field):
    return {k: row.get(field) for k, row in rows.items()
            if isinstance(row, dict) and _hour_date(k) == day}


def _day_prices(rows, day):
    """The published prices the strategy actually used, per hour."""
    prices = {}
    for key, row in rows.items():
        if not isinstance(row, dict) or _hour_date(key) != day:
            continue
        used = row.get('prices_used') or {}
        price = _num(used.get('hour'))
        if price is not None:
            prices[key] = price
    return prices


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Offline backtest of the EnergyPlan strategy (task 25).')
    parser.add_argument('--shadow', required=True, help='ShadowLog JSON file')
    parser.add_argument('--measured', required=True,
                        help='measurement JSON ({"pv": {...}, "home": {...}})')
    parser.add_argument('--what-if', dest='what_if',
                        help='alternative prices JSON ({"prices": {...}})')
    parser.add_argument('--days', type=int, default=7,
                        help='how many days to report (newest first, default 7)')
    args = parser.parse_args(argv)

    shadow_path = Path(args.shadow)
    if not shadow_path.is_file():
        parser.error(f'shadow log not found: {shadow_path}')
    measured_path = Path(args.measured)
    if not measured_path.is_file():
        parser.error(f'measurement file not found: {measured_path}')

    whatif = None
    if args.what_if:
        whatif_path = Path(args.what_if)
        if not whatif_path.is_file():
            parser.error(f'what-if file not found: {whatif_path}')
        whatif = json.loads(whatif_path.read_text(encoding='utf-8'))
        if not isinstance(whatif, dict):
            parser.error('what-if file must be a JSON object')

    _stub_homeassistant()
    shadow = _load_module('backtest_shadow', EP / 'shadow.py')
    strategy = _load_module('backtest_strategy', EP / 'strategy.py')

    rows = load_shadow(shadow_path)
    measured = load_measured(measured_path)

    all_days = days_in_rows(rows)
    if not all_days:
        print('Shadow log is empty — nothing to backtest.')
        return 1
    limit = args.days if args.days > 0 else len(all_days)
    days = all_days[:max(1, limit)]

    print(f'Shadow log : {shadow_path} ({len(rows)} records, {len(all_days)} days)')
    print(f'Measured   : {measured_path} '
          f'(pv={sum(1 for v in measured.get("pv", {}).values() if v is not None)}h, '
          f'home={sum(1 for v in measured.get("home", {}).values() if v is not None)}h)')
    if whatif is not None:
        print(f'What-if    : prices={len(whatif.get("prices") or {})}h')
    print()

    results = []
    for day in days:
        pv_meas = {k: v for k, v in measured.get('pv', {}).items() if _hour_date(k) == day}
        home_meas = {k: v for k, v in measured.get('home', {}).items() if _hour_date(k) == day}
        result = shadow.evaluate_day(rows, pv_meas, home_meas, day=day)
        results.append(result)
        pv_mae = result['pv']['mae_kwh']
        home_mae = result['home']['mae_kwh']
        print(f'{day}  [{result["status"]}]')
        print(f'  pv   : MAE={pv_mae if pv_mae is not None else "-"} kWh/h  '
              f'coverage={result["pv"]["coverage"]}')
        print(f'  home : MAE={home_mae if home_mae is not None else "-"} kWh/h  '
              f'coverage={result["home"]["coverage"]}')
        if result.get('reason'):
            print(f'  note : {result["reason"]}')
        if whatif is not None:
            prices = _day_prices(rows, day)
            alt = dict(prices)
            for key, value in (whatif.get('prices') or {}).items():
                price = _num(value)
                if price is not None:
                    alt[key] = price
            if prices:
                actual = strategy.select_boost_hours(
                    prices, day_count=1, night_count=1)
                alt_sel = strategy.select_boost_hours(
                    alt, day_count=1, night_count=1) if alt else actual
                changed = sorted(set(alt_sel) ^ set(actual))
                mark = f'  changed={changed}' if changed else '  (windows unchanged)'
                print(f'  what-if: actual={actual}  alt={alt_sel}{mark}')
    print()

    evaluated = [r for r in results if r['status'] in ('ok', 'partial')]
    gaps = [r for r in results if r['status'] == 'no_measurement']
    for source in ('pv', 'home'):
        maes = [r[source]['mae_kwh'] for r in evaluated
                if r[source]['mae_kwh'] is not None]
        if maes:
            print(f'Summary {source:5}: avg MAE = {sum(maes) / len(maes):.4f} kWh/h '
                  f'over {len(maes)} evaluated days')
        else:
            print(f'Summary {source:5}: no evaluated days (missing measurement)')
    if gaps:
        print(f'Gaps    : {len(gaps)} day(s) had forecast but no measurement: '
              f'{", ".join(r["date"] for r in gaps)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
