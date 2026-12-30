"""Advisory hourly PV estimate using Open-Meteo shortwave radiation.

This is a panel-plane irradiance approximation, not a panel-plane PV model.
"""
import logging
from datetime import timedelta
from zoneinfo import ZoneInfo

import aiohttp
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)
PL = ZoneInfo('Europe/Warsaw')


def estimate_hourly(payload, kwp, performance_ratio=0.80):
    hourly = payload.get('hourly') or {}
    times, irradiance = hourly.get('time', []), hourly.get('global_tilted_irradiance', [])
    if not times or len(times) != len(irradiance):
        raise ValueError('Open-Meteo hourly radiation data incomplete')
    from datetime import datetime
    result = {}
    for stamp, value in zip(times, irradiance, strict=False):
        hour = datetime.fromisoformat(stamp).replace(tzinfo=PL)
        if value is None or float(value) < 0:
            continue
        result[hour.isoformat()] = round(float(kwp) * float(performance_ratio) * min(float(value), 1400) / 1000, 4)
    return result


class OpenMeteoPVCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry):
        super().__init__(hass, _LOGGER, name='EnergyPlan Open-Meteo PV', update_interval=timedelta(hours=1))
        self.entry = entry
        self.last_success = None
        self.last_error = None
        self.cached = {}
        self._listener_unsub = None

    async def async_add_to_hass(self):
        # DataUpdateCoordinator has no async_add_to_hass of its own: registering a
        # listener is what starts the periodic poll loop (the initial refresh is
        # already done by __init__.py).
        self._listener_unsub = self.async_add_listener(self._keep_polling, None)

    @callback
    def _keep_polling(self):
        # The listener body is intentionally empty; its presence drives the poller.
        # HA invokes update listeners with no arguments, so this must take none.
        pass

    async def async_shutdown(self):
        if self._listener_unsub is not None:
            self._listener_unsub()
            self._listener_unsub = None
        # Base cleanup: sets _shutdown_requested, cancels the internal refresh
        # timer and shuts down the debouncer so no further polling happens.
        # Idempotent: also called again by HA via the config_entry on_unload that
        # DataUpdateCoordinator.__init__ registers automatically.
        await super().async_shutdown()

    async def _async_update_data(self):
        config = {**self.entry.data, **self.entry.options}
        kwp = float(config.get('strategy_pv_peak_kwp') or 0)
        if kwp <= 0:
            self.last_error = 'Configure PV peak power (kWp)'
            return dict(self.cached)
        params = {'latitude': self.hass.config.latitude, 'longitude': self.hass.config.longitude,
                  'hourly': 'global_tilted_irradiance', 'forecast_days': 3,
                  'timezone': 'Europe/Warsaw',
                  'tilt': float(config.get('strategy_pv_tilt_deg', 30)),
                  'azimuth': float(config.get('strategy_pv_azimuth_deg', 0))}
        try:
            session = async_get_clientsession(self.hass)
            async with session.get('https://api.open-meteo.com/v1/forecast', params=params,
                                   timeout=aiohttp.ClientTimeout(total=20)) as response:
                response.raise_for_status()
                payload = await response.json()
            self.cached = estimate_hourly(payload, kwp, float(config.get('strategy_pv_performance_ratio', 0.80)))
            self.last_success = dt_util.utcnow().isoformat()
            self.last_error = None
        except (aiohttp.ClientError, TimeoutError, ValueError, TypeError, KeyError) as exc:
            self.last_error = str(exc)[:250]
        return dict(self.cached)
