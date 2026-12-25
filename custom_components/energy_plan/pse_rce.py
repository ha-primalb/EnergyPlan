"""Official PSE RCE 15-minute price feed; timestamps keyed by UTC interval start."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone, date
from decimal import Decimal, InvalidOperation
from homeassistant.helpers.aiohttp_client import async_get_clientsession

URL = 'https://api.raporty.pse.pl/api/rce-pln'
UTC = timezone.utc

def parse_page(payload, business_date):
    if not isinstance(payload, dict) or not isinstance(payload.get('value'), list):
        raise ValueError('Invalid PSE API response')
    out = {}
    for item in payload['value']:
        if item.get('business_date') != business_date.isoformat():
            continue
        try:
            # dtime_utc is the END of the settlement quarter.
            end = datetime.fromisoformat(item['dtime_utc'].replace(' ', 'T')).replace(tzinfo=UTC)
            start = end - timedelta(minutes=15)
            value = Decimal(str(item['rce_pln']))
        except (KeyError, TypeError, ValueError, InvalidOperation):
            continue
        if value.is_finite() and -10000 <= value <= 50000:
            out[start.isoformat()] = float(value)
    return out

async def fetch_day(hass, day):
    session = async_get_clientsession(hass)
    params = {'$filter':f"business_date eq '{day.isoformat()}'", '$orderby':'dtime_utc asc', '$first':'200'}
    async with session.get(URL, params=params, timeout=25, headers={'Accept':'application/json'}) as resp:
        resp.raise_for_status()
        payload = await resp.json(content_type=None)
    result = parse_page(payload, day)
    # DST days have 92/100 quarters, standard day 96.
    if len(result) not in (92,96,100):
        raise ValueError(f'Incomplete PSE RCE data for {day}: {len(result)} intervals')
    return result
