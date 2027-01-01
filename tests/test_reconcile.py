"""Task 26: supplier invoice reconciliation against the module calculation.

The billing package is importable without Home Assistant (see the
``billing`` module registration in ``tests/test_live_preview.py``).
"""
import sys
import types
from decimal import Decimal
from pathlib import Path

root = Path(__file__).resolve().parents[1] / 'custom_components' / 'energy_plan' / 'billing'
if 'billing' not in sys.modules:
    for name in ('billing',):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules['billing'].__path__ = [str(root)]

from billing.reconcile import (  # noqa: E402
    module_components,
    reconcile_all,
    reconcile_month,
    selected_month,
    supplier_components,
)


def tariff(kind, rate, demo=False):
    return {'kind': kind, 'name': 'EXAMPLE' if demo else 'Verified sample',
            'valid_from': '2020-01-01', 'valid_to': '2099-12-31',
            'zones': {'all': str(rate)},
            'periods': [{'days': list(range(7)), 'start': 0, 'end': 24, 'zone': 'all'}]}


def rows(month, count=4):
    """Complete 15-minute intervals of the given month (local +01:00)."""
    out = []
    for i in range(count):
        hour = 12 + i
        out.append({'timestamp': f'{month}-15T{hour:02d}:00:00+01:00',
                    'import_kwh': '1', 'export_kwh': '0'})
    return out


def supplier_for(month, **overrides):
    base = {'month': month, 'sales_gross': '0', 'distribution_gross': '0',
            'fixed_gross': '0', 'fees_gross': '0', 'deposit_used': '0',
            'vat': '0', 'total': '0'}
    base.update(overrides)
    return base


def test_selected_month_accepts_valid_states():
    assert selected_month('2026-11', '2027-01') == '2026-11'
    # malformed states fall back to the current month, never break
    for bad in ('', '2026-99', '2026', '2026-1', '2026-12-01', 'Główna'):
        assert selected_month(bad, '2027-01') == '2027-01'


def test_module_components_extract_gross_values():
    module = {'sales_gross': '100.00', 'distribution_gross': '40.00',
              'fixed_gross': '10.00', 'fees_total_gross': '2.00',
              'deposit_used': '5.00', 'estimated_to_date': '147.00'}
    comps = module_components(module, vat_percent=23)
    assert comps['sales'] == Decimal('100.00')
    assert comps['distribution'] == Decimal('40.00')
    assert comps['fixed'] == Decimal('10.00')
    assert comps['fees'] == Decimal('2.00')
    # vat = the VAT part of the 152.00 gross sum (gross = net + vat)
    assert comps['vat'] == Decimal('152.00') * Decimal('23') / Decimal('123')
    assert comps['total'] == Decimal('147.00')  # payable, after the deposit


def test_supplier_components_read_csv_row():
    comps = supplier_components(supplier_for('2026-12', sales_gross='10', total='55'))
    assert comps['sales'] == Decimal('10')
    assert comps['total'] == Decimal('55')


def test_reconcile_month_exact_match():
    module = {'sales_gross': '100.00', 'distribution_gross': '40.00',
              'fixed_gross': '10.00', 'fees_total_gross': '0.00',
              'deposit_used': '0.00', 'estimated_to_date': '150.00'}
    supplier = supplier_for('2026-12', sales_gross='100.00', distribution_gross='40.00',
                            fixed_gross='10.00', total='150.00')
    report = reconcile_month('2026-12', module, supplier, vat_percent=0)
    assert report['status'] == 'match'
    assert all(c['within_tolerance'] for c in report['components'].values())


def test_reconcile_month_energy_tolerance_is_percent():
    # 1% above the supplier value for sales -> outside the 0.5% tolerance.
    module = {'sales_gross': '100.00', 'distribution_gross': '0.00',
              'fixed_gross': '0.00', 'fees_total_gross': '0.00',
              'deposit_used': '0.00', 'estimated_to_date': '100.00'}
    supplier = supplier_for('2026-12', sales_gross='98.00', total='98.00')
    report = reconcile_month('2026-12', module, supplier, vat_percent=0)
    assert report['components']['sales']['within_tolerance'] is False
    # a 1 gr difference on a fixed amount is within the absolute tolerance
    module2 = {'sales_gross': '0.00', 'distribution_gross': '0.00',
               'fixed_gross': '10.01', 'fees_total_gross': '0.00',
               'deposit_used': '0.00', 'estimated_to_date': '10.01'}
    report2 = reconcile_month('2026-12', module2,
                              supplier_for('2026-12', fixed_gross='10.00', total='10.00'),
                              vat_percent=0)
    assert report2['components']['fixed']['within_tolerance'] is True


def test_reconcile_month_unexplained_difference_is_mismatch():
    module = {'sales_gross': '100.00', 'distribution_gross': '0.00',
              'fixed_gross': '0.00', 'fees_total_gross': '0.00',
              'deposit_used': '0.00', 'estimated_to_date': '100.00'}
    supplier = supplier_for('2026-12', sales_gross='120.00', total='120.00')
    report = reconcile_month('2026-12', module, supplier, vat_percent=0)
    assert report['status'] == 'mismatch'
    assert report['suspected'] == []


def test_reconcile_month_fee_gap_is_explainable():
    module = {'sales_gross': '100.00', 'distribution_gross': '0.00',
              'fixed_gross': '0.00', 'fees_total_gross': '0.00',
              'deposit_used': '0.00', 'estimated_to_date': '100.00',
              'fees_gap': True,
              'fee_gaps': [{'component': 'opłata jakości', 'month': '2026-12',
                            'valid_to': '2026-12-31'}]}
    supplier = supplier_for('2026-12', sales_gross='100.00', fees_gross='5.00',
                            total='105.00')
    report = reconcile_month('2026-12', module, supplier, vat_percent=0)
    assert report['status'] == 'explainable'
    assert any('opłata jakości' in cause for cause in report['suspected'])


def test_reconcile_all_month_matrix():
    # 4 intervals x 1 kWh import @ 0.5 / 0.2 -> 2.00 + 0.80 = 2.80 gross
    sales = [tariff('sales', '0.5')]
    dist = [tariff('distribution', '0.2')]
    measured = rows('2026-12') + rows('2026-11')
    supplier = [supplier_for('2026-12', sales_gross='2.00', distribution_gross='0.80',
                             total='2.80')]
    report = reconcile_all(measured, supplier, sales, dist, mode='net_billing_15min', vat=0)
    by_month = {m['month']: m for m in report['months']}
    assert by_month['2026-12']['status'] == 'match'
    assert by_month['2026-11']['status'] == 'no_supplier_invoice'
    assert report['overall'] == 'no_supplier_invoice' or report['overall'] in (
        'match', 'explainable')  # no_supplier_invoice months do not mask a mismatch
    # a mismatched month escalates the overall status
    bad = [supplier_for('2026-12', sales_gross='900.00', distribution_gross='8.00',
                        total='908.00')]
    report2 = reconcile_all(measured, bad, sales, dist, mode='net_billing_15min', vat=0)
    assert report2['overall'] == 'mismatch'


def test_reconcile_all_failed_calculation_is_explainable():
    # Demonstration tariffs are refused by calculate_live -> the month is
    # reported as explainable with the refusal reason, not a silent mismatch.
    sales = [tariff('sales', '0.5', demo=True)]
    dist = [tariff('distribution', '0.2')]
    report = reconcile_all(rows('2026-12'), [supplier_for('2026-12')],
                           sales, dist, mode='net_billing_15min', vat=0)
    assert report['months'][0]['status'] == 'explainable'
    assert any('demonstration' in cause.lower() for cause in report['months'][0]['suspected'])


def test_live_preview_reports_energy_totals():
    from billing.live_preview import calculate_live
    result = calculate_live(rows('2026-12')[:1], [tariff('sales', '0.5')],
                            [tariff('distribution', '0.2')], mode='net_billing_15min', vat=0)
    assert result['import_kwh'] == '1'
    assert result['export_kwh'] == '0'
