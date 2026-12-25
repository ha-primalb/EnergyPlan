"""Best-effort public TGE RDN Fixing I HTML adapter (not an official API)."""
from __future__ import annotations
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from html import unescape
from html.parser import HTMLParser
import re
from homeassistant.helpers.aiohttp_client import async_get_clientsession

URL = 'https://tge.pl/energia-elektryczna-rdn?type=1'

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
    session = async_get_clientsession(hass)
    # TGE may change its HTML or block automated access. Fail closed.
    async with session.get(URL, timeout=20, headers={'Accept':'text/html'}) as response:
        response.raise_for_status()
        html = await response.text()
    return parse_fixing(html, delivery_date)
