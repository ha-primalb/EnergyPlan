import importlib.util
import sys
import types
from datetime import date
from pathlib import Path

for name in ('homeassistant', 'homeassistant.helpers', 'homeassistant.helpers.aiohttp_client'):
    sys.modules.setdefault(name, types.ModuleType(name))
sys.modules['homeassistant.helpers.aiohttp_client'].async_get_clientsession = lambda hass: None
path=Path(__file__).resolve().parents[1]/'custom_components/energy_plan/pse_rce.py'
spec=importlib.util.spec_from_file_location('pse_rce',path)
p=importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)

def test_pse_utc_end_is_interval_start():
    payload={'value':[{'business_date':'2026-12-22','dtime_utc':'2026-12-21 23:15:00','rce_pln':123.45}]}
    assert p.parse_page(payload,date(2026,12,22))['2026-12-21T23:00:00+00:00']==123.45

def test_other_day_excluded():
    payload={'value':[{'business_date':'2026-12-21','dtime_utc':'2026-12-21 23:15:00','rce_pln':123.45}]}
    assert p.parse_page(payload,date(2026,12,22))=={}
