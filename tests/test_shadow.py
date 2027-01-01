"""Task 25: shadow log, forecast_mae/evaluate_day, and the offline backtest CLI.

All pure functions are tested without a Home Assistant instance (the HA
``Store`` import is stubbed, same pattern as test_weather.py).
"""
import importlib.util
import json
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TZ = timezone(timedelta(hours=1))


def _stub_homeassistant():
    storage = types.ModuleType('homeassistant.helpers.storage')

    class Store:
        def __init__(self, *args, **kwargs):
            self.data = None

        async def async_load(self):
            return self.data

        async def async_save(self, data):
            self.data = data

    storage.Store = Store
    for name in ('homeassistant', 'homeassistant.helpers',
                 'homeassistant.helpers.storage'):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules['homeassistant.helpers.storage'] = storage


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_stub_homeassistant()
SHADOW = _load('ep_shadow_test', ROOT / 'custom_components' / 'energy_plan' / 'shadow.py')


class FakeStore:
    def __init__(self):
        self.data = None

    async def async_load(self):
        return self.data

    async def async_save(self, data):
        self.data = data


def _h(day, hour):
    return f'{day}T{hour:02d}:00:00+01:00'


# --- ShadowLog -----------------------------------------------------------

def test_record_is_idempotent_per_hour():
    log = SHADOW.ShadowLog(None, None, store=types.SimpleNamespace())
    assert log.record(datetime(2027, 1, 5, 10, 23, tzinfo=TZ), {'x': 1}) is True
    assert log.record(datetime(2027, 1, 5, 10, 59, tzinfo=TZ), {'x': 2}) is False
    assert log.rows[_h('2027-01-05', 10)] == {'x': 1}


def test_retention_drops_old_records():
    store = types.SimpleNamespace()
    log = SHADOW.ShadowLog(None, None, store=store)
    now = datetime(2027, 1, 10, 12, tzinfo=TZ)
    # One record older than RETENTION_DAYS relative to the newest record.
    log.record(now - timedelta(days=SHADOW.RETENTION_DAYS + 2), {'x': 1})
    log.record(now, {'x': 2})
    assert len(log.rows) == 1
    assert now.replace(minute=0, second=0, microsecond=0).isoformat() in log.rows


def test_flush_roundtrip():
    import asyncio

    async def scenario():
        store = FakeStore()
        log = SHADOW.ShadowLog(None, None, store=store)
        await log.async_load()
        log.record(datetime(2027, 1, 10, 12, tzinfo=TZ), {'pv_forecast_kwh': 1.5})
        await log.async_flush()
        return store.data

    data = asyncio.run(scenario())
    assert data['rows'][_h('2027-01-10', 12)] == {'pv_forecast_kwh': 1.5}


def test_tail_is_sorted_and_trimmed():
    log = SHADOW.ShadowLog(None, None, store=types.SimpleNamespace())
    for hour in range(24):
        log.record(datetime(2027, 1, 5, hour, tzinfo=TZ), {'hour': hour})
    tail = log.tail(2)
    assert [item['x'] for item in tail] == [_h('2027-01-05', 22), _h('2027-01-05', 23)]


# --- forecast_mae / evaluate_day ------------------------------------------

def test_forecast_mae_none_without_measurement():
    forecast = {_h('2027-01-05', h): 1.0 for h in range(24)}
    assert SHADOW.forecast_mae(forecast, {}) is None
    assert SHADOW.forecast_mae({}, forecast) is None


def test_forecast_mae_compares_only_common_hours():
    forecast = {_h('2027-01-05', 10): 1.0, _h('2027-01-05', 11): 2.0}
    measured = {_h('2027-01-05', 10): 1.5, _h('2027-01-05', 12): 9.0}
    result = SHADOW.forecast_mae(forecast, measured)
    assert result == {'mae_kwh': 0.5, 'hours': 1, 'coverage': '1/2'}


def test_forecast_mae_none_when_forecast_all_missing():
    forecast = {_h('2027-01-05', 10): None}
    measured = {_h('2027-01-05', 10): 1.0}
    assert SHADOW.forecast_mae(forecast, measured) is None


def _rows(day, hours):
    rows = {}
    for h in hours:
        rows[_h(day, h)] = {
            'pv_forecast_kwh': 1.0,
            'home_forecast_kwh': 2.0,
            'prices_used': {'hour': 0.5, 'coverage': '48/48'},
            'verdict': 'hold',
        }
    return rows


def test_evaluate_day_ok_when_both_measured():
    day = datetime(2027, 1, 5).date()
    rows = _rows('2027-01-05', [10, 11])
    pv = {_h('2027-01-05', 10): 0.5, _h('2027-01-05', 11): 1.5}
    home = {_h('2027-01-05', 10): 3.0, _h('2027-01-05', 11): 2.0}
    result = SHADOW.evaluate_day(rows, pv, home, day=day)
    assert result['status'] == 'ok'
    assert result['date'] == '2027-01-05'
    assert result['pv']['mae_kwh'] == 0.5
    assert result['home']['mae_kwh'] == 0.5


def test_evaluate_day_no_measurement_is_not_zero():
    day = datetime(2027, 1, 5).date()
    result = SHADOW.evaluate_day(_rows('2027-01-05', [10, 11]), {}, {}, day=day)
    assert result['status'] == 'no_measurement'
    assert result['pv']['mae_kwh'] is None
    assert result['home']['mae_kwh'] is None


def test_evaluate_day_no_forecast_is_no_evaluation():
    day = datetime(2027, 1, 5).date()
    result = SHADOW.evaluate_day({}, {}, {}, day=day)
    assert result['status'] == 'no_evaluation'


def test_evaluate_day_partial_when_only_home_measured():
    day = datetime(2027, 1, 5).date()
    rows = _rows('2027-01-05', [10])
    home = {_h('2027-01-05', 10): 2.5}
    result = SHADOW.evaluate_day(rows, {}, home, day=day)
    assert result['status'] == 'partial'
    assert result['home']['mae_kwh'] == 0.5
    assert result['pv']['mae_kwh'] is None
    assert result['pv']['coverage'] == '0/1'


def test_evaluate_day_defaults_to_newest_day():
    rows = {}
    for h in range(3):
        rows[_h('2027-01-05', h)] = {'pv_forecast_kwh': 1.0, 'home_forecast_kwh': 1.0}
        rows[_h('2027-01-06', h)] = {'pv_forecast_kwh': 2.0, 'home_forecast_kwh': 2.0}
    result = SHADOW.evaluate_day(rows, {}, {}, day=None)
    assert result['date'] == '2027-01-06'


def test_evaluate_day_accepts_datetime_keys():
    day = datetime(2027, 1, 5).date()
    rows = _rows('2027-01-05', [10])
    pv = {datetime(2027, 1, 5, 10, tzinfo=TZ): 0.0}
    result = SHADOW.evaluate_day(rows, pv, {}, day=day)
    assert result['pv']['mae_kwh'] == 1.0


# --- backtest_cli ---------------------------------------------------------

def test_backtest_cli_end_to_end(tmp_path, capsys):
    shadow_file = tmp_path / 'shadow.json'
    measured_file = tmp_path / 'measured.json'
    shadow_file.write_text(json.dumps({'rows': _rows('2027-01-05', [10, 11])}), encoding='utf-8')
    measured_file.write_text(json.dumps({
        'pv': {_h('2027-01-05', 10): 0.5, _h('2027-01-05', 11): 1.5},
        'home': {_h('2027-01-05', 10): 3.0, _h('2027-01-05', 11): 2.0},
    }), encoding='utf-8')
    cli = _load('ep_backtest_cli_test', ROOT / 'backtest_cli.py')
    exit_code = cli.main(['--shadow', str(shadow_file), '--measured', str(measured_file)])
    assert exit_code == 0
    out = capsys.readouterr().out
    assert '2027-01-05  [ok]' in out
    assert 'MAE=0.5' in out
    assert 'avg MAE' in out


def test_backtest_cli_reports_gap_not_zero(tmp_path, capsys):
    shadow_file = tmp_path / 'shadow.json'
    measured_file = tmp_path / 'measured.json'
    shadow_file.write_text(json.dumps({'rows': _rows('2027-01-05', [10])}), encoding='utf-8')
    measured_file.write_text(json.dumps({'pv': {}, 'home': {}}), encoding='utf-8')
    cli = _load('ep_backtest_cli_test2', ROOT / 'backtest_cli.py')
    exit_code = cli.main(['--shadow', str(shadow_file), '--measured', str(measured_file)])
    assert exit_code == 0
    out = capsys.readouterr().out
    assert '[no_measurement]' in out
    assert 'MAE=-' in out
