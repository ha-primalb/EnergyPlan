# Dashboard EnergyPlan (v6)

Plik: `energyplan_lovelace_strategia_v6.yaml` — jedyny przykładowy dashboard
(widok „dziś i jutro").

## Instalacja

1. W HACS zainstaluj **ApexCharts Card** (`apexcharts-card`) i odśwież przeglądarkę.
2. Home Assistant > Ustawienia > Pulpity > Dodaj pulpit. Włącz edytor YAML (Raw configuration editor) i wklej zawartość pliku. W razie użycia edytora **pojedynczego widoku** wklej tylko obiekt spod `views[0]`, a nie cały dokument.
3. W Narzędzia deweloperskie > Stany sprawdź rzeczywiste identyfikatory EnergyPlan (`sensor.energyplan_*`) oraz encje liczników i baterii podpinanych w konfiguracji integracji.

## Zakres

- Dziś: bieżące ceny (sprzedaż/dystrybucja/razem), fixing TGE i RCE PSE,
  prognoza PV oraz zmierzone zużycie domu z bilansu liczników
  (`sensor.energyplan_forecast_home_consumption`, atrybut `measured_points`).
- Jutro: cena vs nadwyżka PV po zużyciu domu, planowane akcje baterii i
  werdykt ekonomiczny (`economic.verdict`: charge / export_surplus / hold).
- Rozliczenia: status i podsumowanie bieżącego okresu rozliczeniowego.

Werdykt jest **doradczy** (`automation_allowed: False`) i nie steruje
urządzeniami.

### Uwaga o prognozie

Linia prognozy zużycia to profil godzinowy z tego samego dnia tygodnia
tydzień wcześniej (okno 48 h, z bilansu liczników lub — jako fallback —
jednej encji `strategy_home_energy_entity`). Do wizualizacji prognozy PV
w przyszłości potrzebna będzie encja z tablicą prognoz czasowych i
oddzielna seria ApexCharts. Nie używaj wykresów do rozliczeń finansowych.

### Uwaga o czasie

Widok „jutro" używa `span.start: 'day'` + `offset: '1d'` (ApexCharts nie
zna wartości `tomorrow`). W dniach zmiany czasu letniego/zimowego okno
może wymagać korekty.
