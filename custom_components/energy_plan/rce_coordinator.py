"""Fetch verified PSE RCE by delivery day and retain a small persistent cache."""
from datetime import timedelta
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from .pse_rce import fetch_day

class RCECoordinator(DataUpdateCoordinator):
    def __init__(self, hass, logger, entry):
        super().__init__(hass, logger, name='PSE RCE', update_interval=timedelta(minutes=30))
        self.store = Store(hass, 1, f'energy_plan_{entry.entry_id}_rce')
        self.prices = {}
        self.errors = {}

    async def async_start(self):
        self.prices = (await self.store.async_load() or {}).get('prices', {})
        await self.async_refresh()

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
        from datetime import datetime, timezone
        t = datetime.fromisoformat(timestamp).astimezone(timezone.utc)
        key = t.replace(second=0, microsecond=0).isoformat()
        return self.prices.get(key)
