"""Offline billing preview: python billing_cli.py measurements.csv scenario.json"""
import csv
import json
import sys
from pathlib import Path
from importlib.util import spec_from_file_location, module_from_spec

root = Path(__file__).parent
spec = spec_from_file_location('billing_engine', root/'custom_components/energy_plan/billing/engine.py')
engine = module_from_spec(spec)
spec.loader.exec_module(engine)

def main():
    if len(sys.argv) != 3:
        raise SystemExit('Usage: python billing_cli.py measurements.csv scenario.json')
    with open(sys.argv[1], newline='', encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    with open(sys.argv[2], encoding='utf-8') as f:
        cfg = json.load(f)
    if 'scenarios' in cfg:
        result = engine.compare(rows, cfg['scenarios'], **cfg.get('common', {}))
    else:
        result = engine.calculate(rows, **cfg)
    print(json.dumps(result, indent=2, ensure_ascii=False))

if __name__ == '__main__':
    main()
