"""Fetch verified PSE RCE by delivery day and retain a small persistent cache."""
from datetime import UTC, timedelta

from homeassistant.core import callback
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .pse_rce import fetch_day


class RCECoordinator(DataUpdateCoordinator):
    def __init__(self, hass, logger, entry):
        super().__init__(hass, logger, name='PSE RCE', update_interval=timedelta(minutes=30))
        self.store = Store(hass, 1, f'energy_plan_{entry.entry_id}_rce')
        self.prices = {}
        self.errors = {}
        self._listener_unsub = None

    async def async_start(self):
        self.prices = (await self.store.async_load() or {}).get('prices', {})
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
        await self.store.async_save({'prices': self.prices})
        if self._listener_unsub is not None:
            self._listener_unsub()
            self._listener_unsub = None
        # Base cleanup: sets _shutdown_requested, cancels the internal refresh
        # timer and shuts down the debouncer so no further polling happens.
        await super().async_shutdown()

    async def _async_update_data(self):
        now = dt_util.now().date()
        days = [now - timedelta(days=1), now, now + timedelta(days=1)]
        for day in days:
            try:
                new = await fetch_day(self.hass, day)
                self.prices.update(new)
                self.errors.pop(day.isoformat(), None)
            except Exception as exc:
                self.errors[day.isoformat()] = str(exc)[:180]
        cutoff = (dt_util.utcnow() - timedelta(days=45)).isoformat()
        self.prices = {k:v for k,v in self.prices.items() if k >= cutoff}
        await self.store.async_save({'prices':self.prices})
        return dict(self.prices)

    def for_interval(self, timestamp):
        from datetime import datetime
        t = datetime.fromisoformat(timestamp)
        # Journal timestamps are naive UTC; naive inputs must not be
        # interpreted as server-local time (the lookup would miss the cache).
        if t.tzinfo is None:
            t = t.replace(tzinfo=UTC)
        key = t.astimezone(UTC).replace(second=0, microsecond=0).isoformat()
        return self.prices.get(key)
