# EnergyPlan 0.3.0-alpha.1 - integrated PSE RCE

## Install / upgrade

Replace the files in your GitHub repository with the contents of this ZIP (preserve repository root structure). Commit, push, update the HACS custom integration and restart Home Assistant. No CSV files are needed to run the HA sensors. Existing configuration entries are retained, but backup your HA `.storage` before testing.

## What changed

- Official PSE public endpoint: `https://api.raporty.pse.pl/api/rce-pln` (RCE market prices, **not TGE Fixing I**).
- Fetch yesterday, today, tomorrow every 30 minutes; validates complete delivery-day data (92/96/100 quarters) and retains 45 days of RCE cache.
- Match each price to the **start** of the settlement interval using PSE's `dtime_utc` end timestamp minus 15 minutes.
- New HA sensors: `PSE RCE current` and `PSE RCE tomorrow_average` (tomorrow is an arithmetic mean, not a retail or export invoice rate).
- Net-billing 15-minute credit now uses **PSE RCE**, never the TGE Fixing I price or an arbitrary user-provided RCE sensor.
- Net-billing 1-hour mode groups four quarter-hour meter intervals and accepts an hourly price only if the four PSE RCE values are identical; otherwise it explicitly reports `incomplete_hour_or_inconsistent_RCE` rather than inventing a 1h rate.
- Net-metering uses the configured opust coefficient and kWh balance, not a PLN deposit.
- Missing official RCE or incomplete measurements yield a diagnostic status, not an assumed price.

## Critical caveats

This is an **integrated technical beta, not an invoice-certified implementation**. Meter data come from quarter-hour snapshots of cumulative HA sensors. This is not equivalent to certified OSD settlement profiles. Historical data before installation are not reconstructed. 1-hour net-billing must follow the user's actual historical contract/regime; a modern 15-minute RCE series cannot be automatically treated as historical 1-hour settlement prices. Deposit FIFO/expiry, exact legal rules, tariffs and full invoice breakdown are not complete. No battery automation is enabled.

The PSE API is official but its availability and pagination behavior must be checked on a live HA instance. When PSE is unavailable, the integration retains known cached prices but never replaces RCE with TGE.

## Quick test

1. In HA, configure cumulative grid import and export entities, select the settlement model and opening balance.
2. Search Developer Tools > States for `pse_rce` and `settlement`.
3. Check that `PSE RCE current` matches the corresponding PSE quarter-hour, including UTC offset.
4. Wait at least one full quarter-hour after setting the baseline; compare increments with your meter.
5. Inspect `Settlement status` for `ok`, `missing_RCE`, `incomplete_hour_or_inconsistent_RCE` or counter reset warnings.
6. Do not use the provisional PLN balance for invoicing or automatic battery control.
