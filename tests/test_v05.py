import sys
import types
from pathlib import Path

root=Path(__file__).resolve().parents[1]/'custom_components/energy_plan/billing'
sys.modules.setdefault('billing',types.ModuleType('billing'))
sys.modules['billing'].__path__=[str(root)]
from billing.v05 import compare_invoice, deposit_fifo, fee_breakdown


def test_fifo():
    x=deposit_fifo([{'posted_on':'2026-01-01','amount_pln':'10'}, {'posted_on':'2026-02-01','amount_pln':'20'}],'2026-03-01','15')
    assert x['used_pln']=='15.00' and x['remaining_lots'][0]['amount_pln']=='15'

def test_expiry():
    assert deposit_fifo([{'posted_on':'2025-01-01','amount_pln':'10'}],'2026-01-01','5')['expired_pln']=='10.00'

def test_quality_fee():
    fee={'name':'quality','basis':'per_kwh_import','rate_net':'0.0332','valid_from':'2026-02-01','valid_to':'2026-12-31','source':'TAURON quality 2026'}
    assert fee_breakdown([{'timestamp':'2026-02-02T00:00:00+01:00','import_kwh':'100'}],[fee],vat=0)['total_gross']=='3.32'

def test_reconciliation():
    assert compare_invoice({'sales_gross':'100.00'},{'sales_gross':'99.90'})['sales_gross']['difference_pln']=='-0.10'

def test_quality_fee_expires_after_valid_to():
    # Regression (task 07): the quality fee is deliberately not charged after
    # its valid_to; the gap stays a gap, never a fabricated rate.
    fee={'name':'quality','basis':'per_kwh_import','rate_net':'0.0332','valid_from':'2026-02-01','valid_to':'2026-12-31','source':'TAURON quality 2026'}
    within=fee_breakdown([{'timestamp':'2026-12-30T00:00:00+01:00','import_kwh':'100'}],[fee],vat=0)
    assert within['lines_gross']['quality']=='3.32'
    after=fee_breakdown([{'timestamp':'2027-01-15T00:00:00+01:00','import_kwh':'100'}],[fee],vat=0)
    assert 'quality' not in after['lines_gross']
    assert after['total_gross']=='0.00'
