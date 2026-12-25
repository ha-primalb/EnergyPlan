"""EnergyPlan: tariff-first configuration, PV model, sources and contract terms."""
from __future__ import annotations

import json
import logging
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

DOMAIN = "energy_plan"
_LOGGER = logging.getLogger(__name__)
ROOT = Path(__file__).parent / "tariffs"


def _catalog(kind: str) -> dict[str, dict]:
    result = {}
    for path in sorted((ROOT / kind).glob("*.json")):
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
            if obj.get("kind") == kind and isinstance(obj.get("id"), str):
                result[obj["id"]] = obj
        except (OSError, ValueError) as exc:
            _LOGGER.warning("Invalid tariff %s: %s", path, exc)
    return result


def _select(options: list[tuple[str, str]]):
    return selector.SelectSelector(selector.SelectSelectorConfig(
        options=[selector.SelectOptionDict(value=v, label=label) for v, label in options],
        mode=selector.SelectSelectorMode.DROPDOWN,
    ))


def _selection_schema(current):
    sales = _catalog("sales")
    dist = _catalog("distribution")
    fields = {}
    for key, catalog in (("sales_tariff", sales), ("distribution_tariff", dist)):
        options = [(k, str(v.get("name") or k)) for k, v in catalog.items()]
        if options:
            old = current.get(key)
            default = old if old in catalog else options[0][0]
            fields[vol.Required(key, default=default)] = _select(options)
    models = [
        ("none", "BRAK - bez PV i rozliczenia prosumenckiego"),
        ("net_metering", "Net-metering - opust"),
        ("net_billing_15min", "Net-billing - 15 minut"),
        ("net_billing_1h", "Net-billing - godzinowy"),
    ]
    selected = current.get("settlement_model", "none")
    if selected not in dict(models):
        selected = "none"
    fields[vol.Required("settlement_model", default=selected)] = _select(models)
    return vol.Schema(fields)


def _decimal(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise vol.Invalid("Wprowadź poprawną liczbę") from exc
    if not number.is_finite() or number < 0:
        raise vol.Invalid("Wartość musi być nieujemna")
    return float(number)


def _entity_field(fields, key, current, aliases=(), required=False):
    old = current.get(key) or next((current.get(alias) for alias in aliases if current.get(alias)), None)
    marker = (vol.Required if required else vol.Optional)(key, default=old) if old else (vol.Required if required else vol.Optional)(key)
    fields[marker] = selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor"))


def _details_schema(current):
    sales = _catalog("sales").get(current.get("sales_tariff"), {})
    dist = _catalog("distribution").get(current.get("distribution_tariff"), {})
    fields = {}
    # Show contract-specific values only when needed, never an unverified declaration.
    if sales.get("pricing_model") == "dynamic_fixing_i":
        fields[vol.Required("dynamic_markup_net_per_kwh", default=current.get("dynamic_markup_net_per_kwh", 0))] = _decimal
        fields[vol.Required("dynamic_sales_monthly_net", default=current.get("dynamic_sales_monthly_net", 0))] = _decimal
        fields[vol.Required("dynamic_contract_valid_from", default=current.get("dynamic_contract_valid_from", ""))] = str
        if "max" in str(sales.get("id", "")).lower():
            fields[vol.Required("dynamic_max_weighted_cap_net_per_kwh", default=current.get("dynamic_max_weighted_cap_net_per_kwh", 0))] = _decimal
        # Prices must not be inferred from zeros. Required fields are validated below.
    else:
        fields[vol.Optional("sales_fixed_monthly_net", default=current.get("sales_fixed_monthly_net", sales.get("fixed_monthly_net", 0)))] = _decimal
    fields[vol.Optional("distribution_fixed_monthly_net", default=current.get("distribution_fixed_monthly_net", dist.get("fixed_monthly_net", 0)))] = _decimal
    fields[vol.Optional("vat_percent", default=current.get("vat_percent", 23))] = vol.All(_decimal, vol.Range(max=100))
    if current.get("settlement_model") == "net_metering":
        fields[vol.Required("net_metering_ratio", default=current.get("net_metering_ratio", 0.8))] = vol.All(_decimal, vol.Range(min=0.01, max=1))
    return vol.Schema(fields)


def _sources_schema(current):
    fields = {}
    _entity_field(fields, "grid_import_energy_sensor", current, ("import_energy_entity", "grid_import_entity", "import_sensor"))
    if current.get("settlement_model") != "none":
        _entity_field(fields, "grid_export_energy_sensor", current, ("export_energy_entity", "grid_export_entity", "export_sensor"))
        _entity_field(fields, "rce_entity", current)
    return vol.Schema(fields)


def _validate_details(selection, details):
    sales = _catalog("sales").get(selection.get("sales_tariff"), {})
    if sales.get("pricing_model") != "dynamic_fixing_i":
        return {}
    required = ["dynamic_contract_valid_from", "dynamic_markup_net_per_kwh", "dynamic_sales_monthly_net"]
    if "max" in str(sales.get("id", "")).lower():
        required.append("dynamic_max_weighted_cap_net_per_kwh")
    if any(details.get(k) in (None, "") for k in required) or ("dynamic_max_weighted_cap_net_per_kwh" in required and details.get("dynamic_max_weighted_cap_net_per_kwh", 0) <= 0):
        return {"base": "dynamic_contract_incomplete"}
    return {}


class _Steps:
    async def _tariffs(self, user_input):
        if user_input is not None:
            self._draft.update(user_input)
            return await self._details(None)
        return self.async_show_form(step_id="tariffs", data_schema=_selection_schema(self._draft))

    async def _details(self, user_input):
        if user_input is not None:
            errors = _validate_details(self._draft, user_input)
            if not errors:
                self._draft.update(user_input)
                return await self._sources(None)
        else:
            errors = {}
        return self.async_show_form(step_id="details", data_schema=_details_schema(self._draft), errors=errors)

    async def _sources(self, user_input):
        if user_input is not None:
            self._draft.update(user_input)
            return await self._finish()
        return self.async_show_form(step_id="sources", data_schema=_sources_schema(self._draft))

    async def async_step_tariffs(self, user_input=None):
        return await self._tariffs(user_input)

    async def async_step_details(self, user_input=None):
        return await self._details(user_input)

    async def async_step_sources(self, user_input=None):
        return await self._sources(user_input)


class EnergyPlanConfigFlow(_Steps, config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        self._draft = {}
        return await self._tariffs(user_input)

    async def _finish(self):
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="EnergyPlan", data=self._draft)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return EnergyPlanOptionsFlow(config_entry)


class EnergyPlanOptionsFlow(_Steps, config_entries.OptionsFlow):
    def __init__(self, config_entry):
        self._entry = config_entry
        self._draft = {**config_entry.data, **config_entry.options}

    async def async_step_init(self, user_input=None):
        return await self._tariffs(user_input)

    async def _finish(self):
        # Preserve settings not exposed by this flow, and legacy keys used by existing code.
        for new, old_keys in (
            ("grid_import_energy_sensor", ("import_energy_entity", "grid_import_entity", "import_sensor")),
            ("grid_export_energy_sensor", ("export_energy_entity", "grid_export_entity", "export_sensor")),
        ):
            if new in self._draft:
                for old in old_keys:
                    if old in self._entry.data or old in self._entry.options:
                        self._draft[old] = self._draft[new]
        # Do not set dynamic_contract_verified. A checkbox is not verification.
        self._draft.pop("dynamic_contract_verified", None)
        return self.async_create_entry(title="", data=self._draft)
