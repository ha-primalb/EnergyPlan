from __future__ import annotations
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers import selector
from .const import DOMAIN, CONF_IMPORT, CONF_EXPORT, CONF_SALES, CONF_DISTRIBUTION, CONF_VAT, DEFAULT_VAT
from .tariffs.validator import load_catalog, TariffError
from pathlib import Path

CATALOG = Path(__file__).parent / "tariffs"

class EnergyPlanConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if user_input is not None:
            await self.async_set_unique_id("default")
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title="EnergyPlan", data=user_input)
        return self.async_show_form(step_id="user", data_schema=vol.Schema({
            vol.Optional(CONF_IMPORT): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor")),
            vol.Optional(CONF_EXPORT): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor")),
        }))

    @staticmethod
    def async_get_options_flow(config_entry):
        return EnergyPlanOptionsFlow()

class EnergyPlanOptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        try:
            sales = load_catalog(CATALOG, "sales")
            distribution = load_catalog(CATALOG, "distribution")
        except TariffError:
            return self.async_abort(reason="invalid_catalog")
        if not sales or not distribution:
            return self.async_abort(reason="empty_catalog")
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        current = self.config_entry.options
        return self.async_show_form(step_id="init", data_schema=vol.Schema({
            vol.Required("settlement_mode", default=current.get("settlement_mode", "net_billing_1h")): vol.In({"net_metering":"Net-metering (opust)", "net_billing_15min":"Net-billing RCE 15 min", "net_billing_1h":"Net-billing RCE 1h"}),
            vol.Required("opust_factor", default=current.get("opust_factor", 0.7)): vol.All(vol.Coerce(float), vol.Range(min=0, max=1)),
            vol.Required("deposit_factor", default=current.get("deposit_factor", 1.23)): vol.All(vol.Coerce(float), vol.Range(min=0, max=3)),
            vol.Required("opening_kwh", default=current.get("opening_kwh", 0)): vol.All(vol.Coerce(float), vol.Range(min=0, max=1000000)),
            vol.Required("opening_deposit", default=current.get("opening_deposit", 0)): vol.All(vol.Coerce(float), vol.Range(min=0, max=1000000)),
            vol.Required("sales_fixed_monthly_net", default=current.get("sales_fixed_monthly_net", 0)): vol.All(vol.Coerce(float), vol.Range(min=0, max=100000)),
            vol.Required("distribution_fixed_monthly_net", default=current.get("distribution_fixed_monthly_net", 0)): vol.All(vol.Coerce(float), vol.Range(min=0, max=100000)),
            vol.Required("dynamic_markup_net", default=current.get("dynamic_markup_net", 0)): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
            vol.Required("dynamic_contract_verified", default=current.get("dynamic_contract_verified", False)): bool,
            vol.Optional("dynamic_cap_gross"): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
            vol.Required(CONF_SALES, default=current.get(CONF_SALES, next(iter(sales)))): vol.In(sales),
            vol.Required(CONF_DISTRIBUTION, default=current.get(CONF_DISTRIBUTION, next(iter(distribution)))): vol.In(distribution),
            vol.Required(CONF_VAT, default=current.get(CONF_VAT, DEFAULT_VAT)): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
            vol.Optional(CONF_IMPORT): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor")),
            vol.Optional(CONF_EXPORT): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor")),
        }))
