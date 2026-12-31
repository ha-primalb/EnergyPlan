import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path

spec = importlib.util.spec_from_file_location("energy_balance", Path(__file__).resolve().parents[1] / "custom_components/energy_plan/energy_balance.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
calculate_hourly_home = module.calculate_hourly_home
hourly_from_samples = module.hourly_from_samples
parse_history_states = module.parse_history_states

def test_complete_balance():
    result = calculate_hourly_home({1: .5}, {1: 1}, {1: 3}, {1: 1}, {1: .5})
    assert result == {1: 2}

def test_missing_hour_not_zero():
    assert calculate_hourly_home({1: 1}, {}, {1: 1}, {1: 0}, {1: 0}) == {}

def test_invalid_negative_balance():
    assert calculate_hourly_home({1: 0}, {1: 10}, {1: 1}, {1: 0}, {1: 0}) == {}


def test_hourly_from_samples_interpolates():
    tz = UTC
    t0 = datetime(2026, 1, 1, tzinfo=tz)
    # Window [00:00, 02:00): each hour = import +1.0 + PV +1.0 - charge +0.5
    # - discharge +0.25 = 1.75 (the 00:30 reading only shapes interpolation).
    samples = {'import': [(t0, 0.0), (t0 + timedelta(minutes=30), 0.5), (t0 + timedelta(hours=1), 1.0), (t0 + timedelta(hours=2), 2.0)],
               'export': [(t0, 0.0), (t0 + timedelta(hours=2), 0.0)],
               'pv': [(t0, 0.0), (t0 + timedelta(hours=2), 2.0)],
               'charge': [(t0, 0.0), (t0 + timedelta(hours=2), 1.0)],
               'discharge': [(t0, 0.0), (t0 + timedelta(hours=2), 0.5)]}
    result = hourly_from_samples(samples, t0, t0 + timedelta(hours=2))
    assert result == {t0: 1.75, t0 + timedelta(hours=1): 1.75}


def test_hourly_from_samples_never_extrapolates():
    tz = UTC
    t0 = datetime(2026, 1, 1, tzinfo=tz)
    # Import counter starts at 01:00 -> only hour 01:00 qualifies, never invented.
    samples = {'import': [(t0 + timedelta(hours=1), 0.0), (t0 + timedelta(hours=2), 1.0)],
               'export': [(t0, 0.0), (t0 + timedelta(hours=3), 0.0)],
               'pv': [(t0, 0.0), (t0 + timedelta(hours=3), 0.0)],
               'charge': [(t0, 0.0), (t0 + timedelta(hours=3), 0.0)],
               'discharge': [(t0, 0.0), (t0 + timedelta(hours=3), 0.0)]}
    result = hourly_from_samples(samples, t0, t0 + timedelta(hours=3))
    assert result == {t0 + timedelta(hours=1): 1.0}


def test_hourly_from_samples_missing_counter():
    tz = UTC
    t0 = datetime(2026, 1, 1, tzinfo=tz)
    samples = {'import': [(t0, 0.0), (t0 + timedelta(hours=1), 1.0)],
               'export': [],
               'pv': [(t0, 0.0), (t0 + timedelta(hours=1), 0.0)],
               'charge': [(t0, 0.0), (t0 + timedelta(hours=1), 0.0)],
               'discharge': [(t0, 0.0), (t0 + timedelta(hours=1), 0.0)]}
    assert hourly_from_samples(samples, t0, t0 + timedelta(hours=1)) == {}
    assert hourly_from_samples({}, t0, t0 + timedelta(hours=1)) == {}


def test_hourly_from_samples_single_counter():
    tz = UTC
    t0 = datetime(2026, 1, 1, tzinfo=tz)
    # A single cumulative demand counter (e.g. a statistic-backed entity)
    # yields its own hourly deltas; negative deltas are dropped.
    samples = {'home': [(t0, 0.0), (t0 + timedelta(hours=1), 1.5), (t0 + timedelta(hours=2), 1.0),
                        (t0 + timedelta(hours=3), 4.0)]}
    result = hourly_from_samples(samples, t0, t0 + timedelta(hours=3))
    assert result == {t0: 1.5, t0 + timedelta(hours=2): 3.0}


class _Row:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def test_parse_history_states_dict_rows():
    from zoneinfo import ZoneInfo
    tz = ZoneInfo('Europe/Warsaw')
    local = datetime(2026, 12, 31, 10, 0)  # naive: HA local time
    rows = {
        'sensor.a': [
            {'state': '1.5', 'attributes': '{}', 'last_changed': local},
            {'state': 'unavailable', 'attributes': '{}', 'last_changed': local + timedelta(hours=1)},
            {'state': '2.0', 'attributes': '{"unit_of_measurement": "kWh"}',
             'last_changed': local + timedelta(hours=1)},
        ],
        'sensor.wh': [
            {'state': '5000', 'attributes': '{"unit_of_measurement": "Wh"}', 'last_changed': local},
        ],
        'sensor.empty': [],
    }
    parsed = module.parse_history_states(rows, tz=tz)
    assert parsed['sensor.a'] == [(local.replace(tzinfo=tz), 1.5), ((local + timedelta(hours=1)).replace(tzinfo=tz), 2.0)]
    assert parsed['sensor.wh'] == [(local.replace(tzinfo=tz), 5.0)]
    assert 'sensor.empty' not in parsed


def test_parse_history_states_orm_rows_and_bad_values():
    from zoneinfo import ZoneInfo
    tz = ZoneInfo('Europe/Warsaw')
    local = datetime(2026, 12, 31, 10, 0)
    rows = {
        'sensor.a': [
            _Row(state='3.25', attributes={'unit_of_measurement': 'kWh'}, last_changed=local),
            _Row(state='-1', attributes='{}', last_changed=local + timedelta(hours=1)),
            _Row(state='abc', attributes='{}', last_changed=local + timedelta(hours=1)),
            _Row(state='4.0', attributes='not-json', last_changed=local + timedelta(hours=2)),
        ],
    }
    parsed = module.parse_history_states(rows, tz=tz)
    assert [v for _, v in parsed['sensor.a']] == [3.25, 4.0]


def test_parse_history_states_no_tz_keeps_naive():
    rows = {'sensor.a': [{'state': '1', 'attributes': None, 'last_changed': datetime(2026, 12, 31)}]}
    parsed = module.parse_history_states(rows)
    assert parsed['sensor.a'][0][0].tzinfo is None


def test_history_pipeline_tz_anchored_no_naive_aware_mixed():
    from zoneinfo import ZoneInfo
    tz = ZoneInfo('Europe/Warsaw')
    # Naive local-time rows, as returned by the Recorder, must be anchored to
    # the HA time zone before window math; otherwise hourly_from_samples
    # compares naive stamps against the aware midnight/now bounds and raises.
    local = datetime(2026, 12, 31, 10, 0)
    rows = {
        'sensor.import': [{'state': '10', 'attributes': '{}', 'last_changed': local - timedelta(hours=1)}],
    }
    parsed = module.parse_history_states(rows, tz=tz)
    stamp, _ = parsed['sensor.import'][0]
    assert stamp.tzinfo is not None
    midnight = datetime(2026, 12, 31, tzinfo=tz)
    now = local.replace(tzinfo=tz)
    # Window math on the anchored samples must not raise TypeError.
    samples = {
        'import': parsed['sensor.import'] + [(now, 11.0)],
        'export': [(midnight, 0.0), (now, 0.0)],
        'pv': [(midnight, 0.0), (now, 0.0)],
        'charge': [(midnight, 0.0), (now, 0.0)],
        'discharge': [(midnight, 0.0), (now, 0.0)],
    }
    assert module.hourly_from_samples(samples, midnight, now)
