"""Strict, data-only tariff catalog validation and zone scheduling."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo


class TariffError(ValueError):
    pass

def money(value):
    if isinstance(value, bool):
        raise TariffError('Boolean is not a price')
    try:
        value = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise TariffError('Invalid decimal') from None
    if not value.is_finite() or value < 0 or value > 1000000:
        raise TariffError('Price out of range')
    return value

def _periods_valid(periods, zones):
    if not isinstance(periods, list) or not periods:
        raise TariffError('Periods required')
    grid = [[None]*24 for _ in range(7)]
    for p in periods:
        if not isinstance(p, dict) or set(p) != {'days','start','end','zone'}:
            raise TariffError('Invalid period fields')
        if p['zone'] not in zones or not isinstance(p['days'], list) or not p['days']:
            raise TariffError('Unknown zone or missing days')
        a,b = p['start'],p['end']
        if type(a) is not int or type(b) is not int or not (0 <= a < b <= 24):
            raise TariffError('Hours must be integers 0..24 with start < end')
        for day in p['days']:
            if type(day) is not int or not 0 <= day <= 6:
                raise TariffError('Days must be 0..6')
            for hour in range(a,b):
                if grid[day][hour] is not None:
                    raise TariffError(f'Overlapping periods on day {day} at {hour}:00')
                grid[day][hour] = p['zone']
    if any(None in row for row in grid):
        raise TariffError('Tariff has uncovered hours')

def validate(data, expected_kind=None):
    if not isinstance(data,dict):
        raise TariffError('Tariff must be an object')
    required = {'schema_version','id','name','kind','valid_from','valid_to','currency',
                'zones','periods','fixed_monthly_net'}
    missing = required-data.keys()
    if missing:
        raise TariffError('Missing fields: '+', '.join(sorted(missing)))
    if data['schema_version'] != 1 or data['kind'] not in ('sales','distribution'):
        raise TariffError('Unsupported schema or tariff kind')
    if expected_kind and data['kind'] != expected_kind:
        raise TariffError('Wrong tariff kind')
    if not isinstance(data['id'],str) or not data['id'].replace('_','').replace('-','').isalnum():
        raise TariffError('Invalid tariff id')
    if not isinstance(data['name'],str) or not data['name'].strip() or data['currency'] != 'PLN':
        raise TariffError('Invalid name or currency')
    try:
        start,end = date.fromisoformat(data['valid_from']),date.fromisoformat(data['valid_to'])
    except (TypeError,ValueError):
        raise TariffError('Dates must be YYYY-MM-DD') from None
    if start>end:
        raise TariffError('Invalid validity interval')
    if not isinstance(data['zones'],dict) or not data['zones']:
        raise TariffError('Zones required')
    for zone,price in data['zones'].items():
        if not isinstance(zone,str) or not zone:
            raise TariffError('Invalid zone name')
        money(price)
    money(data['fixed_monthly_net'])
    if data.get('pricing_model','fixed') not in ('fixed','dynamic_fixing_i','external_zone','tiered_g12as'):
        raise TariffError('Unknown pricing model')
    if data.get('clock_mode','local_civil') not in ('local_civil','fixed_winter_time'):
        raise TariffError('Unknown meter clock mode')
    if type(data.get('holidays_as_sunday',False)) is not bool:
        raise TariffError('holidays_as_sunday must be boolean')
    _periods_valid(data['periods'],data['zones'])
    seasonal = data.get('seasonal_periods')
    if seasonal is not None:
        if not isinstance(seasonal,list) or not seasonal:
            raise TariffError('seasonal_periods must be a nonempty list')
        months=[]
        for item in seasonal:
            if not isinstance(item,dict) or set(item) != {'months','periods'}:
                raise TariffError('Invalid seasonal period')
            if not isinstance(item['months'],list) or not item['months']:
                raise TariffError('Missing seasonal months')
            for m in item['months']:
                if type(m) is not int or not 1<=m<=12:
                    raise TariffError('Invalid month')
                months.append(m)
            _periods_valid(item['periods'],data['zones'])
        if sorted(months)!=list(range(1,13)):
            raise TariffError('Seasonal periods must cover each month exactly once')
    for field in ('network_fixed_monthly_net_by_phase','subscription_monthly_net_by_cycle'):
        if field in data:
            if not isinstance(data[field],dict):
                raise TariffError(f'{field} must be an object')
            for value in data[field].values():
                money(value)
    return data

def load_catalog(root:Path,kind:str,on_date=None):
    result={}
    for path in sorted((root/kind).glob('*.json')):
        try:
            item=validate(json.loads(path.read_text(encoding='utf-8')),kind)
            if item['id'] in result:
                raise TariffError('Duplicate tariff ID')
            result[item['id']]=item
        except (OSError,json.JSONDecodeError,TariffError) as exc:
            raise TariffError(f'{path.name}: {exc}') from exc
    # Resolve provider-first tariff versions by the requested date.
    day = on_date or date.today()
    if isinstance(day, str):
        day = date.fromisoformat(day)
    for folder in sorted((root/kind).glob('*/*')):
        if not folder.is_dir():
            continue
        eligible = []
        for path in folder.glob('????-??-??.json'):
            try:
                if date.fromisoformat(path.stem) <= day:
                    eligible.append(path)
            except ValueError:
                continue
        if not eligible:
            continue
        path = max(eligible)
        item = validate(json.loads(path.read_text(encoding='utf-8')),kind)
        if item['valid_from'] <= day.isoformat() <= item['valid_to']:
            result[item['id']] = item
    return result

def _easter(year):
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    week = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * week) // 451
    month = (h + week - 7 * m + 114) // 31
    day = ((h + week - 7 * m + 114) % 31) + 1
    return date(year, month, day)

def is_polish_public_holiday(day:date):
    """Polish statutory holidays incl. Dec 24 from 2025; no substitutes assumed."""
    fixed={(1,1),(1,6),(5,1),(5,3),(8,15),(11,1),(11,11),(12,25),(12,26)}
    if day.year>=2025:
        fixed.add((12,24))
    easter=_easter(day.year)
    return (day.month,day.day) in fixed or day in (easter+timedelta(days=1),easter+timedelta(days=60),easter)

def zone_at(tariff,when:datetime):
    if when.tzinfo is None or when.utcoffset() is None:
        raise TariffError('Timezone-aware timestamp required')
    local=when.astimezone(ZoneInfo('Europe/Warsaw'))
    if not tariff['valid_from']<=local.date().isoformat()<=tariff['valid_to']:
        return None
    if tariff.get('pricing_model') in ('external_zone','tiered_g12as'):
        return None
    # The clock mode describes the actual OSD meter clock, not the civil date.
    clock=local.astimezone(timezone(timedelta(hours=1))) if tariff.get('clock_mode')=='fixed_winter_time' else local
    day=6 if tariff.get('holidays_as_sunday') and is_polish_public_holiday(local.date()) else local.weekday()
    periods=tariff['periods']
    for seasonal in tariff.get('seasonal_periods',[]):
        if local.month in seasonal['months']:
            periods=seasonal['periods']
            break
    for p in periods:
        if day in p['days'] and p['start']<=clock.hour<p['end']:
            return p['zone']
    return None


def tariff_versions(root: Path, kind: str, tariff_id: str):
    """Return all immutable versions for an ID, never the currently active rate.

    Reject overlapping effective dates. A gap remains a gap, not a guessed rate.
    """
    if not tariff_id or '/' in tariff_id or '..' in tariff_id:
        raise TariffError('Invalid tariff identifier')
    versions = []
    for path in sorted((Path(root) / kind).glob('*/' + tariff_id + '/????-??-??.json')):
        item = validate(json.loads(path.read_text(encoding='utf-8')), kind)
        if item['id'] != tariff_id:
            raise TariffError('Tariff ID does not match folder')
        versions.append(item)
    if not versions:
        path = Path(root) / kind / (tariff_id + '.json')
        if not path.is_file():
            raise TariffError('Unknown tariff ID: ' + tariff_id)
        versions = [validate(json.loads(path.read_text(encoding='utf-8')), kind)]
    versions.sort(key=lambda x: x['valid_from'])
    for a, b in zip(versions, versions[1:], strict=False):
        if a['valid_to'] >= b['valid_from']:
            raise TariffError('Overlapping tariff versions: ' + tariff_id)
    return versions
