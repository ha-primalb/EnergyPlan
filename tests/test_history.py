"""Task 21: home-history source hierarchy and the single Recorder reader."""
import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path

spec = importlib.util.spec_from_file_location('history', Path(__file__).resolve().parents[1] / 'custom_components' / 'energy_plan' / 'history.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_source_label_has_per_counter_counts():
    label = m.source_label_for_balance(
        {'import': 52, 'export': 52, 'pv': 0, 'charge': 52, 'discharge': 52},
        ['import', 'export', 'pv', 'charge', 'discharge'])
    assert label == 'balance(import:52,export:52,pv:0,charge:52,discharge:52)'


def test_hierarchy_balance_passes_through():
    history = {datetime(2026, 1, 2, 10, tzinfo=UTC): 1.5}
    out, source, reason = m.apply_home_source_hierarchy(
        history, 'sensor.home_energy', 'balance(import:5,export:5,pv:5,charge:5,discharge:5)', 'readings ok')
    assert out is history
    assert source == 'balance(import:5,export:5,pv:5,charge:5,discharge:5)'
    assert reason == 'readings ok'


def test_hierarchy_empty_balance_without_fallback():
    out, source, reason = m.apply_home_source_hierarchy(
        {}, None, 'balance(import:0,export:0,pv:0,charge:0,discharge:0)', 'no readings: pv=sensor.pv')
    assert out == {}
    assert source.startswith('balance(')
    assert reason == 'no readings: pv=sensor.pv'


def test_hierarchy_empty_balance_falls_back():
    out, source, reason = m.apply_home_source_hierarchy(
        {}, 'sensor.home_energy', 'balance(import:0,export:5, pv:0,charge:5,discharge:5)',
        'no readings: import=sensor.import')
    # The caller replaces out=None with the statistic series; the label and
    # reason must already reflect the fallback target, with the existing
    # failure reason preserved as a prefix.
    assert out is None
    assert source == 'sensor.home_energy'
    assert reason.startswith('no readings: import=sensor.import')
    assert reason.endswith('fallback to sensor.home_energy')


def test_hierarchy_fallback_reason_default_prefix():
    out, source, reason = m.apply_home_source_hierarchy({}, 'sensor.home_energy', 'balance()')
    assert reason == 'balance empty; fallback to sensor.home_energy'


def test_normalize_shape_and_tz():
    tz = UTC  # aware local stamps must be returned for parse_history_states
    rows = [
        {'state': '12.5', 'attributes': {'unit_of_measurement': 'kWh'},
         'last_changed': datetime(2026, 1, 2, 6, 0, tzinfo=UTC)},
        {'state': 'unknown', 'attributes': {}, 'last_changed': datetime(2026, 1, 2, 7, 0, tzinfo=UTC)},
    ]
    out = m._normalize({'sensor.import': rows}, ['sensor.import'], tz)
    assert 'sensor.import' in out
    norm = out['sensor.import']
    assert len(norm) == 1
    assert norm[0]['entity_id'] == 'sensor.import'
    assert norm[0]['state'] == '12.5'
    assert norm[0]['last_updated'].tzinfo is not None


def test_normalize_accepts_orm_rows_and_naive_utc_stamps():
    class Row:
        def __init__(self, state, stamp):
            self.state = state
            self.last_updated = stamp  # naive, recent-Recorder UTC convention

    tz = UTC
    out = m._normalize({'sensor.export': [Row('3.25', datetime(2026, 1, 2, 8, 0))]},
                       ['sensor.export'], tz)
    norm = out['sensor.export']
    assert norm[0]['state'] == '3.25'
    assert norm[0]['last_updated'] == datetime(2026, 1, 2, 8, 0, tzinfo=UTC)


def test_normalize_drops_entities_without_usable_rows():
    tz = UTC
    rows = [{'state': 'unavailable', 'attributes': {},
             'last_changed': datetime(2026, 1, 2, 6, 0, tzinfo=UTC)}]
    out = m._normalize({'sensor.pv': rows, 'sensor.import': []},
                       ['sensor.pv', 'sensor.import'], tz)
    assert out == {}


def test_recorder_session_prefers_async_accessors():
    class RecorderNew:
        def async_async_session(self):
            return ('cm', True)

    class RecorderOld:
        def async_session(self):
            return ('cm', True)

    class RecorderSync:
        def session(self):
            return ('cm', False)

    assert m._recorder_session(RecorderNew()) == (('cm', True), True)
    assert m._recorder_session(RecorderOld()) == (('cm', True), True)
    assert m._recorder_session(RecorderSync()) == (('cm', False), False)
    try:
        m._recorder_session(object())
        assert False, 'expected AttributeError'
    except AttributeError:
        pass
