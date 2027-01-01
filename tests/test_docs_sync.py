"""Tasks 19/28: code and documentation stay in sync.

- const.SENSOR_CATALOG is 1:1 with docs/ARCHITECTURE.md §4 and with the
  sensor classes actually constructed in sensor.py.
- const.CONFIG_KEYS is 1:1 with the data-flow table in
  docs/ARCHITECTURE.md §9 (task 28: a config key change must update the
  table; the test fails on any key without a row).
- strings.json and translations/pl.json are identical (regression of
  tasks 09/10/17 — the wizard copy lives in two files and must not drift).
"""
import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

spec = importlib.util.spec_from_file_location(
    'ep_const', ROOT / 'custom_components' / 'energy_plan' / 'const.py')
const = importlib.util.module_from_spec(spec)
spec.loader.exec_module(const)

SENSOR_PY = ROOT / 'custom_components' / 'energy_plan' / 'sensor.py'
ARCHITECTURE_MD = ROOT / 'docs' / 'ARCHITECTURE.md'


def _section4(doc):
    return doc.split('## 4. Sensory i encje', 1)[1].split('## 5. ', 1)[0]


def _section9(doc):
    return doc.split('## 9. Przepływ danych', 1)[1]


def test_catalog_is_1_to_1_with_architecture_section4():
    doc = ARCHITECTURE_MD.read_text(encoding='utf-8')
    sec4 = _section4(doc)
    missing = [key for key in const.SENSOR_CATALOG if f'`{key}`' not in sec4]
    assert not missing, f'catalog keys missing from ARCHITECTURE.md §4: {missing}'


def test_catalog_keys_are_built_in_sensor_py():
    src = SENSOR_PY.read_text(encoding='utf-8')
    literals, prefixes = set(), set()
    # Match both f"prefix_{kind}" (prefix before the brace) and "literal".
    for match in re.finditer(r'super\(\)\.__init__\(entry,\s*(f?)(["\'])([^"\']*)\2', src):
        is_fstring, _, text = match.group(1), match.group(2), match.group(3)
        if is_fstring:
            prefixes.add(text.split('{')[0])
        else:
            literals.add(text)
    unknown = [s for s in literals if s not in const.SENSOR_CATALOG]
    assert not unknown, f'built suffixes not in SENSOR_CATALOG: {unknown}'
    uncovered = [
        key for key in const.SENSOR_CATALOG
        if key not in literals and not any(key.startswith(p) for p in prefixes)
    ]
    assert not uncovered, f'catalog keys never constructed in sensor.py: {uncovered}'


def test_setup_builds_exactly_one_entity_per_catalog_key():
    src = SENSOR_PY.read_text(encoding='utf-8')
    setup = src.split('async def async_setup_entry', 1)[1].split('def ', 1)[0]
    built = len(re.findall(r'\(\s*entry', setup))
    assert built == len(const.SENSOR_CATALOG), (
        f'async_setup_entry builds {built} sensors, catalog has {len(const.SENSOR_CATALOG)}')


def test_config_keys_are_1_to_1_with_architecture_section9():
    doc = ARCHITECTURE_MD.read_text(encoding='utf-8')
    sec9 = _section9(doc)
    missing = [key for key in const.CONFIG_KEYS if f'`{key}`' not in sec9]
    assert not missing, f'CONFIG_KEYS missing from ARCHITECTURE.md §9: {missing}'


def test_strings_and_pl_translations_are_identical():
    strings = json.loads((ROOT / 'custom_components' / 'energy_plan' / 'strings.json')
                         .read_text(encoding='utf-8'))
    pl = json.loads((ROOT / 'custom_components' / 'energy_plan' / 'translations' / 'pl.json')
                    .read_text(encoding='utf-8'))
    assert strings == pl
