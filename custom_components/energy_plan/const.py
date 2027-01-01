"""Canonical configuration key catalog for the EnergyPlan integration.

Every config key is registered in ``CONFIG_KEYS`` exactly once, together
with the data category it belongs to, where the value comes from
(pochodzenie) and who consumes it (cel/konsument).  See tasks/16 and
docs/ARCHITECTURE.md ("Kanoniczny katalog kluczy konfiguracji").

Raw ``config.get('literal')`` calls with ad-hoc defaults are forbidden
outside this module; consumers must use ``config_value()`` so that legacy
aliases and default values live in a single place.
"""

DOMAIN = "energy_plan"

# ---------------------------------------------------------------------------
# Category names (used by wizard sections, sensor `data_category`,
# docs and the data-health sensor).
# ---------------------------------------------------------------------------
CAT_METER = "meter"            # 1. Produkcja i zużycie + historia domu
CAT_TARIFF = "tariff"          # 2. Taryfy
CAT_SETTLEMENT = "settlement"  # 3. Rozliczenie i opłaty
CAT_PV = "pv"                  # 4. PV i meteo
CAT_BATTERY = "battery"        # 5. Magazyn
CAT_STRATEGY = "strategy"      # 6. Dom i strategia

# ---------------------------------------------------------------------------
# Registry: key -> (category, origin, purpose, consumers)
#   category : one of the CAT_* data categories
#   origin   : where the value comes from (HA entity / user contract /
#              external feed / tariff catalog / module default)
#   purpose  : what the value is used for
#   consumers: code modules that read the key (billing, strategy, ...)
# ---------------------------------------------------------------------------
CONFIG_KEYS = {
    # 1. Metering (production and consumption + house history)
    "grid_import_energy_sensor": (CAT_METER, "HA entity",
        "licznik importu z sieci (kWh, cumulative)", "journal, billing, home_forecast"),
    "grid_export_energy_sensor": (CAT_METER, "HA entity",
        "licznik eksportu do sieci (kWh, cumulative)", "journal, billing, home_forecast"),
    "strategy_pv_energy_entity": (CAT_METER, "HA entity",
        "pomiar uzysku PV (kWh, cumulative)", "home_forecast, forecast_accuracy"),
    "strategy_battery_charge_entity": (CAT_METER, "HA entity",
        "pomiar ładowania magazynu (kWh, cumulative)", "home_forecast"),
    "strategy_battery_discharge_entity": (CAT_METER, "HA entity",
        "pomiar rozładowywania magazynu (kWh, cumulative)", "home_forecast"),
    "tge_fixing_i_entity": (CAT_METER, "HA entity (opcjonalne)",
        "alternatywne źródło ceny TGE Fixing I", "tge_coordinator"),
    # 2. Tariffs
    "sales_provider": (CAT_TARIFF, "katalog taryf", "dostawca energii", "billing"),
    "sales_tariff": (CAT_TARIFF, "katalog taryf", "taryfa sprzedażowa", "billing, strategy, market chart"),
    "distribution_provider": (CAT_TARIFF, "katalog taryf", "operator dystrybucji", "billing"),
    "distribution_tariff": (CAT_TARIFF, "katalog taryf", "taryfa dystrybucyjna", "billing, strategy, market chart"),
    # 3. Settlement and fees
    "settlement_model": (CAT_SETTLEMENT, "umowa użytkownika",
        "model rozliczenia (none/net_metering/net_billing_*)", "billing, settlement"),
    "net_metering_ratio": (CAT_SETTLEMENT, "umowa (opust)",
        "wskaźnik opustu net-metering", "settlement"),
    "vat_percent": (CAT_SETTLEMENT, "umowa", "stawka VAT", "billing, strategy, market chart"),
    "sales_fixed_monthly_net": (CAT_SETTLEMENT, "umowa",
        "stała opłata sprzedażowa PLN/miesiąc", "billing"),
    "distribution_fixed_monthly_net": (CAT_SETTLEMENT, "umowa",
        "stała opłata dystrybucyjna PLN/miesiąc", "billing"),
    "additional_variable_fees_net_per_kwh": (CAT_SETTLEMENT, "umowa",
        "dodatkowe opłaty zmienne PLN/kWh", "billing, strategy, market chart"),
    "export_uplift_net_per_kwh": (CAT_SETTLEMENT, "umowa",
        "premia za eksport PLN/kWh (net-billing)", "billing, market chart"),
    "dynamic_markup_net_per_kwh": (CAT_SETTLEMENT, "umowa dynamiczna",
        "marża na TGE Fixing I PLN/kWh (netto)", "billing, strategy, market chart"),
    "dynamic_max_weighted_cap_net_per_kwh": (CAT_SETTLEMENT, "umowa dynamiczna",
        "cap maksymalnej ważnej ceny PLN/kWh (netto)", "billing, strategy"),
    "dynamic_sales_monthly_net": (CAT_SETTLEMENT, "umowa dynamiczna",
        "miesięczna stała składka umowy dynamicznej PLN (netto)", "billing"),
    "dynamic_contract_valid_from": (CAT_SETTLEMENT, "umowa dynamiczna",
        "data wejścia w życie stawki dynamicznej", "billing, strategy"),
    "dynamic_contract_verified": (CAT_SETTLEMENT, "umowa dynamiczna",
        "akceptacja warunków umowy (wymagana dla dynamicznej)", "billing"),
    "opening_kwh": (CAT_SETTLEMENT, "umowa (stan początkowy)",
        "saldo energii otwarcia okresu, kWh", "settlement"),
    "opening_deposit": (CAT_SETTLEMENT, "umowa (stan początkowy)",
        "depozyt otwarcia okresu, PLN", "billing"),
    "deposit_factor": (CAT_SETTLEMENT, "umowa",
        "współczynnik depozytu (net->gross)", "billing"),
    # 4. PV and weather
    "strategy_pv_peak_kwp": (CAT_PV, "instalacja PV",
        "moc szczytowa instalacji PV, kWp", "open_meteo_pv, strategy"),
    "strategy_pv_performance_ratio": (CAT_PV, "instalacja PV",
        "sprawność realna (PR) instalacji PV", "open_meteo_pv"),
    "strategy_pv_tilt_deg": (CAT_PV, "instalacja PV",
        "nachylenie paneli, stopnie", "open_meteo_pv, weather"),
    "strategy_pv_azimuth_deg": (CAT_PV, "instalacja PV",
        "azymut paneli, stopnie", "open_meteo_pv, weather"),
    "strategy_pv_forecast_entity": (CAT_PV, "HA entity (opcjonalne)",
        "prognoza uzysku PV z zewnętrznego sensora (kWh/h)", "strategy"),
    "strategy_heat_pump_power_kw": (CAT_PV, "urządzenie (pompa ciepła)",
        "moc znamionowa pompy ciepła, kW", "strategy (heat model)"),
    "strategy_heat_pump_efficiency": (CAT_PV, "urządzenie (pompa ciepła)",
        "SCOP/COP pompy ciepła", "strategy (heat model)"),
    "strategy_building_heat_loss_w_k": (CAT_PV, "budynek",
        "mostek cieplny budynku, W/K", "strategy (heat model)"),
    # 5. Battery storage
    "strategy_soc_entity": (CAT_BATTERY, "HA entity",
        "poziom naładowania magazynu, %", "strategy, economic_decision"),
    "strategy_battery_capacity_kwh": (CAT_BATTERY, "urządzenie",
        "pojemność magazynu, kWh", "strategy"),
    "battery_roundtrip_efficiency": (CAT_BATTERY, "urządzenie",
        "sprawność round-trip magazynu", "strategy, economic_decision"),
    "battery_degradation_pln_kwh": (CAT_BATTERY, "urządzenie (ekonomiczne)",
        "koszt degradacji cykli, PLN/kWh", "strategy, economic_decision"),
    # 6. House and strategy
    "strategy_home_energy_entity": (CAT_STRATEGY, "HA entity (opcjonalne)",
        "zużycie domu, kWh (fallback prognozy; primary = bilans liczników)", "home_forecast"),
    "strategy_dhw_day_hours": (CAT_STRATEGY, "preferencje użytkownika",
        "liczba godzin boostu CWU w dzień", "strategy"),
    "strategy_dhw_night_hours": (CAT_STRATEGY, "preferencje użytkownika",
        "liczba godzin boostu CWU w nocy", "strategy"),
    "strategy_heat_day_hours": (CAT_STRATEGY, "preferencje użytkownika",
        "liczba godzin boostu ogrzewania w dzień", "strategy"),
    "strategy_heat_night_hours": (CAT_STRATEGY, "preferencje użytkownika",
        "liczba godzin boostu ogrzewania w nocy", "strategy"),
}

# ---------------------------------------------------------------------------
# Legacy aliases: canonical key -> keys written by pre-v0.5 entries.
# Read-only: canonical keys are always preferred; legacy values are used
# only when the canonical key is absent (or falsy) in the entry.
# ---------------------------------------------------------------------------
LEGACY_ALIASES = {
    "grid_import_energy_sensor": ("import_energy_entity", "grid_import_entity",
                                  "import_sensor", "import_entity"),
    "grid_export_energy_sensor": ("export_energy_entity", "grid_export_entity",
                                  "export_sensor", "export_entity"),
    "settlement_model": ("settlement_mode",),
    "net_metering_ratio": ("opust_factor",),
    "dynamic_markup_net_per_kwh": ("dynamic_markup_net",),
    # NOTE: the legacy `dynamic_cap_gross` is deliberately NOT aliased here:
    # it already stores a GROSS value, whereas the canonical cap key is NET.
    # Aliasing it would apply VAT twice. live.py keeps explicit gross handling.
    "sales_tariff": ("sales_tariff_id",),
    "distribution_tariff": ("distribution_tariff_id",),
}

# ---------------------------------------------------------------------------
# Defaults (single source of truth; previously scattered across
# sensor.py / live.py / open_meteo_pv.py / config_flow.py).
# ---------------------------------------------------------------------------
DEFAULTS = {
    "settlement_model": "net_billing_1h",
    "net_metering_ratio": 0.7,
    "vat_percent": 23.0,
    "sales_fixed_monthly_net": 0.0,
    "distribution_fixed_monthly_net": 0.0,
    "additional_variable_fees_net_per_kwh": 0.0,
    "export_uplift_net_per_kwh": 0.0,
    "dynamic_markup_net_per_kwh": 0.0,
    "dynamic_max_weighted_cap_net_per_kwh": 0.0,
    "dynamic_sales_monthly_net": 0.0,
    "dynamic_contract_verified": False,
    "opening_kwh": 0.0,
    "opening_deposit": 0.0,
    "deposit_factor": 1.23,
    "strategy_pv_peak_kwp": 0.0,
    "strategy_pv_performance_ratio": 0.80,
    "strategy_pv_tilt_deg": 30.0,
    "strategy_pv_azimuth_deg": 0.0,
    "strategy_heat_pump_power_kw": 0.0,
    "strategy_heat_pump_efficiency": 3.0,
    "strategy_building_heat_loss_w_k": 0.0,
    "strategy_battery_capacity_kwh": 15.0,
    "battery_roundtrip_efficiency": 0.90,
    "battery_degradation_pln_kwh": 0.15,
    "strategy_dhw_day_hours": 1,
    "strategy_dhw_night_hours": 1,
    "strategy_heat_day_hours": 2,
    "strategy_heat_night_hours": 2,
}


def merge_opts(entry):
    """Return the merged view of an entry: ``data`` + ``options``."""
    return {**entry.data, **entry.options}


def config_value(config, key, default=None):
    """Read a config key canonically.

    Checks the canonical key first, then any legacy aliases from
    ``LEGACY_ALIASES``, then ``default`` (falls back to ``DEFAULTS``).
    A stored ``0`` / ``False`` is a real value, not "missing".
    """
    aliases = LEGACY_ALIASES.get(key, ())
    for candidate in (key,) + tuple(aliases):
        if candidate in config and config[candidate] is not None:
            return config[candidate]
    if default is not None:
        return default
    return DEFAULTS.get(key)


# ---------------------------------------------------------------------------
# Flat constants (kept for backward-compatible imports).  The strings are
# the canonical keys from CONFIG_KEYS above.
# ---------------------------------------------------------------------------
CONF_GRID_IMPORT = "grid_import_energy_sensor"
CONF_GRID_EXPORT = "grid_export_energy_sensor"
CONF_SETTLEMENT = "settlement_model"
CONF_NET_METERING_RATIO = "net_metering_ratio"
CONF_DYNAMIC_MARKUP = "dynamic_markup_net_per_kwh"
CONF_DYNAMIC_CAP = "dynamic_max_weighted_cap_net_per_kwh"
CONF_DYNAMIC_VERIFIED = "dynamic_contract_verified"
CONF_DYNAMIC_MONTHLY = "dynamic_sales_monthly_net"
CONF_DYNAMIC_VALID_FROM = "dynamic_contract_valid_from"
CONF_SALES_TARIFF = "sales_tariff"
CONF_DIST_TARIFF = "distribution_tariff"
CONF_VAT = "vat_percent"
CONF_SALES_FIXED = "sales_fixed_monthly_net"
CONF_DIST_FIXED = "distribution_fixed_monthly_net"
CONF_EXTRA_FEES = "additional_variable_fees_net_per_kwh"
CONF_EXPORT_UPLIFT = "export_uplift_net_per_kwh"
CONF_OPENING_KWH = "opening_kwh"
CONF_OPENING_DEPOSIT = "opening_deposit"
CONF_DEPOSIT_FACTOR = "deposit_factor"
CONF_PV_KWP = "strategy_pv_peak_kwp"
CONF_PV_PR = "strategy_pv_performance_ratio"
CONF_PV_TILT = "strategy_pv_tilt_deg"
CONF_PV_AZIMUTH = "strategy_pv_azimuth_deg"
CONF_PV_FORECAST_ENTITY = "strategy_pv_forecast_entity"
CONF_PV_ENERGY_ENTITY = "strategy_pv_energy_entity"
CONF_HEAT_PUMP_POWER_KW = "strategy_heat_pump_power_kw"
CONF_HEAT_PUMP_EFFICIENCY = "strategy_heat_pump_efficiency"
CONF_HEAT_LOSS_W_K = "strategy_building_heat_loss_w_k"
CONF_SOC_ENTITY = "strategy_soc_entity"
CONF_BATTERY_CAPACITY = "strategy_battery_capacity_kwh"
CONF_BATTERY_EFFICIENCY = "battery_roundtrip_efficiency"
CONF_BATTERY_DEGRADATION = "battery_degradation_pln_kwh"
CONF_BATTERY_CHARGE = "strategy_battery_charge_entity"
CONF_BATTERY_DISCHARGE = "strategy_battery_discharge_entity"
CONF_HOME_ENERGY = "strategy_home_energy_entity"
CONF_DHW_DAY = "strategy_dhw_day_hours"
CONF_DHW_NIGHT = "strategy_dhw_night_hours"
CONF_HEAT_DAY = "strategy_heat_day_hours"
CONF_HEAT_NIGHT = "strategy_heat_night_hours"
# Legacy keys, kept for reading pre-v0.5 entries (fallback only, never written).
CONF_IMPORT = "import_entity"
CONF_EXPORT = "export_entity"
CONF_SALES = "sales_tariff"
CONF_DISTRIBUTION = "distribution_tariff"
DEFAULT_VAT = 23.0


# ---------------------------------------------------------------------------
# Sensor catalog (task 19): suffix -> (category, source, purpose).
# ``source`` is the *default* data origin; a sensor's runtime attributes may
# override it (e.g. forecast_home_consumption reports the actually-used
# source). The table must stay 1:1 with docs/ARCHITECTURE.md §4 and with the
# classes in sensor.py — enforced by tests/test_docs_sync.py.
# ---------------------------------------------------------------------------
SENSOR_CATALOG = {
    # --- 1. Produkcja i zużycie (liczniki, bilans domu, rozliczenie) ---
    "source_import_entity": ("consumption", "config (encja licznika importu)",
                             "kontrola dostępności licznika importu"),
    "source_export_entity": ("consumption", "config (encja licznika eksportu)",
                             "kontrola dostępności licznika eksportu"),
    "settlement_status": ("consumption", "LiveJournal (próbki 15-min liczników) + config",
                          "stan rozliczenia prosumenta (opust / net-billing)"),
    "settlement_import": ("consumption", "LiveJournal (próbki 15-min liczników)",
                          "dzienny import do sieci [kWh]"),
    "settlement_export": ("consumption", "LiveJournal (próbki 15-min liczników)",
                          "dzienny eksport do sieci [kWh]"),
    "settlement_credit": ("consumption", "LiveJournal + PSE RCE (cena eksportu)",
                          "dzienny kredyt z opustu / net-billing [PLN]"),
    "forecast_home_consumption": ("consumption", "Recorder: bilans 5 liczników (fallback: statystyka)",
                                  "zmierzony + prognozowany zużycie domu [kWh]"),
    # --- 2. Ceny (rynkowe i bieżące) ---
    "price_sales": ("price", "katalog taryf + config (+ TGE przy taryfie dynamicznej)",
                    "bieżąca cena zakupu energii brutto [PLN/kWh]"),
    "price_distribution": ("price", "katalog taryf + config",
                           "bieżąca cena dystrybucji brutto [PLN/kWh]"),
    "price_total": ("price", "katalog taryf + config (+ TGE przy taryfie dynamicznej)",
                    "połączona cena zmienna brutto [PLN/kWh]"),
    "tge_fixing_i_today": ("price", "TGE RDN Fixing I",
                          "cena rynkowa bieżącej godziny [PLN/kWh]"),
    "tge_fixing_i_tomorrow": ("price", "TGE RDN Fixing I",
                              "średnia dzienna cen rynkowych na jutro [PLN/kWh]"),
    "pse_rce_current": ("price", "PSE API rce-pln",
                       "bieżąca cena referencyjna eksportu [PLN/MWh]"),
    "pse_rce_tomorrow_average": ("price", "PSE API rce-pln",
                                "średnia RCE na jutro [PLN/MWh]"),
    "tge_three_days": ("price", "TGE RDN Fixing I",
                       "punkty cenowe wczoraj/dziś/jutro (wykres)"),
    "tge_source_status": ("price", "koordynator TGE (cache + błędy)",
                          "dostępność cen TGE dla dzisiejszego dnia"),
    "market_chart_data": ("price", "TGE Fixing I + PSE RCE + katalog taryf",
                          "serie cen rynkowych do wykresów Lovelace"),
    # --- 3. Taryfy (rozliczenie po taryfie z katalogu) ---
    "invoice_preview": ("tariff", "LiveJournal + katalog taryf + config",
                        "podgląd faktury do dziś [PLN]"),
    "invoice_main": ("tariff", "LiveJournal + katalog taryf (wersje historyczne) + config + select billing_month",
                     "miesięczna faktura główna [PLN]; miesiąc z select.energyplan_billing_month (task 26)"),
    "invoice_comparison": ("tariff", "LiveJournal + katalog taryf porównawczych (config) + select billing_month",
                           "faktura porównawcza — te same dane po innej parze taryf (task 26)"),
    # --- 4. Prognoza (meteo — task 22; PV — task 23) ---
    "weather_temperature_forecast": ("forecast", "open-meteo (shared WeatherCoordinator, task 22)",
                                     "prognoza temperatury na 3 dni — dane dla modelu pomp ciepła"),
    "weather_cloud_forecast": ("forecast", "open-meteo (shared WeatherCoordinator, task 22)",
                               "prognoza zachmurzenia na 3 dni — dane dla modelu PV i ciepła"),
    "pv_forecast_today": ("forecast", "Open-Meteo (clear-sky × zachmurzenie × kWp × PR)",
                          "prognoza uzysku PV na dziś [kWh]"),
    "pv_forecast_tomorrow": ("forecast", "Open-Meteo (clear-sky × zachmurzenie × kWp × PR)",
                             "prognoza uzysku PV na jutro [kWh]"),
    "pv_forecast_next_24h": ("forecast", "Open-Meteo (clear-sky × zachmurzenie × kWp × PR)",
                             "prognoza uzysku PV w ciągu 24 h [kWh]"),
    "pv_forecast_status": ("forecast", "koordynator Open-Meteo (stan fetch)",
                           "status pobierania prognozy PV"),
    "forecast_accuracy": ("forecast", "shadow log (strategy_schedule) + pomiar (liczniki/statystyki)",
                          "MAE prognoza vs pomiar (PV i dom) za ostatni pełny dzień; brak pomiaru = brak oceny"),
    # --- 5. Strategia (advisory, bez uprawnień do urządzeń) ---
    "strategy_status": ("strategy", "lustro strategy_schedule (planner)",
                        "status planera (fail-closed)"),
    "strategy_pv": ("strategy", "lustro strategy_schedule (planner)",
                    "zalecenie dla nadwyżki PV (advisory)"),
    "strategy_battery": ("strategy", "lustro strategy_schedule (planner)",
                         "zalecenie dla magazynu (advisory)"),
    "strategy_heat": ("strategy", "lustro strategy_schedule (planner)",
                      "okna boostu ogrzewania (advisory)"),
    "strategy_dhw": ("strategy", "lustro strategy_schedule (planner)",
                     "okna boostu CWU (advisory)"),
    "strategy_schedule": ("strategy", "TGE + RCE + katalog taryf + prognozy + config",
                          "pełny plan godzinowy (advisory)"),
    # --- 6. Metadane (stan źródeł danych, zad. 20) ---
    "data_health": ("metadata", "agregacja statusów (liczniki, TGE, RCE, taryfy, prognozy)",
                    "pojedynczy widok kompletności danych per kategoria"),
}
