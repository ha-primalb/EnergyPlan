"""EnergyPlan tariff-first configuration, nonblocking catalog access."""
from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .tariffs.validator import TariffError, load_catalog

DOMAIN = "energy_plan"
ROOT = Path(__file__).parent / "tariffs"
_LOGGER = logging.getLogger(__name__)
MODELS = {
    "none": "BRAK - bez instalacji PV",
    "net_metering": "Net-metering - opust",
    "net_billing_15min": "Net-billing 15 minut",
    "net_billing_1h": "Net-billing godzinowy",
}


def _read_catalog_sync(kind):
    """Runs ONLY in HA executor, never in the event loop. Raises TariffError."""
    return load_catalog(ROOT, kind)


def _dropdown(options):
    # Values are always strings. Labels are shown separately.
    return selector.SelectSelector(selector.SelectSelectorConfig(
        options=[selector.SelectOptionDict(value=str(k), label=str(v)) for k, v in options.items()],
        mode=selector.SelectSelectorMode.DROPDOWN,
    ))


def _choice(fields, key, choices, current):
    if not choices:
        return
    value = current.get(key)
    default = value if isinstance(value, str) and value in choices else next(iter(choices))
    fields[vol.Required(key, default=default)] = _dropdown(choices)


def _entity(fields, key, current, aliases=(), default=None):
    previous = current.get(key) or next((current.get(k) for k in aliases if current.get(k)), None) or default
    marker = vol.Optional(key, default=previous) if previous else vol.Optional(key)
    fields[marker] = selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor"))


class _Wizard:
    def _pv_forecast_default(self):
        """Prefer an existing entity with an actual parseable hourly kWh forecast."""
        from .pv_forecast import parse_pv_forecast
        matches = []
        for state in self.hass.states.async_all('sensor'):
            if 'forecast' not in state.entity_id and 'solar' not in state.entity_id:
                continue
            if parse_pv_forecast(state.attributes):
                matches.append(state.entity_id)
        return min(matches) if matches else None

    def _solarman_default(self, entity_id):
        """Suggest a Solarman entity only if it really exists in this HA."""
        return entity_id if self.hass.states.get(entity_id) is not None else None

    async def _ensure_catalog(self):
        """Load the same validated catalog as runtime; return an abort on error."""
        if not hasattr(self, "_catalogs"):
            try:
                self._catalogs = {
                    "sales": await self.hass.async_add_executor_job(_read_catalog_sync, "sales"),
                    "distribution": await self.hass.async_add_executor_job(_read_catalog_sync, "distribution"),
                }
            except TariffError as exc:
                _LOGGER.error("EnergyPlan: invalid tariff catalog: %s", exc)
                return self.async_abort(reason="invalid_catalog", description_placeholders={"detail": str(exc)})
        return None

    def _section(self, fields, key, title, purpose):
        """Static markdown header for one data category (task 17).

        The submitted value is filtered out in `_single` so the header keys
        never reach the config entry.
        """
        fields[vol.Optional(f"_md_{key}", default="")] = selector.MarkdownSelector(
            f"## {title}\n{purpose}")

    def _single_schema(self):
        """One-page editor grouped by data category (task 16/17).

        Six sections: 1. Taryfy i umowa, 2. Liczniki, 3. Rozliczenie i
        opłaty, 4. PV i meteo, 5. Magazyn, 6. Dom i strategia.
        """
        fields = {}
        # 1. Taryfy i umowa
        self._section(fields, "1_tariff", "1. Taryfy i umowa",
                      "Która taryfa sprzedażowa i dystrybucyjna oraz w jakim "
                      "modelu rozliczenia rozlicza faktura.")
        for kind in ("sales", "distribution"):
            catalog = self._catalogs[kind]
            providers = {"tauron": "TAURON" if kind == "sales" else "TAURON Dystrybucja"}
            if any("tauron" not in key.lower() for key in catalog):
                providers["example"] = "Inny / przykładowy"
            _choice(fields, f"{kind}_provider", providers, self._draft)
            choices = {key: item.get("name", key) for key, item in catalog.items()}
            _choice(fields, f"{kind}_tariff", choices, self._draft)
        _choice(fields, "settlement_model", MODELS, self._draft)

        # 2. Liczniki (produkcja i zużycie)
        self._section(fields, "2_meter", "2. Liczniki (produkcja i zużycie)",
                      "Cumulative kWh counters of the grid; every billing and "
                      "house-history value is derived from them.")
        _entity(fields, "grid_import_energy_sensor", self._draft, ("import_energy_entity", "grid_import_entity", "import_sensor", "import_entity"))
        _entity(fields, "grid_export_energy_sensor", self._draft, ("export_energy_entity", "grid_export_entity", "export_sensor", "export_entity"))

        # 3. Rozliczenie i opłaty
        self._section(fields, "3_settlement", "3. Rozliczenie i opłaty",
                      "Contract constants of the invoice: VAT, opust, fixed "
                      "fees, dynamic markup/cap and opening balances.")
        for key, default in (("dynamic_markup_net_per_kwh", 0), ("dynamic_sales_monthly_net", 0),
                              ("dynamic_max_weighted_cap_net_per_kwh", 0),
                              ("sales_fixed_monthly_net", 0), ("distribution_fixed_monthly_net", 0),
                              ("vat_percent", 23), ("net_metering_ratio", 0.8),
                              ("export_uplift_net_per_kwh", 0),
                              ("additional_variable_fees_net_per_kwh", 0),
                              ("opening_kwh", 0), ("opening_deposit", 0),
                              ("deposit_factor", 1.23)):
            fields[vol.Optional(key, default=self._draft.get(key, default))] = vol.All(
                vol.Coerce(float), vol.Range(min=0, max=100 if key == "vat_percent" else None))
        fields[vol.Optional("dynamic_contract_valid_from", default=self._draft.get("dynamic_contract_valid_from", ""))] = str
        # Contract-terms acknowledgement is stored in the entry (not purged), so
        # dynamic tariffs can pass the invoice preview verification.
        fields[vol.Optional("dynamic_contract_verified", default=bool(self._draft.get("dynamic_contract_verified", False)))] = selector.BooleanSelector()

        # 4. PV i meteo
        self._section(fields, "4_pv", "4. PV i meteo",
                      "PV installation parameters drive the hourly yield "
                      "forecast; heat-pump parameters drive the heating "
                      "demand forecast (both advisory).")
        _entity(fields, "strategy_pv_energy_entity", self._draft, default=self._solarman_default("sensor.inverter_total_pv_generation"))
        _entity(fields, "strategy_pv_forecast_entity", self._draft, default=self._pv_forecast_default())
        fields[vol.Optional("strategy_pv_peak_kwp", default=self._draft.get("strategy_pv_peak_kwp", 0.0))] = vol.Coerce(float)
        fields[vol.Optional("strategy_pv_performance_ratio", default=self._draft.get("strategy_pv_performance_ratio", 0.80))] = vol.Coerce(float)
        fields[vol.Optional("strategy_pv_tilt_deg", default=self._draft.get("strategy_pv_tilt_deg", 30.0))] = vol.All(vol.Coerce(float), vol.Range(min=0, max=90))
        fields[vol.Optional("strategy_pv_azimuth_deg", default=self._draft.get("strategy_pv_azimuth_deg", 0.0))] = vol.All(vol.Coerce(float), vol.Range(min=-180, max=180))
        for key, default, maximum in (("strategy_heat_pump_power_kw", 0.0, 200.0),
                                      ("strategy_heat_pump_efficiency", 3.0, 5.0),
                                      ("strategy_building_heat_loss_w_k", 0.0, 20000.0)):
            fields[vol.Optional(key, default=self._draft.get(key, default))] = vol.All(
                vol.Coerce(float), vol.Range(min=0, max=maximum))

        # 5. Magazyn
        self._section(fields, "5_battery", "5. Magazyn",
                      "Battery state and economics used by the strategy "
                      "(charge vs. export decision).")
        _entity(fields, "strategy_soc_entity", self._draft, default="sensor.inverter_battery")
        _entity(fields, "strategy_battery_charge_entity", self._draft, default=self._solarman_default("sensor.inverter_total_battery_charge"))
        _entity(fields, "strategy_battery_discharge_entity", self._draft, default=self._solarman_default("sensor.inverter_total_battery_discharge"))
        fields[vol.Optional("strategy_battery_capacity_kwh", default=self._draft.get("strategy_battery_capacity_kwh", 15))] = vol.All(vol.Coerce(float), vol.Range(min=0, max=1000))
        fields[vol.Optional("battery_roundtrip_efficiency", default=self._draft.get("battery_roundtrip_efficiency", 0.90))] = vol.All(vol.Coerce(float), vol.Range(min=0, max=1))
        fields[vol.Optional("battery_degradation_pln_kwh", default=self._draft.get("battery_degradation_pln_kwh", 0.15))] = vol.All(vol.Coerce(float), vol.Range(min=0))

        # 6. Dom i strategia
        self._section(fields, "6_strategy", "6. Dom i strategia",
                      "House consumption fallback and boost hour preferences "
                      "for the advisory strategy.")
        _entity(fields, "strategy_home_energy_entity", self._draft)
        for key, default, maximum in (("strategy_dhw_day_hours", 1, 16),
                                      ("strategy_dhw_night_hours", 1, 8),
                                      ("strategy_heat_day_hours", 2, 16),
                                      ("strategy_heat_night_hours", 2, 8)):
            fields[vol.Optional(key, default=self._draft.get(key, default))] = vol.All(
                vol.Coerce(float if key.endswith('kwh') else int), vol.Range(min=0, max=maximum))
        return vol.Schema(fields)

    async def _single(self, user_input):
        abort = await self._ensure_catalog()
        if abort is not None:
            return abort
        errors = {}
        if user_input is not None:
            for kind in ("sales", "distribution"):
                selected = user_input.get(f"{kind}_tariff")
                provider = user_input.get(f"{kind}_provider")
                if selected and provider and ("tauron" if "tauron" in selected.lower() else "example") != provider:
                    errors[f"{kind}_tariff"] = "invalid_input"
            sale = self._catalogs["sales"].get(user_input.get("sales_tariff"), {})
            if sale.get("pricing_model") == "dynamic_fixing_i":
                raw_date = user_input.get("dynamic_contract_valid_from", "")
                try:
                    date.fromisoformat(raw_date)
                except (TypeError, ValueError):
                    errors["dynamic_contract_valid_from"] = "invalid_input"
            if not errors:
                # Section headers are UI-only; they must never reach the entry.
                for key in [k for k in user_input if k.startswith("_md_")]:
                    user_input.pop(key, None)
                self._draft.update(user_input)
                return await self._finish()
        return self.async_show_form(step_id="single", data_schema=self._single_schema(), errors=errors)

    async def async_step_single(self, user_input=None):
        return await self._single(user_input)

class EnergyPlanConfigFlow(_Wizard, config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        self._draft = {}
        return await self._single(user_input)

    async def _finish(self):
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="EnergyPlan", data=self._draft)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return EnergyPlanOptionsFlow(config_entry)


class EnergyPlanOptionsFlow(_Wizard, config_entries.OptionsFlow):
    def __init__(self, config_entry):
        self._entry = config_entry
        self._draft = {**config_entry.data, **config_entry.options}

    async def async_step_init(self, user_input=None):
        return await self._single(user_input)

    async def _finish(self):
        for new, old_keys in (
            ("grid_import_energy_sensor", ("import_energy_entity", "grid_import_entity", "import_sensor")),
            ("grid_export_energy_sensor", ("export_energy_entity", "grid_export_entity", "export_sensor")),
        ):
            if new in self._draft:
                for old in old_keys:
                    if old in self._entry.data or old in self._entry.options:
                        self._draft[old] = self._draft[new]
        # Comparison tariff selection was removed (task 08); drop stale keys so
        # the options entry stays consistent with the one-page wizard.
        for key in ("comparison_sales_provider", "comparison_sales_tariff",
                    "comparison_distribution_provider", "comparison_distribution_tariff"):
            self._draft.pop(key, None)
        return self.async_create_entry(title="", data=self._draft)
