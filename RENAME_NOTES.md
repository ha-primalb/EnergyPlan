# EnergyPlan: zmiana nazwy integracji

Wszystkie nazwy `EnergyManager`, `energy_manager` i `energy-manager` zostały zmienione na `EnergyPlan`, `energy_plan` i `energy-plan` w plikach tekstowych, ścieżkach i dashboardzie.

**To zmiana domeny integracji Home Assistant, nie tylko etykiety.** Home Assistant traktuje `energy_plan` jako nową integrację. Nie usuwaj starej konfiguracji `energy_manager` ani jej danych `.storage` przed wykonaniem kopii zapasowej. Stare identyfikatory encji i automatyzacje nie zostaną automatycznie przeniesione. Nową integrację dodaj osobno w HA, skonfiguruj sensory ponownie, sprawdź encje i dopiero wtedy usuń poprzednią.

Dane historii w `.storage/energy_manager_*` nie są automatycznie migrowane do `.storage/energy_plan_*`. Migracja wymaga osobnego, przetestowanego narzędzia. Wersja `0.5.0-alpha.2` ma tę samą logikę co `0.5.0-alpha.1`, zmieniono nazwy i domenę.
