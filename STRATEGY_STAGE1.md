> **Historia, zastąpione** (zad. 24): aktualny, kanoniczny opis
> strategii: [`docs/STRATEGY.md`](docs/STRATEGY.md). Poniższy tekst
> (w tym sekcja „Ograniczenia") opisuje stan z etapu 1 — `decide()`
> i `market_costs.py` zostały usunięte.
>
> Kanoniczny opis całości: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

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

## Ograniczenia (stage 1)

`StrategySensor` still calls `decide(None, None, ...)` — SOC and forecast
are not passed to the decision logic, so the recommendation is
deterministic and advisory-only (`automation_allowed` is always false).
The `reason` attribute lists the specific missing inputs:

- `strategy_soc_entity` not configured (SOC 0–100 %),
- `strategy_pv_forecast_entity` not configured (hourly forecast),
- `strategy_pv_peak_kwp` not configured (kWp used by the Open-Meteo estimate).

Dependencies not yet modeled: household load profile, thermal (DHW/heating)
constraints, reserve requirements and equipment power limits.
