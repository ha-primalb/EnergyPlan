from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import callback
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.util import dt as dt_util

from .const import (
    CONF_DISTRIBUTION,
    CONF_DYNAMIC_MARKUP,
    CONF_EXPORT,
    CONF_HEAT_LOSS_W_K,
    CONF_HEAT_PUMP_EFFICIENCY,
    CONF_GRID_EXPORT,
    config_value,
    CONF_GRID_IMPORT,
    CONF_IMPORT,
    CONF_SALES,
    CONF_SETTLEMENT,
    CONF_VAT,
    DEFAULT_VAT,
    DOMAIN,
    SENSOR_CATALOG,
)
from .data_health import (
    build_data_health,
    coverage_48h as dh_coverage_48h,
    detect_gap,
    meter_status,
    pv_status,
    rce_status,
    tge_status,
)
from .history import apply_home_source_hierarchy, async_read_counter_states, source_label_for_balance
from .open_meteo_pv import resolve_pv_source
from .pv_forecast import parse_pv_forecast, parse_soc
from .recorder_history import async_read_hourly_consumption, shift_weekly_profile
from .shadow import evaluate_day
from .strategy import economic_decision, heat_boost_hours, plan, select_boost_hours
from .tariffs.validator import zone_at
from .weather import estimate_heat_hours, weather_status

_LOGGER = logging.getLogger(__name__)


async def _migrate_legacy_entity_ids(hass, entities):
    """Rename legacy registry entries to the stable sensor.energyplan_* scheme.

    Early versions let Home Assistant derive entity IDs from sensor names
    (e.g. sensor.strategy_schedule). The registry unique_id is stable across
    versions, so we anchor on it and rename once; HA propagates the new ID to
    dashboards, automations and templates automatically.
    """
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    renamed = 0
    for entity in entities:
        target = entity.entity_id
        old = registry.async_get_entity_id("sensor", DOMAIN, entity._attr_unique_id)
        if old is None or old == target:
            continue
        try:
            registry.async_update_entity(old, new_entity_id=target)
        except Exception as exc:  # noqa: BLE001 - a registry conflict must not break entry setup
            _LOGGER.warning("EnergyPlan: could not rename %s -> %s: %s", old, target, exc)
            continue
        renamed += 1
    if renamed:
        _LOGGER.info("EnergyPlan: renamed %d sensor entity IDs to the stable sensor.energyplan_* scheme", renamed)


async def async_setup_entry(hass, entry, async_add_entities):
    # Entity catalog by data category — 1:1 with const.SENSOR_CATALOG and
    # docs/ARCHITECTURE.md §4 (task 19). Order is grouped per category.
    entities = [
        # 1. Produkcja i zużycie (liczniki, bilans domu, rozliczenie)
        SourceSensor(entry, CONF_IMPORT), SourceSensor(entry, CONF_EXPORT),
        SettlementSensor(entry, "status"), SettlementSensor(entry, "import"),
        SettlementSensor(entry, "export"), SettlementSensor(entry, "credit"),
        HomeForecastSensor(entry),
        # 2. Ceny (rynkowe i bieżące)
        PriceSensor(entry, "sales"), PriceSensor(entry, "distribution"),
        PriceSensor(entry, "total"), TGEPriceSensor(entry, "today"),
        TGEPriceSensor(entry, "tomorrow"), RCEPriceSensor(entry, "current"),
        RCEPriceSensor(entry, "tomorrow_average"), TGEThreeDaysSensor(entry),
        TGEStatusSensor(entry), MarketChartSensor(entry),
        # 3. Taryfy (rozliczenie po taryfie z katalogu)
        InvoicePreviewSensor(entry), MonthlyInvoiceSensor(entry, "main"),
        MonthlyInvoiceSensor(entry, "comparison"),
        # 4. Prognoza (meteo — task 22; PV)
        WeatherSensor(entry, "temperature"), WeatherSensor(entry, "cloud"),
        OpenMeteoPVSensor(entry, "today"), OpenMeteoPVSensor(entry, "tomorrow"),
        OpenMeteoPVSensor(entry, "next_24h"), OpenMeteoPVSensor(entry, "status"),
        ForecastAccuracySensor(entry),
        # 5. Strategia (advisory)
        StrategySensor(entry, "status"), StrategySensor(entry, "pv"),
        StrategySensor(entry, "battery"), StrategySensor(entry, "heat"),
        StrategySensor(entry, "dhw"), StrategyScheduleSensor(entry),
        # 6. Metadane (stan źródeł danych)
        DataHealthSensor(entry),
    ]
    await _migrate_legacy_entity_ids(hass, entities)
    async_add_entities(entities)

class BaseEnergySensor(SensorEntity):
    _attr_should_poll = False
    _attr_has_entity_name = False
    def __init__(self, entry, suffix):
        self.entry = entry
        self._attr_unique_id = f"{entry.entry_id}_{suffix}"
        # Explicit object id is independent of the selected HA area/device name.
        # HA may still append _2 if the requested id is already registered.
        self._attr_suggested_object_id = f"energyplan_{suffix}"
        self.entity_id = f"sensor.energyplan_{suffix}"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "EnergyPlan", "manufacturer": "Community"}
    @property
    def config(self):
        return {**self.entry.data, **self.entry.options}
    @property
    def extra_state_attributes(self):
        """Catalog attributes first so sensors always expose their data
        category, origin and purpose (task 19). Runtime attributes written by
        subclasses win: a dynamic ``source`` (e.g. the actually-used home
        history source) overrides the catalog default.
        """
        catalog = SENSOR_CATALOG.get(self._attr_suggested_object_id.removeprefix("energyplan_"))
        if catalog is None:
            return self._attr_extra_state_attributes
        data_category, source, purpose = catalog
        attrs = {"data_category": data_category, "source": source, "purpose": purpose}
        if self._attr_extra_state_attributes:
            attrs.update(self._attr_extra_state_attributes)
        return attrs

def _config_value(config, canonical, *legacy):
    """Canonical config key first, legacy fallback for pre-v0.5 entries.

    Delegates to :func:`const.config_value` so that aliases and defaults
    live in the single canonical catalog (task 16).
    """
    return config_value(config, canonical, *legacy)

class PriceSensor(BaseEnergySensor):
    _attr_native_unit_of_measurement = "PLN/kWh"
    _attr_icon = "mdi:currency-usd"
    def __init__(self, entry, kind):
        super().__init__(entry, f"price_{kind}")
        self.kind = kind
        self._attr_name = {"sales":"Sales price gross", "distribution":"Distribution price gross", "total":"Combined price gross"}[kind]
    def _sales_is_dynamic(self):
        catalogs = self.hass.data.get(DOMAIN, {}).get(self.entry.entry_id, {})
        tariff = catalogs.get("sales", {}).get(self.config.get(CONF_SALES))
        return bool(tariff) and tariff.get("pricing_model") == "dynamic_fixing_i"
    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_change(self.hass, self._tick, minute=0, second=0))
        # Dynamic sales track the TGE feed; refresh when new fixing data arrives.
        if self._sales_is_dynamic():
            coordinator = self.hass.data[DOMAIN][self.entry.entry_id]["tge"]
            self.async_on_remove(coordinator.async_add_listener(self._tick))
        self._refresh()
    @callback
    def _tick(self, now):
        self._refresh()
        self.async_write_ha_state()
    def _refresh(self):
        catalogs = self.hass.data[DOMAIN][self.entry.entry_id]
        config = self.config
        when = dt_util.now()
        values = []
        zones = {}
        dynamic_net = None
        for kind, key in (("sales", CONF_SALES), ("distribution", CONF_DISTRIBUTION)):
            catalog = catalogs[kind]
            tariff = catalog.get(config.get(key)) or next(iter(catalog.values()), None)
            if tariff is None:
                self._attr_native_value = None
                return
            zone = zone_at(tariff, when)
            if zone is None:
                self._attr_native_value = None
                return
            zones[kind] = zone
            if tariff.get("pricing_model") == "dynamic_fixing_i":
                # Exchange price of the current local hour + contract markup.
                # Missing TGE data stays missing (never zero substitution).
                tge = catalogs.get("tge")
                raw = tge.cache.get(when.date().isoformat(), {}).get(str(when.hour + 1)) if tge else None
                if raw is None:
                    self._attr_native_value = None
                    return
                dynamic_net = round(float(raw) / 1000 + float(config.get(CONF_DYNAMIC_MARKUP, 0) or 0), 6)
                values.append(Decimal(str(dynamic_net)))
            else:
                values.append(Decimal(str(tariff["zones"][zone])))
        vat = Decimal(str(config.get(CONF_VAT, DEFAULT_VAT)))
        factor = 1 + vat / 100
        price = {"sales": values[0], "distribution": values[1], "total": sum(values)}[self.kind]
        attrs = {"sales_zone": zones["sales"], "distribution_zone": zones["distribution"],
                 "scope": "variable energy rates only; not invoice total", "vat_percent": float(vat)}
        if dynamic_net is not None:
            attrs["sales_price_net_pln_kwh"] = dynamic_net
            attrs["sales_pricing_model"] = "dynamic_fixing_i"
        self._attr_native_value = float((price * factor).quantize(Decimal("0.00001")))
        self._attr_extra_state_attributes = attrs

class SourceSensor(BaseEnergySensor):
    _attr_icon = "mdi:check-network-outline"
    def __init__(self, entry, key):
        super().__init__(entry, f"source_{key}")
        self.key = key
        self._attr_name = "Import source status" if key == CONF_IMPORT else "Export source status"
    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(async_track_state_change_event(self.hass, [self.config[self.key]], self._changed)) if self.config.get(self.key) else None
        self.async_on_remove(async_track_time_change(self.hass, self._tick, minute=0, second=0))
        self._refresh()
    @callback
    def _changed(self, event):
        self._refresh()
        self.async_write_ha_state()
    @callback
    def _tick(self, now):
        self._refresh()
        self.async_write_ha_state()
    def _refresh(self):
        if self.key == CONF_IMPORT:
            entity = _config_value(self.config, CONF_GRID_IMPORT,
                                   "import_energy_entity", "grid_import_entity", "import_sensor", CONF_IMPORT)
        else:
            entity = _config_value(self.config, CONF_GRID_EXPORT,
                                   "export_energy_entity", "grid_export_entity", "export_sensor", CONF_EXPORT)
        state = self.hass.states.get(entity) if entity else None
        if not entity:
            status = "not_configured"
        elif state is None:
            status = "missing"
        elif state.state in ("unknown", "unavailable"):
            status = "unavailable"
        elif state.attributes.get("unit_of_measurement") not in ("kWh", "Wh", "MWh"):
            status = "invalid_unit"
        else:
            try:
                float(state.state)
                status = "ok"
            except ValueError:
                status = "invalid_value"
        self._attr_native_value = status
        self._attr_extra_state_attributes = {"entity_id": entity or "", "note": "Basic availability check; not billing-grade validation"}


class TGEPriceSensor(BaseEnergySensor):
    _attr_native_unit_of_measurement = "PLN/kWh"
    _attr_icon = "mdi:chart-line"
    def __init__(self, entry, day):
        super().__init__(entry, f"tge_fixing_i_{day}")
        self.day = day
        self._attr_name = f"TGE Fixing I {day} price"
    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        coordinator = self.hass.data[DOMAIN][self.entry.entry_id]["tge"]
        self.async_on_remove(coordinator.async_add_listener(self._refresh))
        self.async_on_remove(async_track_time_change(self.hass, self._tick, minute=0, second=0))
        self._refresh()
    @callback
    def _tick(self, now):
        self._refresh()
    @callback
    def _refresh(self):
        from datetime import timedelta
        coordinator = self.hass.data[DOMAIN][self.entry.entry_id]["tge"]
        now = dt_util.now()
        day = now.date() + timedelta(days=1 if self.day == "tomorrow" else 0)
        prices = coordinator.cache.get(day.isoformat(), {})
        # Hourly contracts H01 = 00:00-01:00, H24 = 23:00-24:00.
        # Tomorrow sensor exposes the day's mean, not a future 'current hour'.
        value = (sum(prices.values()) / len(prices)) if self.day == "tomorrow" and prices else prices.get(str(now.hour + 1), prices.get(now.hour + 1))
        self._attr_native_value = round(value / 1000, 6) if value is not None else None
        self._attr_extra_state_attributes = {
            "delivery_date": day.isoformat(), "source": "TGE RDN Fixing I",
            "price_unit_original": "PLN/MWh", "hourly_prices_pln_mwh": prices,
            "value_kind": "daily_arithmetic_mean" if self.day == "tomorrow" else "current_hour",
            "fetch_error": coordinator.last_error,
            "warning": "Exchange price only: no VAT, margin, excise or distribution",
        }
        self.async_write_ha_state()


class SettlementSensor(BaseEnergySensor):
    _attr_icon = "mdi:calculator-variant"
    def __init__(self, entry, kind):
        super().__init__(entry, f"settlement_{kind}")
        self.kind = kind
        self._attr_name = f"Settlement {kind}"
        if kind in ("import", "export"):
            self._attr_native_unit_of_measurement = "kWh"
        elif kind == "credit":
            self._attr_native_unit_of_measurement = "PLN"
    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        journal = self.hass.data[DOMAIN][self.entry.entry_id]["journal"]
        self.async_on_remove(journal.subscribe(self._refresh))
        self._refresh()
    @callback
    def _refresh(self):
        journal = self.hass.data[DOMAIN][self.entry.entry_id]["journal"]
        try:
            summary = journal.summary()
        except (ValueError, TypeError, KeyError) as exc:
            summary = {"status":f"error: {exc}", "mode":_config_value(self.config, CONF_SETTLEMENT, "settlement_mode")}
        status = summary.get("status", "unknown")
        if self.kind == "status":
            self._attr_native_value = status
        elif status not in ("ok", "rce_missing", "incomplete_current_hour"):
            self._attr_native_value = None
        elif self.kind == "import":
            self._attr_native_value = float(summary.get("import_kwh",0))
        elif self.kind == "export":
            self._attr_native_value = float(summary.get("export_kwh",0))
        else:
            self._attr_native_value = float(summary["credit_pln"]) if summary.get("credit_pln") is not None else None
        self._attr_extra_state_attributes = {"mode":summary.get("mode"), "intervals":summary.get("intervals",0),
            "provisional":True, "detail":summary if self.kind == "status" else {}}
        self.async_write_ha_state()


class RCEPriceSensor(BaseEnergySensor):
    _attr_native_unit_of_measurement = "PLN/MWh"
    _attr_icon = "mdi:transmission-tower"
    def __init__(self, entry, kind):
        super().__init__(entry, f"pse_rce_{kind}")
        self.kind = kind
        self._attr_name = f"PSE RCE {kind}"
    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        rce = self.hass.data[DOMAIN][self.entry.entry_id]["rce"]
        self.async_on_remove(rce.async_add_listener(self._refresh))
        self.async_on_remove(async_track_time_change(self.hass, self._tick, minute=[0,15,30,45], second=0))
        self._refresh()
    @callback
    def _tick(self, now):
        self._refresh()
    @callback
    def _refresh(self):
        from datetime import timedelta
        rce = self.hass.data[DOMAIN][self.entry.entry_id]["rce"]
        now = dt_util.now()
        if self.kind == "current":
            stamp = now.astimezone(UTC).replace(minute=(now.minute//15)*15,second=0,microsecond=0)
            value = rce.for_interval(stamp.isoformat())
            self._attr_extra_state_attributes = {"interval_start_utc":stamp.isoformat(), "source":"PSE API rce-pln"}
        else:
            tomorrow = (now + timedelta(days=1)).date()
            # Include all UTC starts whose corresponding local start belongs to tomorrow.
            values = [price for stamp,price in rce.prices.items() if datetime.fromisoformat(stamp).astimezone(ZoneInfo("Europe/Warsaw")).date() == tomorrow]
            value = sum(values)/len(values) if len(values) in (92,96,100) else None
            self._attr_extra_state_attributes = {"delivery_date":tomorrow.isoformat(),"interval_count":len(values),"value_kind":"arithmetic_mean", "source":"PSE API rce-pln"}
        self._attr_native_value = round(value,4) if value is not None else None
        self.async_write_ha_state()


class InvoicePreviewSensor(BaseEnergySensor):
    _attr_name = "Invoice preview to date"
    _attr_native_unit_of_measurement = "PLN"
    _attr_icon = "mdi:receipt-text-outline"
    def __init__(self, entry):
        super().__init__(entry, "invoice_preview")
    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        self.async_on_remove(data["journal"].subscribe(self._refresh))
        self.async_on_remove(data["rce"].async_add_listener(self._refresh))
        self.async_on_remove(data["tge"].async_add_listener(self._refresh))
        self._refresh()
    @callback
    def _refresh(self):
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        try:
            preview = data["journal"].invoice_preview(data)
            self._attr_native_value = float(preview["estimated_to_date"])
            self._attr_extra_state_attributes = preview
        except (ValueError, TypeError, KeyError) as exc:
            self._attr_native_value = None
            self._attr_extra_state_attributes = {"status":"unavailable", "reason":str(exc),
                "note":"No fabricated invoice amount if required data are missing"}
        self.async_write_ha_state()


class MonthlyInvoiceSensor(BaseEnergySensor):
    """Expose available partial monthly invoice without fabricating missing costs.

    Task 26: the billing month comes from ``select.energyplan_billing_month``
    (falling back to the current month). ``main`` prices the journal with the
    configured tariff pair; ``comparison`` prices the identical data with the
    comparison tariff pair — so any difference is a pure tariff difference.
    """
    _attr_native_unit_of_measurement = "PLN"
    _attr_icon = "mdi:receipt-text"
    def __init__(self, entry, variant):
        super().__init__(entry, f"invoice_{variant}")
        self.variant = variant
        self._attr_name = f"Invoice {variant}"
    def _tariff_pair(self, config):
        if self.variant == 'main':
            return config.get('sales_tariff'), config.get('distribution_tariff')
        return config.get('comparison_sales_tariff'), config.get('comparison_distribution_tariff')
    def _billing_month(self):
        from .billing.reconcile import selected_month
        state = self.hass.states.get('select.energyplan_billing_month')
        return selected_month(state.state if state else None,
                              dt_util.now().strftime('%Y-%m'))
    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        self.async_on_remove(data['journal'].subscribe(self._refresh))
        self.async_on_remove(data['rce'].async_add_listener(self._refresh))
        self.async_on_remove(data['tge'].async_add_listener(self._refresh))
        # Task 26: the billing month is a native select entity.
        self.async_on_remove(async_track_state_change_event(
            self.hass, 'select.energyplan_billing_month', self._refresh))
        self._refresh()
    @callback
    def _refresh(self):
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        config = self.config
        sales, dist = self._tariff_pair(config)
        month = self._billing_month()
        if not sales or not dist:
            self._attr_native_value = None
            self._attr_extra_state_attributes = {
                'status': 'not_configured', 'month': month,
                'sales_tariff': sales, 'distribution_tariff': dist,
                'note': f'The {self.variant} tariff pair is not configured',
            }
            self.async_write_ha_state()
            return
        months = sorted({datetime.fromisoformat(r['timestamp']).astimezone(ZoneInfo('Europe/Warsaw')).strftime('%Y-%m')
                         for r in data['journal'].rows})
        monthly = {}
        errors = {}
        for m in months:
            try:
                preview = data['journal'].invoice_preview(data, month=m,
                                                          sales_tariff=sales,
                                                          distribution_tariff=dist)
                month_info = {
                    'status': preview.get('status', 'provisional'),
                    'to_pay': float(preview['estimated_to_date']),
                    'import_kwh': preview.get('import_kwh'),
                    'export_kwh': preview.get('export_kwh'),
                    'tariff_date': m,
                }
                # Task 27: name the concrete gaps in the month itself —
                # a fee component whose valid_to has passed, and the
                # net-metering per-zone opust allocation when present.
                if preview.get('fees_gap'):
                    month_info['fees_gap'] = True
                    month_info['fee_gaps'] = preview.get('fee_gaps', [])
                if preview.get('offset_kwh') is not None:
                    month_info['offset_kwh'] = preview.get('offset_kwh')
                    month_info['offset_zones'] = preview.get('offset_zones')
                monthly[m] = month_info
            except (ValueError, TypeError, KeyError) as exc:
                # Fail closed: a month without a tariff version (e.g. the
                # 2027-01 GZE gap) lands here with the naming message.
                errors[m] = str(exc)
        self._attr_native_value = monthly.get(month, {}).get('to_pay')
        fees_gap = any(m.get('fees_gap') for m in monthly.values())
        # Contract fields are surfaced so the user sees from which date
        # the dynamic-tariff model is valid and whether the contract
        # terms were acknowledged (fail-closed: without it the dynamic
        # preview raises and the month lands in missing_months).
        attrs = {
            'status': 'provisional' if monthly else 'unavailable',
            'month': month,
            'sales_tariff': sales, 'distribution_tariff': dist,
            'monthly': monthly, 'missing_months': errors,
            'fees_gap': fees_gap,
            'contract_valid_from': config.get('dynamic_contract_valid_from'),
            'dynamic_contract_verified': bool(config.get('dynamic_contract_verified', False)),
            'opening_deposit': config.get('opening_deposit'),
            'note': 'Historical tariff version selected per measured interval; only available measured data, not an official invoice',
        }
        if fees_gap:
            attrs['note'] += '; fees gap — see monthly.fee_gaps for the components without a verified rate'
        if self.variant == 'main':
            comparison = self.hass.states.get('sensor.energyplan_invoice_comparison')
            if comparison is not None:
                comp = (comparison.attributes.get('monthly') or {}).get(month, {})
                main = monthly.get(month, {}).get('to_pay')
                comp_value = comp.get('to_pay')
                if main is not None and comp_value is not None:
                    attrs['difference_main_minus_comparison_pln'] = round(main - comp_value, 2)
        self._attr_extra_state_attributes = attrs
        self.async_write_ha_state()

class TGEThreeDaysSensor(BaseEnergySensor):
    """Price points for yesterday, today and tomorrow, only when TGE supplied them."""
    _attr_icon = 'mdi:chart-line'
    _attr_name = 'TGE three days'
    def __init__(self, entry):
        super().__init__(entry, 'tge_three_days')
    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.data[DOMAIN][self.entry.entry_id]['tge'].async_add_listener(self._refresh))
        self._refresh()
    @callback
    def _refresh(self):
        from datetime import timedelta
        tge = self.hass.data[DOMAIN][self.entry.entry_id]['tge']
        today = dt_util.now().date()
        points = []
        missing = []
        for offset in (-1, 0, 1):
            day = today + timedelta(days=offset)
            prices = tge.cache.get(day.isoformat(), {})
            if not prices:
                missing.append(day.isoformat())
                continue
            for hour in range(1, 26):
                value = prices.get(str(hour), prices.get(hour))
                if value is not None:
                    points.append({'x': f'{day.isoformat()}T{min(hour-1,23):02d}:00:00+01:00', 'y': float(value)})
        self._attr_native_value = len(points)
        self._attr_extra_state_attributes = {'points': points, 'missing_days': missing,
            'unit': 'PLN/MWh', 'note': 'TGE Fixing I, source timestamps approximate on DST transition'}
        self.async_write_ha_state()


class TGEStatusSensor(BaseEnergySensor):
    _attr_name = 'TGE source status'
    _attr_icon = 'mdi:database-check-outline'
    def __init__(self, entry):
        super().__init__(entry, 'tge_source_status')
    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.data[DOMAIN][self.entry.entry_id]['tge'].async_add_listener(self._refresh))
        self._refresh()
    @callback
    def _refresh(self):
        tge = self.hass.data[DOMAIN][self.entry.entry_id]['tge']
        today = dt_util.now().date().isoformat()
        self._attr_native_value = 'ok' if tge.cache.get(today) else 'unavailable'
        self._attr_extra_state_attributes = {'last_error': tge.last_error,
            'cached_days': sorted(tge.cache), 'sources': tge.sources,
            'note': 'Only validated Fixing I; missing values are never replaced by zero'}
        self.async_write_ha_state()


class MarketChartSensor(BaseEnergySensor):
    """Market series for Lovelace and future read-only strategy calculations."""
    _attr_name = "Market chart data"
    _attr_icon = "mdi:chart-line"

    def __init__(self, entry):
        super().__init__(entry, "market_chart_data")

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        self.async_on_remove(data["tge"].async_add_listener(self._refresh))
        self.async_on_remove(data["rce"].async_add_listener(self._refresh))
        self._refresh()

    @callback
    def _refresh(self):
        from datetime import time, timedelta
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        today = dt_util.now().date()
        tz = ZoneInfo("Europe/Warsaw")
        purchase = []
        export = []
        for offset in (-1, 0, 1):
            day = today + timedelta(days=offset)
            prices = data["tge"].cache.get(day.isoformat(), {})
            for hour in range(1, 25):
                value = prices.get(str(hour), prices.get(hour))
                if value is None:
                    continue
                stamp = datetime.combine(day, time(hour - 1), tzinfo=tz)
                purchase.append({"x": stamp.isoformat(), "y": round(float(value) / 1000, 6)})
        for stamp, value in data["rce"].prices.items():
            try:
                instant = datetime.fromisoformat(stamp)
                local = instant.astimezone(tz)
                if abs((local.date() - today).days) <= 1:
                    export.append({"x": local.isoformat(), "y": round(float(value) / 1000, 6)})
            except (TypeError, ValueError, OverflowError):
                continue
        config = self.config
        sales = data['sales'].get(config.get(CONF_SALES))
        dist = data['distribution'].get(config.get(CONF_DISTRIBUTION))
        total = []
        for item in purchase:
            when = datetime.fromisoformat(item['x'])
            if not sales or not dist:
                continue
            sz, dz = zone_at(sales, when), zone_at(dist, when)
            if sz is None or dz is None:
                continue
            model = sales.get('pricing_model', 'fixed')
            if model == 'dynamic_fixing_i':
                sale = item['y'] + float(config.get(CONF_DYNAMIC_MARKUP, 0))
            elif model == 'fixed':
                sale = float(sales['zones'][sz])
            else:
                continue
            delivery = float(dist['zones'][dz])
            extra = float(config.get('additional_variable_fees_net_per_kwh', 0))
            vat = 1 + float(config.get('vat_percent', 23)) / 100
            total.append({'x': item['x'], 'y': round((sale + delivery + extra) * vat, 6)})
        uplift = float(config.get('export_uplift_net_per_kwh', 0))
        export_value = [{'x': item['x'], 'y': round(item['y'] + uplift, 6)} for item in export]
        export.sort(key=lambda item: item["x"])
        self._attr_native_value = len(purchase) + len(export)
        self._attr_extra_state_attributes = {
            "purchase_total_gross_pln_kwh": total,
            "export_value_pln_kwh": export_value,
            "purchase_coverage": f"{len(total)}/{len(purchase)}",
            "tge_fixing_i_pln_kwh": purchase,
            "pse_rce_pln_kwh": export,
            "status": "ok" if purchase and export else "partial",
            "note": "Market prices only; no VAT, sales markup, distribution or prosumer multiplier. Do not interpret as final retail cost.",
        }
        self.async_write_ha_state()

class StrategySensor(BaseEnergySensor):
    """Read-only state suitable for guarded HA automations."""
    _attr_icon = "mdi:robot-outline"
    def __init__(self, entry, kind):
        super().__init__(entry, f"strategy_{kind}")
        self.kind = kind
        self._attr_name = f"Strategy {kind}"

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        self.async_on_remove(data['tge'].async_add_listener(self._refresh))
        self.async_on_remove(data['rce'].async_add_listener(self._refresh))
        # The schedule sensor is the plan's single source of truth; mirror it
        # immediately when it changes instead of waiting for the hourly tick.
        self.async_on_remove(async_track_state_change_event(
            self.hass, 'sensor.energyplan_strategy_schedule', self._refresh))
        self.async_on_remove(async_track_time_change(self.hass, self._tick, minute=0, second=0))
        self._refresh()

    @callback
    def _tick(self, now):
        self._refresh()

    @callback
    def _refresh(self):
        # The schedule sensor is the single source of truth; mirror its current
        # recommendation instead of recomputing a second (divergent) plan here.
        schedule = self.hass.states.get('sensor.energyplan_strategy_schedule')
        attrs = schedule.attributes if schedule else {}
        planner = attrs.get('planner_status', 'missing_data')
        missing = attrs.get('planner_missing', [])
        economic = attrs.get('economic', {}) or {}
        now_iso = dt_util.now().replace(minute=0, second=0, microsecond=0).isoformat()
        in_hours = {name: (now_iso in attrs.get(name, [])) for name in ('dhw_hours', 'heat_hours')}
        if self.kind == 'status':
            value = planner
        elif self.kind == 'pv':
            value = economic.get('surplus') or attrs.get('pv_recommendation', 'hold')
        elif self.kind == 'battery':
            value = economic.get('grid_charge') or attrs.get('battery_recommendation', 'hold')
        elif self.kind == 'dhw':
            value = 'boost' if in_hours['dhw_hours'] else 'hold'
        else:
            value = 'boost' if in_hours['heat_hours'] else 'hold'
        self._attr_native_value = value
        self._attr_extra_state_attributes = {
            'planner_status': planner, 'planner_missing': list(missing),
            'economic_verdict': economic.get('verdict', 'hold'),
            'economic_reason': economic.get('reason', ''),
            'advisory_only': True, 'automation_allowed': False,
            'reason': f"mirror of strategy schedule ({planner})"}
        self.async_write_ha_state()


class HomeForecastSensor(BaseEnergySensor):
    """Today's measured household balance plus the weekly-profile forecast.

    State and measured_points are the measured consumption of the current
    day (grid import minus export plus PV minus battery charge plus
    battery discharge, from state history). points is the forecast: the same
    weekday and wall-clock hour seven days earlier.
    """
    _attr_name = "EnergyPlan forecast home consumption"
    _attr_icon = "mdi:home-lightning-bolt-outline"
    _attr_native_unit_of_measurement = "kWh"

    def __init__(self, entry):
        super().__init__(entry, "forecast_home_consumption")
        self._attr_native_value = None
        self._attr_extra_state_attributes = {"status": "not_configured", "points": [], "measured_points": [],
                                             "measured_readings": {}, "measured_reason": "not_configured"}

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_change(self.hass, self._tick, minute=5, second=0))
        self.hass.async_create_task(self._update())

    @callback
    def _tick(self, now):
        self.hass.async_create_task(self._update())

    async def _counter_samples(self, balance_sources, window_start, window_end, buffer_before=0):
        """Aware local-time cumulative kWh samples per counter key.

        window_start/window_end (aware) bound the hours to compute;
        one extra hour of readings before window_start is always pulled
        so the first hour has an interpolation baseline.
        `history.async_read_counter_states` (official history API with a
        raw-SQL fallback for older builds) returns rows whose stamps are
        already aware local time, so `parse_history_states` runs without a
        time-zone argument and downstream window math stays valid. Returns
        (samples, reading_counts, reason); reason names the exact
        failure so an empty result is diagnosable from attributes.
        """
        from datetime import timedelta

        from .energy_balance import parse_history_states
        start = window_start - timedelta(hours=buffer_before + 1)
        try:
            state_by_entity = await async_read_counter_states(self.hass, list(balance_sources.values()), start, window_end)
        except Exception as exc:
            return {}, {}, f'history: {exc.__class__.__name__}: {exc}'
        parsed = parse_history_states(state_by_entity)
        samples = {}
        counts = {}
        problems = []
        for key, entity_id in balance_sources.items():
            points = parsed.get(entity_id, [])
            counts[key] = len(points)
            if points:
                samples[key] = points
            else:
                problems.append(f'{key}={entity_id}')
        if problems:
            return samples, counts, 'no readings: ' + ', '.join(problems)
        return samples, counts, None

    async def _measured_today(self, balance_sources, now):
        """Measured hourly balance since midnight from counter state history.

        Returns (points, reading_counts, reason). Works without long-term
        statistics: cumulative counters are linearly interpolated at hour
        boundaries and never extrapolated, so hours with missing counter
        readings are left out instead of invented. reason names the exact
        failure so an empty chart is diagnosable from the sensor attributes.
        """
        from .energy_balance import hourly_from_samples
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        samples, counts, reason = await self._counter_samples(balance_sources, midnight, now)
        if reason and not samples:
            return [], counts, reason
        measured = hourly_from_samples(samples, midnight, now)
        points_out = [{'x': t.isoformat(), 'y': round(value, 4)} for t, value in sorted(measured.items())]
        if not points_out:
            reason = reason or f'readings ok ({sum(counts.values())}) but no complete hours'
        return points_out, counts, reason

    async def _update(self):
        from datetime import timedelta

        from homeassistant.util import dt as dt_util
        source = self.config.get('strategy_home_energy_entity')
        balance_sources = {
            'import': self.config.get('grid_import_energy_sensor'),
            'export': self.config.get('grid_export_energy_sensor'),
            'pv': self.config.get('strategy_pv_energy_entity'),
            'charge': self.config.get('strategy_battery_charge_entity'),
            'discharge': self.config.get('strategy_battery_discharge_entity'),
        }
        use_balance = all(balance_sources.values())
        if not use_balance and not source:
            self._attr_native_value = None
            self._attr_extra_state_attributes = {'status': 'not_configured', 'points': [], 'measured_points': [],
                'measured_readings': {},
                'measured_reason': 'not_configured: ' + ', '.join(
                    key for key, value in balance_sources.items() if not value),
                'missing_sources': [key for key, value in balance_sources.items() if not value]}
            self.async_write_ha_state()
            return
        now = dt_util.now().replace(minute=0, second=0, microsecond=0)
        target = [now + timedelta(hours=i) for i in range(48)]
        # Placeholder label for the error path; the balance path replaces it
        # with per-counter reading counts after the history read.
        history_source = source_label_for_balance({}, list(balance_sources)) if use_balance else source
        measured, measured_counts, measured_reason = (
            await self._measured_today(balance_sources, now) if use_balance else ([], {}, 'balance not configured'))
        try:
            begin = target[0] - timedelta(days=7)
            finish = target[-1] - timedelta(days=7) + timedelta(hours=1)
            if use_balance:
                # Five counters are the primary demand model, read from the
                # Recorder state history (works without long-term statistics);
                # a single statistic is the fallback when the balance is empty
                # (hierarchy: history.apply_home_source_hierarchy).
                from .energy_balance import hourly_from_samples
                samples, counter_counts, counter_reason = await self._counter_samples(
                    balance_sources, begin, finish)
                history = hourly_from_samples(samples, begin, finish)
                history, history_source, forecast_reason = apply_home_source_hierarchy(
                    history, source,
                    source_label_for_balance(counter_counts, list(balance_sources)),
                    counter_reason)
                if history is None:
                    history = await async_read_hourly_consumption(self.hass, source, begin, finish)
            else:
                forecast_reason = None
                if source:
                    history = await async_read_hourly_consumption(self.hass, source, begin, finish)
            forecast = shift_weekly_profile(history, target)
            points = [{'x': t.isoformat(), 'y': round(value, 4)} for t, value in sorted(forecast.items())]
            per_source = {key: f'{entity_id}={counter_counts.get(key, 0)} readings'
                          for key, entity_id in balance_sources.items()} if use_balance else {}
            # State: measured consumption of the current day (balance of the
            # counters) when available; the weekly-profile forecast is a
            # separate attribute series for the dashboard.
            self._attr_native_value = round(sum(p['y'] for p in measured), 3) if measured else None
            self._attr_extra_state_attributes = {'status': 'ok' if len(points) == len(target) else 'partial',
                'source': history_source, 'points': points, 'coverage': f'{len(points)}/{len(target)}',
                'per_source': per_source, 'forecast_reason': forecast_reason,
                'measured_points': measured,
                'measured_total_kwh': round(sum(p['y'] for p in measured), 3) if measured else None,
                'measured_readings': measured_counts, 'measured_reason': measured_reason,
                'note': 'State: today measured balance; points: same weekday+hour from previous week'}
        except (ValueError, TypeError, RuntimeError, ImportError, KeyError) as exc:
            # A statistics/forecast failure must not wipe the measured balance,
            # which is computed independently from counter state history.
            self._attr_native_value = round(sum(p['y'] for p in measured), 3) if measured else None
            self._attr_extra_state_attributes = {'status': 'error', 'points': [], 'measured_points': measured,
                'measured_total_kwh': round(sum(p['y'] for p in measured), 3) if measured else None,
                'measured_readings': measured_counts, 'measured_reason': measured_reason,
                'reason': str(exc), 'source': history_source}
        self.async_write_ha_state()


class StrategyScheduleSensor(BaseEnergySensor):
    """Economical boost windows; advisory only until PV/SOC pipeline is validated."""
    _attr_name = "EnergyPlan strategy schedule"
    _attr_icon = 'mdi:calendar-clock'

    def __init__(self, entry):
        super().__init__(entry, 'strategy_schedule')
        self._attr_native_value = 'waiting_for_prices'

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        self.async_on_remove(data['tge'].async_add_listener(self._refresh))
        self.async_on_remove(data['rce'].async_add_listener(self._refresh))
        self.async_on_remove(data['open_meteo_pv'].async_add_listener(self._refresh))
        inputs = [self.config.get('strategy_soc_entity'), self.config.get('strategy_pv_forecast_entity'),
                  'sensor.energyplan_forecast_home_consumption']
        inputs = [entity for entity in inputs if entity]
        if inputs:
            self.async_on_remove(async_track_state_change_event(self.hass, inputs, self._inputs_changed))
        self.async_on_remove(async_track_time_change(self.hass, self._tick, minute=0, second=0))
        self._refresh()

    @callback
    def _tick(self, now):
        self._refresh()

    @callback
    def _inputs_changed(self, event):
        self._refresh()

    @callback
    def _refresh(self):
        from datetime import timedelta
        from zoneinfo import ZoneInfo

        from .tariffs.validator import zone_at
        config = self.config
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        sales = data['sales'].get(config.get('sales_tariff'))
        dist = data['distribution'].get(config.get('distribution_tariff'))
        now = dt_util.now().replace(minute=0, second=0, microsecond=0)
        prices = {}
        for i in range(48):
            t = now + timedelta(hours=i)
            if not sales or not dist:
                continue
            zone_s, zone_d = zone_at(sales, t), zone_at(dist, t)
            if zone_s is None or zone_d is None:
                continue
            raw = data['tge'].cache.get(t.date().isoformat(), {}).get(str(t.hour + 1))
            if sales.get('pricing_model') == 'dynamic_fixing_i':
                if raw is None:
                    continue
                sale = float(raw) / 1000 + float(config.get(CONF_DYNAMIC_MARKUP, 0))
            elif sales.get('pricing_model', 'fixed') == 'fixed':
                sale = float(sales['zones'][zone_s])
            else:
                continue
            price = (sale + float(dist['zones'][zone_d]) + float(config.get('additional_variable_fees_net_per_kwh', 0))) * (1 + float(config.get('vat_percent', 23)) / 100)
            prices[t] = round(price, 5)
        tomorrow = (now + timedelta(days=1)).date()
        def chosen(day, night):
            # Choose separately for each local calendar day.
            selected = set()
            for d in {t.date() for t in prices}:
                day_prices = {t:p for t,p in prices.items() if t.date() == d}
                selected.update(select_boost_hours(day_prices, day_count=day, night_count=night))
            return selected
        # Weather-aware heat-pump boost (task 22): the heat-pump runs only in
        # hours where the shared weather cache gives a positive demand; without
        # weather data the plain cheapest-hours model applies (documented in
        # the strategy_heat_model attribute).
        heat_model = 'cheapest_hours (no weather)'
        heat_eff = config.get('strategy_heat_pump_efficiency')
        heat_loss = config.get('strategy_building_heat_loss_w_k')
        if heat_eff and heat_loss:
            weather = data.get('weather')
            if weather is not None and getattr(weather, 'data', None):
                temps = {t: v.get('temperature_2m')
                         for t, v in weather.data.items()
                         if isinstance(v, dict)}
                demand = estimate_heat_hours(temps, float(heat_loss), float(heat_eff))
                if demand:
                    heat, heat_model = heat_boost_hours(prices, demand,
                                                        day_count=int(config.get('strategy_heat_day_hours', 2)),
                                                        night_count=int(config.get('strategy_heat_night_hours', 2)))
        if heat_model == 'cheapest_hours (no weather)':
            heat = chosen(int(config.get('strategy_heat_day_hours', 2)), int(config.get('strategy_heat_night_hours', 2)))
        dhw = chosen(int(config.get('strategy_dhw_day_hours', 1)), int(config.get('strategy_dhw_night_hours', 1)))
        schedule = [{'x': t.isoformat(), 'price': p, 'dhw': int(t in dhw), 'heat': int(t in heat)} for t,p in sorted(prices.items())]
        # Read SOC and timestamped hourly PV production; missing values remain missing.
        soc_entity = config.get('strategy_soc_entity')
        pv_entity = config.get('strategy_pv_forecast_entity')
        soc = parse_soc(self.hass.states.get(soc_entity)) if soc_entity else None
        pv_state = self.hass.states.get(pv_entity) if pv_entity else None
        tz = ZoneInfo(self.hass.config.time_zone)
        entity_forecast = parse_pv_forecast(pv_state.attributes, local_tz=tz) if pv_state else {}
        om_forecast = {}
        for stamp, value in data['open_meteo_pv'].cached.items():
            try:
                om_forecast[datetime.fromisoformat(stamp).astimezone(tz)] = float(value)
            except (ValueError, TypeError):
                continue
        # Source precedence (task 23): explicit entity first, internal model
        # fills the hours it does not cover; coverage reported per source.
        pv_source, pv_coverage = resolve_pv_source(entity_forecast, om_forecast, pv_entity)
        pv_forecast = {**om_forecast, **entity_forecast}
        home_state = self.hass.states.get('sensor.energyplan_forecast_home_consumption')
        home_forecast = {}
        if home_state:
            for item in home_state.attributes.get('points', []):
                try:
                    hour = datetime.fromisoformat(item['x']).astimezone(tz)
                    home_forecast[hour] = float(item['y'])
                except (KeyError, TypeError, ValueError):
                    continue
        forecast_plan = plan(prices, {}, pv_forecast, home_forecast, soc,
            float(config.get('strategy_battery_capacity_kwh', 15)),
            efficiency=float(config.get('battery_roundtrip_efficiency', 0.9)),
            degradation=float(config.get('battery_degradation_pln_kwh', 0.15)),
            dhw_day=int(config.get('strategy_dhw_day_hours', 1)),
            dhw_night=int(config.get('strategy_dhw_night_hours', 1)),
            heat_day=int(config.get('strategy_heat_day_hours', 2)),
            heat_night=int(config.get('strategy_heat_night_hours', 2)),
            dhw_hours=sorted(dhw), heat_hours=sorted(heat))
        current = forecast_plan.get('hours', {}).get(now.isoformat(), {})
        # Tomorrow's published prices drive the economic charge-vs-export verdict.
        tomorrow_prices = {t: p for t, p in prices.items() if t.date() == tomorrow}
        # Advisory export value: average of tomorrow's published PSE RCE, PLN/kWh.
        rce = data['rce']
        rce_local_tz = ZoneInfo('Europe/Warsaw')
        export_values = [price for stamp, price in rce.prices.items()
                         if datetime.fromisoformat(stamp).astimezone(rce_local_tz).date() == tomorrow]
        export_price = (sum(export_values) / len(export_values) / 1000) if len(export_values) >= 24 else None
        cap_net = float(config.get('dynamic_max_weighted_cap_net_per_kwh', 0) or 0)
        cap_gross = cap_net * (1 + float(config.get('vat_percent', 23)) / 100) if cap_net else None
        economic = economic_decision(
            tomorrow_prices, export_price, soc,
            capacity_kwh=float(config.get('strategy_battery_capacity_kwh', 15)),
            efficiency=float(config.get('battery_roundtrip_efficiency', 0.9)),
            degradation=float(config.get('battery_degradation_pln_kwh', 0.15)),
            cap_gross_per_kwh=cap_gross)
        self._record_shadow(data, now, prices, pv_forecast, home_forecast,
                            soc, forecast_plan.get('target_soc'), dhw, heat,
                            current, economic)
        self._attr_native_value = 'advisory' if prices else 'waiting_for_prices'
        self._attr_extra_state_attributes = {
            'sales_tariff': config.get('sales_tariff'), 'distribution_tariff': config.get('distribution_tariff'),
            'sales_tariff_name': sales.get('name') if sales else None,
            'distribution_tariff_name': dist.get('name') if dist else None,
            'pricing_basis': 'TGE Fixing I + sales markup + selected distribution tariff + variable fees + VAT' if sales and sales.get('pricing_model') == 'dynamic_fixing_i' else 'Configured fixed sales + selected distribution tariff + VAT',
            'soc_percent': soc, 'pv_forecast_source': pv_source,
            'pv_forecast_coverage': len(pv_forecast),
            'pv_forecast_coverage_by_source': pv_coverage,
            'home_forecast_coverage': len(home_forecast),
            'planner_status': forecast_plan.get('status'),
            'planner_missing': forecast_plan.get('missing', []),
            'target_soc_percent': forecast_plan.get('target_soc'),
            'battery_recommendation': current.get('battery', 'hold'),
            'pv_recommendation': current.get('pv', 'hold'),
            'battery_plan': [{'x': x, 'action': row['battery'], 'pv': row['pv'],
                              'surplus_kwh': row['forecast_surplus_kwh']}
                              for x, row in forecast_plan.get('hours', {}).items()],
            'schedule': schedule, 'dhw_hours': [t.isoformat() for t in sorted(dhw)],
            'heat_hours': [t.isoformat() for t in sorted(heat)],
            'heat_boost_model': heat_model,
            'tomorrow_date': tomorrow.isoformat(),
            'tomorrow_price_coverage': f'{len(tomorrow_prices)}/24',
            'tomorrow_export_price_pln_kwh': (round(export_price, 4) if export_price is not None else None),
            'rce_tomorrow_intervals': len(export_values),
            'max_cap_gross_pln_kwh': (round(cap_gross, 4) if cap_gross else None),
            'economic': economic,
            'automation_allowed': False,
            'reason': 'Advisory boost schedule; temperature, PV forecast, SOC and device safety not validated',
            'coverage': f'{len(prices)}/48',
            'note': 'Only published prices are used; no zero price substitutions. Incomplete future day is not filled.'}
        self.async_write_ha_state()

    def _record_shadow(self, data, now, prices, pv_forecast, home_forecast,
                       soc, target_soc, dhw, heat, current, economic):
        """Task 25: log this hour's recommendation (once per local hour).

        The record keeps the exact inputs the plan used, so the
        recommendation can be compared afterwards with what actually
        happened (boost hour vs real heat-pump runtime, PV forecast vs
        measured yield, ...).
        """
        try:
            shadow = data.get('shadow')
            if shadow is None:
                return
            pv_hour = pv_forecast.get(now)
            home_hour = home_forecast.get(now)
            added = shadow.record(now, {
                'soc': soc,
                'pv_forecast_kwh': (round(float(pv_hour), 4) if pv_hour is not None else None),
                'home_forecast_kwh': (round(float(home_hour), 4) if home_hour is not None else None),
                'prices_used': {'hour': prices.get(now), 'coverage': f'{len(prices)}/48'},
                'verdict': economic.get('verdict'),
                'target_soc': target_soc,
                'dhw': now in dhw,
                'heat': now in heat,
            })
            if added:
                self.hass.async_create_task(shadow.async_flush())
        except Exception as exc:  # noqa: BLE001 - shadow logging is best-effort
            _LOGGER.warning('EnergyPlan: shadow log record failed: %s', exc)


class ForecastAccuracySensor(BaseEnergySensor):
    """Task 25: forecast vs measurement (MAE per source, last full day).

    Compares what the advisory strategy logged (shadow log, once per hour)
    with what the counters actually measured: PV from
    ``strategy_pv_energy_entity`` and household consumption from the five-
    counter balance (same source as ``forecast_home_consumption``), with the
    single demand statistic as fallback. Missing measurement is reported as
    ``no_measurement`` — never as a zero error.
    """
    _attr_name = "EnergyPlan forecast accuracy"
    _attr_icon = 'mdi:target'
    _attr_native_unit_of_measurement = "kWh"

    def __init__(self, entry):
        super().__init__(entry, 'forecast_accuracy')
        self._attr_native_value = None
        self._attr_extra_state_attributes = {'status': 'waiting', 'date': None,
                                             'pv': {'mae_kwh': None, 'hours': 0, 'coverage': '0/0'},
                                             'home': {'mae_kwh': None, 'hours': 0, 'coverage': '0/0'},
                                             'reason': 'waiting for a full day of shadow log'}

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_change(self.hass, self._tick, minute=5, second=0))
        self.hass.async_create_task(self._update())

    @callback
    def _tick(self, now):
        self.hass.async_create_task(self._update())

    def _counter_sources(self):
        return {
            'import': self.config.get('grid_import_energy_sensor'),
            'export': self.config.get('grid_export_energy_sensor'),
            'pv': self.config.get('strategy_pv_energy_entity'),
            'charge': self.config.get('strategy_battery_charge_entity'),
            'discharge': self.config.get('strategy_battery_discharge_entity'),
        }

    async def _hourly_window(self, start, end, sources):
        """Hourly (PV, home) kWh for a window from counter state history."""
        from datetime import timedelta

        from .energy_balance import hourly_from_samples, parse_history_states
        try:
            state_by_entity = await async_read_counter_states(
                self.hass, [v for v in sources.values() if v], start - timedelta(hours=1), end)
        except Exception as exc:  # noqa: BLE001 - report as missing, do not break the sensor
            return {}, f'history: {exc.__class__.__name__}: {exc}'
        parsed = parse_history_states(state_by_entity)
        samples = {key: parsed[entity] for key, entity in sources.items() if parsed.get(entity)}
        if len(samples) not in (1, 5):
            missing = [f'{key}={entity}' for key, entity in sources.items() if not parsed.get(entity)]
            return {}, ('no usable counter readings: ' + ', '.join(missing)) if missing else 'incomplete counter set'
        pv_map, home_map = {}, {}
        for hour, value in sorted(hourly_from_samples(samples, start, end).items()):
            if 'pv' in samples:
                pv_map[hour] = value
            if len(samples) == 5:
                home_map[hour] = value
        return {'pv': pv_map, 'home': home_map}, None

    async def _update(self):
        from datetime import timedelta

        from homeassistant.util import dt as dt_util
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        shadow = data.get('shadow')
        rows = getattr(shadow, 'rows', None) if shadow is not None else None
        if not rows:
            self._attr_native_value = None
            self._attr_extra_state_attributes = {'status': 'no_evaluation', 'date': None,
                'pv': {'mae_kwh': None, 'hours': 0, 'coverage': '0/0'},
                'home': {'mae_kwh': None, 'hours': 0, 'coverage': '0/0'},
                'reason': 'shadow log is empty — the strategy has not logged a full day yet'}
            self.async_write_ha_state()
            return
        now = dt_util.now().replace(minute=0, second=0, microsecond=0)
        day = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
        # Window: the whole previous local day plus the start of today; the
        # shadow log keys select only the full day. One extra hour of counter
        # baseline before window start feeds the first-hour interpolation.
        window_start, window_end = now - timedelta(days=1), now
        sources = self._counter_sources()
        statistic = self.config.get('strategy_home_energy_entity')
        if not any(sources.values()) and not statistic:
            self._attr_native_value = None
            self._attr_extra_state_attributes = {'status': 'not_configured', 'date': day.isoformat(),
                'pv': {'mae_kwh': None, 'hours': 0, 'coverage': '0/0'},
                'home': {'mae_kwh': None, 'hours': 0, 'coverage': '0/0'},
                'reason': 'no measurement source configured (counters or home energy statistic)'}
            self.async_write_ha_state()
            return
        pv_measured, home_measured, measured_source = {}, {}, None
        window_result, window_reason = await self._hourly_window(window_start, window_end, sources)
        if window_reason is None:
            pv_measured = window_result.get('pv', {})
            home_measured = window_result.get('home', {})
            measured_source = 'counters'
        if not home_measured and statistic:
            # Fallback hierarchy, same as forecast_home_consumption.
            try:
                fallback = await async_read_hourly_consumption(self.hass, statistic, window_start, window_end)
            except Exception as exc:  # noqa: BLE001
                fallback = {}
            if fallback:
                home_measured = fallback
                measured_source = 'statistic'
        result = evaluate_day(rows, pv_measured, home_measured, day=day.date())
        self._attr_native_value = result['home']['mae_kwh']
        self._attr_extra_state_attributes = {'status': result['status'], 'date': result['date'],
                                             'pv': result['pv'], 'home': result['home'],
                                             'measured_source': measured_source,
                                             'reason': result['reason'],
                                             'note': 'MAE of the advisory forecast vs counter measurement; missing measurement is reported, never a zero error'}
        self.async_write_ha_state()


class OpenMeteoPVSensor(BaseEnergySensor):
    """Read-only advisory PV estimates; no automation authority."""
    def __init__(self, entry, kind):
        super().__init__(entry, f'pv_forecast_{kind}')
        self.kind = kind
        self._attr_name = f'EnergyPlan PV forecast {kind}'
        if kind != 'status':
            self._attr_native_unit_of_measurement = 'kWh'

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        pv = self.hass.data[DOMAIN][self.entry.entry_id]['open_meteo_pv']
        self.async_on_remove(pv.async_add_listener(self._refresh))
        self._refresh()

    @callback
    def _refresh(self):
        from datetime import timedelta
        pv = self.hass.data[DOMAIN][self.entry.entry_id]['open_meteo_pv']
        now = dt_util.now().astimezone(ZoneInfo('Europe/Warsaw'))
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if self.kind == 'status':
            self._attr_native_value = 'ok' if pv.last_success and not pv.last_error else ('stale' if pv.cached else 'unavailable')
            self._attr_extra_state_attributes = {'last_success': pv.last_success, 'last_error': pv.last_error,
                                                  'method': 'Open-Meteo global tilted irradiance estimate'}
        else:
            if self.kind == 'today':
                a, b = start, start + timedelta(days=1)
            elif self.kind == 'tomorrow':
                a, b = start + timedelta(days=1), start + timedelta(days=2)
            else:
                a, b = now, now + timedelta(hours=24)
            from datetime import datetime
            points = [{'x': stamp, 'y': value} for stamp, value in pv.cached.items()
                      if a <= datetime.fromisoformat(stamp) < b]
            self._attr_native_value = round(sum(p['y'] for p in points), 3) if points else None
            self._attr_extra_state_attributes = {'hourly': points, 'source': 'open-meteo', 'estimated': True,
                                                  'model': 'clear_sky + cloud_cover',
                                                  'last_success': pv.last_success, 'last_error': pv.last_error,
                                                  'method': 'clear-sky sun position x cloud cover x kWp x performance ratio (shared weather data, task 22/23)'}
        self.async_write_ha_state()


class WeatherSensor(BaseEnergySensor):
    """Shared Open-Meteo weather view (task 22): temperature / cloud cover.

    Reads the shared ``WeatherCoordinator`` cache (the ONLY weather source —
    the PV forecast of task 23 computes from the same data, so no second API
    call exists). ``state`` is the value for the current hour; the ``hourly``
    attribute carries the full 3-day forecast. ``estimated: false`` — this is
    forecast data from the provider, not an integration-side estimate.
    """

    def __init__(self, entry, kind):
        super().__init__(entry, f"weather_{kind}_forecast")
        self.kind = kind
        self._attr_name = f"EnergyPlan weather {kind}"
        self._attr_icon = "mdi:thermometer" if kind == "temperature" else "mdi:cloud"
        self._attr_native_unit_of_measurement = "°C" if kind == "temperature" else "%"

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        weather = data.get("weather")
        if weather is not None:
            self.async_on_remove(weather.async_add_listener(self._refresh))
        self.async_on_remove(async_track_time_change(self.hass, self._tick, minute=0, second=0))
        self._refresh()

    @callback
    def _tick(self, now):
        self._refresh()

    @callback
    def _refresh(self):
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        weather = data.get("weather")
        cache = getattr(weather, "data", None) or {} if weather is not None else {}
        now = dt_util.now()
        hour = now.replace(minute=0, second=0, microsecond=0)
        field = "temperature_2m" if self.kind == "temperature" else "cloud_cover"
        entry = cache.get(hour)
        value = entry.get(field) if entry is not None else None
        points = [{"x": stamp.isoformat(), "y": item.get(field)}
                  for stamp, item in sorted(cache.items())]
        self._attr_native_value = value
        self._attr_extra_state_attributes = {
            "hourly": points,
            "source": "open-meteo",
            "estimated": False,
            "status": weather_status(weather),
            "last_success": getattr(weather, "last_success", None),
            "last_error": getattr(weather, "last_error", None),
        }
        self.async_write_ha_state()


class DataHealthSensor(BaseEnergySensor):
    """Single, category-level view of data source health (task 20).

    Aggregates the *existing* per-source statuses (meters, TGE, RCE, tariff
    versions, PV forecast, home history) — it never re-fetches anything and
    never duplicates raw data. ``state`` is the overall ``ok`` /
    ``degraded`` / ``missing``; the attributes break it down per category
    and list the consequences (``impacts``). Subscribes to the journal and
    to every coordinator, so it refreshes without polling.
    """
    _attr_name = "Data health"
    _attr_icon = "mdi:heart-multiple-outline"
    _attr_native_value = "degraded"

    def __init__(self, entry):
        super().__init__(entry, "data_health")

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        self.async_on_remove(data["journal"].subscribe(self._refresh))
        self.async_on_remove(data["tge"].async_add_listener(self._refresh))
        self.async_on_remove(data["rce"].async_add_listener(self._refresh))
        self.async_on_remove(data["open_meteo_pv"].async_add_listener(self._refresh))
        self.async_on_remove(async_track_time_change(self.hass, self._tick, minute=0, second=0))
        self._refresh()

    @callback
    def _tick(self, now):
        self._refresh()

    @callback
    def _refresh(self):
        from pathlib import Path

        from .tariffs.validator import tariff_versions

        config = self.config
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        now = dt_util.now()
        # 1. Meters — the same check SourceSensor uses, so the two never diverge.
        import_entity = _config_value(config, CONF_GRID_IMPORT,
                                      "import_energy_entity", "grid_import_entity",
                                      "import_sensor", CONF_IMPORT)
        export_entity = _config_value(config, CONF_GRID_EXPORT,
                                      "export_energy_entity", "grid_export_entity",
                                      "export_sensor", CONF_EXPORT)
        import_status = meter_status(import_entity, self.hass.states.get(import_entity))
        export_status = meter_status(export_entity, self.hass.states.get(export_entity))
        # Home history status comes from the forecast sensor's own report.
        home_state = self.hass.states.get("sensor.energyplan_forecast_home_consumption")
        home_attrs = home_state.attributes if home_state else {}
        home_history = home_attrs.get("status", "not_configured")
        if home_history in ("partial", "error"):
            home_history = "degraded"
        if home_history == "ok" and isinstance(home_attrs.get("source"), str) \
                and not home_attrs["source"].startswith("balance("):
            home_history = "fallback"
        # 2. Prices.
        tge = data["tge"]
        rce = data["rce"]
        # 3. Tariffs — version windows and gaps from the immutable catalog.
        root = Path(__file__).parent / "tariffs"
        tariff_infos = {}
        for kind, key in (("sales", CONF_SALES), ("distribution", CONF_DISTRIBUTION)):
            tariff_id = config_value(config, key)
            tariff = data[kind].get(tariff_id)
            info = {"ok": tariff is not None, "valid_window": None, "gap": None}
            if tariff is not None:
                info["valid_window"] = f"{tariff.get('valid_from')}..{tariff.get('valid_to')}"
                try:
                    info["gap"] = detect_gap(tariff_versions(root, kind, tariff_id))
                except Exception:  # noqa: BLE001 — fail closed on malformed history
                    _LOGGER.debug("tariff_versions failed for %s", tariff_id, exc_info=True)
                    info["ok"] = False
            tariff_infos[kind] = info
        report = build_data_health(
            import_status=import_status,
            export_status=export_status,
            home_history=home_history,
            tge_status_=tge_status(tge, now),
            rce_status_=rce_status(rce, now),
            coverage_48h_=dh_coverage_48h(tge, now),
            sales_ok=tariff_infos["sales"]["ok"],
            distribution_ok=tariff_infos["distribution"]["ok"],
            valid_window=tariff_infos["sales"]["valid_window"] or tariff_infos["distribution"]["valid_window"],
            tariff_gap=tariff_infos["sales"]["gap"] or tariff_infos["distribution"]["gap"],
            pv_status_=pv_status(data["open_meteo_pv"]),
            fee_valid_to_=max((f.get("valid_to") for f in (data.get("fees") or [])
                               if f.get("valid_to")), default=None),
            config=config,
            home_forecast_status=home_history,
            weather_status_=weather_status(data.get("weather")),
        )
        self._attr_native_value = report.pop("overall")
        self._attr_extra_state_attributes = report
        self.async_write_ha_state()
