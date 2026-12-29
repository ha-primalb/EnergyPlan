from pathlib import Path
p=Path('/mnt/data/epfix/custom_components/energy_plan')
s=(p/'sensor.py').read_text().replace('    _attr_has_entity_name = True','    _attr_has_entity_name = False')
s=s.replace('        self._attr_unique_id = f"{entry.entry_id}_{suffix}"','''        self._attr_unique_id = f"{entry.entry_id}_{suffix}"
        # Explicit object id is independent of the selected HA area/device name.
        # HA may still append _2 if the requested id is already registered.
        self._attr_suggested_object_id = f"energyplan_{suffix}"''')
# Prefer stable semantic names for sensors whose internal suffixes differ.
s=s.replace('        self._attr_name = {"sales":"Sales price gross", "distribution":"Distribution price gross", "total":"Combined price gross"}[kind]', '        self._attr_name = {"sales":"Sales price gross", "distribution":"Distribution price gross", "total":"Combined price gross"}[kind]')
(p/'sensor.py').write_text(s)
s=(p/'controls.py').read_text()
s=s.replace("        self._attr_unique_id = f'{entry.entry_id}_billing_month'", "        self._attr_unique_id = f'{entry.entry_id}_billing_month'\n        self._attr_suggested_object_id = 'energyplan_billing_month'")
s=s.replace("        self._attr_unique_id = f'{entry.entry_id}_invoice_tariff'", "        self._attr_unique_id = f'{entry.entry_id}_invoice_tariff'\n        self._attr_suggested_object_id = 'energyplan_invoice_tariff'")
s=s.replace("        self._attr_unique_id = f'{entry.entry_id}_month_{direction}'", "        self._attr_unique_id = f'{entry.entry_id}_month_{direction}'\n        self._attr_suggested_object_id = 'energyplan_previous_month' if direction < 0 else 'energyplan_next_month'")
(p/'controls.py').write_text(s)
