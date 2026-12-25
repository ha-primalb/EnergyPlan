"""Run: python validate_tariffs.py"""
from pathlib import Path
import importlib.util
import sys
path = Path(__file__).parent / 'custom_components/energy_plan/tariffs/validator.py'
spec = importlib.util.spec_from_file_location('tariff_validator', path)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
root = path.parent
for kind in ('sales', 'distribution'):
    catalog = module.load_catalog(root, kind)
    if not catalog:
        raise SystemExit(f'ERROR: no {kind} tariffs')
    print(f'OK {kind}: {len(catalog)} tariff(s)')
