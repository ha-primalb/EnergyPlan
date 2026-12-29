"""Conservative advisory strategy, never actuates equipment."""
from __future__ import annotations

def decide(purchase, export, battery_cost, efficiency, soc=None, pv_surplus=None, demand=None):
    if purchase is None or export is None:
        return {'status': 'missing_prices', 'pv': 'hold', 'battery': 'hold', 'heat': 'hold', 'dhw': 'hold'}
    if soc is None or pv_surplus is None or demand is None:
        return {'status': 'missing_operational_inputs', 'pv': 'hold', 'battery': 'hold', 'heat': 'hold', 'dhw': 'hold'}
    if not 0 <= soc <= 100 or not 0 < efficiency <= 1 or battery_cost < 0:
        return {'status': 'invalid_inputs', 'pv': 'hold', 'battery': 'hold', 'heat': 'hold', 'dhw': 'hold'}
    # Export only surplus; no forced battery discharge in stage 1.
    pv = 'charge_battery' if pv_surplus > 0 and soc < 95 else 'export_surplus' if pv_surplus > 0 else 'hold'
    return {'status': 'advisory', 'pv': pv, 'battery': 'hold', 'heat': 'hold', 'dhw': 'hold',
            'spread_pln_kwh': round(purchase - export, 5), 'battery_cost_pln_kwh': battery_cost}
