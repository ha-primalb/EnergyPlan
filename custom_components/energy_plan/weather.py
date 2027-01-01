"""Shared weather data for EnergyPlan (task 22).

One ``WeatherCoordinator`` fetches the ONLY weather data the integration
uses: Open-Meteo hourly ``temperature_2m`` and ``cloud_cover`` for the next
3 days. Consumers (heat-pump demand model, task 22; PV yield forecast,
task 23) read this cache and never issue their own API calls.

Models (advisory, documented in docs/ARCHITECTURE.md §4):
- Heat demand: ``Q(t) = heat_loss_w_k * max(0, 21 - T_2m(t))`` W,
  ``E_pompa(t) = Q * 1h / efficiency / 1000`` kWh. ``T_wew = 21 °C`` is a
  constant, documented assumption. Missing data stays ``None`` — never 0.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from math import isfinite
from zoneinfo import ZoneInfo

import aiohttp
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)
PL = ZoneInfo("Europe/Warsaw")
API_URL = "https://api.open-meteo.com/v1/forecast"
FORECAST_DAYS = 3
HOURLY_FIELDS = "temperature_2m,cloud_cover"
INDOOR_TEMPERATURE_C = 21.0


def estimate_heat_hours(hourly, heat_loss_w_k, efficiency, indoor_c=INDOOR_TEMPERATURE_C):
    """Advisory heat-pump electricity demand per hour, in kWh.

    ``hourly`` is a mapping of aware datetime -> numeric outdoor
    temperature in degrees Celsius (any missing key simply stays missing).

    Returns a mapping of the same keys to kWh, where:
    - hours with a valid temperature are always present
      (0.0 when there is no demand at that hour);
    - hours without a temperature (or with a non-numeric one) map to
      ``None`` — missing data is never substituted with zero;
    - the result is empty when the parameters are unusable.
    """
    try:
        loss = float(heat_loss_w_k)
        eff = float(efficiency)
        indoor = float(indoor_c)
    except (TypeError, ValueError):
        return {}
    if loss <= 0 or not (0 < eff <= 10) or not isfinite(indoor):
        return {}
    result = {}
    for when, temp in hourly.items():
        if temp is None:
            result[when] = None
            continue
        try:
            outdoor = float(temp)
        except (TypeError, ValueError):
            result[when] = None
            continue
        if not isfinite(outdoor):
            result[when] = None
            continue
        # Q in W for the hour; E = Q * 1 h / efficiency / 1000 -> kWh.
        watts = loss * max(0.0, indoor - outdoor)
        result[when] = round(watts * 1.0 / eff / 1000.0, 4)
    return result


def parse_hourly_weather(payload, tz=PL):
    """Normalize an Open-Meteo forecast payload into the shared cache shape.

    Returns a mapping of aware datetime -> ``{"temperature_2m": float|None,
    "cloud_cover": float|None}``. Raises ``ValueError`` when the payload is
    incomplete (the coordinator treats that as a fetch error).
    """
    if not isinstance(payload, dict):
        raise ValueError("Open-Meteo payload is not an object")
    block = payload.get("hourly")
    if not isinstance(block, dict):
        raise ValueError("Open-Meteo hourly block missing")
    times = block.get("time")
    temps = block.get("temperature_2m")
    clouds = block.get("cloud_cover")
    if not times or temps is None or clouds is None:
        raise ValueError("Open-Meteo hourly weather data incomplete")
    if not (len(times) == len(temps) == len(clouds)):
        raise ValueError("Open-Meteo hourly arrays have mismatched lengths")

    def _num(value):
        if value is None:
            return None
        number = float(value)
        return number if isfinite(number) else None

    result = {}
    for stamp, temp, cloud in zip(times, temps, clouds):
        instant = datetime.fromisoformat(stamp)
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=tz)
        result[instant.astimezone(tz)] = {
            "temperature_2m": _num(temp),
            "cloud_cover": _num(cloud),
        }
    return result


def weather_status(weather):
    """ok / stale / unavailable for the shared weather cache (task 22)."""
    if weather is None:
        return "unavailable"
    data = getattr(weather, "data", None) or {}
    if getattr(weather, "last_success", None) and not getattr(weather, "last_error", None) and data:
        return "ok"
    if data:
        return "stale"
    return "unavailable"


class WeatherCoordinator(DataUpdateCoordinator):
    """Hourly Open-Meteo fetch of temperature_2m + cloud_cover (3 days).

    Lifecycle contract (tests/test_coordinator_lifecycle.py):
    ``async_add_to_hass`` starts the poll loop, ``async_shutdown`` calls
    ``super().async_shutdown()``. ``data`` is the shared mapping; consumers
    (open_meteo_pv, strategy heat model) never fetch the API themselves.
    """

    def __init__(self, hass, entry):
        super().__init__(
            hass, _LOGGER, name="EnergyPlan weather (Open-Meteo)",
            update_interval=timedelta(hours=1))
        self.entry = entry
        self.last_success = None
        self.last_error = None
        self.data: dict = {}
        self._listener_unsub = None

    async def async_add_to_hass(self):
        # DataUpdateCoordinator has no async_add_to_hass of its own: registering
        # a listener is what starts the periodic poll loop (the initial refresh
        # is already done by __init__.py).
        self._listener_unsub = self.async_add_listener(self._keep_polling, None)

    @callback
    def _keep_polling(self):
        # Intentionally empty; its presence drives the poller. HA invokes
        # update listeners with no arguments, so this must take none.
        pass

    async def async_shutdown(self):
        if self._listener_unsub is not None:
            self._listener_unsub()
            self._listener_unsub = None
        await super().async_shutdown()

    async def _async_update_data(self):
        config = {**self.entry.data, **self.entry.options}
        params = {
            "latitude": self.hass.config.latitude,
            "longitude": self.hass.config.longitude,
            "hourly": HOURLY_FIELDS,
            "forecast_days": FORECAST_DAYS,
            "timezone": "Europe/Warsaw",
        }
        try:
            session = async_get_clientsession(self.hass)
            async with session.get(API_URL, params=params,
                                   timeout=aiohttp.ClientTimeout(total=20)) as response:
                response.raise_for_status()
                payload = await response.json()
            self.data = parse_hourly_weather(payload)
            self.last_success = dt_util.utcnow().isoformat()
            self.last_error = None
        except (aiohttp.ClientError, TimeoutError, ValueError, TypeError, KeyError) as exc:
            self.last_error = str(exc)[:250]
        return dict(self.data)
