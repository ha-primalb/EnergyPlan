import importlib.util
from datetime import date
from pathlib import Path

import pytest

path = Path(__file__).resolve().parents[1] / 'custom_components/energy_plan/tge.py'
spec = importlib.util.spec_from_file_location('tge', path)
# homeassistant is not installed in isolated unit-test runner; test parser source by loading with stub
import sys
import types

for name in ('homeassistant', 'homeassistant.helpers', 'homeassistant.helpers.aiohttp_client'):
    sys.modules.setdefault(name, types.ModuleType(name))
sys.modules['homeassistant.helpers.aiohttp_client'].async_get_clientsession = lambda hass: None
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

def test_parse_hourly():
    html = '<table>' + ''.join(f'<tr><td>2026-12-23_H{i:02}</td><td>60</td><td>733,00</td></tr>' for i in range(1,25)) + '</table>'
    assert len(mod.parse_fixing(html, date(2026,12,23))) == 24

def test_reject_incomplete():
    with pytest.raises(ValueError):
        mod.parse_fixing('<tr><td>2026-12-23_H01</td><td>60</td><td>733,00</td></tr>', date(2026,12,23))
