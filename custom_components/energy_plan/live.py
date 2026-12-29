"""Local 15-minute sampling journal of HA cumulative grid counters.

Does not invent missing measurements. Persistence is independent of Recorder.
"""
from __future__ import annotations
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from homeassistant.helpers.storage import Store
from homeassistant.helpers.event import async_track_time_change
from homeassistant.core import callback
from homeassistant.util import dt as dt_util
from .const import CONF_IMPORT, CONF_EXPORT
from .billing.settlement import settle
from .billing.live_preview import calculate_live

class LiveJournal:
    def __init__(self, hass, entry, rce, tge):
        self.hass, self.entry, self.rce, self.tge = hass, entry, rce, tge
        self.store = Store(hass, 1, f'energy_plan_{entry.entry_id}_journal')
        self.rows = []
        self.baseline = None
        self.status = 'starting'
        self.listeners = []
        self.unsubscribe = None

    def subscribe(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener) if listener in self.listeners else None

    def notify(self):
        for listener in list(self.listeners):
            listener()

    async def async_start(self):
        saved = await self.store.async_load() or {}
        self.rows = saved.get('rows', [])
        self.baseline = saved.get('baseline')
        self.unsubscribe = async_track_time_change(self.hass, self._tick, minute=[0,15,30,45], second=0)
        self.rce_unsubscribe = self.rce.async_add_listener(self._on_rce)
        self.tge_unsubscribe = self.tge.async_add_listener(self._on_rce)
        await self.async_sample()

    @callback
    def _tick(self, now):
        self.hass.async_create_task(self.async_sample())

    def _counter(self, key):
        entity = self.entry.options.get(key, self.entry.data.get(key)) or self.entry.options.get('grid_import_energy_sensor' if key == CONF_IMPORT else 'grid_export_energy_sensor') or self.entry.data.get('grid_import_energy_sensor' if key == CONF_IMPORT else 'grid_export_energy_sensor')
        state = self.hass.states.get(entity) if entity else None
        if not state or state.state in ('unknown','unavailable'):
            raise ValueError(f'{key}: sensor missing/unavailable')
        unit = state.attributes.get('unit_of_measurement')
        factor = {'Wh':0.001,'kWh':1,'MWh':1000}.get(unit)
        if factor is None:
            raise ValueError(f'{key}: expected Wh/kWh/MWh, got {unit}')
        value = float(state.state) * factor
        if not (0 <= value < 1e12):
            raise ValueError(f'{key}: invalid counter')
        return value

    @callback
    def _on_rce(self):
        self.notify()

    async def async_sample(self):
        try:
            imp = self._counter(CONF_IMPORT)
            exp = self._counter(CONF_EXPORT)
        except (ValueError, TypeError) as exc:
            self.status = str(exc)
            self.notify()
            return
        now = dt_util.utcnow()
        current = {'timestamp':now.isoformat(), 'import':imp, 'export':exp}
        if self.baseline:
            old = self.baseline
            dt = (now - datetime.fromisoformat(old['timestamp'])).total_seconds()
            di, de = imp - old['import'], exp - old['export']
            if di < 0 or de < 0:
                self.status = 'counter_reset; baseline replaced'
            elif dt < 30:
                self.status = 'waiting for interval'
                return
            elif dt > 20 * 60:
                self.status = f'missing interval ({int(dt)} seconds); no estimation'
            else:
                rce = self.rce.for_interval(old['timestamp'])
                if datetime.fromisoformat(old['timestamp']).minute not in (0,15,30,45) or abs(dt-900) > 45:
                    self.status = 'incomplete_quarter_hour; no estimation'
                    self.baseline = current
                    await self.store.async_save({'rows':self.rows, 'baseline':self.baseline})
                    self.notify()
                    return
                self.rows.append({'timestamp':old['timestamp'], 'import_kwh':round(di,6),
                                  'export_kwh':round(de,6), 'rce_pln_mwh':rce})
                self.status = 'ok' if rce is not None or de == 0 else 'rce_missing'
        else:
            self.status = 'baseline_set'
        self.baseline = current
        cutoff = now - timedelta(days=400)
        self.rows = [r for r in self.rows if datetime.fromisoformat(r['timestamp']) >= cutoff]
        await self.store.async_save({'rows':self.rows, 'baseline':self.baseline})
        self.notify()

    def summary(self):
        mode = self.entry.options.get('settlement_model', self.entry.options.get('settlement_mode', 'net_billing_1h'))
        now = dt_util.now()
        rows = [dict(r, rce_pln_mwh=self.rce.for_interval(r['timestamp'])) for r in self.rows if datetime.fromisoformat(r['timestamp']).astimezone(ZoneInfo("Europe/Warsaw")).year == now.year and datetime.fromisoformat(r['timestamp']).astimezone(ZoneInfo("Europe/Warsaw")).month == now.month]
        if mode == 'net_billing_1h':
            from collections import defaultdict
            buckets = defaultdict(list)
            for r in rows:
                stamp = datetime.fromisoformat(r['timestamp'])
                buckets[stamp.replace(minute=0, second=0, microsecond=0)].append(r)
            hourly = []
            for stamp, items in sorted(buckets.items()):
                # Four complete quarter-hours; hourly arithmetic mean of quarter-hour RCE is provisional.
                minutes = [datetime.fromisoformat(r['timestamp']).minute for r in items]
                prices = {r.get('rce_pln_mwh') for r in items}
                if len(items) != 4 or sorted(minutes) != [0,15,30,45] or (None in prices and any(r['export_kwh'] > 0 for r in items)):
                    return {'mode':mode, 'status':'incomplete_hour_or_missing_RCE', 'intervals':len(rows)}
                hourly.append({'import_kwh':sum(r['import_kwh'] for r in items),
                               'export_kwh':sum(r['export_kwh'] for r in items),
                               'rce_pln_mwh':(sum(float(r['rce_pln_mwh']) for r in items)/4 if None not in prices else None)})
            rows = hourly
            if not rows:
                return {'mode': mode, 'status': 'waiting_for_complete_hour', 'intervals': 0}
        if mode == 'net_billing_15min' and any(r['export_kwh'] > 0 and r.get('rce_pln_mwh') is None for r in rows):
            return {'mode':mode, 'status':'missing_RCE', 'intervals':len(rows)}
        result = settle(rows, mode,
                        opust=self.entry.options.get('opust_factor',0.7),
                        opening_kwh=self.entry.options.get('opening_kwh',0),
                        opening_pln=self.entry.options.get('opening_deposit',0),
                        deposit_factor=self.entry.options.get('deposit_factor',1.23))
        result['status'] = self.status
        return result

    def invoice_preview(self, catalogs, month=None):
        from .const import CONF_SALES, CONF_DISTRIBUTION, CONF_VAT
        opts = {**self.entry.data, **self.entry.options}
        from pathlib import Path
        from .tariffs.validator import tariff_versions
        root = Path(__file__).parent / 'tariffs'
        sales = tariff_versions(root, 'sales', opts.get(CONF_SALES))
        dist = tariff_versions(root, 'distribution', opts.get(CONF_DISTRIBUTION))
        now = dt_util.now()
        target_month = month or now.strftime('%Y-%m')
        from datetime import date
        date.fromisoformat(target_month + '-01')
        if target_month > now.strftime('%Y-%m'):
            raise ValueError('Future months cannot be invoiced')
        rows = [dict(r, rce_pln_mwh=self.rce.for_interval(r['timestamp']),
                     tge_pln_mwh=self.tge.for_interval(r['timestamp'])) for r in self.rows
                if datetime.fromisoformat(r['timestamp']).astimezone(ZoneInfo('Europe/Warsaw')).strftime('%Y-%m') == target_month]
        mode = opts.get('settlement_mode','net_billing_1h')
        if mode == 'net_billing_1h':
            from collections import defaultdict
            buckets = defaultdict(list)
            for r in rows:
                t = datetime.fromisoformat(r['timestamp'])
                buckets[t.replace(minute=0,second=0,microsecond=0)].append(r)
            hourly = []
            for t, group in sorted(buckets.items()):
                minutes = sorted(datetime.fromisoformat(r['timestamp']).minute for r in group)
                prices = {r.get('rce_pln_mwh') for r in group}
                if minutes != [0,15,30,45] or len(prices) != 1:
                    raise ValueError('Incomplete hour or inconsistent hourly RCE')
                hourly.append({'timestamp':t.isoformat(),
                               'import_kwh':sum(r['import_kwh'] for r in group),
                               'export_kwh':sum(r['export_kwh'] for r in group),
                               'rce_pln_mwh':group[0].get('rce_pln_mwh'),
                               'tge_pln_mwh':group[0].get('tge_pln_mwh')})
            rows = hourly
        return calculate_live(rows, sales, dist, mode=mode,
            vat=opts.get(CONF_VAT,23), opust=opts.get('opust_factor',0.7),
            opening_kwh=opts.get('opening_kwh',0), opening_deposit=opts.get('opening_deposit',0),
            deposit_factor=opts.get('deposit_factor',1.23),
            sales_fixed_net=opts.get('sales_fixed_monthly_net',0),
            distribution_fixed_net=opts.get('distribution_fixed_monthly_net',0),
            dynamic_markup_net=opts.get('dynamic_markup_net',0),
            dynamic_contract_verified=opts.get('dynamic_contract_verified',False),
            dynamic_cap_gross=opts.get('dynamic_cap_gross') or None,
            fee_components=catalogs.get('fees',[]))

    def compare_tariffs(self, catalogs):
        # Comparison remains unavailable until invoice-grade tariff catalog and
        # settlement data are complete. Never present an unreliable ranking.
        raise ValueError('Full tariff comparison requires verified complete tariff components')

    async def async_stop(self):
        if self.unsubscribe:
            self.unsubscribe()
            self.unsubscribe = None
        if getattr(self, "rce_unsubscribe", None):
            self.rce_unsubscribe()
            self.rce_unsubscribe = None
        if getattr(self, "tge_unsubscribe", None):
            self.tge_unsubscribe()
            self.tge_unsubscribe = None
