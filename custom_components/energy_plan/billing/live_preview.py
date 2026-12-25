"""Strict live billing preview. Refuses demonstration rates and missing prices."""
from __future__ import annotations
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo
from .engine import D, cents, tariff_for, zone
from .settlement import settle
from .v05 import fee_breakdown, deposit_fifo

PL = ZoneInfo('Europe/Warsaw')


def calculate_live(rows, sales, distribution, *, mode, vat=23,
                   opust=0.7, opening_kwh=0, opening_deposit=0,
                   deposit_factor=1.23, sales_fixed_net=0, distribution_fixed_net=0,
                   dynamic_markup_net=0, dynamic_cap_gross=None, holidays=frozenset(),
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
    sales_gross = s_net * factor
    if dynamic_cap_gross is not None:
        sales_gross = min(sales_gross, D(dynamic_cap_gross)*D(settlement['import_kwh']))
    distribution_gross = d_net * factor
    if mode == 'net_metering':
        # Opust offsets energy volume, not a cash deposit. A full invoice-grade
        # allocation of zone-dependent rates requires meter settlement records.
        raise ValueError('Net-metering zone allocation requires OSD settlement profile')
    available = D(settlement['available_deposit_pln'])
    used = min(max(available,D(0)), max(sales_gross,D(0)))
    ledger = None
    if posted_deposit_lots is not None:
        if not bill_date:
            raise ValueError('Bill date required for FIFO ledger')
        ledger = deposit_fifo(posted_deposit_lots,bill_date,str(sales_gross))
        used = D(ledger['used_pln'])
    fees = fee_breakdown(rows,fee_components or [],vat)
    fixed = (D(sales_fixed_net)+D(distribution_fixed_net))*len(months)*factor
    return {'status':'provisional', 'mode':mode,
            'sales_gross':str(cents(sales_gross)),
            'distribution_gross':str(cents(distribution_gross)),
            'fixed_gross':str(cents(fixed)),
            'deposit_generated':str(cents(D(settlement['credit_pln']))),
            'deposit_used':str(cents(used)),
            'estimated_to_date':str(cents(sales_gross+distribution_gross+fixed+D(fees['total_gross'])-used)),
            'fee_components':fees['lines_gross'], 'fees_total_gross':fees['total_gross'],
            'deposit_fifo':ledger,
            'intervals':len(rows), 'months':len(months),
            'note':'Partial-period preview, no regulated fee breakdown or official deposit FIFO'}
