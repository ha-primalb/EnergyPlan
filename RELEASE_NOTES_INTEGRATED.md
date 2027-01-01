# EnergyPlan changelog

## 0.5.0-alpha.10 (2027-01-01)

Kolejna naprawa polowa — po aktualizacji na stronę konfiguracji wrócił
`500 Internal Server Error: Nie udało się wczytać interfejsu
konfiguracji`. Diagnoza (z porównaniem `homeassistant/helpers/selector.py`
aktualnego buildu HA z kodem integracji):

- **Przyczyna:** `selector.MarkdownSelector`, używany przez wizyt do
  statycznych nagłówków 6 sekcji danych (zad. 17), **nie istnieje już w
  współczesnych buildach HA**. Wywołanie `selector.MarkdownSelector(...)`
  w `_single_schema()` rzucało `AttributeError` **przed** zbudowaniem
  formularza, więc zarówno `async_step_user` (konfiguracja) jak i
  `async_step_init` (opcje) kończyły się 500. Reszta integracji działała
  normalnie (ceny, TGE, RCE, rozliczenie, meteo, PV), bo konfiguracja to
  jedyna ścieżka, która używała tego selektora — a wizyt nie miały żadnego
  testu jednostkowego, więc błąd ujawnił się dopiero w runtime.
- **Naprawa:** usunięto `_section()` i wszystkie pola nagłówkowe `_md_*`
  (wraz z ich filtrowaniem w `_single`); grupowanie na 6 kategorii danych
  jest przeniesione na etykiety i opisy pól w `strings.json`/
  `translations/pl.json` (już kończyły się „Do czego: …"). Katalogi
  `SelectSelector`/`EntitySelector`/`BooleanSelector` używane przez wizyt
  zostały zweryfikowane z aktualnym `selector.py` — nadal istnieją i są
  poprawnie używane.
- **Regresja:** nowy [`tests/test_config_flow.py`](tests/test_config_flow.py)
  ładuje prawdziwy `config_flow` na stubie selektorów **odzwierciedlającym
  aktualny build HA** (bez `MarkdownSelector`) i sprawdza, że:
  `_single_schema()` buduje się bez wyjątku, pola schematu są 1:1 z
  `strings.json` (`data` kroku `single`), a żadne pole UI `_md_*` nie
  wycieka do entry.
- **Dla użytkownika:** po wdrożeniu **alpha.10** (restart HA) strona
  konfiguracji/opcji znowu się otwiera; pola są pogrupowane w tej samej
  kolejności (Taryfy i umowa → Liczniki → Rozliczenie i opłaty →
  PV i meteo → Magazyn → Dom i strategia), ale bez statycznych nagłówków.

Quality: `pytest` 159 testów (155 + 4 nowe), `validate_tariffs.py`
`OK sales: 3 tariff(s)` / `OK distribution: 1 tariff(s)` (z oczekiwanymi
komunikatami GAP dla 2027-01, zad. 27).

## 0.5.0-alpha.9 (2026-12-31)

Kolejna naprawa polowa — po wdrożeniu alpha.8 błąd
`history: AttributeError: 'Recorder' object has no attribute
'async_async_session'` potwierdził, że nawet **nazwa akcesora sesji**
bazy danych zmienia się między buildami HA. Dlatego:
- [`_recorder_session()`](custom_components/energy_plan/sensor.py)
  (staticmethod) — próbuje po kolei `async_async_session`,
  `async_session`, a na końcu synchroniczny `session`; zwraca
  `(context_manager, is_async)`, więc reszta kodu działa na każdym
  buildzie.
- [`_stored_timestamps_utc()`](custom_components/energy_plan/sensor.py)
  — jednorazowa sonda (buforowana per instancja): bierze ostatni wiersz
  `states.last_updated` i porównuje odległość od `now` w dwóch
  konwencjach (UTC vs lokalny HA); bliższa wygrywa, a przy awaryjnie
  przyjmowane jest UTC (domyślny build współczesny).
- [`_read_counter_states()`](custom_components/energy_plan/sensor.py)
  — raw SQL teraz łączy `states_changes JOIN states ON state_id` (dla
  `entity_id`) + `LEFT JOIN states_attributes` (dla JSON atrybutów);
  okno jest konwertowane do wykrytej konwencji (UTC lub lokalny),
  znaczniki wierszy są odwracane do świadomego lokalnego czasu HA przed
  powrotem.

Wymagane wdrożenie to **alpha.9** (manifest). Quality: `pytest` 76
testów, `ruff check` 0 błędów.

## 0.5.0-alpha.8 (2026-12-31)

Kolejna naprawa polowa — po wdrożeniu alpha.7 zwrócony błąd
`forecast_reason: history: ImportError: cannot import name
'StateChanges' from 'homeassistant.components.recorder.models'`
pokazało, że importy modeli ORM recordera są równie niestabilne między
buildami HA co API komponentu history (w buildzie pola `recorder.models`
to pakiet bez re-eksportu `StateChanges`). Dlatego
[`_read_counter_states()`](custom_components/energy_plan/sensor.py)
odczytuje historię liczników **raw SQL-em** na tabelach `states_changes`
+ `states_attributes` (łączenie po `attributes_id`) — dokładnie ten
schemat, z którego korzysta własny history HA, stabilny od 2018; nie
wymaga już żadnych importów modeli. Zmienne ograniczajace są
parametryzowane, znaczniki wierszy (naiwne UTC wg konwencji recordera)
są konwertowane do świadomego czasu lokalnego HA przed powrotem, więc
dalsza matematyka okienna działa bez zmian. Wymagane wdrożenie to
**alpha.8** (manifest). Quality: `pytest` 76 testów, `ruff check` 0
błędów.

## 0.5.0-alpha.7 (2026-12-31)

Kontynuacja napraw pól — po wdrożeniu alpha.6 z sensora wrócił błąd
`measured_reason: history: ImportError: cannot import name
'async_get_significant_states' from 'homeassistant.components.history'`:
w buildzie HA użytkownika **nie ma ani** `get_history()`, **ani**
modułowej funkcji `async_get_significant_states`. Dlatego oba szlaki
bilansu (zmierzone dziś i prognoza) czytywają stany liczników
**bezpośrednio z bazy Recordera** (`get_instance()` +
`async_async_session()` + model `States` — API stabilne od HA 2021.x):

- Nowe w [`HomeForecastSensor`](custom_components/energy_plan/sensor.py):
  - `_read_counter_states()` — wiersze `states` dla okna czasu i listy
    encji, grupowane po `entity_id`; błąd rzuca dalej do diagnostyki.
  - `_counter_samples()` — próbkowanie kumulatywne (kotwiczona strefa
    HA, bufor 1h przed oknem jako baza interpolacji), zwraca
    `(samples, reading_counts, reason)`.
  - `_measured_today()` i szlak prognozy bilansu używają teraz tego
    samego odczytu DB — **bez** `async_get_history` i **bez**
    `statistics_during_period` (statystyki zostają wyłącznie jako
    fallback dla pojedynczej encji `strategy_home_energy_entity`).
- [`energy_balance.py`](custom_components/energy_plan/energy_balance.py):
  `hourly_from_samples()` przyjmuje **1 lub 5** liczników — pojedyncza
  kumulatywna encja (np. zaindeksowana statystyka) daje własne
  godzinowe przyrosty (ujemne odrzucane).
- Nowy atrybut `forecast_reason` — nazwuje przyczynę pustej linii
  prognozy (np. `no readings: pv=sensor.…`, `balance empty; fallback to
  sensor.…`), podobnie jak `measured_reason`.
- Quality: `pytest` 76 testów (nowe: pojedynczy licznik w
  `hourly_from_samples`); `ruff check` 0 błędów.
- Dashboardy: jedyny przykładowy pulpit to
  [`dashboards/energyplan_lovelace_strategia_v6.yaml`](dashboards/energyplan_lovelace_strategia_v6.yaml);
  usunięto starsze warianty (v4/v5, stage1, diagnostic, market_prices,
  energy_plan_example oraz `energyplan_lovelace_integrated.yaml`),
  dokumentacja (`dashboards/README.md`, `README.md`,
  `MARKET_CHART_NOTES.md`) odnosi się teraz wyłącznie do v6.

## 0.5.0-alpha.6 (2026-12-31)

Poprawki pól (diagnozowane po atrybutach `reason`/`measured_reason`
sensora `sensor.energyplan_forecast_home_consumption`):

- `reason: statistics_during_period() missing 2 required positional
  arguments: 'units' and 'types'` — wywołanie odbite w locie od sygnatury
  (patrz [`recorder_history.py`](custom_components/energy_plan/recorder_history.py)).
- `measured_reason: history: ImportError: cannot import name
  'async_get_history'` — pierwsza próba przeszła na publiczną
  `async_get_significant_states`; w alpha.7 okazywało się, że w buildzie
  pola nie ma jej ani w formie modułowej, ani metody, więc szlaki bilansu
  odczytują stany liczników bezpośrednio z bazy Recordera (patrz alpha.7);
  wiersze normalizuje `parse_history_states()`.
- `reason: 'NoneType' object is not iterable` — brak statystyki (wartość
  `None` z `statistics_during_period`) nie jest już błędem; czytany jako
  „brak danych".
- Awaria ścieżki statystyk nie usuwa już zmierzonego bilansu liczników
  (`measured_points`/`measured_total_kwh` pozostają na wykresie).
- Wiersze z historii mają znaczniki naiwne w czasie lokalnym HA; są kotwiczone
  do strefy HA (`dt_util.get_default_time_zone()`) przed okienkową interpolacją,
  więc nie rzucają `TypeError: can't compare offset-naive and offset-aware`.
- Quality: `pytest` 75 testów (nowe: sygnatura statystyk ×3,
  `parse_history_states` ×4); `ruff check` 0 błędów.

## 0.5.0-alpha.5 (2026-12-30)

- Strategy: decyzja ekonomiczna na jutro (ładowanie z sieci vs sprzedaż
  nadwyżki PV). Nowe, czyste funkcje w [`strategy.py`](custom_components/energy_plan/strategy.py):
  - `effective_capped_price()` — cena efektywna z limitem MAX (miesięczny cap
    brutto ogranicza koszt sprzedaży; cena godzinowa = średnia ważona
    `min(cena, cap)` i nigdy nie przekracza cen bez capu).
  - `economic_decision()` — werdykt fail-closed: porównuje koszt ładowania
    (cena efektywna / η + degradacja) z wartością rozładowania (cena szczytu
    jutra) oraz wartość eksportu (średnia RCE jutra) z wartością nadwyżki w
    baterii. Zwraca `hold` przy brakach lub niepoprawnych danych (SOC,
    pojemność, efektywność). Wszystkie ceny brutto PLN/kWh.
- [`StrategyScheduleSensor`](custom_components/energy_plan/sensor.py): do planu
  dodał jutrzejsze ceny, średnią RCE jutra (wartość eksportu), limit MAX, oraz
  pełny werdykt ekonomiczny w atrybucie `economic`; słucha teraz też koordynatora
  RCE (wcześniej tylko TGE + Open-Meteo PV).
- [`StrategySensor`](custom_components/energy_plan/sensor.py): zamiast
  niekompletnego stuba `decide()` **lustruje** atrybuty
  `strategy_schedule` (jedyne źródło prawdy) i aktualizuje się natychmiast po
  zmianie tego sensora (listener stanu), nie czekając na godzinny tick. Stany:
  `status`=planer, `pv`=nadwyżka, `battery`=ładuj siecią, `dhw`/`heat`=boost/hold.
- [`HomeForecastSensor`](custom_components/energy_plan/sensor.py): stan i
  atrybut `measured_points` to **zmierzone dziś** domowe zużycie — bilans 5
  liczników (import − export + PV − charge + discharge) liczony z historii
  stanów przez nowy, czysty
  `hourly_from_samples()` w [`energy_balance.py`](custom_components/energy_plan/energy_balance.py);
  działa bez włączonych long-term statistics (liczniki interpolowane liniowo
  w granicach godzin, nigdy ekstrapolowane — brak odczytu = brak godziny).
  Odczyty pobierane przez publiczny API `async_get_significant_states`
  (`get_history()` z fallbackiem do funkcji modułowej i odbiciem opcjonalnego
  `end_time`); surowe wiersze normalizuje `parse_history_states()` (dict lub
  obiekty ORM, atrybuty jako JSON albo dict, znaczniki naiwne w czasie
  lokalnym HA lub aware). Wynik nie jest usuwany przy awarii ścieżki
  statystyk, a atrybut `measured_reason` nazwuje dokładną przyczynę pustki
  (`history: …`, `no readings: …`, `readings ok … but no complete hours`).
  Prognoza (ta sama godzina tydzień wcześniej z `calculate_hourly_home()` na
  statystykach) pozostaje w atrybutach `points`/`coverage`; pojedyncza
  statystyka `strategy_home_energy_entity` jest fallbackiem, a atrybuty
  `per_source` i `reason` pokazują, który licznik nie zwraca danych.
- Dashboard v6: karta „Dziś — zużycie domu” pokazuje teraz **dwa szeregi** —
  słupki zmierzonego zużycia (do teraz) i linię prognozy na resztę dnia.
- [`recorder_history.py`](custom_components/energy_plan/recorder_history.py):
  - `_candidate_statistic_ids()` — podana encja jest próbowana także jako
    auto-statystyka (`.total`, `.energy`, `.sum`), więc konfiguracja przyjmuje
    i statystykę, i encję, którą ją obejmuje.
  - `statistics_during_period()` — wywołanie odbite w locie od sygnatury
    funkcji (`_statistic_tail_kwargs()`): w zależności od wersji HA domagana
    jest inna lista ogonowych argumentów (`units`/`types` albo
    `units`/`statistic_types`, albo żadna). Poprzednia „stabilna" forma
    5-argumentowa rzucała na polu `TypeError: missing 2 required positional
    arguments: 'units' and 'types'`; normalizator i tak wymaga `change`,
    więc pozostałe typy są traktowane jako brak danych.
  - Brak danych statystyki zwracany przez HA jako `None` nie jest już
    bledem `rows.extend(None)` — pusty wynik to po prostu „brak danych".
- Dashboard v6 [`dashboards/energyplan_lovelace_strategia_v6.yaml`](dashboards/energyplan_lovelace_strategia_v6.yaml):
  widok „dziś + jutro” — bieżące ceny, prognoza zużycia (godzina z tydzień
  wcześniej), cena vs nadwyżka PV na jutro, werdykt ekonomiczny i akcje baterii.
  Poprawiono nieważny `span.start: tomorrow` oraz brakujący znak offsetu
  (`offset: 1d` → `offset: '+1d'`) w kartach „Jutro” (apexcharts-card v3.2.0
  wymaga, by `span.offset` zaczynał się od `+` lub `-`; `graph_span: 1d`
  zaczyna się od jutra), zdjęto niestandardowy `include_in_legend` z `yaxis`,
  a `data_generator` kart jutra działa obronnie, gdy atrybut `tomorrow_date`
  jeszcze nie istnieje.
- Migracja rejestrów: przy uruchomieniu platformy [`sensor.py`](custom_components/energy_plan/sensor.py)
  jednorazowo przekazuje stare, nazwane `entity_id` (np. `sensor.strategy_schedule`,
  utworzone przez wcześniejsze wersje) na stabilne `sensor.energyplan_*` po
  `unique_id`; HA automatycznie aktualizuje odnośniki w dashboardach,
  automatyzacjach i szablonach.
- Testy: [`tests/test_economic_decision.py`](tests/test_economic_decision.py)
  (11 testów: hold przy brakach, sprzedaż vs magazynowanie, cap, SOC pełne,
  niepoprawne dane, kandydackie ID statystyk).
- Quality: `pytest` 65 testów; `ruff check` 0 błędów. (Stan na alpha.5;
  wersje alpha.6+ widne wyżej.)

## 0.5.0-alpha.4 (2026-12-30)

- P1: koordynatory TGE/RCE/Open-Meteo PV są rejestrowane w HA i odświeżają się
  cyklicznie zamiast raz przy starcie. Implementacja weryfikowana przeciw
  źródłowi `DataUpdateCoordinator` (HA core 2023.1–2025.6):
  - `async_add_to_hass()` rejestruje listener `async_add_listener` — to
    pierwszy listener startuje wewnętrzny poller koordynatora
    (`update_interval` 30 min / 30 min / 1 h); jednorazowy `async_refresh()`
    pozostaje w `async_setup_entry`, więc nie ma podwójnego pierwszego pobrania.
  - Listener `_keep_polling()` przyjmuje **zero argumentów** — HA wywołuje
    update callbacks jako `update_callback()` bez parametrów; poprzednia
    sygnatura `(self, coordinator)` rzucałaby `TypeError` przy każdym
    odświeżeniu z danymi.
  - `async_shutdown()` najpierw zapisuje cache `Store` (TGE/RCE), odłącza
    listener, a na końcu wywołuje `super().async_shutdown()` — bez tego
    `_shutdown_requested` nigdy by nie wstawił, a wewnętrzny timer i
    debouncer pollera nie zostałyby odwołane. Metoda jest idempotentna,
    bo HA wywołuje ją drugi raz przez `config_entry.async_on_unload`
    zarejestrowany automatycznie w `DataUpdateCoordinator.__init__`.
  - `async_unload_entry` wywołuje `async_shutdown()` wszystkich trzech
    koordynatorów przed `journal.async_stop()` (journal trzyma listenery
    na koordynatorach).
- Quality: `ruff check` (E/W/F/I/B/UP/SIM, policy w `pyproject.toml`)
  0 błędów; `pytest` 50 testów, w tym 4 nowe testy regresji
  [`tests/test_coordinator_lifecycle.py`](tests/test_coordinator_lifecycle.py)
  (AST) zamrażające kontrakt: sygnatura `_keep_polling()`,
  `super().async_shutdown()`, rejestracja listenera i kolejność teardownu w
  `__init__.py`; `validate_tariffs.py` 7 sales + 5 distribution.

## 0.5.0-alpha.3 (2026-12-30, wycofany — setup entries nie startował)

- P1: koordynatory TGE/RCE/Open-Meteo PV są rejestrowane w HA (`async_add_to_hass`)
  — ceny, RCE i prognoza PV odświeżają się cyklicznie zamiast raz przy starcie;
  `async_unload_entry` wywołuje `async_shutdown` koordynatorów (zapis cache) przed stopem journala.
  **Uwaga:** ta wersja wywoływała metody, których `DataUpdateCoordinator` nie
  posiada — zamknięta przez 0.5.0-alpha.4.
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
