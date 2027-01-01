"""Task 26: supplier invoice vs. module invoice, component by component.

Pure, HA-independent. One supplier row per month (values transcribed from
the official invoice, all amounts GROSS as printed — see
``examples/invoices_template.csv``) and one module calculation per month
(``calculate_live``). Deltas are judged per component:

- energy components (sales, distribution): up to 0.5% of the supplier value
  (never less than 1 gr);
- fixed amounts (fixed, fees, deposit, VAT, total): 1 gr.

A month is ``match`` when every component is within tolerance,
``explainable`` when the differences carry a known cause (missing TGE/RCE
hours, fee component outside its validity, opening deposit, provisional
net-metering allocation, dynamic cap, or a tariff version gap), and
``mismatch`` otherwise.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from .engine import D, PL
from .live_preview import calculate_live

COMPONENTS = ('sales', 'distribution', 'fixed', 'fees', 'deposit', 'vat', 'total')
ENERGY_TOLERANCE_PERCENT = Decimal('0.5')
ABSOLUTE_TOLERANCE = Decimal('0.01')


def selected_month(select_state, current):
    """Billing month from ``select.energyplan_billing_month``, else ``current``.

    Fails open to the current month on any malformed state — the invoice
    sensors must never break on a select entity hiccup.
    """
    if not isinstance(select_state, str) or len(select_state) != 7 or select_state[4] != '-':
        return current
    year, month = select_state[:4], select_state[5:]
    if not (year.isdigit() and month.isdigit()):
        return current
    if not (1 <= int(month) <= 12):
        return current
    return select_state


def module_components(module, vat_percent=23):
    """Module-side component values, all GROSS.

    ``vat`` is the VAT part of the gross sales+distribution+fixed+fees sum
    (the module exposes gross totals only); ``total`` is the payable
    ``estimated_to_date`` (gross, after the used deposit).
    """
    gross = (D(module['sales_gross']) + D(module['distribution_gross'])
             + D(module['fixed_gross']) + D(module['fees_total_gross']))
    rate = D(vat_percent) / 100
    return {
        'sales': D(module['sales_gross']),
        'distribution': D(module['distribution_gross']),
        'fixed': D(module['fixed_gross']),
        'fees': D(module['fees_total_gross']),
        'deposit': D(module['deposit_used']),
        'vat': gross * rate / (1 + rate),
        'total': D(module['estimated_to_date']),
    }


def supplier_components(row):
    """Supplier-side component values from one invoice CSV row (GROSS)."""
    return {
        'sales': D(row['sales_gross']),
        'distribution': D(row['distribution_gross']),
        'fixed': D(row['fixed_gross']),
        'fees': D(row.get('fees_gross') or 0),
        'deposit': D(row.get('deposit_used') or 0),
        'vat': D(row.get('vat') or 0),
        'total': D(row['total']),
    }


def _tolerance(component, supplier_value):
    if component in ('sales', 'distribution'):
        return max(ABSOLUTE_TOLERANCE, abs(supplier_value) * ENERGY_TOLERANCE_PERCENT / 100)
    return ABSOLUTE_TOLERANCE


def suspected_causes(module, cap_gross=None):
    """Known causes for a non-zero delta, read from the module result itself."""
    out = []
    if module.get('rce_missing_hours'):
        out.append(f"RCE price missing for {module['rce_missing_hours']} exported hour(s) — "
                   'the export value may differ from the supplier pricing')
    if module.get('tge_missing_hours'):
        out.append(f"TGE Fixing I missing for {module['tge_missing_hours']} hour(s) — "
                   'dynamic sales price incomplete')
    if module.get('fees_gap'):
        names = ', '.join(g['component'] for g in module.get('fee_gaps', []))
        out.append(f'fee component outside its validity (valid_to passed): {names} — '
                   'the supplier may still charge it')
    if module.get('deposit_used') != '0.00':
        out.append('opening deposit applied — supplier FIFO/expiry rules may differ')
    if module.get('offset_kwh') is not None:
        out.append('net-metering opust allocation is provisional — the official per-zone '
                   'split is the OSD settlement record')
    if cap_gross is not None:
        out.append('dynamic cap (MAX type) in force — sales may be capped below the market level')
    return out


def reconcile_month(month, module, supplier, vat_percent=23, cap_gross=None):
    """Component-level reconciliation for one month. See the module docstring."""
    mods = module_components(module, vat_percent)
    sup = supplier_components(supplier)
    components = {}
    for name in COMPONENTS:
        m, s = mods[name], sup[name]
        delta = s - m
        components[name] = {
            'module': str(m),
            'supplier': str(s),
            'delta': str(delta),
            'delta_percent': str(delta / m * 100) if m else 'n/a',
            'tolerance': str(_tolerance(name, s)),
            'within_tolerance': abs(delta) <= _tolerance(name, s),
        }
    suspected = suspected_causes(module, cap_gross)
    if all(c['within_tolerance'] for c in components.values()):
        status = 'match'
    elif suspected:
        status = 'explainable'
    else:
        status = 'mismatch'
    return {'month': month, 'status': status, 'components': components,
            'suspected': suspected, 'supplier_source': supplier.get('source_url')}


def reconcile_all(measured, invoices, sales_versions, distribution_versions, *, mode,
                  vat=23, **calculate_kwargs):
    """Per-month reconciliation report.

    ``measured``: journal-export rows (timestamp, import_kwh, export_kwh,
    rce_pln_mwh, tge_pln_mwh). ``invoices``: supplier CSV rows, one per
    month. Extra keyword arguments are passed to ``calculate_live`` (opust,
    opening_kwh, fixed charges, dynamic contract parameters, fee_components).
    """
    months = {datetime.fromisoformat(r['timestamp']).astimezone(PL).strftime('%Y-%m')
              for r in measured}
    months.update(row['month'] for row in invoices if row.get('month'))
    supplier_by_month = {row['month']: row for row in invoices if row.get('month')}
    reports = []
    for month in sorted(months):
        rows = [r for r in measured
                if datetime.fromisoformat(r['timestamp']).astimezone(PL).strftime('%Y-%m') == month]
        supplier = supplier_by_month.get(month)
        try:
            module = calculate_live(rows, sales_versions, distribution_versions,
                                    mode=mode, vat=vat, **calculate_kwargs)
        except (ValueError, TypeError) as exc:
            reports.append({'month': month, 'status': 'explainable', 'components': {},
                            'suspected': [f'module calculation failed: {exc}'],
                            'supplier_source': supplier.get('source_url') if supplier else None})
            continue
        if supplier is None:
            reports.append({'month': month, 'status': 'no_supplier_invoice',
                            'components': {}, 'module': module, 'suspected': []})
            continue
        reports.append(reconcile_month(month, module, supplier, vat_percent=vat,
                                       cap_gross=calculate_kwargs.get('dynamic_cap_gross')))
    statuses = {r['status'] for r in reports}
    if not reports or statuses <= {'match'}:
        overall = 'match'
    elif statuses <= {'match', 'explainable', 'no_supplier_invoice'}:
        overall = 'explainable'
    else:
        overall = 'mismatch'
    return {'months': reports, 'overall': overall}
