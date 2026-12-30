"""Versioned invoice calculation core, independent from HA.

All amounts PLN. Inputs must be measured grid import/export in kWh per interval.
This is a configurable simulation, NOT a legal/contractual invoice replica.
"""
from __future__ import annotations
from collections import defaultdict
from datetime import datetime, date
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

PL = ZoneInfo('Europe/Warsaw')

def D(value):
    n = Decimal(str(value))
    if not n.is_finite():
        raise ValueError('Non-finite number')
    return n

def cents(n):
    return D(n).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

def tariff_for(versions, local_date):
    matching = [v for v in versions if v['valid_from'] <= local_date.isoformat() <= v['valid_to']]
    if len(matching) != 1:
        raise ValueError(f'Expected one tariff version for {local_date}, got {len(matching)}')
    return matching[0]

def zone(tariff, when, holidays=frozenset()):
    try:
        from ..tariffs.validator import zone_at
    except ImportError:
        from importlib.util import spec_from_file_location, module_from_spec
        from pathlib import Path
        spec=spec_from_file_location("tariff_validator_for_billing",Path(__file__).resolve().parents[1]/"tariffs/validator.py")
        mod=module_from_spec(spec);spec.loader.exec_module(mod)
        zone_at=mod.zone_at
    # Caller-provided holiday list remains supported for external calculations.
    # Official Polish statutory holidays are included by zone_at.
    value = zone_at(tariff,when)
    if value is None:
        raise ValueError('Unsupported tariff zone or outside validity')
    return value

def calculate(rows, sales_versions, distribution_versions, *, vat_percent=23,
              dynamic_markup_net=0, dynamic_cap_gross=None,
              fixed_sales_monthly_net=0, fixed_distribution_monthly_net=0,
              export_value_factor=1, opening_deposit=0, holidays=frozenset()):
    """Rows: aware ISO timestamp, import_kwh, export_kwh, optional rdn_pln_mwh,
    optional export_pln_kwh. One row per measured interval (typically 15/60 min).

    The dynamic cap is applied to the consumption-weighted average SALES price
    for the whole input period. Supply an actual complete billing period.
    Export credits are illustrative and never reduce distribution charges.
    """
    factor = 1 + D(vat_percent) / 100
    if not 0 < factor <= 2:
        raise ValueError('Invalid VAT')
    imports = D(0)
    exports = D(0)
    sale_net = D(0)
    dist_net = D(0)
    export_credit = D(0)
    months = set()
    previous = None
    seen = set()
    count = 0
    for row in rows:
        when = datetime.fromisoformat(row['timestamp'])
        if when.tzinfo is None or when.utcoffset() is None:
            raise ValueError('Timestamps must include UTC offset')
        utc = when.astimezone(ZoneInfo('UTC'))
        if utc in seen or (previous is not None and utc <= previous):
            raise ValueError('Intervals must be strictly increasing and unique')
        seen.add(utc)
        previous = utc
        local = when.astimezone(PL)
        months.add((local.year, local.month))
        sale = tariff_for(sales_versions, local.date())
        dist = tariff_for(distribution_versions, local.date())
        imp, exp = D(row['import_kwh']), D(row['export_kwh'])
        if imp < 0 or exp < 0:
            raise ValueError('Negative energy')
        imports += imp
        exports += exp
        if sale.get('pricing_model') == 'dynamic_fixing_i':
            if 'rdn_pln_mwh' not in row or row['rdn_pln_mwh'] == '':
                raise ValueError('Missing TGE price for dynamic tariff')
            sale_rate = D(row['rdn_pln_mwh']) / 1000 + D(dynamic_markup_net)
        else:
            sale_rate = D(sale['zones'][zone(sale, local, holidays)])
        dist_rate = D(dist['zones'][zone(dist, local, holidays)])
        sale_net += imp * sale_rate
        dist_net += imp * dist_rate
        if exp and row.get('export_pln_kwh') not in (None, ''):
            export_credit += exp * D(row['export_pln_kwh']) * D(export_value_factor)
        elif exp:
            raise ValueError('Missing export settlement rate')
        count += 1
    if not count:
        raise ValueError('Empty measurement period')
    raw_sale_gross = sale_net * factor
    capped_sale_gross = min(raw_sale_gross, D(dynamic_cap_gross) * imports) if dynamic_cap_gross is not None else raw_sale_gross
    fixed_gross = (D(fixed_sales_monthly_net) + D(fixed_distribution_monthly_net)) * len(months) * factor
    distribution_gross = dist_net * factor
    opening = D(opening_deposit)
    available = opening + export_credit
    deposit_used = min(max(available, D(0)), max(capped_sale_gross, D(0)))
    payable = capped_sale_gross + distribution_gross + fixed_gross - deposit_used
    return {
        'intervals': count, 'months_covered': len(months),
        'import_kwh': str(imports), 'export_kwh': str(exports),
        'sales_gross': str(cents(capped_sale_gross)),
        'sales_before_cap_gross': str(cents(raw_sale_gross)),
        'distribution_gross': str(cents(distribution_gross)),
        'fixed_gross': str(cents(fixed_gross)),
        'export_credit': str(cents(export_credit)),
        'deposit_used': str(cents(deposit_used)),
        'deposit_remaining': str(cents(available - deposit_used)),
        'estimated_payable_gross': str(cents(payable)),
        'limitations': 'Illustrative: no regulated fee breakdown, billing-period proration, deposit expiry or statutory invoice rounding'
    }

def compare(rows, scenarios, **common):
    rows = list(rows)
    results = {name: calculate(rows, **params, **common) for name, params in scenarios.items()}
    return results
