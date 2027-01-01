"""Local 15-minute sampling journal of HA cumulative grid counters.

Does not invent missing measurements. Persistence is independent of Recorder.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .billing.live_preview import calculate_live
from .billing.settlement import settle
from .const import (
    CONF_DYNAMIC_CAP,
    CONF_DYNAMIC_MARKUP,
    CONF_DYNAMIC_MONTHLY,
    CONF_DYNAMIC_VERIFIED,
    CONF_EXPORT,
    CONF_GRID_EXPORT,
    CONF_GRID_IMPORT,
    CONF_IMPORT,
    CONF_SALES_FIXED,
    CONF_SETTLEMENT,
    CONF_DIST_FIXED,
    CONF_VAT,
    config_value,
)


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
        # Canonical grid_* keys first; legacy aliases for pre-v0.5 entries.
        opts = {**self.entry.data, **self.entry.options}
        if key == CONF_IMPORT:
            aliases = ("import_energy_entity", "grid_import_entity", "import_sensor")
        else:
            aliases = ("export_energy_entity", "grid_export_entity", "export_sensor")
        canonical = CONF_GRID_IMPORT if key == CONF_IMPORT else CONF_GRID_EXPORT
        entity = opts.get(canonical) or next((opts.get(k) for k in aliases if opts.get(k)), None)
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
                                  'export_kwh':round(de,6), 'rce_pln_mwh':rce,
                                  'tge_pln_mwh':self.tge.for_interval(old['timestamp'])})
                self.status = 'ok' if rce is not None or de == 0 else 'rce_missing'
        else:
            self.status = 'baseline_set'
        self.baseline = current
        cutoff = now - timedelta(days=400)
        self.rows = [r for r in self.rows if datetime.fromisoformat(r['timestamp']) >= cutoff]
        await self.store.async_save({'rows':self.rows, 'baseline':self.baseline})
        self.notify()

    def _opts(self):
        # Canonical keys first, legacy fallback for pre-v0.5 entries.
        return {**self.entry.data, **self.entry.options}

    @staticmethod
    def _settlement_mode(opts):
        # Canonical key first; legacy `settlement_mode` only for pre-v0.5 entries.
        return config_value(opts, CONF_SETTLEMENT)

    @staticmethod
    def _settle_params(opts):
        opust = config_value(opts, 'net_metering_ratio')
        opening_kwh = config_value(opts, 'opening_kwh')
        opening_pln = config_value(opts, 'opening_deposit')
        deposit_factor = config_value(opts, 'deposit_factor')
        return opust, opening_kwh, opening_pln, deposit_factor

    def summary(self):
        opts = self._opts()
        mode = self._settlement_mode(opts)
        opust, opening_kwh, opening_pln, deposit_factor = self._settle_params(opts)
        now = dt_util.now()
        rows = []
        for r in self.rows:
            if datetime.fromisoformat(r['timestamp']).astimezone(ZoneInfo("Europe/Warsaw")).year == now.year and datetime.fromisoformat(r['timestamp']).astimezone(ZoneInfo("Europe/Warsaw")).month == now.month:
                row = dict(r)
                # The journal stores the RCE price recorded at sample time; the
                # live cache only holds recent days, so it is a backfill for
                # gaps, never an override of what was measured.
                if row.get('rce_pln_mwh') is None:
                    row['rce_pln_mwh'] = self.rce.for_interval(row['timestamp'])
                rows.append(row)
        rce_missing = 0
        partial_hours = 0
        if mode == 'net_billing_1h':
            from collections import defaultdict
            buckets = defaultdict(list)
            for r in rows:
                stamp = datetime.fromisoformat(r['timestamp'])
                buckets[stamp.replace(minute=0, second=0, microsecond=0)].append(r)
            hourly = []
            for _stamp, items in sorted(buckets.items()):
                # A missing RCE price only blocks the balance for hours that
                # contain an export which would need to be valued; pure-import
                # hours keep their measured kWh. A partial current hour is
                # billed from its recorded samples instead of blocking the
                # whole month.
                minutes = [datetime.fromisoformat(r['timestamp']).minute for r in items]
                prices = [r.get('rce_pln_mwh') for r in items]
                complete = len(items) == 4 and sorted(minutes) == [0,15,30,45]
                has_rce = all(p is not None for p in prices)
                exported = any(r['export_kwh'] > 0 for r in items)
                if not has_rce and exported:
                    return {'mode':mode, 'status':'missing_RCE_for_export', 'intervals':len(rows)}
                if not has_rce:
                    rce_missing += 1
                if not complete:
                    partial_hours += 1
                hourly.append({'import_kwh':sum(r['import_kwh'] for r in items),
                               'export_kwh':sum(r['export_kwh'] for r in items),
                               'rce_pln_mwh':(sum(float(p) for p in prices)/len(prices) if has_rce else None)})
            rows = hourly
            if not rows:
                return {'mode': mode, 'status': 'waiting_for_complete_hour', 'intervals': 0}
        if mode == 'net_billing_15min':
            if any(r['export_kwh'] > 0 and r.get('rce_pln_mwh') is None for r in rows):
                return {'mode':mode, 'status':'missing_RCE', 'intervals':len(rows)}
            rce_missing = sum(1 for r in rows if r.get('rce_pln_mwh') is None)
        result = settle(rows, mode,
                        opust=opust,
                        opening_kwh=opening_kwh,
                        opening_pln=opening_pln,
                        deposit_factor=deposit_factor)
        result['rce_missing_hours'] = rce_missing
        result['partial_hours'] = partial_hours
        if partial_hours:
            result['status'] = 'incomplete_current_hour'
        elif rce_missing:
            result['status'] = 'rce_missing'
        else:
            result['status'] = self.status
        return result

    def invoice_preview(self, catalogs, month=None, sales_tariff=None, distribution_tariff=None):
        """Month-to-date invoice preview for one tariff pair (fail-closed).

        Task 26: ``sales_tariff`` / ``distribution_tariff`` override the
        configured tariffs — the comparison invoice sensor uses this to price
        the identical journal data with the comparison tariff pair.
        """
        from .const import CONF_DISTRIBUTION, CONF_SALES
        opts = {**self.entry.data, **self.entry.options}
        from pathlib import Path

        from .tariffs.validator import tariff_versions
        root = Path(__file__).parent / 'tariffs'
        sales = tariff_versions(root, 'sales', sales_tariff or opts.get(CONF_SALES))
        dist = tariff_versions(root, 'distribution', distribution_tariff or opts.get(CONF_DISTRIBUTION))
        now = dt_util.now()
        target_month = month or now.strftime('%Y-%m')
        from datetime import date
        date.fromisoformat(target_month + '-01')
        if target_month > now.strftime('%Y-%m'):
            raise ValueError('Future months cannot be invoiced')
        rows = []
        for r in self.rows:
            if datetime.fromisoformat(r['timestamp']).astimezone(ZoneInfo('Europe/Warsaw')).strftime('%Y-%m') == target_month:
                row = dict(r)
                # Journal-recorded prices win; live caches (RCE ~3 days, TGE
                # month backfill) only fill rows recorded during an outage.
                if row.get('rce_pln_mwh') is None:
                    row['rce_pln_mwh'] = self.rce.for_interval(row['timestamp'])
                if row.get('tge_pln_mwh') is None:
                    row['tge_pln_mwh'] = self.tge.for_interval(row['timestamp'])
                rows.append(row)
        dynamic_sales = any(v.get('pricing_model') == 'dynamic_fixing_i' for v in sales)
        mode = self._settlement_mode(opts)
        opust, opening_kwh, opening_pln, deposit_factor = self._settle_params(opts)
        if mode == 'net_billing_1h':
            from collections import defaultdict
            buckets = defaultdict(list)
            for r in rows:
                t = datetime.fromisoformat(r['timestamp'])
                buckets[t.replace(minute=0,second=0,microsecond=0)].append(r)
            hourly = []
            skipped = 0
            for t, group in sorted(buckets.items()):
                minutes = sorted(datetime.fromisoformat(r['timestamp']).minute for r in group)
                if minutes != [0,15,30,45]:
                    # A partial current hour is excluded from the invoice.
                    # Exports inside it could not be priced reliably.
                    if any(r['export_kwh'] > 0 for r in group):
                        raise ValueError('Incomplete hour with export: cannot price the invoice')
                    skipped += 1
                    continue
                # Prices missing on part of the samples are averaged over the
                # available ones. A missing RCE still blocks the invoice only
                # for hours that contain an export which needs to be valued.
                rce_values = [r['rce_pln_mwh'] for r in group if r.get('rce_pln_mwh') is not None]
                tge_values = [r['tge_pln_mwh'] for r in group if r.get('tge_pln_mwh') is not None]
                if not rce_values and any(r['export_kwh'] > 0 for r in group):
                    raise ValueError('RCE price missing for an exported hour')
                hourly.append({'timestamp':t.isoformat(),
                               'import_kwh':sum(r['import_kwh'] for r in group),
                               'export_kwh':sum(r['export_kwh'] for r in group),
                               'rce_pln_mwh':(sum(map(float, rce_values))/len(rce_values) if rce_values else None),
                               'tge_pln_mwh':(sum(map(float, tge_values))/len(tge_values) if tge_values else None)})
            rows = hourly
        # The wizard stores the contract cap NET (PLN/kWh); calculate_live
        # expects GROSS, so convert with the configured VAT. Legacy
        # `dynamic_cap_gross` entries already hold a gross value.
        cap_net = config_value(opts, CONF_DYNAMIC_CAP)
        if cap_net:
            dynamic_cap_gross = float(cap_net) * (1 + float(config_value(opts, CONF_VAT)) / 100)
        else:
            dynamic_cap_gross = float(opts.get('dynamic_cap_gross')) if opts.get('dynamic_cap_gross') else None
        result = calculate_live(rows, sales, dist, mode=mode,
            vat=config_value(opts, CONF_VAT), opust=opust,
            opening_kwh=opening_kwh, opening_deposit=opening_pln,
            deposit_factor=deposit_factor,
            sales_fixed_net=float(config_value(opts, CONF_SALES_FIXED)),
            distribution_fixed_net=float(config_value(opts, CONF_DIST_FIXED)),
            dynamic_sales_monthly_net=float(config_value(opts, CONF_DYNAMIC_MONTHLY))
                if dynamic_sales else 0.0,
            dynamic_markup_net=float(config_value(opts, CONF_DYNAMIC_MARKUP)),
            dynamic_contract_verified=bool(config_value(opts, CONF_DYNAMIC_VERIFIED)),
            dynamic_cap_gross=dynamic_cap_gross,
            fee_components=catalogs.get('fees',[]))
        # A missing RCE no longer blocks the invoice for pure-import hours,
        # so report how many priced hours are absent instead of failing.
        rce_missing = sum(1 for r in rows if r.get('export_kwh') and r.get('rce_pln_mwh') is None)
        tge_missing = sum(1 for r in rows if r.get('tge_pln_mwh') is None) if dynamic_sales else 0
        result['rce_missing_hours'] = rce_missing
        result['incomplete_hours'] = skipped
        if dynamic_sales:
            result['tge_missing_hours'] = tge_missing
        if rce_missing or tge_missing:
            result['status'] = 'provisional_with_missing_prices'
        elif skipped:
            result['status'] = 'provisional_with_incomplete_hours'
        return result

    def export_csv(self):
        """Task 26: journal rows in the measurements CSV format used by
        ``billing_cli.py reconcile`` / ``--dump-journal`` round-trips.

        Columns match ``examples/measurements_template.csv``: timestamp,
        import_kwh, export_kwh plus the market prices recorded per interval
        (RCE/TGE) — empty when a price was missing at sample time.
        """
        rows = sorted(self.rows, key=lambda r: r['timestamp'])
        return [
            ['timestamp', 'import_kwh', 'export_kwh', 'rce_pln_mwh', 'tge_pln_mwh'],
            *[ [r['timestamp'], str(r['import_kwh']), str(r['export_kwh']),
                '' if r.get('rce_pln_mwh') is None else str(r['rce_pln_mwh']),
                '' if r.get('tge_pln_mwh') is None else str(r['tge_pln_mwh'])]
               for r in rows ]
        ]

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
