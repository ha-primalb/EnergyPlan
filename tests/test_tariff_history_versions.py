import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / 'custom_components/energy_plan/tariffs'
spec = importlib.util.spec_from_file_location('tariff_history_validator', ROOT / 'validator.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

def test_gze_versions_by_date():
    versions = module.tariff_versions(ROOT, 'sales', 'tauron_sales_g12w_2026')
    from datetime import date
    from importlib.util import module_from_spec, spec_from_file_location
    engine = ROOT.parent / 'billing/engine.py'
    spec2 = spec_from_file_location('tariff_history_engine', engine)
    e = module_from_spec(spec2)
    spec2.loader.exec_module(e)
    assert e.tariff_for(versions, date(2026, 9, 15))['zones']['peak'] == '0.6420'
    assert e.tariff_for(versions, date(2027, 2, 1))['zones']['peak'] == '0.6980'
    with pytest.raises(ValueError):
        e.tariff_for(versions, date(2027, 1, 15))

def test_distribution_history_unchanged():
    versions = module.tariff_versions(ROOT, 'distribution', 'tauron_distribution_g12w_2026')
    assert len(versions) == 1
