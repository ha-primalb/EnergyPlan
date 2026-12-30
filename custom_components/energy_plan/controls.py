"""Native Home Assistant entities for EnergyPlan dashboard navigation."""
from datetime import date
from homeassistant.components.select import SelectEntity
from homeassistant.components.button import ButtonEntity
from homeassistant.util import dt as dt_util
from .const import DOMAIN


def months_back(count=24):
    today = dt_util.now().date()
    y, m = today.year, today.month
    result = []
    for _ in range(count):
        result.append(f'{y:04d}-{m:02d}')
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return list(reversed(result))

class MonthSelect(SelectEntity):
    _attr_should_poll = False
    _attr_name = 'EnergyPlan billing month'
    _attr_icon = 'mdi:calendar-month'
    def __init__(self, entry):
        self._attr_unique_id = f'{entry.entry_id}_billing_month'
        self._attr_suggested_object_id = 'energyplan_billing_month'
        self._attr_options = months_back()
        self._attr_current_option = self._attr_options[-1]
        self._attr_device_info = {'identifiers': {(DOMAIN, entry.entry_id)}, 'name': 'EnergyPlan'}
    def select_option(self, option):
        if option not in self._attr_options:
            raise ValueError('Month not available')
        self._attr_current_option = option
        self.async_write_ha_state()
    async def async_select_option(self, option):
        self.select_option(option)

class TariffSelect(SelectEntity):
    _attr_should_poll = False
    _attr_name = 'EnergyPlan invoice tariff'
    _attr_icon = 'mdi:compare-horizontal'
    _attr_options = ['Główna', 'Porównawcza']
    def __init__(self, entry):
        self._attr_unique_id = f'{entry.entry_id}_invoice_tariff'
        self._attr_suggested_object_id = 'energyplan_invoice_tariff'
        self._attr_current_option = 'Główna'
        self._attr_device_info = {'identifiers': {(DOMAIN, entry.entry_id)}, 'name': 'EnergyPlan'}
    def select_option(self, option):
        if option not in self._attr_options:
            raise ValueError('Invalid tariff selection')
        self._attr_current_option = option
        self.async_write_ha_state()
    async def async_select_option(self, option):
        self.select_option(option)

class MonthButton(ButtonEntity):
    _attr_should_poll = False
    def __init__(self, entry, direction):
        self.direction = direction
        self._attr_name = 'EnergyPlan ' + ('previous month' if direction < 0 else 'next month')
        self._attr_unique_id = f'{entry.entry_id}_month_{direction}'
        self._attr_suggested_object_id = 'energyplan_previous_month' if direction < 0 else 'energyplan_next_month'
        self._attr_icon = 'mdi:chevron-left' if direction < 0 else 'mdi:chevron-right'
        self._attr_device_info = {'identifiers': {(DOMAIN, entry.entry_id)}, 'name': 'EnergyPlan'}
    async def async_press(self):
        entities = self.hass.data.get(DOMAIN, {}).get(self.entry_id, {})
        month = entities.get('month_select')
        if not month:
            return
        idx = month.options.index(month.current_option) + self.direction
        if 0 <= idx < len(month.options):
            month.select_option(month.options[idx])
    @property
    def entry_id(self):
        return self._entry_id
    def bind(self, entry):
        self._entry_id = entry.entry_id
        return self
