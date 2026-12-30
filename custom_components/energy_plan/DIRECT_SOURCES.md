> Kanoniczny opis: [`../docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md).
> Ten dokument: źródła danych (TGE, PSE RCE) — notatka pogłębiająca.

EnergyPlan retrieves TGE RDN Fixing I directly from the public TGE page and PSE RCE via the existing PSE client. No external Home Assistant TGE integration or entity is required. TGE HTML is not a guaranteed API: HTTP resets or markup changes can still prevent downloads. Cached verified prices remain available; missing prices are never replaced with RCE.
