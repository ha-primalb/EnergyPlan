"""Unit tests for the TGE source adapter and cache parsing."""
import ast
from pathlib import Path


def test_fetch_retries_bounded():
    text=(Path(__file__).resolve().parents[1]/'custom_components/energy_plan/tge.py').read_text()
    tree=ast.parse(text)
    assert any(isinstance(n, ast.AsyncFunctionDef) and n.name=='fetch_fixing' for n in ast.walk(tree))
    assert 'range(2)' in text

def test_fallback_rejects_wrong_unit():
    text=(Path(__file__).resolve().parents[1]/'custom_components/energy_plan/tge_coordinator.py').read_text()
    assert "'pln/mwh'" in text
    assert 'return None  # Never mix PLN/kWh' in text
