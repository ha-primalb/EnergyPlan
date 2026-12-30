import sys
import types
from pathlib import Path

root=Path(__file__).resolve().parents[1]/"custom_components/energy_plan/billing"
sys.modules.setdefault("billing",types.ModuleType("billing"))
sys.modules["billing"].__path__=[str(root)]
from billing.live_preview import calculate_live


def tariff(kind, model=None):
    v={'kind':kind,'name':'Custom verified tariff','valid_from':'2020-01-01','valid_to':'2099-12-31','zones':{'all':'0.2'},'periods':[{'days':list(range(7)),'start':0,'end':24,'zone':'all'}]}
    if model: v['pricing_model']=model
    return v

def test_dynamic_tge_and_rce_are_separate():
    rows=[{'timestamp':'2026-12-22T00:00:00+01:00','import_kwh':2,'export_kwh':1,'rce_pln_mwh':100,'tge_pln_mwh':500}]
    result=calculate_live(rows,[tariff('sales','dynamic_fixing_i')],[tariff('distribution')],mode='net_billing_15min',vat=0,deposit_factor=1,dynamic_markup_net=0)
    assert result['sales_gross']=='1.00'
    assert result['deposit_generated']=='0.10'
    assert result['estimated_to_date']=='1.30'
