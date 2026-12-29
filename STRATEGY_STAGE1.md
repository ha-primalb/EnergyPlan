# EnergyPlan strategy stage 1
Read-only indicative recommendations. No inverter, battery, heating or DHW controls are sent.

The market chart now exposes `purchase_total_gross_pln_kwh` and
`export_value_pln_kwh`, with explicit completeness. Export uplift is an
optional contract-specific parameter, not a default entitlement.

Marginal prices exclude fixed monthly fees. `additional_variable_fees_net_per_kwh`
must only be set for verified marginal charges not already present in the tariff.
No recommendation to heat/DHW or discharge a battery is issued without load,
thermal constraints, SOC, forecasts, reserve and equipment power limits.
Battery cost = configured degradation PLN per discharged kWh; efficiency
is tracked separately for future dispatch evaluation.
