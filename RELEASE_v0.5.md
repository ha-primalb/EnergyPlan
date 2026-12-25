# EnergyPlan v0.5.0-alpha.1

## Install

Upload the **contents** of this ZIP to the root of your GitHub repository, commit/push, update in HACS and restart HA. Back up Home Assistant `.storage` first. This replaces v0.4; it does not require CSV for live HA readings.

## New

- Versioned, independently editable fee components in `custom_components/energy_plan/tariffs/fee_components.json`.
- The fee engine supports `per_kwh_import` and `per_month`, with validity dates, net rates, VAT and required source citations.
- The live `Invoice preview to date` sensor includes configured fees as separate attributes. A verified **quality charge** of **0.0332 PLN/kWh net from 2026-02-01** is included as a starting example from an official TAURON notice. **Other regulated charges are NOT populated.**
- Standalone FIFO deposit ledger supports seller-posted monthly credit lots, 12-month expiry, oldest-credit-first use and a configurable *upper bound* on refund. It is **not automatically applied** to the live HA invoice sensor until seller-posting records are available.
- Pure invoice-line reconciliation function calculates line-by-line differences; it is **not yet exposed as a HA form**.
- Additional automated tests for fees, FIFO and invoice differences.

## How to configure fees

Add objects to `tariffs/fee_components.json` with:

```json
{"name":"oze","basis":"per_kwh_import","rate_net":"YOUR_VERIFIED_RATE",
 "valid_from":"2026-01-01","valid_to":"2026-12-31","source":"OFFICIAL_SOURCE_URL"}
```

Replace `YOUR_VERIFIED_RATE` with a numeric string and `OFFICIAL_SOURCE_URL` with an actual source. Names supported: `quality`, `oze`, `cogeneration`, `capacity`, `transition`, `network_fixed`, `subscription`, `commercial`, `excise`, `other`. Do not include the same charge twice in a tariff rate and fee component. Fixed monthly charges may already be configured in integration Options; avoid duplication.

## Scope / known blockers

**This release is an integrated alpha, not full TAURON invoice parity.** Actual sales and distribution tariff files remain demonstration-only until replaced with verified contract-specific rates. The live preview remains unavailable with demonstration tariffs. The full 2026 G12w rate table, seasonal/holiday zones, regulated fee revisions, precise MAX settlement period, invoice rounding, deposit timing/FIFO and historical certified meter profiles remain incomplete. The live invoice uses provisional deposit calculation, not seller-posted FIFO. Net-metering invoice preview and reliable full tariff ranking remain unavailable. The 72-hour battery optimizer is not included. No automatic inverter control is enabled.

The included quality charge applies only to 2026-02-01 through 2026-12-31 and should be removed or revised for other periods. For accuracy, reconcile against actual TAURON invoice line items and PSE/OSD meter data before trusting any PLN figure.
