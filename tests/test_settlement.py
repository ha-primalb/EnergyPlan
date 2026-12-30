import importlib.util
from pathlib import Path

import pytest

path = Path(__file__).resolve().parents[1]/'custom_components/energy_plan/billing/settlement.py'
spec = importlib.util.spec_from_file_location('settlement',path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

def test_net_metering():
    r = m.settle([{'import_kwh':10,'export_kwh':10}], 'net_metering', opust='0.7')
    assert r['chargeable_import_kwh'] == '3.0'

def test_net_billing_quarter():
    r = m.settle([{'import_kwh':0,'export_kwh':2,'rce_pln_mwh':100}], 'net_billing_15min')
    assert r['credit_pln'] == '0.246'

def test_net_billing_hour():
    r = m.settle([{'import_kwh':0,'export_kwh':1,'rce_pln_mwh':200}], 'net_billing_1h')
    assert r['credit_pln'] == '0.246'

def test_missing_rce_fails():
    with pytest.raises(ValueError, match='RCE missing'):
        m.settle([{'import_kwh':0,'export_kwh':1}], 'net_billing_15min')
