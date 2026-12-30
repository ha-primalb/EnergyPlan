import importlib.util
from pathlib import Path
from datetime import datetime, timezone
p=Path(__file__).resolve().parents[1]/'custom_components'/'energy_plan'/'pv_forecast.py'
spec=importlib.util.spec_from_file_location('pv_forecast',p)
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

def test_hourly_kwh():
    rows={'forecast':[{'datetime':'2026-12-30T10:00:00+01:00','pv_estimate':2.4}]}
    assert list(m.parse_pv_forecast(rows).values())==[2.4]

def test_watts_are_not_kwh():
    assert m.parse_pv_forecast({'hourly':[{'time':'2026-12-30T10:00:00+01:00','watts':3000}]})=={}

def test_bad_soc():
    class State:
        state='unavailable'
    assert m.parse_soc(State()) is None
    State.state='70.5'
    assert m.parse_soc(State())==70.5
