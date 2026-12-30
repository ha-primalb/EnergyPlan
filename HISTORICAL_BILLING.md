> Kanoniczny opis: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
> Ten dokument: luka styczeń 2027 w stawkach GZE, historia wersji taryf — pogłębienie tematyczne.

# Historical billing and tariff versions

`tariff_versions()` loads all effective-dated JSON versions for a tariff ID. The billing engine selects the version for the date of each measurement interval, not the date when the dashboard is opened. The `monthly` attribute of the main invoice sensor contains separately calculated available months. An incomplete month is reported in `missing_months`, never filled with fabricated rates or zero values.

The January 2027 TAURON GZE price is not provided in the attached source. The 2026 file ends 2026-12-31 and the new file starts 2027-02-01; January 2027 therefore cannot be calculated using either rate. Similarly, distribution prices for 2027 have not been provided. The module does not substitute future rates for past periods.

The invoice is still a provisional preview based on available locally sampled measurements, cached TGE/PSE data, and configured fees. Missing history is not reconstructed. Comparison invoice calculation remains unimplemented. Selection of a tariff is not a record of changes in a user's historical contract; contract history needs its own effective-date mapping if a user changed tariff IDs.
