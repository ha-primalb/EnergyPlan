"""Offline billing CLI (tasks 25/26).

python billing_cli.py measurements.csv scenario.json
    Historical invoice preview from a measurements CSV + scenario JSON
    (see examples/measurements_template.csv and examples/scenario_demo.json).

python billing_cli.py reconcile journal.csv invoices.csv config.json
    Task 26: reconcile the module calculation against the official supplier
    invoices, per month and per component (sales/distribution/fixed/fees/
    deposit/VAT/total), with tolerances and suspected causes.
    journal.csv  — journal export: timestamp,import_kwh,export_kwh,rce_pln_mwh,tge_pln_mwh
    invoices.csv — examples/invoices_template.csv (GROSS values from the invoice)
    config.json  — {"sales": "<tariff id>", "distribution": "<tariff id>",
                    "mode": "net_billing_1h", "vat": 23, ...calculate_live kwargs}

python billing_cli.py --dump-journal storage_dir entry_id [output.csv]
    Task 26: export the persistent LiveJournal rows to the journal CSV format
    (storage file: <storage_dir>/energy_plan_<entry_id>_journal.json).
"""
import csv
import json
import sys
import types
from pathlib import Path

root = Path(__file__).parent
billing_path = root / 'custom_components' / 'energy_plan' / 'billing'
tariff_validator_path = root / 'custom_components' / 'energy_plan' / 'tariffs' / 'validator.py'

# Load the billing package without requiring Home Assistant: the package is
# HA-independent by design (task 26).
package = types.ModuleType('billing')
package.__path__ = [str(billing_path)]
sys.modules['billing'] = package
from billing.reconcile import reconcile_all

from importlib.util import module_from_spec, spec_from_file_location
_spec = spec_from_file_location('ep_tariff_validator', tariff_validator_path)
_validator = module_from_spec(_spec)
sys.modules['ep_tariff_validator'] = _validator
_spec.loader.exec_module(_validator)


def _read_csv(path):
    with open(path, newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def _cell(value):
    return '' if value is None else value


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == '--dump-journal':
        if len(sys.argv) < 4:
            raise SystemExit('Usage: python billing_cli.py --dump-journal storage_dir entry_id [output.csv]')
        storage, entry_id = sys.argv[2], sys.argv[3]
        out = sys.argv[4] if len(sys.argv) > 4 else f'energyplan_journal_{entry_id}.csv'
        storage_file = Path(storage) / f'energy_plan_{entry_id}_journal.json'
        data = json.loads(storage_file.read_text(encoding='utf-8'))
        rows = data.get('rows', [])
        with open(out, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(['timestamp', 'import_kwh', 'export_kwh', 'rce_pln_mwh', 'tge_pln_mwh'])
            for row in sorted(rows, key=lambda r: r['timestamp']):
                writer.writerow([row['timestamp'], row['import_kwh'], row['export_kwh'],
                                 _cell(row.get('rce_pln_mwh')), _cell(row.get('tge_pln_mwh'))])
        print(f'Wrote {len(rows)} rows to {out}')
        return

    if len(sys.argv) == 4 and sys.argv[1] == 'reconcile':
        journal, invoices, config_path = sys.argv[2], sys.argv[3], sys.argv[4]
        measured = _read_csv(journal)
        supplier = _read_csv(invoices)
        cfg = json.loads(Path(config_path).read_text(encoding='utf-8'))
        sales = _validator.tariff_versions(root / 'custom_components' / 'energy_plan' / 'tariffs',
                                           'sales', cfg.pop('sales'))
        distribution = _validator.tariff_versions(root / 'custom_components' / 'energy_plan' / 'tariffs',
                                                  'distribution', cfg.pop('distribution'))
        if not sales:
            raise SystemExit(f'No tariff versions found for sales tariff id {cfg}')
        if not distribution:
            raise SystemExit(f'No tariff versions found for distribution tariff id {cfg}')
        # Null / absent contract fields stay out of the call (calculate_live
        # defaults cover them).
        kwargs = {key: value for key, value in cfg.items() if value not in (None, '')}
        report = reconcile_all(measured, supplier, sales, distribution, **kwargs)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return

    if len(sys.argv) == 3:
        with open(sys.argv[1], newline='', encoding='utf-8-sig') as f:
            rows = list(csv.DictReader(f))
        with open(sys.argv[2], encoding='utf-8') as f:
            cfg = json.load(f)
        if 'scenarios' in cfg:
            from billing import engine
            result = engine.compare(rows, cfg['scenarios'], **cfg.get('common', {}))
        else:
            from billing import engine
            result = engine.calculate(rows, **cfg)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return

    raise SystemExit(__doc__)


if __name__ == '__main__':
    main()
