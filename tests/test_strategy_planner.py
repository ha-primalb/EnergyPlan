from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
spec = importlib.util.spec_from_file_location("strategy", Path(__file__).resolve().parents[1] / "custom_components" / "energy_plan" / "strategy.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
weekly_profile, select_boost_hours, plan = module.weekly_profile, module.select_boost_hours, module.plan

def hours(n=24):
    start = datetime(2026, 12, 30, tzinfo=timezone.utc)
    return [start + timedelta(hours=i) for i in range(n)]

def test_weekday_mapping():
    t = hours()[0]
    assert weekly_profile({t - timedelta(days=7): 1.7}, [t]) == {t: 1.7}

def test_missing_not_zero():
    assert weekly_profile({}, hours()) == {}

def test_boost_counts():
    ts = hours()
    chosen = select_boost_hours({t: float(24-i) for i,t in enumerate(ts)}, day_count=1, night_count=1)
    assert len(chosen) == 2 and chosen[0].hour == 21 and chosen[1].hour == 23

def test_planner_fail_closed():
    assert plan({}, {}, {}, {}, None, 15)['automation_allowed'] is False

def test_pv_room_and_boost():
    ts = hours()
    p = plan({t: 0.5+i/100 for i,t in enumerate(ts)}, {}, {t: 1 for t in ts},
             {t: 0.5 for t in ts}, 80, 15)
    assert p['status'] == 'advisory'
    assert p['target_soc'] < 80
    assert sum(v['dhw']=='boost' for v in p['hours'].values()) == 2
    assert p['automation_allowed'] is False
