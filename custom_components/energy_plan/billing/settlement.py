"""Three independent settlement models; no implicit TGE/RCE substitution."""
from decimal import Decimal

MODES = ('net_metering', 'net_billing_15min', 'net_billing_1h')

def dec(v):
    n = Decimal(str(v))
    if not n.is_finite():
        raise ValueError('Nonfinite number')
    return n

def settle(rows, mode, *, opust=Decimal('0.7'), opening_kwh=0,
           opening_pln=0, deposit_factor=Decimal('1.23')):
    """Rows with import/export kWh and, for net-billing, RCE PLN/MWh.

    Calculates provisional balance only. Does not model statutory FIFO expiry,
    period-end settlement, meter phase balancing, or cash refund rules.
    """
    if mode not in MODES:
        raise ValueError('Unknown settlement model')
    if not Decimal('0') <= dec(opust) <= 1 or dec(deposit_factor) < 0:
        raise ValueError('Invalid settlement parameters')
    imp = exp = credit = Decimal(0)
    count = 0
    for r in rows:
        i, e = dec(r['import_kwh']), dec(r['export_kwh'])
        if i < 0 or e < 0:
            raise ValueError('Negative energy')
        imp += i
        exp += e
        if mode != 'net_metering' and e:
            if r.get('rce_pln_mwh') in (None, ''):
                raise ValueError('RCE missing: cannot calculate net-billing credit')
            credit += e * max(Decimal(0), dec(r['rce_pln_mwh'])) / 1000 * dec(deposit_factor)
        count += 1
    if mode == 'net_metering':
        available = dec(opening_kwh) + exp * dec(opust)
        offset = min(imp, available)
        return {'mode':mode,'import_kwh':str(imp),'export_kwh':str(exp),
                'offset_kwh':str(offset),'chargeable_import_kwh':str(imp-offset),
                'remaining_kwh':str(available-offset),'credit_pln':None,'intervals':count}
    return {'mode':mode,'import_kwh':str(imp),'export_kwh':str(exp),
            'credit_pln':str(credit),'available_deposit_pln':str(dec(opening_pln)+credit),
            'offset_kwh':None,'chargeable_import_kwh':str(imp),'intervals':count}
