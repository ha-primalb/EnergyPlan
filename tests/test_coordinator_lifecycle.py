"""Regression tests for TGE/RCE/PV coordinator lifecycle (task 01, P1).

Home Assistant's DataUpdateCoordinator (verified against core 2023.1 through
2025.6) has no async_add_to_hass of its own, invokes update listeners with
NO arguments (update_callback()), and cancels the internal poll timer only in
its own async_shutdown. These AST checks lock the contract in place so the
coordinators cannot regress to a signature or shutdown that HA rejects.
"""
import ast
from pathlib import Path

COORDINATORS = [
    ("custom_components/energy_plan/tge_coordinator.py", "TGECoordinator"),
    ("custom_components/energy_plan/rce_coordinator.py", "RCECoordinator"),
    ("custom_components/energy_plan/open_meteo_pv.py", "OpenMeteoPVCoordinator"),
    ("custom_components/energy_plan/weather.py", "WeatherCoordinator"),
]

ROOT = Path(__file__).resolve().parents[1]


def _methods(path, class_name):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return {n.name: n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    raise AssertionError(f"class {class_name} not found in {path}")


def _has_super_shutdown_call(method):
    """True when the method body contains `await super().async_shutdown()`."""
    for node in ast.walk(method):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "async_shutdown" and isinstance(node.func.value, ast.Call):
                if isinstance(node.func.value.func, ast.Name) and node.func.value.func.id == "super":
                    return True
    return False


def test_keep_polling_takes_no_arguments():
    for path, cls in COORDINATORS:
        method = _methods(path, cls).get("_keep_polling")
        assert method is not None, f"{cls}: _keep_polling missing in {path}"
        args = [a.arg for a in method.args.args]
        assert args == ["self"], f"{cls}: HA calls listeners as callback(); found args {args} in {path}"


def test_async_shutdown_calls_super():
    for path, cls in COORDINATORS:
        method = _methods(path, cls).get("async_shutdown")
        assert method is not None, f"{cls}: async_shutdown missing in {path}"
        assert _has_super_shutdown_call(method), (
            f"{cls}: async_shutdown must call super().async_shutdown() to cancel the "
            f"internal poll timer / debouncer (HA DataUpdateCoordinator contract) in {path}"
        )


def test_async_add_to_hass_registers_listener():
    for path, cls in COORDINATORS:
        method = _methods(path, cls).get("async_add_to_hass")
        assert method is not None, f"{cls}: async_add_to_hass missing in {path}"
        sources = ast.get_source_segment((ROOT / path).read_text(encoding="utf-8"), method) or ""
        assert "async_add_listener" in sources, f"{cls}: async_add_to_hass must register an async_add_listener in {path}"


def test_init_registers_and_unloads_coordinators():
    text = (ROOT / "custom_components/energy_plan/__init__.py").read_text(encoding="utf-8")
    for call in ("coordinator.async_add_to_hass()", "weather.async_add_to_hass()",
                 "pv.async_add_to_hass()", "rce.async_add_to_hass()"):
        assert call in text, f"__init__.py: {call} missing"
    setup = text.index("async_unload_entry")
    tail = text[setup:]
    for call in ("data[\"tge\"].async_shutdown()", "data[\"rce\"].async_shutdown()",
                 "data[\"open_meteo_pv\"].async_shutdown()", "data[\"weather\"].async_shutdown()"):
        assert call in tail, f"async_unload_entry: {call} missing"
    assert tail.index("async_shutdown") < tail.index('data["journal"].async_stop()'), "coordinator shutdown must persist Store before journal stop"
    # The shared weather cache feeds the PV coordinator (task 22/23): the PV
    # coordinator must be constructed with the weather object, before RCE.
    assert text.index("OpenMeteoPVCoordinator(hass, entry, weather=weather)") < text.index("RCECoordinator(hass, _LOGGER, entry)")
