"""Regression for the configuration page ``HTTP 500`` (selector.MarkdownSelector).

Home Assistant removed ``selector.MarkdownSelector`` in a later 2026.x build.
The one-page wizard built its six section headers with it, so
``_single_schema()`` raised ``AttributeError`` *before* the form was rendered
and HA answered the configuration page with ``500 Internal Server Error``.

This test loads the real :mod:`config_flow` module against a
``homeassistant.helpers.selector`` stub that mirrors the *current* selector
surface (``MarkdownSelector`` intentionally absent) and proves that
``_single_schema()``:

* builds without raising (the exact code path that produced the 500),
* exposes exactly the fields declared in ``strings.json`` (no UI-only
  ``_md_*`` headers remain in the schema),
* does not rely on any removed selector.
"""
import importlib.util
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'custom_components' / 'energy_plan'

# --- Minimal voluptuous (not installed in the isolated test runner). -------
# config_flow only uses voluptuous to build the schema; the schema is never
# evaluated here, so the stubs just need to be hashable dict keys / values.
_DEFAULT = object()


class _Marker:
    def __init__(self, key, default, required):
        self.key = key
        self.default = default
        self.required = required

    def __hash__(self):
        return hash(('marker', self.key))

    def __eq__(self, other):
        return isinstance(other, _Marker) and other.key == self.key


class _Validator:
    def __init__(self, *args, **kwargs):
        pass


class _Schema:
    def __init__(self, fields):
        self.fields = fields


vol_mod = types.ModuleType('voluptuous')


def _schema(fields):
    return _Schema(fields)


def _required(key, default=_DEFAULT):
    return _Marker(key, default, True)


def _optional(key, default=_DEFAULT):
    return _Marker(key, default, False)


def _all(*args, **kwargs):
    return _Validator(*args, **kwargs)


def _coerce(func, **kwargs):
    return _Validator(func)


def _range(*args, **kwargs):
    return _Validator(*args, **kwargs)


vol_mod.Schema = _schema
vol_mod.Required = _required
vol_mod.Optional = _optional
vol_mod.All = _all
vol_mod.Coerce = _coerce
vol_mod.Range = _range
sys.modules['voluptuous'] = vol_mod

# --- Home Assistant stubs mirroring the CURRENT selector surface. ----------
# SelectSelector / SelectSelectorConfig / SelectOptionDict / SelectSelectorMode
# / EntitySelector / EntitySelectorConfig / BooleanSelector all still exist in
# the 2026.x build; ``MarkdownSelector`` does NOT (its removal caused the 500).
def _mod(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m


def _pkg(name):
    m = _mod(name)
    m.__path__ = []  # package marker so submodule imports resolve
    return m


ha = _pkg('homeassistant')
core = _mod('homeassistant.core', callback=lambda fn: fn)
ha.core = core
helpers = _pkg('homeassistant.helpers')
ha.helpers = helpers
selector = _mod('homeassistant.helpers.selector')


class _Selector:
    def __init__(self, config=None):
        self.config = config


class SelectSelectorConfig(dict):
    pass


class SelectOptionDict(dict):
    pass


class SelectSelectorMode:
    LIST = "list"
    DROPDOWN = "dropdown"


class EntitySelectorConfig(dict):
    pass


class SelectSelector(_Selector):
    pass


class EntitySelector(_Selector):
    pass


class BooleanSelector(_Selector):
    pass


selector.SelectSelector = SelectSelector
selector.SelectSelectorConfig = SelectSelectorConfig
selector.SelectOptionDict = SelectOptionDict
selector.SelectSelectorMode = SelectSelectorMode
selector.EntitySelector = EntitySelector
selector.EntitySelectorConfig = EntitySelectorConfig
selector.BooleanSelector = BooleanSelector
# NOTE: MarkdownSelector is deliberately *not* defined here, matching current HA.
helpers.selector = selector


class _AcceptKwargsMeta(type):
    def __new__(mcls, name, bases, namespace, **kwargs):
        return super().__new__(mcls, name, bases, namespace)


class ConfigFlow(metaclass=_AcceptKwargsMeta):
    pass


class OptionsFlow(metaclass=_AcceptKwargsMeta):
    pass


config_entries = _mod('homeassistant.config_entries',
                     ConfigFlow=ConfigFlow, OptionsFlow=OptionsFlow)
ha.config_entries = config_entries


# --- Load config_flow inside a synthetic package so relative imports work. --
ep = types.ModuleType('ep')
ep.__path__ = [str(PKG)]
sys.modules['ep'] = ep

_spec = importlib.util.spec_from_file_location('ep.config_flow', PKG / 'config_flow.py')
cf = importlib.util.module_from_spec(_spec)
cf.__package__ = 'ep'
sys.modules['ep.config_flow'] = cf
_spec.loader.exec_module(cf)


def _wizard():
    """A real ``_Wizard`` with a live catalog and an empty state registry."""
    wizard = cf._Wizard()

    class _States:
        def async_all(self, domain=None):
            return []

        def get(self, entity_id):
            return None

    class _Hass:
        states = _States()

        def async_add_executor_job(self, fn, *args):
            return fn(*args)

    wizard.hass = _Hass()
    wizard._draft = {}
    wizard._catalogs = {
        'sales': cf._read_catalog_sync('sales'),
        'distribution': cf._read_catalog_sync('distribution'),
    }
    return wizard


def _schema_keys():
    return {marker.key for marker in _wizard()._single_schema().fields}


def test_current_ha_selector_surface_has_no_markdown_selector():
    # Documents the root cause: current HA no longer provides it, so the wizard
    # must not reference it.
    assert not hasattr(selector, 'MarkdownSelector')


def test_single_schema_builds_against_current_selector_surface():
    # The exact code path that raised AttributeError (-> HTTP 500) before.
    _wizard()._single_schema()


def test_schema_fields_match_strings_json_1_to_1():
    strings = json.loads((PKG / 'strings.json').read_text(encoding='utf-8'))
    expected = set(strings['config']['step']['single']['data'])
    keys = _schema_keys()
    missing = sorted(expected - keys)
    extra = sorted(keys - expected)
    assert not missing and not extra, (
        f'wizard schema diverges from strings.json: missing={missing} extra={extra}')


def test_no_ui_only_md_headers_leak_into_the_schema():
    keys = _schema_keys()
    assert not any(key.startswith('_md_') for key in keys), (
        f'UI-only section headers leaked into the config entry: {sorted(keys)}')
