"""Read-only price based recommendations. No device control is performed."""
from __future__ import annotations

def battery_cost(degradation, roundtrip_efficiency):
    efficiency = float(roundtrip_efficiency)
    if not 0 < efficiency <= 1:
        raise ValueError('Battery round-trip efficiency must be between 0 and 1')
    if float(degradation) < 0:
        raise ValueError('Battery degradation cost must be nonnegative')
    return float(degradation), efficiency

def recommend(buy_price, export_value, battery_degradation, efficiency, pv_surplus=False):
    """Indicative arbitrage only, not a forecast or safe dispatch command."""
    cost, eta = battery_cost(battery_degradation, efficiency)
    if buy_price is None or export_value is None:
        return {'action': 'hold', 'status': 'missing_prices'}
    if pv_surplus:
        action = 'export_surplus' if export_value > buy_price * eta - cost else 'charge_battery'
    else:
        action = 'hold'
    return {'action': action, 'status': 'indicative_only', 'battery_degradation_pln_kwh': cost, 'roundtrip_efficiency': eta}
