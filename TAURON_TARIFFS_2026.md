> Kanoniczny opis: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
> Ten dokument: taryfy TAURON 2026 (GZE/dystrybucja) — pogłębienie tematyczne.

# EnergyPlan: TAURON tariffs 2026

Based on the two user-supplied 2026 tariff PDFs (sales GZE and TAURON Dystrybucja).

- `tariffs/sales`: G11, G12, G12w, G13; plus **contract-required** templates for Ceny Dynamiczne and Ceny Dynamiczne MAX.
- `tariffs/distribution`: G11, G12, G12w, G13.
- Select sales and distribution independently in the EnergyPlan integration options.
- Amounts are **net PLN/kWh**. Sale fixed fee 8.50 PLN/month is recorded. Distribution network fixed charges and regulated fees are stored as metadata; not all are automatically applied by the current invoice preview.
- Dynamic templates do **not** contain a verified markup, monthly fee or MAX settlement cap. The `0.00` placeholder is NOT a valid price. The preview must not be treated as an invoice until contract terms are verified and implemented.
- G13 seasonal schedule and G12w weekends/holidays are represented. Confirm meter clock behavior and time zones against your OSD settings.
- Some distribution fees may have changed within 2026; historical billing requires effective-date versions, especially subscription/quality fees.
- Run `python validate_tariffs.py` and `pytest -q` before publishing.
- This release does not claim full TAURON invoice parity.
