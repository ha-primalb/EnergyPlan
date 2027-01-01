"""Strict live billing preview. Refuses demonstration rates and missing prices."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from .engine import D, cents, tariff_for, zone
from .settlement import settle
from .v05 import deposit_fifo, fee_breakdown

PL = ZoneInfo('Europe/Warsaw')

def calculate_live(rows, sales, distribution, *, mode, vat=23,
                   opust=0.7, opening_kwh=0, opening_deposit=0,
                   deposit_factor=1.23, sales_fixed_net=0, distribution_fixed_net=0,
                   dynamic_sales_monthly_net=0, dynamic_markup_net=0,
                   dynamic_cap_gross=None, holidays=frozenset(),
                   fee_components=None, posted_deposit_lots=None, bill_date=None,
                   dynamic_contract_verified=False):
    """Period-to-date preview from recorded intervals; no projection beyond now."""
    if not rows:
        raise ValueError('No complete HA meter intervals')
    if not sales or not distribution:
        raise ValueError('Missing tariff definitions')
    for t in list(sales)+list(distribution):
        if 'DEMONSTRATION' in str(t.get('source','')).upper() or 'EXAMPLE' in t.get('name','').upper():
            raise ValueError('Replace demonstration tariff before billing')
    factor = Decimal(1) + D(vat)/100
    if not 1 <= factor <= 2:
        raise ValueError('Invalid VAT')
    s_net = d_net = D(0)
    measured = []
    months = set()
    for row in rows:
        when = datetime.fromisoformat(row['timestamp']).astimezone(PL)
        months.add((when.year, when.month))
        s = tariff_for(sales, when.date())
        d = tariff_for(distribution, when.date())
        imp = D(row['import_kwh'])
        exp = D(row['export_kwh'])
        if imp < 0 or exp < 0:
            raise ValueError('Negative meter delta')
        if s.get('pricing_model') == 'dynamic_fixing_i':
            if s.get('requires_contract_terms') and not dynamic_contract_verified:
                raise ValueError('Dynamic offer requires confirmed contract markup and cap')
            if row.get('tge_pln_mwh') is None:
                raise ValueError('Historical TGE Fixing I price missing')
            rate = D(row['tge_pln_mwh']) / 1000 + D(dynamic_markup_net)
        else:
            rate = D(s['zones'][zone(s,when,holidays)])
        s_net += imp * rate
        d_net += imp * D(d['zones'][zone(d,when,holidays)])
        measured.append(row)
    settlement = settle(measured, mode, opust=opust, opening_kwh=opening_kwh,
                        opening_pln=opening_deposit, deposit_factor=deposit_factor)
    # Task 27 (option A): net-metering is calculated, not refused. Chronological
    # FIFO: within one interval, that interval's export (x opust) offsets its
    # own import first; leftover export surplus and the opening opust kWh
    # offset later intervals' imports, each offset kWh valued at the rate of
    # the zone it actually offsets. The total offset equals settle()'s
    # min(total_import, opening + total_export x opust), so the kWh report and
    # the PLN report never diverge. The official per-zone allocation remains
    # the OSD settlement record; this preview is provisional.
    offset_value = D(0)
    offset_zones = None
    if mode == 'net_metering':
        credit = D(opening_kwh)
        for row in measured:
            when = datetime.fromisoformat(row['timestamp']).astimezone(PL)
            s = tariff_for(sales, when.date())
            z = zone(s, when, holidays)
            imp = D(row['import_kwh'])
            exp = D(row['export_kwh'])
            if s.get('pricing_model') == 'dynamic_fixing_i':
                rate = D(row['tge_pln_mwh'])/1000 + D(dynamic_markup_net)
            else:
                rate = D(s['zones'][z])
            direct = min(imp, exp*D(opust))
            from_pool = min(imp - direct, credit)
            offset = direct + from_pool
            credit = credit - from_pool + max(exp*D(opust) - direct, D(0))
            offset_zones = offset_zones or {}
            offset_zones[z] = offset_zones.get(z, D(0)) + offset
            offset_value += offset*rate
        offset_zones = {z: f"{v:.3f}" for z, v in offset_zones.items()}
    s_net -= offset_value
    sales_gross = s_net * factor
    if dynamic_cap_gross is not None:
        sales_gross = min(sales_gross, D(dynamic_cap_gross)*D(settlement['import_kwh']))
    distribution_gross = d_net * factor
    if mode == 'net_metering':
        # Energy offset, not a cash deposit: nothing is "used" from a PLN pool.
        if posted_deposit_lots is not None:
            raise ValueError('FIFO deposit ledger requires net-billing mode')
        used = D(0)
    else:
        available = D(settlement['available_deposit_pln'])
        used = min(max(available,D(0)), max(sales_gross,D(0)))
    ledger = None
    if mode != 'net_metering' and posted_deposit_lots is not None:
        if not bill_date:
            raise ValueError('Bill date required for FIFO ledger')
        ledger = deposit_fifo(posted_deposit_lots,bill_date,str(sales_gross))
        used = D(ledger['used_pln'])
    fees = fee_breakdown(rows,fee_components or [],vat)
    fee_gaps = fees.get('gaps', [])
    # `dynamic_sales_monthly_net` is the fixed monthly contribution of a
    # dynamic-sales contract; it stacks on top of the tariff fixed charges
    # only for months covered by the preview rows.
    fixed = (D(sales_fixed_net)+D(distribution_fixed_net)
             +D(dynamic_sales_monthly_net))*len(months)*factor
    note = 'Partial-period preview, no regulated fee breakdown or official deposit FIFO'
    if fee_gaps:
        names = '; '.join(f"{g['component']} (month {g['month']}, valid_to {g['valid_to']})"
                          for g in fee_gaps)
        note += f'; FEES GAP: {names} — no verified rate in catalog, the supplier may still charge this fee'
    if mode == 'net_metering':
        note += ('; net-metering opust allocated per zone from tariff versions '
                 '(provisional — the official per-zone allocation is the OSD settlement record)')
    result = {'status':'provisional', 'mode':mode,
            'import_kwh':settlement['import_kwh'],
            'export_kwh':settlement['export_kwh'],
            'sales_gross':str(cents(sales_gross)),
            'distribution_gross':str(cents(distribution_gross)),
            'fixed_gross':str(cents(fixed)),
            'deposit_generated':str(cents(D(0) if settlement['credit_pln'] is None else settlement['credit_pln'])),
            'deposit_used':str(cents(used)),
            'estimated_to_date':str(cents(sales_gross+distribution_gross+fixed+D(fees['total_gross'])-used)),
            'fee_components':fees['lines_gross'], 'fees_total_gross':fees['total_gross'],
            'fees_gap':bool(fee_gaps), 'fee_gaps':fee_gaps,
            'deposit_fifo':ledger,
            'intervals':len(rows), 'months':len(months),
            'note':note}
    if mode == 'net_metering':
        result['offset_kwh'] = f"{D(settlement['offset_kwh']):.3f}"
        result['chargeable_import_kwh'] = f"{D(settlement['chargeable_import_kwh']):.3f}"
        result['offset_zones'] = offset_zones
    return result
