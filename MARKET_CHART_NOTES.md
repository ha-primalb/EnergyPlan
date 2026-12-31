> Kanoniczny opis: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
> Ten dokument: notatka o wykresie cen rynkowych (TGE/RCE) — pogłębienie tematyczne.

New sensor: EnergyPlan market chart data. Attributes tge_fixing_i_pln_kwh and pse_rce_pln_kwh are timestamped market series, not final retail rates. The series is shown on the TGE/RCE card of dashboards/energyplan_lovelace_strategia_v6.yaml (requires ApexCharts Card). No invented prices. Strategy module should consume this series only after retail and network charges are modeled per hour.
