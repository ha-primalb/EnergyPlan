"""Unit tests for the economic charge-vs-export verdict (pure, no HA)."""
import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path

spec = importlib.util.spec_from_file_location('strategy', Path(__file__).resolve().parents[1] / 'custom_components' / 'energy_plan' / 'strategy.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

T = datetime(2026, 12, 31, tzinfo=UTC)


def prices(values):
    """values: iterable of per-hour prices starting at T."""
    return {T + timedelta(hours=i): p for i, p in enumerate(values)}


def test_no_prices_fails_closed():
    r = m.economic_decision({}, None, 50, capacity_kwh=15)
    assert r['verdict'] == 'hold' and r['grid_charge'] == 'hold'


def test_export_cheap_vs_battery():
    # Export worth more than peak-battery value -> sell the surplus.
    r = m.economic_decision(prices((0.5, 0.5, 0.9, 0.5)), 1.2, 40, capacity_kwh=15)
    assert r['surplus'] == 'export_surplus'
    assert r['verdict'] == 'export_surplus'
    assert r['spread_per_kwh'] is not None


def test_export_cheap_store_surplus():
    # Battery peak value beats a low export price -> store the PV.
    # surplus_value_per_kwh = export - battery_peak_value, negative means storing wins.
    r = m.economic_decision(prices((0.4, 0.4, 1.1, 0.4)), 0.3, 40, capacity_kwh=15)
    assert r['surplus'] == 'store_surplus'
    assert r['surplus_value_per_kwh'] < 0


def test_grid_charge_spread_positive():
    r = m.economic_decision(prices((0.4, 0.4, 1.2, 0.4)), None, 30, capacity_kwh=15)
    # effective/eff + degradation < peak -> charging is profitable
    assert r['grid_charge'] == 'charge'
    assert r['spread_per_kwh'] > 0


def test_grid_charge_holds_when_soc_full():
    r = m.economic_decision(prices((0.4, 0.4, 1.2, 0.4)), None, 99, capacity_kwh=15)
    assert r['grid_charge'] == 'hold'


def test_unknown_export_keeps_surplus_unknown_but_grid_still_evaluated():
    r = m.economic_decision(prices((0.4, 0.4, 1.2, 0.4)), None, 30, capacity_kwh=15)
    assert r['surplus'] == 'unknown_value'
    assert r['grid_charge'] == 'charge'


def test_invalid_capacity_fails_closed():
    r = m.economic_decision(prices((0.5, 0.5)), 0.5, 50, capacity_kwh=0)
    assert r['verdict'] == 'hold' and r['reason'] == 'invalid battery parameters'


def test_invalid_soc_fails_closed():
    r = m.economic_decision(prices((0.5, 0.5)), 0.5, 120, capacity_kwh=15)
    assert r['verdict'] == 'hold' and r['reason'] == 'invalid soc'


def test_cap_loweres_effective_price():
    p = prices((0.9, 0.9, 0.9, 0.9))
    uncapped = m.economic_decision(p, None, 30, capacity_kwh=15)
    capped = m.economic_decision(p, None, 30, capacity_kwh=15, cap_gross_per_kwh=0.6)
    assert capped['effective_price_gross'] <= uncapped['effective_price_gross']
    assert capped['effective_price_gross'] <= 0.6


def test_cap_none_ignored():
    p = prices((0.9, 0.9, 0.9, 0.9))
    base = m.economic_decision(p, None, 30, capacity_kwh=15)
    withcap = m.economic_decision(p, None, 30, capacity_kwh=15, cap_gross_per_kwh=None)
    assert base['effective_price_gross'] == withcap['effective_price_gross']


def test_candidate_statistic_ids():
    path = Path(__file__).resolve().parents[1] / 'custom_components' / 'energy_plan' / 'recorder_history.py'
    rh_spec = importlib.util.spec_from_file_location('rh', path)
    rh = importlib.util.module_from_spec(rh_spec)
    rh_spec.loader.exec_module(rh)
    assert rh._candidate_statistic_ids('sensor.x') == ['sensor.x', 'sensor.x.total', 'sensor.x.energy', 'sensor.x.sum']
