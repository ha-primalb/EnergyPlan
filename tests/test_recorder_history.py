import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path

spec = importlib.util.spec_from_file_location('recorder_history', Path(__file__).resolve().parents[1] / 'custom_components' / 'energy_plan' / 'recorder_history.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

def test_units_and_missing():
    t = datetime(2026, 12, 23, 12, tzinfo=UTC)
    data = m.normalize_hourly_statistics([{'start':t.timestamp(),'change':1200}, {'start':(t+timedelta(hours=1)).timestamp(),'change':None}],unit='Wh')
    assert list(data.values()) == [1.2]

def test_weekday_shift():
    t = datetime(2026, 12, 30, 12, tzinfo=UTC)
    assert m.shift_weekly_profile({t-timedelta(days=7):2.4},[t]) == {t:2.4}

def test_reject_negative():
    assert m.normalize_hourly_statistics([{'start':0,'change':-2}]) == {}


def test_statistic_tail_kwargs_new_signature():
    # Recent HA: optional units / statistic_types tail.
    def modern(hass, start, end, statistic_ids, period, units=None, statistic_types=None):
        return (units, statistic_types)
    assert m._statistic_tail_kwargs(modern) == {'units': None, 'statistic_types': None}


def test_statistic_tail_kwargs_required_units_types():
    # At least one HA build declares required positional units and types;
    # omitting them is exactly the TypeError seen in the field.
    def legacy(hass, start, end, statistic_ids, period, units, types):
        return (units, types)
    assert m._statistic_tail_kwargs(legacy) == {'units': None, 'types': None}


def test_statistic_tail_kwargs_none_tail():
    # Very old HA: no tail at all; nothing extra to pass.
    def old(hass, start, end, statistic_ids, period):
        return period
    assert m._statistic_tail_kwargs(old) == {}
