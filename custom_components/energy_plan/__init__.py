from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_time_change

from .billing.v05 import fee_breakdown
from .const import DOMAIN
from .live import LiveJournal
from .open_meteo_pv import OpenMeteoPVCoordinator
from .rce_coordinator import RCECoordinator
from .tariffs.validator import TariffError, load_catalog
from .tge_coordinator import TGECoordinator
from .shadow import ShadowLog
from .weather import WeatherCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor", "select", "button"]

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    try:
        catalogs = await hass.async_add_executor_job(_load_catalogs)
    except TariffError as exc:
        from homeassistant.exceptions import ConfigEntryNotReady
        raise ConfigEntryNotReady(str(exc)) from exc
    coordinator = TGECoordinator(hass, _LOGGER, entry)
    await coordinator.async_start()
    # Register the poller so prices keep refreshing on the update_interval
    # (async_start only loads the Store and does the one-shot first refresh).
    await coordinator.async_add_to_hass()
    catalogs["tge"] = coordinator
    # Shared weather cache (task 22): the ONLY weather source. The PV
    # forecast (task 23) computes from this cache — no extra API call.
    weather = WeatherCoordinator(hass, entry)
    await weather.async_refresh()
    await weather.async_add_to_hass()
    catalogs["weather"] = weather
    pv = OpenMeteoPVCoordinator(hass, entry, weather=weather)
    await pv.async_refresh()
    await pv.async_add_to_hass()
    catalogs["open_meteo_pv"] = pv
    rce = RCECoordinator(hass, _LOGGER, entry)
    await rce.async_start()
    await rce.async_add_to_hass()
    catalogs["rce"] = rce
    journal = LiveJournal(hass, entry, rce, coordinator)
    await journal.async_start()
    catalogs["journal"] = journal
    # Task 25: hourly strategy recommendations, persisted for verification.
    shadow = ShadowLog(hass, entry)
    await shadow.async_load()
    catalogs["shadow"] = shadow
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = catalogs
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    async def _refresh_tariffs(_now):
        updated = await hass.async_add_executor_job(_load_catalogs)
        hass.data[DOMAIN][entry.entry_id].update({"sales": updated["sales"], "distribution": updated["distribution"]})
    entry.async_on_unload(async_track_time_change(hass, _refresh_tariffs, hour=0, minute=1, second=0))
    return True

def _load_catalogs():
    root = Path(__file__).parent / "tariffs"
    import json
    fees_path = root / 'fee_components.json'
    fees = json.loads(fees_path.read_text(encoding='utf-8')) if fees_path.exists() else []
    # Validate fees before HA startup, fail closed on malformed user data.
    fee_breakdown([], fees)
    return {"sales": load_catalog(root, "sales"), "distribution": load_catalog(root, "distribution"),
            "fees":fees}

async def _options_updated(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)

async def async_unload_entry(hass, entry):
    if await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        data = hass.data[DOMAIN][entry.entry_id]
        # Shut down the pollers before the journal: TGE/RCE async_shutdown
        # persists their Store cache and detaches the periodic poller, and
        # the journal still holds listeners on the coordinators.
        await data["tge"].async_shutdown()
        await data["rce"].async_shutdown()
        await data["open_meteo_pv"].async_shutdown()
        await data["weather"].async_shutdown()
        await data["journal"].async_stop()
        await data["shadow"].async_flush()
        hass.data[DOMAIN].pop(entry.entry_id, None)
        return True
    return False
