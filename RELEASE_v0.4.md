# EnergyPlan v0.4.0-alpha.1 - live invoice preview foundations

## What is new

- A live HA sensor **Invoice preview to date** backed by the persistent grid-meter journal, not CSV.
- The sensor calculates period-to-date variable sales and distribution charges separately, VAT, configurable fixed monthly charges, provisional net-billing export credit and opening deposit.
- Dynamic sales model `pricing_model: dynamic_fixing_i` can use TGE Fixing I price for import, while PSE RCE is used for export. TGE hourly prices are now persisted across restarts (up to 45 days) and assigned to 15-minute meter intervals.
- Dynamic markup (`dynamic_markup_net`, PLN/kWh) and consumption-weighted cap (`dynamic_cap_gross`, PLN/kWh) can be configured independently. **Values are not prefilled from TAURON and are not contract-verified.**
- Missing historical TGE/RCE, missing meter intervals or demonstration tariff rates cause the invoice preview to become **unavailable**, rather than display a fabricated PLN amount.
- Configurable monthly fixed sales/distribution charges (net PLN). Detailed regulated charges are not yet implemented.

## How to test in Home Assistant

1. Replace repository files, commit/push and update HACS. Back up HA before restarting.
2. Keep cumulative import/export sensors configured and choose net-billing mode.
3. Replace **both** demonstration JSON tariff files with verified, valid definitions under `tariffs/sales` and `tariffs/distribution` in your GitHub fork. The validator is `python validate_tariffs.py`.
4. For a dynamic sales tariff, add `"pricing_model": "dynamic_fixing_i"` to its JSON. Keep required schema fields, including `zones` and `periods` (used for schema validation).
5. In integration Options, select the tariffs, VAT, actual monthly charges, markup and optional cap.
6. Find `Invoice preview to date`. If unavailable, inspect the `reason` attribute; do not bypass validation with example rates.

## Important scope and limitations

**Not yet an invoice-faithful TAURON calculation.** The preview only covers intervals collected since installation, not the entire billing period. It does not reconstruct prior HA Recorder history. The legal net-billing deposit FIFO, expiration, refunds and timing of allocation are not implemented. The cap is applied to available consumption in the partial period, not guaranteed to equal a final period cap. Fixed monthly charges are counted per touched month, without proration. Detailed regulated distribution fees, DST-specific TGE hourly contract mapping, public holiday calendars and contract-specific rounding are missing. Net-metering invoice preview deliberately refuses to estimate zone allocation without OSD settlement data. Full tariff comparisons are blocked until verified complete tariff components are available.

The live TGE HTML parser remains experimental and must be checked against actual TGE pages. No automatic battery control is included. All invoice amounts are **provisional and not suitable for financial settlement**.
