from pathlib import Path
import importlib.util, sys, types
import pytest
root=Path(__file__).resolve().parents[1]/'custom_components/energy_plan/billing'
# Import through a synthetic package to avoid requiring HA in core tests.
for name in ('billing',):
    sys.modules.setdefault(name, types.ModuleType(name))
sys.modules['billing'].__path__=[str(root)]
from billing.live_preview import calculate_live

def tariff(kind, rate, demo=False):
    return {'kind':kind,'name':'EXAMPLE' if demo else 'Verified sample','valid_from':'2020-01-01','valid_to':'2099-12-31','zones':{'all':str(rate)},'periods':[{'days':list(range(7)),'start':0,'end':24,'zone':'all'}]}

def test_demo_blocked():
    with pytest.raises(ValueError,match='demonstration'):
        calculate_live([{'timestamp':'2026-12-22T00:00:00+01:00','import_kwh':1,'export_kwh':0}], [tariff('sales',1,True)], [tariff('distribution',1)],mode='net_billing_15min')

def test_provisional_invoice():
    r=calculate_live([{'timestamp':'2026-12-22T00:00:00+01:00','import_kwh':10,'export_kwh':0}], [tariff('sales','0.5')], [tariff('distribution','0.2')],mode='net_billing_15min',vat=0)
    assert r['estimated_to_date']=='7.00'
