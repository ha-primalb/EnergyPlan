"""V0.5 reusable invoice reconciliation, dated fee components and FIFO ledger.

Inputs are verified user rates and actual seller-posted deposits. No implicit
legal rate or historical invoice data is fabricated.
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .engine import D, cents

FEE_NAMES = {'quality','oze','cogeneration','capacity','transition','network_fixed',
             'subscription','commercial','excise','other'}

def fee_breakdown(rows, components, vat=23):
    """Each fee: name, basis (per_kwh_import/per_month), rate_net, dates, source.

    ``gaps`` lists (component, month) pairs where the invoice period exceeds
    the ``valid_to`` of a known component: the supplier may still charge that
    fee for the month, but no verified rate exists in the catalog. A gap is
    never filled with a guessed rate (task 27).
    """
    result = {}
    months = set()
    for fee in components:
        if (fee.get('name') not in FEE_NAMES or fee.get('basis') not in ('per_kwh_import','per_month')
                or not fee.get('source') or D(fee['rate_net']) < 0
                or date.fromisoformat(fee['valid_from']) > date.fromisoformat(fee['valid_to'])):
            raise ValueError('Invalid fee definition or missing source')
    for row in rows:
        t = datetime.fromisoformat(row['timestamp']).astimezone(ZoneInfo('Europe/Warsaw'))
        months.add((t.year,t.month))
        for fee in components:
            if fee['basis'] == 'per_kwh_import' and fee['valid_from'] <= t.date().isoformat() <= fee['valid_to']:
                result[fee['name']] = result.get(fee['name'],D(0)) + D(row['import_kwh'])*D(fee['rate_net'])
    for fee in components:
        if fee['basis'] == 'per_month':
            for year,month in months:
                if fee['valid_from'] <= date(year,month,1).isoformat() <= fee['valid_to']:
                    result[fee['name']] = result.get(fee['name'],D(0)) + D(fee['rate_net'])
    # Task 27: months of the invoice period that outlive every known window of
    # a component. A fee that starts later (valid_from after the month) is not
    # a gap — it simply did not apply yet.
    gaps = []
    seen = set()
    for fee in sorted(components, key=lambda f: f['name']):
        for year, month in sorted(months):
            month_label = f'{year:04d}-{month:02d}'
            if fee['valid_to'] < date(year, month, 1).isoformat():
                key = (fee['name'], month_label)
                if key not in seen:
                    seen.add(key)
                    gaps.append({'component': fee['name'], 'month': month_label,
                                 'valid_to': fee['valid_to']})
    gaps.sort(key=lambda g: (g['month'], g['component']))
    factor = D(1)+D(vat)/100
    return {'lines_gross':{name:str(cents(value*factor)) for name,value in result.items()},
            'total_gross':str(cents(sum(result.values(),D(0))*factor)),
            'gaps':gaps}

def add_months(day, n):
    x = day.year*12+day.month-1+n
    y,m = divmod(x,12)
    return date(y,m+1,min(day.day,monthrange(y,m+1)[1]))

def deposit_fifo(lots, bill_date, energy_due_gross, refund_limit='0.30'):
    """Seller-posted monthly credit lots, oldest first; expiry after 12 months.

    The refund is only an upper bound, not an entitlement calculation.
    """
    day=date.fromisoformat(bill_date)
    due=D(energy_due_gross)
    cap=D(refund_limit)
    if due<0 or not 0<=cap<=1:
        raise ValueError('Invalid due or refund limit')
    used=expired=refund=D(0)
    remaining=[]
    for lot in sorted(lots,key=lambda x:x['posted_on']):
        posted=date.fromisoformat(lot['posted_on'])
        value=D(lot['amount_pln'])
        if value<0 or posted>day:
            raise ValueError('Invalid credit lot')
        if day>=add_months(posted,12):
            expired+=value
            refund+=value*cap
            continue
        taken=min(due,value)
        due-=taken
        used+=taken
        if value>taken:
            remaining.append({'posted_on':posted.isoformat(),'amount_pln':str(value-taken)})
    return {'used_pln':str(cents(used)),'remaining_energy_due_pln':str(cents(due)),
            'expired_pln':str(cents(expired)),'maximum_refund_pln':str(cents(refund)),
            'remaining_lots':remaining}

def compare_invoice(invoice_lines, calculated_lines):
    result={}
    for key, value in invoice_lines.items():
        if key not in calculated_lines:
            result[key]={'status':'missing_calculation'}
        else:
            delta=cents(D(calculated_lines[key])-D(value))
            result[key]={'difference_pln':str(delta),'status':'match' if delta==0 else 'different'}
    return result
