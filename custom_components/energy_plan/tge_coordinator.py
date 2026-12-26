from datetime import timedelta
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.helpers.storage import Store
from datetime import datetime
from zoneinfo import ZoneInfo
from homeassistant.util import dt as dt_util
from .tge import fetch_fixing

class TGECoordinator(DataUpdateCoordinator):
    def __init__(self, hass, logger, entry):
        super().__init__(hass, logger, name='TGE Fixing I', update_interval=timedelta(minutes=30))
        self.cache = {}
        self.store = Store(hass, 1, f"energy_plan_{entry.entry_id}_tge")
        self.last_error = None

    async def async_start(self):
        self.cache = (await self.store.async_load() or {}).get("cache", {})
        await self.async_refresh()

    async def _async_update_data(self):
        today = dt_util.now().date()
        from datetime import timedelta
        for day in (today - timedelta(days=1), today, today + timedelta(days=1)):
            try:
                self.cache[day.isoformat()] = await fetch_fixing(self.hass, day)
                self.last_error = None
            except Exception as exc:
                self.last_error = str(exc)[:200]
        if not self.cache:
            raise UpdateFailed(self.last_error or 'No TGE data')
        for key in list(self.cache):
            if key < (today - timedelta(days=45)).isoformat():
                self.cache.pop(key)
        await self.store.async_save({"cache":self.cache})
        return dict(self.cache)

    def for_interval(self, timestamp):
        local = datetime.fromisoformat(timestamp).astimezone(ZoneInfo("Europe/Warsaw"))
        day = self.cache.get(local.date().isoformat(), {})
        return day.get(local.hour + 1) or day.get(str(local.hour + 1))
