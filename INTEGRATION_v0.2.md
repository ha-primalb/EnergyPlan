# EnergyPlan 0.2.0-beta.2: one install, no CSV needed for live settlement

## What's integrated in Home Assistant

This package contains all v0.1 tariff, source diagnostics and experimental TGE Fixing I sensors, the v0.2 offline engine, and a **live local journal** of HA import/export cumulative meters. Data are stored in HA `.storage/energy_plan_<entry-id>_journal` and survive HA restarts. No CSV is required to use live sensors.

### Configure

1. In HA Settings > Devices & services > EnergyPlan > Configure.
2. Choose `Grid import energy sensor` and `Grid export energy sensor`: **cumulative grid meters** with Wh, kWh or MWh units, not instantaneous W readings. Prefer settlement meter readings over inverter estimates.
3. Choose one of three settlement modes:
   - `net_metering`: energy-based offset with configurable 0.8 or 0.7 factor; no PLN deposit.
   - `net_billing_15min`: export credited against the configured **PSE RCE 15-minute price**.
   - `net_billing_1h`: four complete quarter-hour readings aggregated to one hour; requires a **constant hourly PSE RCE** throughout that hour.
4. For net-billing choose an existing RCE sensor with units `PLN/MWh` or `PLN/kWh`, reporting the **correct settlement-period price**. The TGE Fixing I sensor is NOT a replacement for RCE.
5. Configure opening opust balance (kWh) or opening PLN deposit, and multiplier if applicable to your contract.
6. Monitor `Settlement status`, `Settlement import`, `Settlement export`, `Settlement credit`. The journal begins with a baseline and needs full intervals to generate results.

### Limitations that must be resolved before invoice accuracy

- The live journal **starts collecting only after installation**. It does not reconstruct history from HA Recorder or the distributor's settlement meter. Missing HA uptime/measurements are not interpolated.
- Readings are taken at quarter-hour boundaries. Cumulative counter changes between samples are assigned to the elapsed interval. This is a monitoring estimate, **not a certified 15-minute meter profile**.
- RCE values are read from the mapped HA sensor at sampling time. The integration cannot verify that a source provides the RCE for the **preceding interval**. A source that updates at the wrong time can misprice exports. Check the source's timestamp semantics.
- 1h mode requires complete four-quarter coverage and an identical price in all four quarters. A gap makes the mode unavailable instead of guessing.
- Net-metering is a simplified energy balance: it does not implement statutory 12-month expiry, detailed FIFO, distributor-specific phase balancing or invoice allocation.
- Net-billing modes calculate **provisional generated credit**, not legally exact deposit aging/settlement, statutory returns or total invoice payable.
- Live journal does **not yet feed the invoice-cost engine**, which remains separately testable; full invoice and tariff comparison sensors are not implemented.
- Bundled sales/distribution rates remain explicitly fictional. There is no official TAURON invoice match, no accurate MAX contract calculation, and no automatic battery control.

## Test checklist

- Configure sensors and verify `Settlement status` becomes `baseline_set`, then `ok` after a complete interval.
- Compare import/export kWh increments against your meter readings after 1 hour.
- For 15min billing verify the RCE sensor changes in step with its published PSE settlement intervals.
- For 1h billing verify a constant RCE across all four 15min samples; if not, status will be `incomplete_hour_or_inconsistent_RCE`.
- Confirm journal resumes after restart and missing intervals are flagged.
- Never use provisional results for automatic charge/discharge decisions.
