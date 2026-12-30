"""Marginal energy costs; fixed monthly fees intentionally excluded."""
from datetime import datetime
from .tariffs.validator import zone_at

def interval_cost(when, tge_mwh, sales, distribution, config):
    sales_zone = zone_at(sales, when)
    dist_zone = zone_at(distribution, when)
    if sales_zone is None or dist_zone is None:
        return None
    model = sales.get('pricing_model', 'fixed')
    if model == 'dynamic_fixing_i':
        sale = float(tge_mwh) / 1000 + float(config.get('dynamic_markup_net_per_kwh', 0))
    elif model == 'fixed':
        sale = float(sales['zones'][sales_zone])
    else:
        return None
    distribution_net = float(distribution['zones'][dist_zone])
    # Only tariff-proven marginal charges are included. Do not invent regulated fees.
    extra = float(config.get('additional_variable_fees_net_per_kwh', 0))
    factor = 1 + float(config.get('vat_percent', 23)) / 100
    return {'sales': round(sale * factor, 6),
            'distribution': round(distribution_net * factor, 6),
            'other': round(extra * factor, 6),
            'total': round((sale + distribution_net + extra) * factor, 6)}
