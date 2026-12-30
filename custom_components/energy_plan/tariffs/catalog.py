"""Provider-first catalog for tariff selection and historical versions."""
import json
from pathlib import Path


class ProviderCatalog:
    def __init__(self, root):
        self.root = Path(root)

    def providers(self, kind):
        result = {}
        for path in sorted((self.root / kind).glob('*/provider.json')):
            data = json.loads(path.read_text(encoding='utf-8'))
            result[data['id']] = data['name']
        return result

    def tariffs(self, kind, provider):
        result = {}
        base = self.root / kind / provider
        for folder in sorted(base.iterdir()) if base.exists() else []:
            if not folder.is_dir():
                continue
            versions = sorted(folder.glob('*.json'))
            if versions:
                data = json.loads(versions[-1].read_text(encoding='utf-8'))
                result[data['id']] = data.get('name', data['id'])
        return result

    def version(self, kind, provider, tariff, on_date):
        from datetime import date
        day = date.fromisoformat(str(on_date))
        folder = self.root / kind / provider / tariff
        eligible = [p for p in folder.glob('*.json') if date.fromisoformat(p.stem) <= day] if folder.exists() else []
        if not eligible:
            raise ValueError('No applicable tariff version')
        return json.loads(max(eligible).read_text(encoding='utf-8'))
