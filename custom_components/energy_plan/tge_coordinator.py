"""TGE Fixing I coordinator with cached days and optional HA sensor fallback."""
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from homeassistant.core import callback
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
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
    key = 'prices_today' if delivery_date == dt_util.now().astimezone(PL).date() else 'prices_tomorrow'
    # A date-specific array is required: yesterday cannot be inferred from today.
    if delivery_date not in (dt_util.now().astimezone(PL).date(), dt_util.now().astimezone(PL).date() + timedelta(days=1)):
        return None
    values = state.attributes.get(key)
    if not isinstance(values, list):
        return None
    prices = {}
    for item in values:
        if not isinstance(item, dict) or 'time' not in item or 'price' not in item:
            return None
        try:
            timestamp = datetime.fromisoformat(str(item['time']))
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
        self.failed_attempts = {}
        self.backfill_batch_size = 3
        self.last_success = None
        self._listener_unsub = None

    async def async_start(self):
        saved = await self.store.async_load() or {}
        self.cache = saved.get('cache', {})
        self.sources = saved.get('sources', {})
        self.failed_attempts = saved.get('failed_attempts', {})
        self.last_success = saved.get('last_success')
        await self.async_refresh()

    async def async_add_to_hass(self):
        # DataUpdateCoordinator has no async_add_to_hass of its own: registering a
        # listener is what starts the periodic poll loop (async_start only loads the
        # Store and performs the one-shot first refresh).
        self._listener_unsub = self.async_add_listener(self._keep_polling, None)

    @callback
    def _keep_polling(self):
        # The listener body is intentionally empty; its presence drives the poller.
        # HA invokes update listeners with no arguments, so this must take none.
        pass

    async def async_shutdown(self):
        # Persist the freshest cache before the entry disappears from hass.data.
        # Idempotent: also called again by HA via the config_entry on_unload that
        # DataUpdateCoordinator.__init__ registers automatically.
        await self.store.async_save({'cache': self.cache, 'sources': self.sources, 'failed_attempts': self.failed_attempts, 'last_success': self.last_success})
        if self._listener_unsub is not None:
            self._listener_unsub()
            self._listener_unsub = None
        # Base cleanup: sets _shutdown_requested, cancels the internal refresh
        # timer and shuts down the debouncer so no further polling happens.
        await super().async_shutdown()

    async def _async_update_data(self):
        today = dt_util.now().astimezone(PL).date()
        errors = []
        # Current prices first, then a small batch of missing month days.
        month_start = today.replace(day=1)
        history = [month_start + timedelta(days=i) for i in range((today - month_start).days)]
        now = dt_util.now()
        pending_history = [day for day in history if not self.cache.get(day.isoformat())]
        attempted_history = 0
        for day in (today, today + timedelta(days=1), *reversed(pending_history)):
            key = day.isoformat()
            if self.cache.get(key):
                continue
            is_history = day < today
            if is_history:
                if attempted_history >= self.backfill_batch_size:
                    continue
                last = self.failed_attempts.get(key)
                if last:
                    try:
                        if now - datetime.fromisoformat(last) < timedelta(hours=6):
                            continue
                    except (ValueError, TypeError):
                        pass
                attempted_history += 1
            try:
                prices = None
                source = 'tge.pl:Fixing I'
                direct_error = None
                try:
                    prices = await fetch_fixing(self.hass, day)
                except Exception as exc:
                    direct_error = exc
                if prices is None and not is_history:
                    entity_id = (self.entry.options.get('tge_fixing_i_entity')
                                 or self.entry.data.get('tge_fixing_i_entity'))
                    if entity_id:
                        prices = parse_ha_prices(self.hass.states.get(entity_id), day)
                        if prices:
                            source = f'ha_entity:{entity_id}'
                if prices is None:
                    raise direct_error or ValueError('No valid TGE Fixing I prices')
                self.cache[key] = prices
                self.sources[key] = source
                self.last_success = now.isoformat()
                self.failed_attempts.pop(key, None)
            except Exception as exc:
                self.failed_attempts[key] = now.isoformat()
                errors.append(f'{key}: {type(exc).__name__}: {str(exc)[:100]}')
        self.last_error = '; '.join(errors)[:400] if errors else None
        cutoff = (today - timedelta(days=400)).isoformat()
        for key in list(self.cache):
            if key < cutoff:
                self.cache.pop(key, None)
                self.sources.pop(key, None)
                self.failed_attempts.pop(key, None)
        await self.store.async_save({'cache': self.cache, 'sources': self.sources, 'failed_attempts': self.failed_attempts, 'last_success': self.last_success})
        # A connection reset must not bring down the whole EnergyPlan coordinator.
        # An empty cache is not a successful price: sensors stay unavailable.
        if self.last_error:
            _LOGGER.debug('TGE data unavailable for some days: %s', self.last_error)
        return dict(self.cache)

    def for_interval(self, timestamp):
        from datetime import UTC
        t = datetime.fromisoformat(timestamp)
        # Journal timestamps are naive UTC; naive inputs must not be
        # interpreted as server-local time (the lookup would miss the cache).
        if t.tzinfo is None:
            t = t.replace(tzinfo=UTC)
        local = t.astimezone(PL)
        day = self.cache.get(local.date().isoformat(), {})
        value = day.get(str(local.hour + 1), day.get(local.hour + 1))
        return value if value is not None else None
