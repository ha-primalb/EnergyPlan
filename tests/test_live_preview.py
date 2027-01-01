import sys
import types
from pathlib import Path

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

def two_zone_tariff(kind, day, night):
    return {'kind':kind,'name':'Verified sample','valid_from':'2020-01-01','valid_to':'2099-12-31',
            'zones':{'day':day,'night':night},
            'periods':[{'days':list(range(7)),'start':0,'end':6,'zone':'night'},
                       {'days':list(range(7)),'start':6,'end':24,'zone':'day'}]}

def test_net_metering_does_not_raise():
    # Task 27 (option A): net-metering is calculated, not refused — the opust
    # offsets import kWh per zone, valued at that zone's rate.
    r=calculate_live(
        [{'timestamp':'2026-12-22T00:00:00+01:00','import_kwh':10,'export_kwh':4}],
        [two_zone_tariff('sales','0.80','0.40')], [two_zone_tariff('distribution','0.10','0.10')],
        mode='net_metering',vat=0,opust=0.7)
    assert r['status']=='provisional'
    # 4 kWh export * 0.7 = 2.8 kWh offset in the night zone (rate 0.40):
    # sales = (10-2.8)*0.40, distribution = 10*0.10.
    assert r['sales_gross']=='2.88'
    assert r['distribution_gross']=='1.00'
    assert r['estimated_to_date']=='3.88'
    assert r['offset_kwh']=='2.800'
    assert r['offset_zones']=={'night':'2.800'}
    assert r['deposit_used']=='0.00'
    assert 'net-metering' in r['note']

def test_net_metering_opust_carries_over_between_zones():
    # Night export covers day imports through the opening/surplus remainder:
    # total offset = min(20, 0 + 4*0.7 + 10) is capped by imports: 12.800 kWh,
    # direct 2.800 in night, 10.000 day imports fully covered (opening 10).
    r=calculate_live(
        [{'timestamp':'2026-12-22T00:00:00+01:00','import_kwh':10,'export_kwh':4},
         {'timestamp':'2026-12-22T08:00:00+01:00','import_kwh':10,'export_kwh':0}],
        [two_zone_tariff('sales','0.80','0.40')], [two_zone_tariff('distribution','0.10','0.10')],
        mode='net_metering',vat=0,opust=0.7,opening_kwh=10)
    assert r['offset_kwh']=='12.800'
    assert r['chargeable_import_kwh']=='7.200'
    # FIFO: night interval offsets 2.8 export + 7.2 opening = 10.000 @ 0.40;
    # the leftover 2.800 opening kWh offsets the day interval @ 0.80.
    assert r['offset_zones']=={'night':'10.000','day':'2.800'}
    # sales = (10-10)*0.40 + (10-2.8)*0.80 = 0 + 5.76
    assert r['sales_gross']=='5.76'
    assert r['distribution_gross']=='2.00'

def test_net_metering_fifo_deposit_ledger_rejected():
    # The cash deposit FIFO belongs to net-billing only.
    with pytest.raises(ValueError, match='FIFO'):
        calculate_live([{'timestamp':'2026-12-22T00:00:00+01:00','import_kwh':1,'export_kwh':0}],
                       [tariff('sales','0.5')], [tariff('distribution','0.2')],
                       mode='net_metering', vat=0,
                       posted_deposit_lots=[{'posted_on':'2026-11-01','amount_pln':'5'}])

def test_invoice_reports_fees_gap_after_valid_to():
    # Task 27: a fee whose valid_to is in the past is not silently dropped —
    # the result names the gap, the supplier may still charge it.
    fee={'name':'quality','basis':'per_kwh_import','rate_net':'0.0332',
         'valid_from':'2026-02-01','valid_to':'2026-12-31','source':'TAURON quality 2026'}
    within=calculate_live([{'timestamp':'2026-12-22T00:00:00+01:00','import_kwh':10,'export_kwh':0}],
                          [tariff('sales','0.5')],[tariff('distribution','0.2')],
                          mode='net_billing_15min',vat=0,fee_components=[fee])
    assert within['fees_gap'] is False and within['fee_gaps']==[]
    after=calculate_live([{'timestamp':'2027-01-15T00:00:00+01:00','import_kwh':10,'export_kwh':0}],
                         [tariff('sales','0.5')],[tariff('distribution','0.2')],
                         mode='net_billing_15min',vat=0,fee_components=[fee])
    assert after['fees_gap'] is True
    assert after['fee_gaps']==[{'component':'quality','month':'2027-01','valid_to':'2026-12-31'}]
    assert 'FEES GAP' in after['note']
    # The fee is still not charged — a gap is a gap, never a guessed rate.
    assert after['fees_total_gross']=='0.00'
