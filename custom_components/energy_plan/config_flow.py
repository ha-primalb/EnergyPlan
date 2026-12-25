"""EnergyPlan configuration and options flow.

Drop-in replacement for custom_components/energy_plan/config_flow.py.
The tariff selector stores IDs (strings), never tariff objects.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

DOMAIN = "energy_plan"
_LOGGER = logging.getLogger(__name__)
_TARIFF_ROOT = Path(__file__).parent / "tariffs"


def _tariff_options(kind: str) -> list[selector.SelectOptionDict]:
    """Read bundled tariff names, keeping stable IDs as select values."""
    result: list[selector.SelectOptionDict] = []
    folder = _TARIFF_ROOT / kind
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("kind") != kind or not isinstance(data.get("id"), str):
                continue
            name = str(data.get("name") or data["id"])
            if data.get("requires_contract_terms"):
                name += " (wymaga warunków umowy)"
            result.append(selector.SelectOptionDict(value=data["id"], label=name))
        except (OSError, ValueError, TypeError) as exc:
            _LOGGER.warning("Skipping invalid tariff file %s: %s", path, exc)
    return result


def _choice(options: list[selector.SelectOptionDict], default: str | None = None):
    """Select selector accepts strings as values and human-readable labels."""
    config = selector.SelectSelectorConfig(
        options=options,
        mode=selector.SelectSelectorMode.DROPDOWN,
        custom_value=False,
    )
    return selector.SelectSelector(config)


def _default(options: list[selector.SelectOptionDict], current: Any) -> str | None:
    valid = {item["value"] for item in options}
    return current if isinstance(current, str) and current in valid else (options[0]["value"] if options else None)


def _schema(current: dict[str, Any]) -> vol.Schema:
    sales = _tariff_options("sales")
    distribution = _tariff_options("distribution")
    fields: dict[Any, Any] = {}
    if sales:
        fields[vol.Required("sales_tariff", default=_default(sales, current.get("sales_tariff")))] = _choice(sales)
    if distribution:
        fields[vol.Required("distribution_tariff", default=_default(distribution, current.get("distribution_tariff")))] = _choice(distribution)
    fields[vol.Optional("import_energy_entity", default=current.get("import_energy_entity", ""))] = str
    fields[vol.Optional("export_energy_entity", default=current.get("export_energy_entity", ""))] = str
    fields[vol.Optional("rce_entity", default=current.get("rce_entity", ""))] = str
    fields[vol.Optional("settlement_model", default=current.get("settlement_model", "net_billing_1h"))] = selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=[
                selector.SelectOptionDict(value="net_metering", label="Net-metering (opust)"),
                selector.SelectOptionDict(value="net_billing_15min", label="Net-billing 15 minut"),
                selector.SelectOptionDict(value="net_billing_1h", label="Net-billing godzinowy"),
            ], mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )
    for key in ("sales_fixed_monthly_net", "distribution_fixed_monthly_net", "vat_percent"):
        fields[vol.Optional(key, default=current.get(key, 23 if key == "vat_percent" else 0))] = vol.All(
            vol.Coerce(float), vol.Range(min=0, max=100 if key == "vat_percent" else 100000)
        )
    fields[vol.Optional("dynamic_contract_verified", default=current.get("dynamic_contract_verified", False))] = bool
    return vol.Schema(fields)


class EnergyPlanConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            await self.async_set_unique_id(DOMAIN)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title="EnergyPlan", data=user_input)
        return self.async_show_form(step_id="user", data_schema=_schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return EnergyPlanOptionsFlow(config_entry)


class EnergyPlanOptionsFlow(config_entries.OptionsFlow):
    def __init__(self, config_entry):
        self._entry = config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        current = {**self._entry.data, **self._entry.options}
        return self.async_show_form(step_id="init", data_schema=_schema(current))
