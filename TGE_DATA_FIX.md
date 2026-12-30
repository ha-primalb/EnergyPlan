> Kanoniczny opis: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
> Ten dokument: poprawka warstwy danych TGE Fixing I — pogłębienie tematyczne.

# EnergyPlan TGE Fixing I data-layer repair

- TGE website is not the same as the PSE public RCE JSON API. Fixing I must not be replaced by Fixing II, RCE, Nord Pool or forecasts.
- Two bounded HTTP attempts with timeout, retry delay and browser-compatible Accept headers.
- A reset does not stop EnergyPlan: validated disk cache stays usable and missing days stay missing.
- Once a date is cached, it is not re-fetched every 30 minutes.
- Optional HA sensor `tge_fixing_i_entity` (from another TGE Fixing I integration) can provide `prices_today` and `prices_tomorrow` if direct TGE is blocked. Only complete, dated, PLN/MWh data is accepted.
- New sensor `EnergyPlan TGE source status` exposes last_error, cached_days and sources.
- A TGE connection reset can persist if the remote site blocks this IP. This code cannot bypass access controls.

## Limitations
- Historical days before cache creation are not automatically backfilled.
- External sensor fallback does not accept ambiguous 23/25-hour DST days.
- The invoice and hourly settlement engine still require independent work; this patch addresses TGE acquisition and diagnostics.
