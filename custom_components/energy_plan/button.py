from .controls import ExportButton, MonthButton


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([MonthButton(entry, -1).bind(entry), MonthButton(entry, 1).bind(entry),
                        ExportButton(entry)])
