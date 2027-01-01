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
    CONF_GRID_EXPORT,
    CONF_GRID_IMPORT,
    CONF_IMPORT,
    CONF_SALES,
    CONF_SETTLEMENT,
    CONF_VAT,
    DEFAULT_VAT,
    DOMAIN,
)
from .pv_forecast import parse_pv_forecast, parse_soc
from .recorder_history import async_read_hourly_consumption, shift_weekly_profile
from .strategy import economic_decision, plan, select_boost_hours
from .tariffs.validator import zone_at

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
    entities = [PriceSensor(entry, "sales"), PriceSensor(entry, "distribution"), PriceSensor(entry, "total"), SourceSensor(entry, CONF_IMPORT), SourceSensor(entry, CONF_EXPORT), TGEPriceSensor(entry, "today"), TGEPriceSensor(entry, "tomorrow"), SettlementSensor(entry, "status"), SettlementSensor(entry, "import"), SettlementSensor(entry, "export"), SettlementSensor(entry, "credit"), RCEPriceSensor(entry, "current"), RCEPriceSensor(entry, "tomorrow_average"), InvoicePreviewSensor(entry), MonthlyInvoiceSensor(entry, "main"), MonthlyInvoiceSensor(entry, "comparison"), TGEThreeDaysSensor(entry), TGEStatusSensor(entry), MarketChartSensor(entry), StrategySensor(entry, "status"), StrategySensor(entry, "pv"), StrategySensor(entry, "battery"), StrategySensor(entry, "heat"), StrategySensor(entry, "dhw"), HomeForecastSensor(entry), OpenMeteoPVSensor(entry, "today"), OpenMeteoPVSensor(entry, "tomorrow"), OpenMeteoPVSensor(entry, "next_24h"), OpenMeteoPVSensor(entry, "status"), StrategyScheduleSensor(entry)]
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

def _config_value(config, canonical, *legacy):
    """Canonical config key first, legacy fallback for pre-v0.5 entries."""
    return config.get(canonical) or next((config.get(k) for k in legacy if config.get(k)), None)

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
    """Expose available partial monthly invoice without fabricating missing costs."""
    _attr_native_unit_of_measurement = "PLN"
    _attr_icon = "mdi:receipt-text"
    def __init__(self, entry, variant):
        super().__init__(entry, f"invoice_{variant}")
        self.variant = variant
        self._attr_name = f"Invoice {variant}"
    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        self.async_on_remove(data['journal'].subscribe(self._refresh))
        self.async_on_remove(data['rce'].async_add_listener(self._refresh))
        self.async_on_remove(data['tge'].async_add_listener(self._refresh))
        self._refresh()
    @callback
    def _refresh(self):
        data = self.hass.data[DOMAIN][self.entry.entry_id]
        config = self.config
        tariff = config.get('sales_tariff') if self.variant == 'main' else config.get('comparison_sales_tariff')
        if self.variant == 'comparison':
            self._attr_native_value = None
            self._attr_extra_state_attributes = {'status': 'comparison_not_calculated', 'tariff': tariff, 'monthly': {}}
        else:
            months = sorted({datetime.fromisoformat(r['timestamp']).astimezone(ZoneInfo('Europe/Warsaw')).strftime('%Y-%m')
                             for r in data['journal'].rows})
            monthly = {}
            errors = {}
            for month in months:
                try:
                    preview = data['journal'].invoice_preview(data, month=month)
                    monthly[month] = {
                        'status': 'provisional', 'to_pay': float(preview['estimated_to_date']),
                        'import_kwh': preview.get('import_kwh'),
                        'export_kwh': preview.get('export_kwh'),
                        'tariff_date': month,
                    }
                except (ValueError, TypeError, KeyError) as exc:
                    errors[month] = str(exc)
            current = dt_util.now().strftime('%Y-%m')
            self._attr_native_value = monthly.get(current, {}).get('to_pay')
            self._attr_extra_state_attributes = {
                'status': 'provisional' if monthly else 'unavailable',
                'tariff': tariff, 'monthly': monthly, 'missing_months': errors,
                'note': 'Historical tariff version selected per measured interval; only available measured data, not an official invoice',
            }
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
        self._stored_utc = None
        self._attr_extra_state_attributes = {"status": "not_configured", "points": [], "measured_points": [],
                                             "measured_readings": {}, "measured_reason": "not_configured"}

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_change(self.hass, self._tick, minute=5, second=0))
        self.hass.async_create_task(self._update())

    @callback
    def _tick(self, now):
        self.hass.async_create_task(self._update())

    @staticmethod
    def _recorder_session(recorder):
        """A DB session context manager, tolerating per-build API drift.

        Returns (context_manager, is_async): recent HA exposes
        `Recorder.async_async_session`, older builds
        `Recorder.async_session`, and ancient builds only the
        synchronous `Recorder.session`. All three were observed missing
        on different field builds; the SQL below works on any of them.
        """
        for name in ('async_async_session', 'async_session'):
            factory = getattr(recorder, name, None)
            if callable(factory):
                return factory(), True
        factory = getattr(recorder, 'session', None)
        if callable(factory):
            return factory(), False
        raise AttributeError('no session accessor on this recorder build')

    async def _stored_timestamps_utc(self):
        """Whether this recorder stores naive UTC (True) or naive local (False).

        HA changed this convention across releases. A recent `states` row
        is compared against both conventions and the closer one wins: the
        UTC offset difference is at least 1h, which dwarfs any row
        staleness. Cached per instance; on any failure UTC is assumed
        (the recent default).
        """
        if self._stored_utc is not None:
            return self._stored_utc
        from datetime import UTC, datetime

        from homeassistant.components.recorder import get_instance
        from sqlalchemy import text

        tz = dt_util.get_default_time_zone()
        verdict = True
        try:
            cm, is_async = self._recorder_session(get_instance(self.hass))
            probe = text('SELECT last_updated FROM states ORDER BY state_id DESC LIMIT 1')
            if is_async:
                async with cm as session:
                    stamp = (await session.execute(probe)).scalar_one_or_none()
            else:
                with cm as session:
                    stamp = session.execute(probe).scalar_one_or_none()
            if stamp is not None and stamp.tzinfo is None:
                as_utc = abs((datetime.now(UTC) - stamp.replace(tzinfo=UTC)).total_seconds())
                as_local = abs((dt_util.now() - stamp.replace(tzinfo=tz)).total_seconds())
                verdict = as_utc <= as_local
        except Exception:
            verdict = True
        self._stored_utc = verdict
        return verdict

    async def _read_counter_states(self, entity_ids, start, end=None):
        """Counter state-change rows from the Recorder DB for a window.

        A raw SQL query against `states_changes` joined to `states` (for
        `entity_id`) and `states_attributes` (for the attribute JSON) —
        the same schema HA's own history component reads, stable since
        2018. This avoids the history component and the recorder ORM
        models, whose APIs differ per build: `async_get_significant_states`,
        `recorder.models.StateChanges`, and even the session accessor name
        were all missing on different field builds. The recorder stores
        naive timestamps in UTC or local time depending on the build;
        `_stored_timestamps_utc()` probes the convention once. Aware
        window bounds are converted to the stored convention before the
        query, and each row stamp is converted to aware local time
        before returning. Rows are plain dicts grouped by entity id,
        shaped for `parse_history_states()` without tz (stamps already
        aware). Raises on failure so the caller can report the exact
        error.
        """
        from datetime import UTC

        from homeassistant.components.recorder import get_instance
        from sqlalchemy import text

        tz = dt_util.get_default_time_zone()
        stored_utc = await self._stored_timestamps_utc()

        def to_db(stamp):
            return stamp.astimezone(UTC if stored_utc else tz).replace(tzinfo=None)

        placeholders = ', '.join(f':e{i}' for i in range(len(entity_ids)))
        sql = (
            'SELECT st.entity_id, sc.last_updated, sc.state, sa.attributes '
            'FROM states_changes AS sc '
            'JOIN states AS st ON st.state_id = sc.state_id '
            'LEFT JOIN states_attributes AS sa ON sa.attributes_id = sc.attributes_id '
            f'WHERE st.entity_id IN ({placeholders}) '
            'AND sc.last_updated >= :start')
        params = {f'e{i}': entity_id for i, entity_id in enumerate(entity_ids)}
        params['start'] = to_db(start)
        if end is not None:
            sql += ' AND sc.last_updated <= :end'
            params['end'] = to_db(end)
        sql += ' ORDER BY sc.last_updated ASC'
        cm, is_async = self._recorder_session(get_instance(self.hass))
        if is_async:
            async with cm as session:
                result = await session.execute(text(sql), params)
                raw_rows = result.all()
        else:
            with cm as session:
                result = session.execute(text(sql), params)
                raw_rows = result.all()
        state_by_entity: dict = {}
        for row in raw_rows:
            stamp = row[1]
            if stamp is None:
                continue
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=UTC if stored_utc else tz)
            state_by_entity.setdefault(row[0], []).append(
                {'entity_id': row[0], 'state': row[2], 'attributes': row[3],
                 'last_updated': stamp.astimezone(tz)})
        return state_by_entity

    async def _counter_samples(self, balance_sources, window_start, window_end, buffer_before=0):
        """Aware local-time cumulative kWh samples per counter key.

        window_start/window_end (aware) bound the hours to compute;
        one extra hour of readings before window_start is always pulled
        so the first hour has an interpolation baseline. `_read_counter_states`
        returns rows whose stamps are already aware local time, so
        `parse_history_states` runs without a time-zone argument and
        downstream window math stays valid. Returns
        (samples, reading_counts, reason); reason names the exact
        failure so an empty result is diagnosable from attributes.
        """
        from datetime import timedelta

        from .energy_balance import parse_history_states
        start = window_start - timedelta(hours=buffer_before + 1)
        try:
            state_by_entity = await self._read_counter_states(list(balance_sources.values()), start, window_end)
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
        history_source = 'balance(import,export,pv,battery)' if use_balance else source
        measured, measured_counts, measured_reason = (
            await self._measured_today(balance_sources, now) if use_balance else ([], {}, 'balance not configured'))
        try:
            begin = target[0] - timedelta(days=7)
            finish = target[-1] - timedelta(days=7) + timedelta(hours=1)
            if use_balance:
                # Five counters are the primary demand model, read from the
                # Recorder state history (works without long-term statistics);
                # a single statistic is the fallback when the balance is empty.
                from .energy_balance import hourly_from_samples
                samples, counter_counts, counter_reason = await self._counter_samples(
                    balance_sources, begin, finish)
                history = hourly_from_samples(samples, begin, finish)
                if counter_reason:
                    forecast_reason = counter_reason
                else:
                    forecast_reason = None
                # A counter without enough readings breaks the balance; use
                # the single statistic if one is configured instead of going
                # empty.
                if not history and source:
                    history = await async_read_hourly_consumption(self.hass, source, begin, finish)
                    history_source = source
                    forecast_reason = (forecast_reason or 'balance empty; ') + 'fallback to ' + source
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
        dhw = chosen(int(config.get('strategy_dhw_day_hours', 1)), int(config.get('strategy_dhw_night_hours', 1)))
        heat = chosen(int(config.get('strategy_heat_day_hours', 2)), int(config.get('strategy_heat_night_hours', 2)))
        schedule = [{'x': t.isoformat(), 'price': p, 'dhw': int(t in dhw), 'heat': int(t in heat)} for t,p in sorted(prices.items())]
        # Read SOC and timestamped hourly PV production; missing values remain missing.
        soc_entity = config.get('strategy_soc_entity')
        pv_entity = config.get('strategy_pv_forecast_entity')
        soc = parse_soc(self.hass.states.get(soc_entity)) if soc_entity else None
        pv_state = self.hass.states.get(pv_entity) if pv_entity else None
        tz = ZoneInfo(self.hass.config.time_zone)
        pv_forecast = parse_pv_forecast(pv_state.attributes, local_tz=tz) if pv_state else {}
        pv_source = pv_entity if pv_forecast else 'open_meteo_direct'
        if not pv_forecast:
            for stamp, value in data['open_meteo_pv'].cached.items():
                try:
                    hour = datetime.fromisoformat(stamp).astimezone(tz)
                    pv_forecast[hour] = float(value)
                except (ValueError, TypeError):
                    continue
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
            heat_night=int(config.get('strategy_heat_night_hours', 2)))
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
        self._attr_native_value = 'advisory' if prices else 'waiting_for_prices'
        self._attr_extra_state_attributes = {
            'sales_tariff': config.get('sales_tariff'), 'distribution_tariff': config.get('distribution_tariff'),
            'sales_tariff_name': sales.get('name') if sales else None,
            'distribution_tariff_name': dist.get('name') if dist else None,
            'pricing_basis': 'TGE Fixing I + sales markup + selected distribution tariff + variable fees + VAT' if sales and sales.get('pricing_model') == 'dynamic_fixing_i' else 'Configured fixed sales + selected distribution tariff + VAT',
            'soc_percent': soc, 'pv_forecast_source': pv_source,
            'pv_forecast_coverage': len(pv_forecast),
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
                                                 'last_success': pv.last_success, 'last_error': pv.last_error,
                                                 'method': 'global tilted irradiance x kWp x performance ratio'}
        self.async_write_ha_state()
