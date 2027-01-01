"""Task 25: offline backtest and shadow log (pure, no Home Assistant instance)."""
import importlib.util
import sys
import types
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# shadow.py imports the HA Store; stub the package (precedent: test_weather.py).
for name in ('homeassistant', 'homeassistant.helpers', 'homeassistant.helpers.storage'):
    sys.modules.setdefault(name, types.ModuleType(name))
if not hasattr(sys.modules['homeassistant.helpers.storage'], 'Store'):
    sys.modules['homeassistant.helpers.storage'].Store = object

def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module

backtest = _load('ep_backtest', 'custom_components/energy_plan/backtest.py')
shadow = _load('ep_shadow', 'custom_components/energy_plan/shadow.py')

run_backtest = backtest.run_backtest
forecast_mae, ShadowLog = shadow.forecast_mae, shadow.ShadowLog


def _prices(n=24, base=0.5):
    return {datetime(2027, 1, 4, h): base for h in range(n)}


def test_full_day_shifts_boost_from_peak_to_off_peak():
    prices = {datetime(2027, 1, 4, h): 0.5 for h in range(24)}
    prices[datetime(2027, 1, 4, 3)] = 0.43   # off-peak
    prices[datetime(2027, 1, 4, 18)] = 1.25  # peak
    home = {datetime(2027, 1, 4, 12): 2.0}
    pv = {datetime(2027, 1, 4, 12): 0.6}     # net surplus 0
    pv[datetime(2027, 1, 4, 11)] = 0.2       # net surplus +0.2
    pv[datetime(2027, 1, 4, 13)] = 0.4       # net surplus +0.4
    result = run_backtest(prices, home, pv)
    assert result['status'] == 'ok'
    day = result['days'][0]
    assert day['status'] == 'ok'
    assert day['off_peak_hour'] == 3 and day['peak_hour'] == 18
    assert day['shifted_kwh'] == 9.4  # 10 - 0.6 PV surplus
    # 1.25 - 0.43/0.9 - 0.15 = 0.62222/kWh; 9.4 * 0.62222 = 5.8488 -> 5.85
    assert day['savings_pln'] == 5.85
    assert result['total_savings_pln'] == 5.85


def test_partial_day_is_reported_not_fabricated():
    prices = {datetime(2027, 1, 4, h): 0.5 + h / 100 for h in range(23)}
    result = run_backtest(prices)
    assert result['days'][0]['status'] == 'partial'
    assert result['days'][0]['savings_pln'] is None


def test_flat_day_has_no_benefit():
    result = run_backtest(_prices(24))
    assert result['days'][0]['status'] == 'flat'
    assert result['days'][0]['savings_pln'] == 0.0


def test_invalid_capacity_fails_closed():
    result = run_backtest(_prices(24), capacity_kwh=0)
    assert result['status'] == 'invalid_input'
    assert result['days'] == []


def test_demo_fixture_is_deterministic():
    demo = (ROOT / 'examples' / 'strategy_backtest_demo.json').read_text(encoding='utf-8')
    import json
    data = json.loads(demo)
    prices = {datetime.fromisoformat(k): v for k, v in data['prices'].items()}
    home = {datetime.fromisoformat(k): v for k, v in data['home'].items()}
    pv = {datetime.fromisoformat(k): v for k, v in data['pv'].items()}
    result = run_backtest(prices, home, pv, **data['scenario'])
    assert result['status'] == 'ok'
    assert result['total_savings_pln'] == 5.85
    assert result['total_shifted_kwh'] == 9.4


class FakeStore:
    def __init__(self, data=None):
        self.data, self.saved = data, None

    async def async_load(self):
        return self.data

    async def async_save(self, payload):
        self.saved = payload


def test_forecast_mae_only_common_finite_hours():
    fc = {'2027-01-04T00:00:00': 1.0, '2027-01-04T01:00:00': 2.0,
          '2027-01-04T02:00:00': None, '2027-01-04T03:00:00': 5.0}
    meas = {'2027-01-04T00:00:00': 1.4, '2027-01-04T01:00:00': 1.6,
            '2027-01-04T02:00:00': 3.0}  # 02 not comparable (forecast None)
    result = forecast_mae(fc, meas)
    assert result['mae_kwh'] == 0.4  # |1-1.4| and |2-1.6|
    assert result['hours'] == 2
    assert result['coverage'] == '2/4'


def test_forecast_mae_missing_measurement_is_no_evaluation():
    assert forecast_mae({'2027-01-04T00:00:00': 1.0}, {}) is None
    assert forecast_mae({}, {'2027-01-04T00:00:00': 1.0}) is None
    assert forecast_mae({'2027-01-04T00:00:00': None}, {'2027-01-04T00:00:00': 1.0}) is None


import asyncio


def test_shadow_log_records_once_per_hour_and_rotates():
    store = FakeStore({'rows': {}})

    async def drive():
        log = ShadowLog(hass=None, entry=None, store=store)
        await log.async_load()
        base = datetime(2027, 1, 4, 3, 0)
        assert log.record(base, {'soc': 50}) is True
        assert log.record(base + timedelta(minutes=15), {'soc': 51}) is False  # same hour
        assert len(log.rows) == 1
        # An old hour is rotated out on insert.
        assert log.record(base - timedelta(days=32), {'soc': 1}) is True
        assert base - timedelta(days=32) not in log.rows
        assert len(log.rows) == 1
        await log.async_flush()
        assert store.saved == {'rows': log.rows}
        return log.tail(48), base

    tail, base = asyncio.run(drive())
    assert tail[0]['x'] == base.isoformat()
