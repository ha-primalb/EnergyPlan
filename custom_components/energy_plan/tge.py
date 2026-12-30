"""Best-effort public TGE RDN Fixing I HTML adapter (not an official API)."""
from __future__ import annotations
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from html import unescape
from html.parser import HTMLParser
import re
import asyncio
import aiohttp
from homeassistant.helpers.aiohttp_client import async_get_clientsession

URL = 'https://tge.pl/energia-elektryczna-rdn'


def fixing_url(delivery_date):
    # dateShow selects the exchange SESSION date, one day before delivery.
    session_date = delivery_date - timedelta(days=1)
    return f'{URL}?dateShow={session_date:%d-%m-%Y}&type=1'


class _Rows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = None
        self.cell = None
        self.depth = 0
    def handle_starttag(self, tag, attrs):
        if tag == 'tr':
            self.row = []
        elif tag in ('td', 'th') and self.row is not None:
            self.cell = []
    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)
    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.cell is not None and self.row is not None:
            self.row.append(' '.join(' '.join(self.cell).split()))
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.row = None

def parse_fixing(html, delivery_date):
    """Read only first numeric price after YYYY-MM-DD_Hxx instrument 60.

    Reject incomplete dates; never silently use another fixing or forecast.
    """
    parser = _Rows()
    parser.feed(html)
    prices = {}
    for row in parser.rows:
        for i, cell in enumerate(row):
            m = re.fullmatch(r'(\d{4}-\d{2}-\d{2})_H(\d{2})', cell)
            if not m or m.group(1) != delivery_date.isoformat():
                continue
            if i + 2 >= len(row) or row[i + 1].strip() != '60':
                continue
            value = row[i + 2].replace(' ', '').replace('\u00a0', '').replace(',', '.')
            try:
                price = Decimal(value)
            except InvalidOperation:
                continue
            if not price.is_finite() or not -10000 <= price <= 50000:
                continue
            hour = int(m.group(2))
            if 1 <= hour <= 25 and hour not in prices:
                prices[hour] = float(price)
    if len(prices) < 23 or len(prices) > 25 or sorted(prices) != list(range(1, len(prices) + 1)):
        raise ValueError(f'Incomplete Fixing I for {delivery_date}: {len(prices)} rows')
    return prices

async def fetch_fixing(hass, delivery_date):
    """Best-effort TGE HTML; bounded retries for resets/429/5xx.

    TGE does not expose the PSE-style public JSON API. Never substitute Fixing II.
    """
    session = async_get_clientsession(hass)
    headers = {
        'Accept': 'text/html,application/xhtml+xml',
        'Accept-Language': 'pl-PL,pl;q=0.9,en;q=0.6',
        'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
        'Referer': 'https://tge.pl/',
        'Cache-Control': 'no-cache',
    }
    last = None
    for attempt in range(2):
        try:
            async with session.get(fixing_url(delivery_date), timeout=aiohttp.ClientTimeout(total=12),
                                   headers=headers, allow_redirects=True) as response:
                if response.status in (429, 500, 502, 503, 504):
                    raise aiohttp.ClientResponseError(response.request_info, response.history,
                                                      status=response.status, message='TGE temporarily unavailable')
                response.raise_for_status()
                html = await response.text()
            return parse_fixing(html, delivery_date)
        except (aiohttp.ClientError, asyncio.TimeoutError, ConnectionResetError) as exc:
            last = exc
            if attempt < 1:
                await asyncio.sleep(2 ** attempt * 2)
    raise ConnectionError(f'TGE Fixing I unavailable after 2 attempts: {last}')
