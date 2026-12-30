import importlib.util
from pathlib import Path

import pytest

path = Path(__file__).resolve().parents[1]/'custom_components/energy_plan/billing/engine.py'
spec = importlib.util.spec_from_file_location('billing_engine', path)
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)

def tariff(kind, rate, pricing_model=None):
    v = dict(id=kind, kind=kind, valid_from='2020-01-01', valid_to='2099-12-31', zones={'all':str(rate)}, periods=[{'days':list(range(7)), 'start':0, 'end':24, 'zone':'all'}])
    if pricing_model: v['pricing_model'] = pricing_model
    return [v]

def row(t='2026-12-01T00:00:00+01:00', imp='10', exp='2', rdn='1000', export='0.2'):
    return dict(timestamp=t, import_kwh=imp, export_kwh=exp, rdn_pln_mwh=rdn, export_pln_kwh=export)

def test_flat_invoice_deposit_only_sales():
    x = b.calculate([row()], tariff('sales','0.5'), tariff('distribution','0.2'), vat_percent=0, fixed_sales_monthly_net=5)
    assert x['estimated_payable_gross'] == '11.60'
    assert x['deposit_remaining'] == '0.00'

def test_dynamic_cap_weighted_not_per_hour():
    rows = [row(imp='1',exp='0',rdn='1000'), row(t='2026-12-01T01:00:00+01:00',imp='9',exp='0',rdn='0')]
    x = b.calculate(rows, tariff('sales',0,'dynamic_fixing_i'), tariff('distribution',0), vat_percent=0, dynamic_cap_gross='0.68')
    assert x['sales_gross'] == '1.00'

def test_cap_applies_to_aggregate():
    rows = [row(imp='1',exp='0',rdn='1000'), row(t='2026-12-01T01:00:00+01:00',imp='1',exp='0',rdn='1000')]
    x = b.calculate(rows, tariff('sales',0,'dynamic_fixing_i'), tariff('distribution',0), vat_percent=0, dynamic_cap_gross='0.68')
    assert x['sales_gross'] == '1.36'

def test_timezone_and_duplicate():
    rows = [row(), row(t='2026-11-30T23:00:00+00:00')]
    with pytest.raises(ValueError, match='unique'):
        b.calculate(rows, tariff('sales',1), tariff('distribution',1))

def test_version_gap_rejected():
    t = tariff('sales',1)
    t[0]['valid_to']='2025-12-31'
    with pytest.raises(ValueError, match='one tariff'):
        b.calculate([row()], t, tariff('distribution',1))
