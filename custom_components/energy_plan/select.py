from .controls import MonthSelect, TariffSelect
from .const import DOMAIN

async def async_setup_entry(hass, entry, async_add_entities):
    month = MonthSelect(entry)
    hass.data[DOMAIN][entry.entry_id]['month_select'] = month
    async_add_entities([month, TariffSelect(entry)])
