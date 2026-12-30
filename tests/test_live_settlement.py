"""Regression: settlement must not block the month on missing RCE for pure-import
hours, must keep the partial current hour, and must let journal-recorded prices
win over the live cache."""
import sys
import types
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

WARSZAWA = ZoneInfo("Europe/Warsaw")
NOW = datetime(2026, 12, 30, 17, 0, tzinfo=WARSZAWA)

def _mod(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m

# Stub the Home Assistant modules so the integration module imports cleanly.
ha = _mod("homeassistant")
core = _mod("homeassistant.core")
core.callback = lambda fn: fn
ha.core = core
helpers = _mod("homeassistant.helpers")
ha.helpers = helpers
event = _mod("homeassistant.helpers.event")
event.async_track_time_change = lambda *a, **k: None
helpers.event = event
storage = _mod("homeassistant.helpers.storage")
storage.Store = type("Store", (), {})
helpers.storage = storage
util = _mod("homeassistant.util")
ha.util = util
dt = _mod("homeassistant.util.dt")
util.dt = dt
dt.now = lambda: NOW

pkg = Path(__file__).resolve().parents[1] / "custom_components"
ep = types.ModuleType("energy_plan")
ep.__path__ = [str(pkg / "energy_plan")]
sys.modules["energy_plan"] = ep

from energy_plan.live import LiveJournal  # noqa: E402


class FakeTGE:
    def for_interval(self, ts):
        return 500.0


class FakeRCE:
    """Live cache holds only a single recent day (yesterday, 2026-12-29)."""
    def for_interval(self, ts):
        d = datetime.fromisoformat(ts).astimezone(WARSZAWA).date()
        return 400.0 if d == NOW.date() - timedelta(days=1) else None


def q(day, minute, imp=1.0, exp=0.0, rce=None):
    # Quarter-hours 0/15/30/45 of the first hour.
    return {"timestamp": f"2026-12-{day:02d}T00:{minute:02d}:00+01:00",
            "import_kwh": imp, "export_kwh": exp, "rce_pln_mwh": rce}


def journal(rows):
    entry = types.SimpleNamespace(entry_id="x", data={}, options={"settlement_mode": "net_billing_1h"})
    j = LiveJournal.__new__(LiveJournal)
    j.hass = types.SimpleNamespace(states={})
    j.entry, j.rce, j.tge = entry, FakeRCE(), FakeTGE()
    j.rows, j.status = rows, "ok"
    return j


def test_partial_current_hour_and_pure_import_do_not_block():
    # Yesterday's full hour (pure import) + today's partial hour (2 quarters,
    # pure import, no RCE cached). Neither may block the month balance.
    rows = [q(29, m) for m in (0, 15, 30, 45)]
    rows += [q(30, 0), q(30, 15)]
    s = journal(rows).summary()
    assert s["status"] == "incomplete_current_hour"
    assert s["import_kwh"] == "6.0"          # 4 (yesterday) + 2 (today partial)
    assert s["credit_pln"] == "0"
    assert s["rce_missing_hours"] == 1       # today's partial hour has no RCE
    assert s["partial_hours"] == 1


def test_export_hour_without_rce_still_blocks():
    # 2026-12-28 is not in the live cache, so RCE stays None; the hour has
    # exports, therefore the balance must be refused.
    rows = [q(28, m, exp=0.5) for m in (0, 15, 30, 45)]
    s = journal(rows).summary()
    assert s["status"] == "missing_RCE_for_export"


def test_current_partial_export_hour_blocks():
    rows = [q(30, 0, exp=0.5)]
    s = journal(rows).summary()
    assert s["status"] == "missing_RCE_for_export"
    assert s["intervals"] == 1


def test_journal_price_wins_over_live_cache():
    # Yesterday's full hour recorded RCE=900 at sample time; the live cache
    # (400) must not overwrite the measured value.
    rows = [q(29, m, exp=1.0, rce=900.0) for m in (0, 15, 30, 45)]
    s = journal(rows).summary()
    assert s["status"] == "ok"
    # credit = 4 kWh export * 900 PLN/MWh / 1000 * 1.23 deposit factor
    assert s["credit_pln"] == "4.4280"
    assert s["import_kwh"] == "4.0"
