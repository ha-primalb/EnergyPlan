> Kanoniczny opis: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
> Ten dokument: notatka o architekturze modułowej (ProfileManager, history) — pogłębienie tematyczne.

# EnergyPlan: modular architecture (incremental)

This release introduces provider-first tariff selection, versioned provider directories,
source interval normalization, and a multi-profile domain model.

## Compatibility
Legacy flat tariff JSON files and the existing billing engine remain in place.
The UI still edits the active profile via options flow. Multi-profile registry is
currently a domain module only: there is no profile persistence, multi-profile
sensors, or invoice UI yet. Do not assume invoice-grade accuracy.

## Next integration steps
- Store interval and market price history with source timestamps and quality flags.
- Wire ProfileManager into HA config entries and add per-profile sensors.
- Pass immutable interval records to billing engine, no direct network calls.
- Add historical version selection by bill date, tests for tariff transitions.
- Migrate legacy entry options to a default profile without losing entity IDs.
