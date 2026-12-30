import importlib.util
import json
from pathlib import Path

import pytest

path = Path(__file__).resolve().parents[1] / 'custom_components/energy_plan/tariffs/validator.py'
spec = importlib.util.spec_from_file_location('tariff_validator', path)
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)

def sample():
    return json.loads((path.parent / 'sales/example/example_sales_flat/2026-01-01.json').read_text())

def test_example_valid():
    assert v.validate(sample(), 'sales')['kind'] == 'sales'

def test_missing_hour_rejected():
    data = sample()
    data['periods'][0]['end'] = 23
    with pytest.raises(v.TariffError, match='uncovered'):
        v.validate(data)

def test_overlap_rejected():
    data = sample()
    data['periods'].append(dict(data['periods'][0]))
    with pytest.raises(v.TariffError, match='Overlapping'):
        v.validate(data)

def test_negative_price_rejected():
    data = sample()
    data['zones']['all'] = '-0.1'
    with pytest.raises(v.TariffError):
        v.validate(data)
