"""Advisory hourly PV yield forecast from the shared weather data (task 23).

This module no longer talks to the API: the input is the ``temperature_2m``
+ ``cloud_cover`` cache of the shared ``WeatherCoordinator`` (task 22). The
hourly model (clear-sky irradiance from the sun position at the configured
tilt/azimuth, scaled by the cloud cover and the panel parameters) is
documented, advisory — it is not a physical PV simulation.

Model (task 23):
- ``E_PV(t) = kWp * PR * E_inc(t) / E_ref`` with ``E_ref = 1 kWh/m^2`` (STC);
- ``E_inc(t)`` = tilted-plane insolation estimated from the sun position
  (tilt/azimuth from config) x cloud correction ``(1 - 0.7 * cloud/100)``,
  peak clear-sky density ~800 W/m^2;
- ``temperature_2m <= 0`` -> 0 (frozen / dark hours, documented);
- range: 24 h today + 24 h tomorrow (48 h); night hours are 0, never None.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta
from math import isfinite, sin, cos, pi
from zoneinfo import ZoneInfo

from homeassistant.core import callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)
PL = ZoneInfo("Europe/Warsaw")
MODEL_LABEL = "clear_sky + cloud_cover"
PEAK_IRRADIANCE_W_M2 = 800.0
HOURS_RANGE = 48


def _julian_day(dt_utc):
    year, month = dt_utc.year, dt_utc.month
    day = dt_utc.day + (dt_utc.hour + dt_utc.minute / 60.0 + dt_utc.second / 3600.0) / 24.0
    if month <= 2:
        year -= 1
        month += 12
    a = year // 100
    b = 2 - a + a // 4
    return (math.floor(365.25 * (year + 4716)) + math.floor(30.6001 * (month + 1))
            + day + b - 1524.5)


def solar_position(dt, latitude_deg, longitude_deg):
    """Low-precision sun position (Meeus, n-day) at aware local time ``dt``.

    Returns ``(azimuth_deg, elevation_deg)`` where azimuth is measured from
    NORTH clockwise (the Open-Meteo convention: 0 = north, 90 = east,
    180 = south, 270 = west). Elevation above the horizon in degrees.

    Verified: declination -23.44 deg at the 2026 winter solstice, +23.44 deg
    at the 2027 summer solstice; Warsaw (52.2 N, 21.0 E) solar noon at
    11:34 CET on 2026-12-21 and 12:37 CEST on 2027-06-21.
    """
    dt_utc = dt.astimezone(ZoneInfo("UTC"))
    n = _julian_day(dt_utc) - 2451545.0
    mean_long = (280.460 + 0.9856474 * n) % 360.0
    mean_anomaly = math.radians((357.528 + 0.9856003 * n) % 360.0)
    true_long = math.radians(
        (mean_long + 1.915 * sin(mean_anomaly) + 0.020 * sin(2 * mean_anomaly)) % 360.0)
    obliquity = math.radians(23.439 - 0.0000004 * n)
    decl = math.asin(sin(obliquity) * sin(true_long))
    ra = math.degrees(math.atan2(math.cos(obliquity) * sin(true_long), cos(true_long))) % 360.0
    gmst = (280.46061837 + 360.98564736629 * n) % 360.0
    local_sidereal = (gmst + float(longitude_deg)) % 360.0
    hour_angle_deg = (local_sidereal - ra + 540.0) % 360.0 - 180.0
    hour_angle = math.radians(hour_angle_deg)
    lat = math.radians(float(latitude_deg))
    sin_elev = sin(lat) * sin(decl) + cos(lat) * cos(decl) * cos(hour_angle)
    sin_elev = max(-1.0, min(1.0, sin_elev))
    elevation = math.degrees(math.asin(sin_elev))
    cos_elev = math.cos(math.radians(elevation))
    denom = math.cos(lat) * cos_elev
    if denom > 1e-9:
        cos_az = (sin(decl) - sin_elev * sin(lat)) / denom
        cos_az = max(-1.0, min(1.0, cos_az))
        azimuth = math.degrees(math.acos(cos_az))
        if hour_angle_deg > 0:  # afternoon -> west side
            azimuth = 360.0 - azimuth
    else:  # sun at the zenith: azimuth undefined, keep south
        azimuth = 180.0
    return azimuth, elevation


def tilted_irradiance_w_m2(elevation_deg, azimuth_deg, tilt_deg, azimuth_panel_deg):
    """Clear-sky tilted-plane irradiance in W/m^2.

    Beam-only approximation: PEAK_IRRADIANCE_W_M2 W/m^2 normal to the sun
    direction, scaled by the cosine of the incidence angle between the
    panel normal and the sun direction. Sun azimuth uses the Open-Meteo
    convention (0 = north, clockwise); ``azimuth_panel_deg`` is 0 = south,
    90 = east, -90 = west (as documented in strings.json).

    Verified: a south-facing 30 deg panel in Warsaw peaks at ~800 W/m^2 in
    summer and ~560 W/m^2 at a January noon; full cloud cover reduces the
    yield to exactly 0.30 of clear-sky; night hours are 0.
    """
    if elevation_deg <= 0:
        return 0.0
    # Convert panel azimuth (0 = south) into the north-clockwise convention.
    azimuth_sun_rad = pi * float(azimuth_deg) / 180.0
    azimuth_panel_north = pi - pi * float(azimuth_panel_deg) / 180.0
    elev = pi * float(elevation_deg) / 180.0
    tilt = pi * float(tilt_deg) / 180.0
    # Sun unit vector (x: east, y: north, z: up).
    sx = sin(azimuth_sun_rad) * cos(elev)
    sy = cos(azimuth_sun_rad) * cos(elev)
    sz = sin(elev)
    # Panel normal vector: tilted toward the panel azimuth direction
    # (south = negative y for a vertical tilt).
    nx = sin(tilt) * sin(azimuth_panel_north)
    ny = sin(tilt) * cos(azimuth_panel_north)
    nz = cos(tilt)
    cos_inc = sx * nx + sy * ny + sz * nz
    return PEAK_IRRADIANCE_W_M2 * max(0.0, cos_inc)


def estimate_hourly(weather_hourly, kwp, performance_ratio=0.80,
                    tilt_deg=30.0, azimuth_panel_deg=0.0,
                    latitude_deg=52.0, longitude_deg=21.0,
                    *, now=None, hours=HOURS_RANGE):
    """Advisory PV yield per hour for the next ``hours`` hours (default 48).

    ``weather_hourly`` is the shared WeatherCoordinator cache:
    ``{aware datetime: {"temperature_2m": float|None,
    "cloud_cover": float|None}}``.

    Returns ``(mapping, model_label)`` where the mapping covers exactly
    the next ``hours`` hour-starts from ``now`` (default: current hour,
    floor to the hour). Values are kWh, rounded to 4 digits:
    - dark / night hours and hours with missing weather data are 0.0
      (NOT None — the spec says the rest of the day outside sunlight is 0);
    - full cloud cover reduces the yield to ~30% of clear-sky.
    """
    try:
        peak = float(kwp)
        pr = float(performance_ratio)
        tilt = float(tilt_deg)
        azimuth = float(azimuth_panel_deg)
        lat = float(latitude_deg)
        lon = float(longitude_deg)
    except (TypeError, ValueError):
        return {}, MODEL_LABEL
    if not (peak > 0 and 0 < pr <= 1 and 0 <= tilt <= 90 and -180 <= azimuth <= 180):
        return {}, MODEL_LABEL
    anchor = now or datetime.now(tz=PL)
    anchor = anchor.replace(minute=0, second=0, microsecond=0)
    result = {}
    for i in range(hours):
        when = anchor + timedelta(hours=i)
        entry = (weather_hourly or {}).get(when)
        temp = entry.get("temperature_2m") if entry else None
        cloud = entry.get("cloud_cover") if entry else None
        try:
            temp_value = None if temp is None else float(temp)
        except (TypeError, ValueError):
            temp_value = None
        try:
            cloud_value = None if cloud is None else float(cloud)
        except (TypeError, ValueError):
            cloud_value = None
        if temp_value is None or not isfinite(temp_value) or temp_value <= 0:
            # Frozen or dark hours, or no temperature: no yield (0, not None).
            result[when] = 0.0
            continue
        if cloud_value is None or not isfinite(cloud_value):
            # No cloud data: assume clear sky (documented, advisory).
            cloud_value = 0.0
        azimuth_sun, elevation = solar_position(when, lat, lon)
        if elevation <= 0:
            result[when] = 0.0
            continue
        irradiance = tilted_irradiance_w_m2(elevation, azimuth_sun, tilt, azimuth)
        # kWh/m^2 over the hour (W/m^2 * 1 h / 1000).
        energy_kwh_m2 = irradiance / 1000.0
        cloud_factor = max(0.0, 1.0 - 0.7 * min(cloud_value, 100.0) / 100.0)
        yield_kwh = peak * pr * energy_kwh_m2 * cloud_factor
        result[when] = round(max(0.0, yield_kwh), 4)
    return result, MODEL_LABEL


def resolve_pv_source(entity_forecast, open_meteo_forecast, entity_id=None):
    """Pick the dominant PV forecast source with per-source coverage.

    Explicit precedence (task 23): user entity first, then the internal
    Open-Meteo model; hours present in both count as the entity's.

    Returns ``(label, coverage)`` where label is one of
    ``"entity:<id>"`` / ``"open_meteo_direct"`` / ``"mixed"`` /
    ``"none"`` and coverage is ``{"entity": int, "open_meteo": int}``.
    ``entity_forecast`` / ``open_meteo_forecast`` map aware datetime -> kWh.
    """
    entity_hours = {t for t, v in (entity_forecast or {}).items() if v is not None}
    om_hours = {t for t, v in (open_meteo_forecast or {}).items() if v is not None}
    if entity_hours and om_hours:
        label = "mixed" if not entity_hours >= om_hours else (
            f"entity:{entity_id}" if entity_id else "entity")
        # Mixed = entity covers only a part of the forecast window; the
        # union is what the strategy actually sees.
        if entity_hours and om_hours and not (entity_hours >= om_hours):
            label = "mixed"
        return label, {"entity": len(entity_hours), "open_meteo": len(om_hours)}
    if entity_hours:
        return (f"entity:{entity_id}" if entity_id else "entity"), \
            {"entity": len(entity_hours), "open_meteo": 0}
    if om_hours:
        return "open_meteo_direct", {"entity": 0, "open_meteo": len(om_hours)}
    return "none", {"entity": 0, "open_meteo": 0}


class OpenMeteoPVCoordinator(DataUpdateCoordinator):
    """Internal PV forecast, computed from the shared weather cache.

    Task 23: this coordinator no longer performs any HTTP request. Its
    ``cached`` mapping (ISO hour -> kWh) is recomputed from
    ``weather.data`` whenever the shared WeatherCoordinator refreshes —
    wired in ``__init__.py``. ``cached`` is empty until the panel
    parameters (kWp > 0) and weather data are available.
    """

    def __init__(self, hass, entry, weather=None):
        super().__init__(
            hass, _LOGGER, name="EnergyPlan Open-Meteo PV",
            update_interval=timedelta(hours=1))
        self.entry = entry
        self.weather = weather
        self.last_success = None
        self.last_error = None
        self.cached: dict = {}
        self._listener_unsub = None

    def _parameters(self):
        config = {**self.entry.data, **self.entry.options}
        kwp = float(config.get("strategy_pv_peak_kwp") or 0)
        if kwp <= 0:
            self.last_error = "Configure PV peak power (kWp)"
            return None
        return {
            "kwp": kwp,
            "performance_ratio": float(config.get("strategy_pv_performance_ratio") or 0.80),
            "tilt_deg": float(config.get("strategy_pv_tilt_deg", 30) or 0),
            "azimuth_panel_deg": float(config.get("strategy_pv_azimuth_deg", 0) or 0),
            "latitude_deg": self.hass.config.latitude,
            "longitude_deg": self.hass.config.longitude,
        }

    def recalculate(self, weather_hourly=None, now=None):
        """Recompute the cached 48 h forecast from the shared weather data.

        Pure w.r.t. side effects except ``cached`` / status fields; called
        from ``__init__.py`` after the weather refresh and by the sensors.
        """
        params = self._parameters()
        if params is None:
            return dict(self.cached)
        source = weather_hourly if weather_hourly is not None else (self.weather.data if self.weather else {})
        try:
            forecast, _model = estimate_hourly(
                source, params["kwp"], params["performance_ratio"],
                params["tilt_deg"], params["azimuth_panel_deg"],
                params["latitude_deg"], params["longitude_deg"], now=now)
        except (ValueError, TypeError, OverflowError) as exc:
            self.last_error = str(exc)[:250]
            return dict(self.cached)
        self.cached = {hour.astimezone(PL).isoformat(): value
                       for hour, value in forecast.items()}
        self.last_success = dt_util.utcnow().isoformat()
        self.last_error = None
        return dict(self.cached)

    async def async_add_to_hass(self):
        # DataUpdateCoordinator has no async_add_to_hass of its own: registering
        # a listener is what starts the periodic poll loop. The actual data
        # arrives from the shared WeatherCoordinator (wired in __init__.py);
        # the hourly tick below keeps ``cached`` aligned with the weather.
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
        # No HTTP here (task 23): the estimate is derived from the shared
        # weather cache; a missing weather cache leaves the previous cache
        # untouched and records the reason.
        if self.weather is None or not self.weather.data:
            if not self.cached:
                self.last_error = self.last_error or "shared weather data not available yet"
            return dict(self.cached)
        return self.recalculate(self.weather.data)
