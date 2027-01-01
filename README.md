# EnergyPlan

Custom integration for Home Assistant. Separate sales and distribution tariff catalogs, strict JSON validation, current **illustrative** gross variable prices, and basic HA sensor availability checks.

## Wersja

Aktualna wersja: **0.5.0-alpha.10** (patrz [`custom_components/energy_plan/manifest.json`](custom_components/energy_plan/manifest.json)).
Pełny changelog: [`RELEASE_NOTES_INTEGRATED.md`](RELEASE_NOTES_INTEGRATED.md).

Custom integration for Home Assistant. Separate sales and distribution tariff catalogs, strict JSON validation, current **illustrative** gross variable prices, and basic HA sensor availability checks.

**IMPORTANT:** Bundled tariff files contain DEMONSTRATION PRICES ONLY. They are NOT TAURON tariffs. The resulting prices are NOT invoice estimates. No battery control, net-billing, actual bill reconciliation, dynamic-price API, tariff comparison engine, or 72-hour forecast is implemented in v0.1.

## Installation via GitHub and HACS

1. Create a public GitHub repository, e.g. `energy-plan`.
2. Upload the **contents of this directory to the repository root** (not the parent folder).
3. Replace `OWNER` in `custom_components/energy_plan/manifest.json` with your GitHub username.
4. In Home Assistant HACS: Custom repositories > paste your GitHub repository URL > category **Integration** > Add.
5. Find EnergyPlan in HACS, download, restart Home Assistant.
6. Settings > Devices & services > Add integration > EnergyPlan.
7. Optionally select cumulative import/export sensor entities; in integration **Configure** choose separate sales and distribution tariffs and VAT.

Alternatively copy `custom_components/energy_plan` to `/config/custom_components/energy_plan`, then restart HA.

## Dane i encje

Sensory i encje pogrupowane wg kategorii danych (kanoniczny katalog:
tabela w [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) §4, przepływ
danych w §9 — [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)).

### 1. Produkcja i zużycie + historia domu

- `sensor.energyplan_source_import_entity` / `sensor.energyplan_source_export_entity`
  (kontrola liczników)
- `sensor.energyplan_settlement_status` / `_import` / `_export` / `_credit`
  (dzienny rozliczenie prosumenta, z LiveJournal)
- `sensor.energyplan_forecast_home_consumption` (zmierzone + prognozowane
  zużycie domu; źródło w atrybucie `source`)

### 2. Ceny (PLN/kWh gross)

- `sensor.energyplan_price_sales` / `sensor.energyplan_price_distribution` / `sensor.energyplan_price_total`
- `sensor.energyplan_tge_fixing_i_today` / `sensor.energyplan_tge_fixing_i_tomorrow`
- `sensor.energyplan_pse_rce_current` / `sensor.energyplan_pse_rce_tomorrow_average`
- `sensor.energyplan_tge_three_days` (`PLN/MWh`) / `sensor.energyplan_tge_source_status`
- `sensor.energyplan_market_chart_data` (godzinowe serie do wykresów)

### 3. Taryfy i faktura

- `sensor.energyplan_invoice_preview` (bieżąca do dziś)
- `sensor.energyplan_invoice_main` (miesięczna; miesiąc z
  `select.energyplan_billing_month`)
- `sensor.energyplan_invoice_comparison` (ten sam journal, inna para
  taryf — czysta różnica taryf)
- `button.energyplan_export_journal` (eksport journala CSV do
  `energyplan_journal.csv`)

Harmonizacja z oficjalną fakturą dostawcy:
`python billing_cli.py reconcile …` — procedura w
[`docs/INVOICE_VERIFICATION.md`](docs/INVOICE_VERIFICATION.md).

### 4. Prognoza (meteo → pompa ciepła + uzysk PV)

- `sensor.energyplan_weather_temperature_forecast` / `sensor.energyplan_weather_cloud_forecast`
  (wspólne meteo, jedyne źródło pogody)
- `sensor.energyplan_pv_forecast_today` / `_tomorrow` / `_next_24h` / `_status`
  (liczone z wspólnych danych meteo, bez osobnego API)
- `sensor.energyplan_forecast_accuracy` (MAE prognozy vs pomiar)

### Strategia (advisory) i metadane

- `sensor.energyplan_strategy_status` / `_pv` / `_battery` / `_heat` / `_dhw`
- `sensor.energyplan_strategy_schedule` (pełny plan godzinowy)
- `sensor.energyplan_data_health` (kompletność danych per kategoria +
  skutki)

### Kontrolki

- `select.energyplan_billing_month` (czytany przez sensory faktury)
- `button.energyplan_previous_month` / `button.energyplan_next_month`

Prices are variable net zone rates multiplied by (1 + configured VAT/100). Fixed charges and all other bill components are **excluded** from the simple price sensors (the invoice sensors do include them). Source status checks existence, numeric state and unit, not metrological accuracy or timeliness.

## Editing tariff files

- `custom_components/energy_plan/tariffs/sales/*.json`
- `custom_components/energy_plan/tariffs/distribution/*.json`

Each file is a tariff **version**. To add a new version, create a new file with a unique `id` and date interval. Do not overwrite historical versions. The active version is chosen in HA Options. **Automatic version selection across dates is not yet implemented**; outside the selected tariff's validity dates, price sensors become unavailable.

Example (demonstration only):

```json
{
  "schema_version": 1,
  "id": "example_sales_flat",
  "name": "EXAMPLE sales flat (NOT official)",
  "kind": "sales",
  "valid_from": "2020-01-01",
  "valid_to": "2099-12-31",
  "currency": "PLN",
  "zones": {"all": "0.5000"},
  "periods": [{"days": [0,1,2,3,4,5,6], "start": 0, "end": 24, "zone": "all"}],
  "fixed_monthly_net": "0.00"
}
```

Days are Monday=0 to Sunday=6; hours are local whole hours, start inclusive, end exclusive. All 168 weekday-hour slots must be covered exactly once. Current schema does **not** support seasonal schedules, public holidays, DST-specific schedules, or dynamic tariffs. Do not encode G12w as a simplified weekly schedule and expect invoice accuracy.

Run `python validate_tariffs.py` before deploying. CI runs validator and tests. Invalid catalog files block setup rather than silently changing prices. Changes to files require a HA restart or integration reload. Editing files in HACS-managed directories may be overwritten by updates; maintain custom versions in your own repository fork for now.

## Limitations / roadmap

v0.2: accurate invoice engine, dated rate revisions, holiday calendars, time-zone-aware rules, dynamic MAX and net-billing (subject to verified contractual terms), full source mapping, comparisons, user-editable tariff storage outside integration folder.

v0.3+: PV and load forecast, 72h optimizer, safety checks, optional battery control.

## Diagnostics

`python validate_tariffs.py` should report two OK lines. In HA Developer Tools > States search `energy_plan`. If a price is unavailable, check dates in tariff files, local timezone, and HA logs. Do not use preview prices to control battery charging or estimate bills.

## TGE Fixing I automatic feed (v0.1.1 experimental)

The integration attempts to download the public [TGE RDN](https://tge.pl/energia-elektryczna-rdn?type=1) HTML page every 30 minutes and parse hourly **Fixing I** prices for today and tomorrow. The public page is **not a stable documented API**. Its layout or access restrictions may change; if parsing fails, the sensors become unavailable (or cached data remain visible with a `fetch_error` attribute). **This network integration has not been verified against a live HA installation.**

- `TGE Fixing I today price`: current hourly raw exchange price PLN/kWh.
- `TGE Fixing I tomorrow price`: arithmetic mean of tomorrow's raw hourly exchange prices PLN/kWh.
- Both include `hourly_prices_pln_mwh` attributes for the corresponding delivery day.
- No forecasts are substituted for missing confirmed prices.
- Raw TGE prices are **not** TAURON retail prices. The 0.1097 PLN/kWh gross margin and 0.68 PLN/kWh MAX cap mentioned in some offers are **not applied**: actual contractual versions, tax treatment and consumption-weighted cap calculation require separate verified implementation.
- TGE publishing time and daily data availability vary. A missing next-day sensor before publication is normal.

## v0.2.0-beta.1 development preview

See [ROADMAP_v0.2.md](ROADMAP_v0.2.md). Adds a separately testable interval-based billing simulation core and CLI for importing measured CSV intervals, versioned tariffs, weighted dynamic caps, basic export-credit simulation and scenario comparisons. **The new engine is not yet connected to HA sensors.** The bundled tariffs remain fictional; do not treat the outputs as actual TAURON invoices.

## v0.2.0-beta.2 integrated live journal

See [INTEGRATION_v0.2.md](INTEGRATION_v0.2.md). Adds HA-native sampling and persistent settlement monitoring for three prosumer modes, without requiring CSV. The billing calculation engine is **not yet wired into live invoice sensors**, and the results are provisional. This supersedes the v0.2.0-beta.1 test package.

## v0.3.0-alpha.1: official PSE RCE

See [RELEASE_v0.3.md](RELEASE_v0.3.md). Integrated official PSE RCE 15-minute prices and UTC-aware interval matching. No CSV is required for live HA sensors. The invoice calculation engine and legal deposit aging are **not yet complete**.

## v0.4.0-alpha.1 live invoice preview

See [RELEASE_v0.4.md](RELEASE_v0.4.md). Adds a provisional live invoice preview sensor using real HA journal intervals, persistent TGE price history and official PSE RCE for export. Demo tariffs are blocked from producing invoice values. Full invoice parity, net-metering invoice and tariff comparison are **not yet complete**.

## v0.5.0-alpha.1

See [RELEASE_v0.5.md](RELEASE_v0.5.md). Adds versioned fee components to live invoice preview, plus a separately tested FIFO deposit ledger and invoice-line reconciliation core. **Full TAURON invoice parity is not yet achieved.**

## v0.5.0-alpha.5: tomorrow economics and balance-based forecast

Adds a fail-closed **economic decision for tomorrow** — charge from the grid vs sell the PV surplus. New pure, HA-independent helpers in [`strategy.py`](custom_components/energy_plan/strategy.py): `effective_capped_price()` (MAX monthly cap as a consumption-weighted effective price) and `economic_decision()` (compares grid-charge cost `price/η + degradation` against the peak discharge value and the RCE export value). The strategy schedule sensor now exposes tomorrow's prices, average RCE export value, the MAX cap, and the full verdict in the `economic` attribute, and listens to the RCE coordinator. The strategy sensor mirrors the schedule sensor's single source of truth instead of a divergent stub, and the household-demand forecast is computed from the 5-counter energy balance with a single-statistic fallback. Recorder reads now also accept the underlying entity (auto-statistic `.total/.energy/.sum`). Companion dashboard: [`dashboards/energyplan_lovelace_strategia_v6.yaml`](dashboards/energyplan_lovelace_strategia_v6.yaml). Verdicts remain **advisory only** — no device control.

## v0.5.0-alpha.9: recorder session accessor and timestamp convention drift

A third field error — `'Recorder' object has no attribute
'async_async_session'` — showed that even the **DB session accessor name**
drifts between HA builds. [`_recorder_session()`](custom_components/energy_plan/sensor.py)
now probes `async_async_session`, `async_session` and the synchronous
`session` in turn and reports whether the context manager is async;
`_stored_timestamps_utc()` probes once (cached) whether this recorder
stores naive UTC or naive local timestamps by comparing a recent
`states.last_updated` row against both conventions, and
[`_read_counter_states()`](custom_components/energy_plan/sensor.py)
converts the window bounds and row stamps accordingly. The raw SQL now
joins `states_changes` to `states` (for `entity_id`) and
`states_attributes` (for the attribute JSON). Deploying this fix
requires **alpha.9**. 76 tests, ruff clean.

## v0.5.0-alpha.8: counter history via raw SQL on Recorder tables

A second field error — `cannot import name 'StateChanges' from
'homeassistant.components.recorder.models'` — showed the recorder's
**ORM model imports are unstable too** (on the field build
`recorder.models` is a package that does not re-export `StateChanges`).
[`_read_counter_states()`](custom_components/energy_plan/sensor.py) now
reads `states_changes` joined to `states_attributes` with a parameterised
raw SQL query — the same schema HA's own history component uses, stable
since 2018 and requiring no model imports. Window bounds are converted to
naive UTC (the recorder convention) and row stamps are re-anchored to
aware local time before return. Deploying this fix requires
**alpha.8**. 76 tests, ruff clean.

## v0.5.0-alpha.7: balance paths read Recorder DB directly

A field deployment on an HA build with **no** `get_history()` and **no**
module-level `async_get_significant_states` proved that the history
component's public API is not stable enough to depend on. Both balance
paths of [`HomeForecastSensor`](custom_components/energy_plan/sensor.py)
(measured-today and the previous-week forecast) now read counter state
rows directly from the Recorder instead of the history component, grouped
per entity and normalized by `parse_history_states()`. Long-term
statistics remain only as a fallback for the single
`strategy_home_energy_entity` configuration. `hourly_from_samples()`
accepts one or five cumulative counters, and a new `forecast_reason`
attribute names any empty forecast cause the same way `measured_reason`
does. 76 tests, ruff clean.

## v0.5.0-alpha.6: field-reported forecast failures repaired

Three production failures surfaced through the new `reason` /
`measured_reason` attributes of [`HomeForecastSensor`](custom_components/energy_plan/sensor.py)
and were fixed: (1) `statistics_during_period()` is now invoked by
mirroring the live signature (`_statistic_tail_kwargs()`), because HA
releases disagree on the required tail arguments (`units`/`types` vs
`units`/`statistic_types`); (2) the measured-balance path moved to the
public history API and a tolerant row normalizer `parse_history_states()`
(the stable public call was not available on the field build, so alpha.7
switched both balance paths to the Recorder DB); (3) a `None` statistics
payload is read as "no data" instead of crashing. A statistics-path
failure no longer wipes the independently computed measured balance.

## Dashboard Lovelace

Jedyny przykładowy dashboard to [`dashboards/energyplan_lovelace_strategia_v6.yaml`](dashboards/energyplan_lovelace_strategia_v6.yaml) — widok „dziś i jutro": bieżące ceny, zmierzone zużycie domu z bilansu liczników, prognoza ceny vs nadwyżki PV, akcje baterii i doradczy werdykt ekonomiczny. Wymaga karty **ApexCharts Card** z HACS. Szczegóły: [`dashboards/README.md`](dashboards/README.md).

## Zmiana nazwy na EnergyPlan

Zobacz [RENAME_NOTES.md](RENAME_NOTES.md). Zmiana domeny HA wymaga ponownej konfiguracji; stare dane nie są migrowane automatycznie.

## Wersja

Aktualna wersja: **0.5.0-alpha.10** (patrz [`custom_components/energy_plan/manifest.json`](custom_components/energy_plan/manifest.json)).
Pełny changelog: [`RELEASE_NOTES_INTEGRATED.md`](RELEASE_NOTES_INTEGRATED.md).

## Audyt i dokumentacja

- Kanoniczny opis architektury: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
- Katalog zadań ze statycznego audytu (2026-12-30) z dowodami
  `plik:wiersz`, naprawą i weryfikacją: [`tasks/00-README.md`](tasks/00-README.md).
  Priorytety: P1 (funkcjonalne bugi) → P2 (spójność danych) → P3
  (UX/tłumaczenia) → P4 (higiena/martwy kod).
