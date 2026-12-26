# EnergyPlan integrated dashboard alpha

- Native select entities for month and invoice variant; native button entities for navigation.
- Partial invoice sensors for main and comparison. Comparison deliberately unavailable until its billing calculation is implemented.
- Hourly settlement no longer requires identical RCE in all 15-minute slots. Uses arithmetic mean as provisional approximation; requires all four slots and valid RCE for exported energy.
- TGE cache attempts yesterday, today, tomorrow. Three-day series is empty if TGE unavailable.
- Dashboard uses ApexCharts card already installed in the target HA; no extra helpers.

Known limitations:
- This is NOT invoice-grade TAURON billing. Monthly result is current-month provisional only.
- No historical invoice replay or comparison computation yet.
- TGE graph hour timestamps are approximate during DST changes; no official settlement should use these chart timestamps.
- The UI entity IDs may be suffixed by HA registry if names already exist.
- Home Assistant integration runtime has not been exercised in a real HA instance.
