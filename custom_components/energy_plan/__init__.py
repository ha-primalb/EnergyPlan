from __future__ import annotations
from pathlib import Path
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_time_change
from .const import DOMAIN
from .tariffs.validator import load_catalog, TariffError
from .billing.v05 import fee_breakdown
from .tge_coordinator import TGECoordinator
from .open_meteo_pv import OpenMeteoPVCoordinator
from .live import LiveJournal
from .rce_coordinator import RCECoordinator
import logging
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
    catalogs["tge"] = coordinator
    pv = OpenMeteoPVCoordinator(hass, entry)
    await pv.async_refresh()
    catalogs["open_meteo_pv"] = pv
    rce = RCECoordinator(hass, _LOGGER, entry)
    await rce.async_start()
    catalogs["rce"] = rce
    journal = LiveJournal(hass, entry, rce, coordinator)
    await journal.async_start()
    catalogs["journal"] = journal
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
        await hass.data[DOMAIN][entry.entry_id]["journal"].async_stop()
        hass.data[DOMAIN].pop(entry.entry_id, None)
        return True
    return False
