"""TGE Fixing I coordinator with cached days and optional HA sensor fallback."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import logging
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from .tge import fetch_fixing

_LOGGER = logging.getLogger(__name__)
PL = ZoneInfo('Europe/Warsaw')


def parse_ha_prices(state, delivery_date):
    """Accept only dated, complete Fixing I data from a configured HA entity.

    Compatible with price arrays of PiotrMachowski/TGE and elmystico/ha-tge-rdn.
    No fallback to Fixing II, Nord Pool or forecasts.
    """
    if state is None:
        return None
    unit = str(state.attributes.get('unit_of_measurement', '')).lower()
    if unit not in ('pln/mwh', 'zł/mwh', 'zl/mwh'):
        return None  # Never mix PLN/kWh with PLN/MWh
    key = 'prices_today' if delivery_date == dt_util.now().date() else 'prices_tomorrow'
    # A date-specific array is required: yesterday cannot be inferred from today.
    if delivery_date not in (dt_util.now().date(), dt_util.now().date() + timedelta(days=1)):
        return None
    values = state.attributes.get(key)
    if not isinstance(values, list):
        return None
    prices = {}
    for item in values:
        if not isinstance(item, dict) or 'time' not in item or 'price' not in item:
            return None
        try:
            timestamp = datetime.fromisoformat(str(item['time']).replace('Z', '+00:00'))
            if timestamp.tzinfo is None:
                return None
            local = timestamp.astimezone(PL)
            if local.date() != delivery_date:
                return None
            hour = local.hour + 1
            price = float(item['price'])
            if not -10000 <= price <= 50000:
                return None
            if hour in prices:
                return None  # Ambiguous DST fall-back without indexed hours
            prices[hour] = price
        except (TypeError, ValueError, OverflowError):
            return None
    return prices if len(prices) == 24 and sorted(prices) == list(range(1,25)) else None


class TGECoordinator(DataUpdateCoordinator):
    def __init__(self, hass, logger, entry):
        super().__init__(hass, logger, name='TGE Fixing I', update_interval=timedelta(minutes=30))
        self.entry = entry
        self.cache = {}
        self.store = Store(hass, 1, f'energy_plan_{entry.entry_id}_tge')
        self.last_error = None
        self.sources = {}

    async def async_start(self):
        saved = await self.store.async_load() or {}
        self.cache = saved.get('cache', {})
        self.sources = saved.get('sources', {})
        await self.async_refresh()

    async def _async_update_data(self):
        today = dt_util.now().date()
        errors = []
        for day in (today, today + timedelta(days=1)):
            key = day.isoformat()
            if self.cache.get(key):
                continue
            try:
                prices = await fetch_fixing(self.hass, day)
                self.cache[key] = prices
                self.sources[key] = 'tge.pl:Fixing I'
            except Exception as exc:
                errors.append(f'{key}: {type(exc).__name__}: {str(exc)[:100]}')
                entity_id = self.entry.options.get('tge_fixing_i_entity') or self.entry.data.get('tge_fixing_i_entity')
                state = self.hass.states.get(entity_id) if entity_id else None
                prices = parse_ha_prices(state, day)
                if prices:
                    self.cache[key] = prices
                    self.sources[key] = f'HA:{entity_id}'
        self.last_error = '; '.join(errors)[:400] if errors else None
        cutoff = (today - timedelta(days=400)).isoformat()
        for key in list(self.cache):
            if key < cutoff:
                self.cache.pop(key, None)
                self.sources.pop(key, None)
        await self.store.async_save({'cache': self.cache, 'sources': self.sources})
        # A connection reset must not bring down the whole EnergyPlan coordinator.
        # An empty cache is not a successful price: sensors stay unavailable.
        if self.last_error:
            _LOGGER.debug('TGE data unavailable for some days: %s', self.last_error)
        return dict(self.cache)

    def for_interval(self, timestamp):
        local = datetime.fromisoformat(timestamp).astimezone(PL)
        day = self.cache.get(local.date().isoformat(), {})
        value = day.get(str(local.hour + 1), day.get(local.hour + 1))
        return value if value is not None else None
