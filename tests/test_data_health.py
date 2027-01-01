"""Task 20: pure functions of data_health.py (no Home Assistant instance)."""
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name, *chain):
    path = ROOT / 'custom_components' / 'energy_plan'
    for part in chain:
        path = path / part
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dh = _load('dh', 'data_health.py')
const = _load('const', 'const.py')

TODAY = datetime(2027, 1, 1, 12, 0, tzinfo=timezone(timedelta(hours=1)))


def test_meter_status_not_configured_and_missing():
    assert dh.meter_status(None, None) == "not_configured"
    assert dh.meter_status("sensor.x", None) == "missing"


def test_meter_status_ok_requires_numeric_kwh_like_unit():
    class State:
        def __init__(self, state, unit="kWh"):
            self.state = state
            self.attributes = {"unit_of_measurement": unit}

    assert dh.meter_status("sensor.x", State("1.5")) == "ok"
    assert dh.meter_status("sensor.x", State("unknown")) == "unavailable"
    assert dh.meter_status("sensor.x", State("1.5", unit="kW")) == "invalid_unit"
    assert dh.meter_status("sensor.x", State("abc")) == "invalid_value"


def test_tge_status_unavailable_when_cache_empty():
    class TGE:
        cache = {}

    assert dh.tge_status(TGE(), TODAY) == "unavailable"


def test_tge_status_ok_when_today_cached():
    class TGE:
        cache = {"2027-01-01": {"12": 500.0}}

    assert dh.tge_status(TGE(), TODAY) == "ok"


def test_coverage_48h_counts_only_present_hours():
    class TGE:
        cache = {}

    tge = TGE()
    for i in range(48):
        hour = (TODAY + timedelta(hours=i)).replace(minute=0, second=0, microsecond=0)
        tge.cache.setdefault(hour.date().isoformat(), {})[str(hour.hour + 1)] = 500.0
    assert dh.coverage_48h(tge, TODAY) == "48/48"
    tge.cache = {}
    assert dh.coverage_48h(tge, TODAY) == "0/48"


def test_rce_status_fresh_vs_stale_vs_missing():
    class RCE:
        def __init__(self, prices):
            self.prices = prices

    today_utc = datetime.now(timezone.utc).date().isoformat() + "T06:00:00+00:00"
    assert dh.rce_status(RCE({}), TODAY) == "missing"
    assert dh.rce_status(None, TODAY) == "missing"
    assert dh.rce_status(RCE({today_utc: 600.0}), TODAY) == "ok"
    assert dh.rce_status(RCE({"2026-01-01T06:00:00+00:00": 600.0}), TODAY) == "stale"


def test_detect_gap_between_versions():
    versions = [
        {"valid_from": "2026-01-01", "valid_to": "2026-12-31"},
        {"valid_from": "2027-02-01", "valid_to": "2027-12-31"},
    ]
    assert dh.detect_gap(versions) == "2027-01"
    assert dh.detect_gap([]) is None
    assert dh.detect_gap(versions[:1]) is None


def test_heat_pump_configured_requires_any_sizing_value():
    assert dh.heat_pump_configured({}) is False
    assert dh.heat_pump_configured({const.CONF_HEAT_PUMP_POWER_KW: 0}) is False
    assert dh.heat_pump_configured({const.CONF_HEAT_PUMP_POWER_KW: 12.0}) is True
    assert dh.heat_pump_configured({const.CONF_HEAT_LOSS_W_K: 8000}) is True


def test_build_data_health_ok_when_everything_ok():
    report = dh.build_data_health(
        import_status="ok", export_status="ok", home_history="ok",
        tge_status_="ok", rce_status_="ok", coverage_48h_="48/48",
        sales_ok=True, distribution_ok=True,
        valid_window="2026-01-01..2026-12-31", tariff_gap=None,
        pv_status_="ok", config={"strategy_heat_pump_power_kw": 12},
        home_forecast_status="ok", weather_status_="ok")
    assert report["overall"] == "ok"
    assert report["impacts"] == []


def test_build_data_health_flags_missing_meter_and_tge():
    report = dh.build_data_health(
        import_status="missing", export_status="ok", home_history="not_configured",
        tge_status_="unavailable", rce_status_="missing", coverage_48h_="0/48",
        sales_ok=True, distribution_ok=True,
        valid_window="2026-01-01..2026-12-31", tariff_gap=None,
        pv_status_="unavailable", config={}, home_forecast_status="not_configured")
    assert report["consumption"]["status"] == "degraded"
    assert report["consumption"]["import"] == "missing"
    assert report["prices"]["tge"] == "unavailable"
    assert any("waiting_for_prices" in note for note in report["impacts"])
    assert any("heat_pump" in note for note in report["impacts"])


def test_build_data_health_reports_tariff_gap():
    report = dh.build_data_health(
        import_status="ok", export_status="ok", home_history="ok",
        tge_status_="ok", rce_status_="ok", coverage_48h_="48/48",
        sales_ok=True, distribution_ok=False,
        valid_window="2026-01-01..2026-12-31", tariff_gap="2027-01",
        pv_status_="ok", config={}, home_forecast_status="ok")
    assert report["tariffs"]["gap"] == "2027-01"
    assert report["tariffs"]["status"] == "degraded"
    assert any("2027-01" in note for note in report["impacts"])


def test_build_data_health_shows_fees_valid_to():
    # Task 27: the latest verified fee date is surfaced per tariff category.
    report = dh.build_data_health(
        import_status="ok", export_status="ok", home_history="ok",
        tge_status_="ok", rce_status_="ok", coverage_48h_="48/48",
        sales_ok=True, distribution_ok=True,
        valid_window="2026-01-01..2026-12-31", tariff_gap=None,
        fee_valid_to_="2026-12-31",
        pv_status_="ok", config={}, home_forecast_status="ok",
        weather_status_="ok")
    assert report["tariffs"]["fees_valid_to"] == "2026-12-31"
