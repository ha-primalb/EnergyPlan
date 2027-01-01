"""Run: python validate_tariffs.py

Validates the tariff catalog schema and — since task 27 — also reports
version-continuity gaps: months for which no immutable tariff version
exists (e.g. GZE 2027-01 before the official January rate is published).
A gap is printed, never silently bridged with a guessed rate.
"""
import importlib.util
import json
import sys
from datetime import date, timedelta
from pathlib import Path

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
    # Task 27: continuity of the immutable version windows per tariff folder.
    for folder in sorted((root / kind).glob('*/*')):
        if not folder.is_dir():
            continue
        label = f'{kind}/{folder.parent.name}/{folder.name}'
        files = sorted(folder.glob('????-??-??.json'))
        if not files:
            continue
        previous_end = None
        last_end = None
        for file in files:
            try:
                item = module.validate(json.loads(file.read_text(encoding='utf-8')), kind)
            except (OSError, json.JSONDecodeError, module.TariffError) as exc:
                raise SystemExit(f'ERROR: {file.name}: {exc}')
            if previous_end is not None and previous_end + timedelta(days=1) < date.fromisoformat(item['valid_from']):
                print(f'GAP {label}: {previous_end.isoformat()} .. {item["valid_from"]} '
                      f'(month without a version)')
            previous_end = date.fromisoformat(item['valid_to'])
            last_end = previous_end
        if last_end is not None and last_end < date.today():
            print(f'GAP {label}: last valid_to {last_end.isoformat()} is before today '
                  f'{date.today().isoformat()} — no version covers the current month')
