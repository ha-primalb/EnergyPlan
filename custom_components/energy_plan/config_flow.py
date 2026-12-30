"""EnergyPlan tariff-first configuration, nonblocking catalog access."""
from __future__ import annotations

import json
import logging
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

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
    """Runs ONLY in HA executor, never in the event loop."""
    catalog = {}
    for path in sorted((ROOT / kind).glob("*.json")):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            if item.get("kind") == kind and isinstance(item.get("id"), str):
                catalog[item["id"]] = item
        except (OSError, ValueError, TypeError) as exc:
            _LOGGER.warning("Skipping tariff %s: %s", path, exc)
    return catalog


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


def _number(value):
    try:
        n = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise vol.Invalid("Niepoprawna liczba") from exc
    if not n.is_finite() or n < 0:
        raise vol.Invalid("Wymagana liczba nieujemna")
    return float(n)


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
        return sorted(matches)[0] if matches else None

    def _solarman_default(self, entity_id):
        """Suggest a Solarman entity only if it really exists in this HA."""
        return entity_id if self.hass.states.get(entity_id) is not None else None

    async def _ensure_catalog(self):
        if not hasattr(self, "_catalogs"):
            self._catalogs = {
                "sales": await self.hass.async_add_executor_job(_read_catalog_sync, "sales"),
                "distribution": await self.hass.async_add_executor_job(_read_catalog_sync, "distribution"),
            }

    def _single_schema(self):
        """One-page editor for data sources, primary and comparison tariffs."""
        fields = {}
        for key, default in (("battery_degradation_pln_kwh", 0.15),
                             ("battery_roundtrip_efficiency", 0.90),
                             ("export_uplift_net_per_kwh", 0),
                             ("additional_variable_fees_net_per_kwh", 0)):
            fields[vol.Optional(key, default=self._draft.get(key, default))] = vol.All(
                vol.Coerce(float), vol.Range(min=0, max=1 if key == "battery_roundtrip_efficiency" else None))

        for kind in ("sales", "distribution"):
            catalog = self._catalogs[kind]
            providers = {"tauron": "TAURON" if kind == "sales" else "TAURON Dystrybucja"}
            if any("tauron" not in key.lower() for key in catalog):
                providers["example"] = "Inny / przykładowy"
            _choice(fields, f"{kind}_provider", providers, self._draft)
            choices = {key: item.get("name", key) for key, item in catalog.items()}
            _choice(fields, f"{kind}_tariff", choices, self._draft)
            _choice(fields, f"comparison_{kind}_provider", {"none": "Brak porównania", **providers}, self._draft)
            _choice(fields, f"comparison_{kind}_tariff", {"none": "Brak porównania", **choices}, self._draft)
        _choice(fields, "settlement_model", MODELS, self._draft)
        _entity(fields, "grid_import_energy_sensor", self._draft, ("import_energy_entity", "grid_import_entity", "import_sensor", "import_entity"))
        _entity(fields, "grid_export_energy_sensor", self._draft, ("export_energy_entity", "grid_export_entity", "export_sensor", "export_entity"))
        _entity(fields, "strategy_soc_entity", self._draft, default="sensor.inverter_battery")
        _entity(fields, "strategy_pv_energy_entity", self._draft, default=self._solarman_default("sensor.inverter_total_pv_generation"))
        _entity(fields, "strategy_battery_charge_entity", self._draft, default=self._solarman_default("sensor.inverter_total_battery_charge"))
        _entity(fields, "strategy_battery_discharge_entity", self._draft, default=self._solarman_default("sensor.inverter_total_battery_discharge"))
        _entity(fields, "strategy_home_energy_entity", self._draft)
        _entity(fields, "strategy_pv_forecast_entity", self._draft, default=self._pv_forecast_default())
        fields[vol.Optional("strategy_pv_peak_kwp", default=self._draft.get("strategy_pv_peak_kwp", 0.0))] = vol.Coerce(float)
        fields[vol.Optional("strategy_pv_performance_ratio", default=self._draft.get("strategy_pv_performance_ratio", 0.80))] = vol.Coerce(float)
        fields[vol.Optional("strategy_pv_tilt_deg", default=self._draft.get("strategy_pv_tilt_deg", 30.0))] = vol.All(vol.Coerce(float), vol.Range(min=0, max=90))
        fields[vol.Optional("strategy_pv_azimuth_deg", default=self._draft.get("strategy_pv_azimuth_deg", 0.0))] = vol.All(vol.Coerce(float), vol.Range(min=-180, max=180))
        for key, default, maximum in (("strategy_battery_capacity_kwh", 15, 1000),
                                      ("strategy_dhw_day_hours", 1, 16),
                                      ("strategy_dhw_night_hours", 1, 8),
                                      ("strategy_heat_day_hours", 2, 16),
                                      ("strategy_heat_night_hours", 2, 8)):
            fields[vol.Optional(key, default=self._draft.get(key, default))] = vol.All(
                vol.Coerce(float if key.endswith('kwh') else int), vol.Range(min=0, max=maximum))

        for key, default in (("dynamic_markup_net_per_kwh", 0), ("dynamic_sales_monthly_net", 0),
                             ("dynamic_max_weighted_cap_net_per_kwh", 0),
                             ("sales_fixed_monthly_net", 0), ("distribution_fixed_monthly_net", 0),
                             ("vat_percent", 23), ("net_metering_ratio", 0.8)):
            fields[vol.Optional(key, default=self._draft.get(key, default))] = vol.All(
                vol.Coerce(float), vol.Range(min=0, max=100 if key == "vat_percent" else None))
        fields[vol.Optional("dynamic_contract_valid_from", default=self._draft.get("dynamic_contract_valid_from", ""))] = str
        return vol.Schema(fields)

    async def _single(self, user_input):
        await self._ensure_catalog()
        errors = {}
        if user_input is not None:
            for kind in ("sales", "distribution"):
                selected = user_input.get(f"{kind}_tariff")
                provider = user_input.get(f"{kind}_provider")
                if selected and provider and ("tauron" if "tauron" in selected.lower() else "example") != provider:
                    errors[f"{kind}_tariff"] = "invalid_input"
                comparison = user_input.get(f"comparison_{kind}_tariff", "none")
                cp = user_input.get(f"comparison_{kind}_provider", "none")
                if comparison != "none" and ("tauron" if "tauron" in comparison.lower() else "example") != cp:
                    errors[f"comparison_{kind}_tariff"] = "invalid_input"
            sale = self._catalogs["sales"].get(user_input.get("sales_tariff"), {})
            if sale.get("pricing_model") == "dynamic_fixing_i":
                raw_date = user_input.get("dynamic_contract_valid_from", "")
                try:
                    date.fromisoformat(raw_date)
                except (TypeError, ValueError):
                    errors["dynamic_contract_valid_from"] = "invalid_input"
            if not errors:
                self._draft.update(user_input)
                return await self._finish()
        return self.async_show_form(step_id="single", data_schema=self._single_schema(), errors=errors)

    async def async_step_single(self, user_input=None):
        return await self._single(user_input)

    def _provider_schema(self):
        fields = {}
        for kind, key in (("sales", "sales_provider"), ("distribution", "distribution_provider")):
            providers = {"tauron": "TAURON" if kind == "sales" else "TAURON Dystrybucja"}
            # Include provider IDs inferred from legacy catalogs for compatibility.
            for item in self._catalogs[kind].values():
                pid = "tauron" if "tauron" in item.get("id", "").lower() else "example"
                providers.setdefault(pid, "Example / other" if pid == "example" else "TAURON")
            _choice(fields, key, providers, self._draft)
        return vol.Schema(fields)

    async def _providers(self, user_input):
        await self._ensure_catalog()
        if user_input is not None:
            self._draft.update(user_input)
            return await self._tariffs(None)
        return self.async_show_form(step_id="providers", data_schema=self._provider_schema())

    async def async_step_providers(self, user_input=None):
        return await self._single(user_input)

    def _tariff_schema(self):
        fields = {}
        for kind, key in (("sales", "sales_tariff"), ("distribution", "distribution_tariff")):
            provider = self._draft.get(f"{kind}_provider", "tauron")
            choices = {k: v.get("name", k) for k, v in self._catalogs[kind].items()
                       if ("tauron" if "tauron" in k.lower() else "example") == provider}
            _choice(fields, key, choices, self._draft)
        _choice(fields, "settlement_model", MODELS, self._draft)
        return vol.Schema(fields)

    def _detail_schema(self):
        sale = self._catalogs["sales"].get(self._draft.get("sales_tariff"), {})
        dist = self._catalogs["distribution"].get(self._draft.get("distribution_tariff"), {})
        fields = {}
        if sale.get("pricing_model") == "dynamic_fixing_i":
            for key in ("dynamic_markup_net_per_kwh", "dynamic_sales_monthly_net"):
                fields[vol.Required(key, default=self._draft.get(key, 0))] = vol.All(vol.Coerce(float), vol.Range(min=0))
            fields[vol.Required("dynamic_contract_valid_from", default=self._draft.get("dynamic_contract_valid_from", ""))] = str
            if "max" in str(sale.get("id", "")).lower():
                key = "dynamic_max_weighted_cap_net_per_kwh"
                fields[vol.Required(key, default=self._draft.get(key, 0))] = vol.All(vol.Coerce(float), vol.Range(min=0))
        else:
            key = "sales_fixed_monthly_net"
            fields[vol.Optional(key, default=self._draft.get(key, sale.get("fixed_monthly_net", 0)))] = vol.All(vol.Coerce(float), vol.Range(min=0))
        key = "distribution_fixed_monthly_net"
        fields[vol.Optional(key, default=self._draft.get(key, dist.get("fixed_monthly_net", 0)))] = vol.All(vol.Coerce(float), vol.Range(min=0))
        fields[vol.Optional("vat_percent", default=self._draft.get("vat_percent", 23))] = vol.All(vol.Coerce(float), vol.Range(min=0, max=100))
        if self._draft.get("settlement_model") == "net_metering":
            fields[vol.Required("net_metering_ratio", default=self._draft.get("net_metering_ratio", 0.8))] = vol.All(vol.Coerce(float), vol.Range(min=0.01, max=1))
        return vol.Schema(fields)

    def _source_schema(self):
        fields = {}
        _entity(fields, "grid_import_energy_sensor", self._draft, ("import_energy_entity", "grid_import_entity", "import_sensor"))
        if self._draft.get("settlement_model") != "none":
            _entity(fields, "grid_export_energy_sensor", self._draft, ("export_energy_entity", "grid_export_entity", "export_sensor"))
        return vol.Schema(fields)

    async def _tariffs(self, user_input):
        await self._ensure_catalog()
        if user_input is not None:
            self._draft.update(user_input)
            return await self._details(None)
        return self.async_show_form(step_id="tariffs", data_schema=self._tariff_schema())

    async def _details(self, user_input):
        await self._ensure_catalog()
        errors = {}
        if user_input is not None:
            sale = self._catalogs["sales"].get(self._draft.get("sales_tariff"), {})
            if sale.get("pricing_model") == "dynamic_fixing_i":
                value = user_input.get("dynamic_contract_valid_from", "")
                try:
                    date.fromisoformat(value)
                except (TypeError, ValueError):
                    errors["base"] = "invalid_input"
                if "max" in str(sale.get("id", "")).lower() and user_input.get("dynamic_max_weighted_cap_net_per_kwh", 0) <= 0:
                    errors["base"] = "invalid_input"
            if not errors:
                self._draft.update(user_input)
                return await self._sources(None)
        try:
            schema = self._detail_schema()
        except Exception:
            _LOGGER.exception("EnergyPlan: cannot build details form; selected tariffs=%s/%s", self._draft.get("sales_tariff"), self._draft.get("distribution_tariff"))
            raise
        return self.async_show_form(step_id="details", data_schema=schema, errors=errors)

    async def _sources(self, user_input):
        if user_input is not None:
            self._draft.update(user_input)
            return await self._finish()
        return self.async_show_form(step_id="sources", data_schema=self._source_schema())

    async def async_step_tariffs(self, user_input=None):
        return await self._tariffs(user_input)

    async def async_step_details(self, user_input=None):
        return await self._details(user_input)

    async def async_step_sources(self, user_input=None):
        return await self._sources(user_input)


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
        self._draft.pop("dynamic_contract_verified", None)
        return self.async_create_entry(title="", data=self._draft)
