import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("energy_balance", Path(__file__).resolve().parents[1] / "custom_components/energy_plan/energy_balance.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
calculate_hourly_home = module.calculate_hourly_home

def test_complete_balance():
    result = calculate_hourly_home({1: .5}, {1: 1}, {1: 3}, {1: 1}, {1: .5})
    assert result == {1: 2}

def test_missing_hour_not_zero():
    assert calculate_hourly_home({1: 1}, {}, {1: 1}, {1: 0}, {1: 0}) == {}

def test_invalid_negative_balance():
    assert calculate_hourly_home({1: 0}, {1: 10}, {1: 1}, {1: 0}, {1: 0}) == {}
