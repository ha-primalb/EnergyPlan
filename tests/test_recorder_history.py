import importlib.util
from pathlib import Path
from datetime import datetime, timedelta, timezone
spec = importlib.util.spec_from_file_location('recorder_history', Path(__file__).resolve().parents[1] / 'custom_components' / 'energy_plan' / 'recorder_history.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

def test_units_and_missing():
    t = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
    data = m.normalize_hourly_statistics([{'start':t.timestamp(),'change':1200}, {'start':(t+timedelta(hours=1)).timestamp(),'change':None}],unit='Wh')
    assert list(data.values()) == [1.2]

def test_weekday_shift():
    t = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)
    assert m.shift_weekly_profile({t-timedelta(days=7):2.4},[t]) == {t:2.4}

def test_reject_negative():
    assert m.normalize_hourly_statistics([{'start':0,'change':-2}]) == {}
