# EnergyPlan v0.2.0-beta.1: billing engine preview

This is a **development build**, not a production-ready billing integration. The existing HA sensors from v0.1.1 remain available; the new billing core is currently usable via the included **offline CSV CLI**, not yet as an automatically updated HA invoice sensor.

## Included
- Version selection by validity date with gap/overlap rejection in the calculation engine.
- Separate sales and distribution rate application per interval.
- Zone schedule and optional explicit holiday list, localized to Europe/Warsaw.
- Hourly/15-minute import/export measurements from a CSV file with timezone-aware timestamps.
- Optional dynamic TGE price + net markup and aggregate consumption-weighted MAX cap.
- Separate net-billing export credit and opening deposit as **simplified simulation**.
- VAT, user-specified flat monthly charges, and multiple-scenario comparison function.
- Strict timestamp ordering and input validation, test cases for caps, deposits, DST-safe offsets, tariff gaps.

## How to run

Prepare CSV based on `examples/measurements_template.csv` with **real measurements**, one row per interval, including timezone offsets (`+01:00` / `+02:00`). For dynamic offers, provide `rdn_pln_mwh`; for positive export, provide `export_pln_kwh`. The values must correspond to the same delivery interval. Do not feed cumulative meter counters as interval energy.

```bash
python billing_cli.py your_measurements.csv examples/scenario_demo.json
```

The demo scenario uses **fictional flat prices** and is only for testing. Modify its `sales_versions` and `distribution_versions` to verified contract data. To simulate dynamic sales, set `pricing_model: dynamic_fixing_i` on the relevant sales tariff and add `dynamic_markup_net`, `dynamic_cap_gross` to the scenario. Both are optional and are **not automatically set to TAURON values**.

## Not implemented yet (required before invoice parity)
- HA recorder/history ingestion, automated bill sensor and invoice import/reconciliation.
- Accurate TAURON Dynamiczny MAX contract-specific markup, rounding, monthly/period cap and tax rules.
- Regulated distribution fees (OZE, quality, capacity, transition, cogeneration, etc.) as individually versioned components.
- Full net-billing legal deposit rules (allocation/aging/expiry, adjustment factors and returns).
- Proration for partial months and different settlement periods.
- Automatic holiday calendar, DST-specific 23/25-hour tariff mapping and exact 15-minute tariff boundaries.
- Stable official TGE API integration (current HTML fetch is experimental).
- Editing tariff JSON through HA UI and persisted user catalogs outside HACS managed code.
- Full source quality validation, invoice-grade meter verification and cross-tariff historical comparison UI.

**Do not use estimated amounts for financial settlement or automatic battery control.**
