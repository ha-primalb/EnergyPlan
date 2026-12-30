"""Billing profiles are independent of source data and sensors."""
from dataclasses import dataclass


@dataclass(frozen=True)
class BillingProfile:
    profile_id: str
    sales_provider: str
    sales_tariff: str
    distribution_provider: str
    distribution_tariff: str
    settlement_model: str = 'none'

    def __post_init__(self):
        if self.settlement_model not in {'none','net_metering','net_billing_15min','net_billing_1h'}:
            raise ValueError('Unsupported settlement model')
        if not all((self.profile_id,self.sales_provider,self.sales_tariff,self.distribution_provider,self.distribution_tariff)):
            raise ValueError('Incomplete billing profile')
