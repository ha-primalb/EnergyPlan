"""Unit tests for the shared weather cache (task 22) and the PV estimate
pipeline that consumes it (task 23).

Home Assistant modules are stubbed the same way as test_pse_rce.py /
test_tge.py so the integration modules load in the isolated runner.
"""
import importlib.util
import sys
import types
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

PL = ZoneInfo("Europe/Warsaw")

# --- Stub Home Assistant so weather.py / open_meteo_pv.py import cleanly. ---
def _mod(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m

ha = _mod("homeassistant")
core = _mod("homeassistant.core")
core.callback = lambda fn: fn
ha.core = core
helpers = _mod("homeassistant.helpers")
ha.helpers = helpers
aiohttp_client = _mod("homeassistant.helpers.aiohttp_client")
aiohttp_client.async_get_clientsession = lambda hass: None
helpers.aiohttp_client = aiohttp_client
update_coordinator = _mod("homeassistant.helpers.update_coordinator")


class DataUpdateCoordinator:
    def __init__(self, hass, logger, *, name, update_interval):
        self.data = None

    def async_add_listener(self, update_callback, event_data=None):
        return lambda: None


update_coordinator.DataUpdateCoordinator = DataUpdateCoordinator
helpers.update_coordinator = update_coordinator
util = _mod("homeassistant.util")
ha.util = util
dt = _mod("homeassistant.util.dt")
dt.utcnow = lambda: datetime.now(tz=ZoneInfo("UTC"))
util.dt = dt
_mod("aiohttp", ClientError=Exception, ClientTimeout=type("ClientTimeout", (), {"total": None}))

PKG = Path(__file__).resolve().parents[1] / "custom_components" / "energy_plan"


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, PKG / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


weather = _load("ep_weather", "weather.py")
om_pv = _load("ep_open_meteo_pv", "open_meteo_pv.py")
strategy = _load("ep_strategy", "strategy.py")


# ---------------------------------------------------------------- task 22
def test_heat_model_formula():
    # Q(t) = heat_loss_w_k * max(0, 21 - T), E = Q * 1h / efficiency / 1000.
    t = datetime(2026, 12, 31, 14, tzinfo=PL)
    demand = weather.estimate_heat_hours({t: 6.0}, 3000.0, 3.0)
    # 3000 W * (21 - 6) = 45000 W -> 45 kWh of heat / 3.0 COP = 15 kWh.
    assert demand == {t: 15.0}


def test_heat_no_demand_below_indoor():
    t = datetime(2026, 12, 31, 14, tzinfo=PL)
    assert weather.estimate_heat_hours({t: 25.0}, 3000.0, 3.0) == {t: 0.0}


def test_heat_missing_never_zero():
    t = datetime(2026, 12, 31, 14, tzinfo=PL)
    assert weather.estimate_heat_hours({t: None}, 3000.0, 3.0) == {t: None}


def test_heat_unusable_params():
    t = datetime(2026, 12, 31, 14, tzinfo=PL)
    assert weather.estimate_heat_hours({t: 5.0}, 0, 3.0) == {}
    assert weather.estimate_heat_hours({t: 5.0}, 3000.0, 0) == {}


def test_parse_hourly_weather_shape_and_tz():
    payload = {
        "hourly": {
            "time": ["2027-01-01T12:00", "2027-01-01T13:00"],
            "temperature_2m": [2.0, None],
            "cloud_cover": [80, 40],
        }
    }
    cache = weather.parse_hourly_weather(payload)
    assert len(cache) == 2
    first = datetime(2027, 1, 1, 12, tzinfo=PL)
    assert first in cache
    assert cache[first] == {"temperature_2m": 2.0, "cloud_cover": 80.0}
    # Missing values stay None (never fabricated).
    assert cache[first + timedelta(hours=1)]["temperature_2m"] is None


def test_parse_hourly_weather_rejects_incomplete():
    import pytest

    with pytest.raises(ValueError):
        weather.parse_hourly_weather({"hourly": {"time": ["2027-01-01T12:00"]}})
    with pytest.raises(ValueError):
        weather.parse_hourly_weather(
            {"hourly": {"time": ["a", "b"], "temperature_2m": [1], "cloud_cover": [1]}})


def test_weather_status_ladder():
    assert weather.weather_status(None) == "unavailable"

    class W:
        data = {datetime(2027, 1, 1, tzinfo=PL): {"temperature_2m": 1, "cloud_cover": 1}}
        last_success = None
        last_error = None

    stale = W()
    assert weather.weather_status(stale) == "stale"
    ok = W()
    ok.last_success = "2027-01-01T00:00:00+00:00"
    assert weather.weather_status(ok) == "ok"


# ---------------------------------------------------------------- task 23
def _noon_weather(cloud, temp=10.0, hours=48):
    base = datetime(2027, 6, 21, 0, tzinfo=PL)  # summer: long day
    return {base + timedelta(hours=i): {"temperature_2m": temp, "cloud_cover": cloud}
            for i in range(hours)}


def test_estimate_exactly_48_hours_and_night_zero():
    now = datetime(2027, 6, 21, 0, tzinfo=PL)
    forecast, model = om_pv.estimate_hourly(_noon_weather(0.0), 10.0, 0.8,
                                            tilt_deg=30, azimuth_panel_deg=0,
                                            latitude_deg=52.2, longitude_deg=21.0,
                                            now=now)
    assert model == "clear_sky + cloud_cover"
    assert len(forecast) == 48
    night = forecast[now + timedelta(hours=3)]
    assert night == 0.0  # 03:00 local is dark in summer
    midday = forecast[now + timedelta(hours=13)]
    assert midday > 1.0  # ~52.2N noon, clear sky, 10 kWp


def test_estimate_full_cloud_is_30_percent():
    now = datetime(2027, 6, 21, 0, tzinfo=PL)
    clear, _ = om_pv.estimate_hourly(_noon_weather(0.0), 10.0, 0.8,
                                     latitude_deg=52.2, longitude_deg=21.0, now=now)
    cloudy, _ = om_pv.estimate_hourly(_noon_weather(100.0), 10.0, 0.8,
                                      latitude_deg=52.2, longitude_deg=21.0, now=now)
    assert set(clear) == set(cloudy)
    for hour, value in cloudy.items():
        if clear[hour] > 0.01:
            # Full cloud cover reduces the yield to exactly 30% of clear-sky
            # (tolerance for the 4-digit rounding done inside the model).
            assert abs(value / clear[hour] - 0.30) < 1e-3, (hour, value, clear[hour])
        else:
            assert value == 0.0


def test_estimate_frozen_hours_zero():
    now = datetime(2027, 6, 21, 0, tzinfo=PL)
    frozen = _noon_weather(0.0, temp=-2.0)
    forecast, _ = om_pv.estimate_hourly(frozen, 10.0, 0.8,
                                        latitude_deg=52.2, longitude_deg=21.0, now=now)
    assert all(v == 0.0 for v in forecast.values())


def test_estimate_missing_weather_is_zero_not_none():
    now = datetime(2027, 6, 21, 0, tzinfo=PL)
    partial = {h + timedelta(hours=24): {"temperature_2m": 10.0, "cloud_cover": 0.0}
               for h, _ in list(_noon_weather(0.0).items())[:24]}
    forecast, _ = om_pv.estimate_hourly(partial, 10.0, 0.8,
                                        latitude_deg=52.2, longitude_deg=21.0, now=now)
    assert len(forecast) == 48
    assert forecast[now] == 0.0  # hour without data
    assert forecast[now + timedelta(hours=30)] > 0.0  # covered hour


def test_estimate_invalid_params_fail_closed():
    now = datetime(2027, 6, 21, 0, tzinfo=PL)
    assert om_pv.estimate_hourly(_noon_weather(0.0), 0, 0.8, now=now) == ({}, "clear_sky + cloud_cover")
    assert om_pv.estimate_hourly(_noon_weather(0.0), 10, 0, now=now) == ({}, "clear_sky + cloud_cover")


def test_resolve_pv_source_precedence():
    base = datetime(2027, 6, 21, tzinfo=PL)
    entity = {base + timedelta(hours=i): 1.0 for i in range(24)}
    om = {base + timedelta(hours=i): 0.5 for i in range(48)}
    label, cov = om_pv.resolve_pv_source(entity, om, "sensor.x_pv")
    assert label == "mixed"
    assert cov == {"entity": 24, "open_meteo": 48}

    label, cov = om_pv.resolve_pv_source({}, om, None)
    assert label == "open_meteo_direct" and cov == {"entity": 0, "open_meteo": 48}
    label, cov = om_pv.resolve_pv_source({**entity, **om}, entity, "sensor.x_pv")
    assert label == "entity:sensor.x_pv"
    label, cov = om_pv.resolve_pv_source({}, {}, None)
    assert label == "none" and cov == {"entity": 0, "open_meteo": 0}


def test_heat_boost_hours_selects_only_demand():
    """Task 22: with weather data the boost only falls on hours where the
    heat pump actually has demand (never a no-demand cheapest hour)."""
    base = datetime(2027, 1, 1, tzinfo=PL)
    prices = {base + timedelta(hours=i): float(5 - i / 10) for i in range(24)}
    demand = {}
    for i in range(24):
        demand[base + timedelta(hours=i)] = 2.0 if i in (3, 9) else (0.0 if i < 12 else None)
    selected, model = strategy.heat_boost_hours(prices, demand, day_count=1, night_count=1)
    assert model == "temperature_demand"
    hours = {t.hour for t in selected}
    assert hours <= {3, 9}
    # Demand>0 exists in both the day and night budget.
    assert len(selected) == 2


def test_heat_boost_hours_falls_back_without_weather():
    base = datetime(2027, 1, 1, tzinfo=PL)
    prices = {base + timedelta(hours=i): float(5 - i / 10) for i in range(24)}
    selected, model = strategy.heat_boost_hours(prices, None, day_count=1, night_count=1)
    assert model == "cheapest_hours (no weather)"
    # Prices ramp down over the day: cheapest day hour is 21 (day 06-21),
    # cheapest night hour is 23.
    assert {t.hour for t in selected} == {21, 23}
