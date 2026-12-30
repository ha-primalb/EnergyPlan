# EnergyPlan changelog

## 0.5.0-alpha.3 (2026-12-30)

- P1: koordynatory TGE/RCE/Open-Meteo PV są rejestrowane w HA (`async_add_to_hass`)
  — ceny, RCE i prognoza PV odświeżają się cyklicznie zamiast raz przy starcie;
  `async_unload_entry` wywołuje `async_shutdown` koordynatorów (zapis cache) przed stopem journala.
- P1: kanoniczne klucze konfiguracyjne (`settlement_model`, `net_metering_ratio`,
  `grid_import_energy_sensor`/`grid_export_energy_sensor`, `dynamic_markup_net_per_kwh`,
  `dynamic_max_weighted_cap_net_per_kwh`) z fallbackiem na stare klucze legacy;
  `dynamic_contract_verified` jest zapisywane, nie usuwane.
- P2: usunięte wszystkie płaskie duplikaty taryf — kanoniczny layout to
  `tariffs/<kind>/<provider>/<tariff_id>/<YYYY-MM-DD>.json`; wizyta i runtime
  czytają ten sam zwalidowany katalog (`load_catalog`).
- P2: opłata jakości (`quality`) świadomie nie jest liczona od 2027-01-01
  (`valid_to: 2026-12-31` w `fee_components.json`); dodano test regresyjny.
- P2: pola `comparison_*` usunięte z wizyty; porównawcza faktura pozostaje
  niedostępna, dopóki nie będzie pełnych danych do obliczenia.
- P3: `translations/en.json` usunięty (był polski); `strings.json` i
  `translations/pl.json` opisują tylko realny krok `single` (config + options),
  z kompletnymi etykietami, opisami pól i blokiem `errors`; usunięte martwe
  bloki `init`/`sources`/`user` oraz legacy klucze.
- P3: usunięte martwe kroki wizyty (`providers`/`details`/`sources`); tylko ścieżka one-page.
- P4: usunięte skrypty serwisowe z hardcodowanymi ścieżkami WSL (`apply.py`, `patch_labels.py`);
  `StrategySensor` podaje konkretny `reason` braków; README ma sekcję "Wersja";
  `docs/ARCHITECTURE.md` jest kanonicznym opisem (stare dokumenty mają odnośniki).

## 0.5.0-alpha.2 (wcześniej)

- Native select entities for month and invoice variant; native button entities for navigation.
- Partial invoice sensors for main and comparison. Comparison deliberately unavailable until its billing calculation is implemented.
- Hourly settlement no longer requires identical RCE in all 15-minute slots. Uses arithmetic mean as provisional approximation; requires all four slots and valid RCE for exported energy.
- TGE cache attempts yesterday, today, tomorrow. Three-day series is empty if TGE unavailable.
- Dashboard uses ApexCharts card already installed in the target HA; no extra helpers.

Known limitations:
- This is NOT invoice-grade TAURON billing. Monthly result is current-month provisional only.
- No historical invoice replay or comparison computation yet.
- TGE graph hour timestamps are approximate during DST changes; no official settlement should use these chart timestamps.
- The UI entity IDs may be suffixed by HA registry if names already exist.
- Home Assistant integration runtime has not been exercised in a real HA instance.
