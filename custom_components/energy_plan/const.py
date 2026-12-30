DOMAIN = "energy_plan"
# Canonical config keys (wizard, v0.5+).
CONF_GRID_IMPORT = "grid_import_energy_sensor"
CONF_GRID_EXPORT = "grid_export_energy_sensor"
CONF_SETTLEMENT = "settlement_model"
CONF_NET_METERING_RATIO = "net_metering_ratio"
CONF_DYNAMIC_MARKUP = "dynamic_markup_net_per_kwh"
CONF_DYNAMIC_CAP = "dynamic_max_weighted_cap_net_per_kwh"
CONF_DYNAMIC_VERIFIED = "dynamic_contract_verified"
# Legacy keys, kept for reading pre-v0.5 entries (fallback only, never written).
CONF_IMPORT = "import_entity"
CONF_EXPORT = "export_entity"
CONF_SALES = "sales_tariff"
CONF_DISTRIBUTION = "distribution_tariff"
CONF_VAT = "vat_percent"
DEFAULT_VAT = 23.0
