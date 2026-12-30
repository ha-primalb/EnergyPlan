# Przykładowy dashboard EnergyPlan

Plik: `energy_plan_example.yaml`.

## Instalacja

1. W HACS zainstaluj **ApexCharts Card** (`apexcharts-card`) i odśwież przeglądarkę.
2. Home Assistant > Ustawienia > Pulpity > Dodaj pulpit. Włącz edytor YAML (Raw configuration editor) i wklej zawartość pliku. W razie użycia edytora **pojedynczego widoku** wklej tylko obiekt spod `views[0]`, a nie cały dokument.
3. W Narzędzia deweloperskie > Stany sprawdź rzeczywiste nazwy encji. W pliku podmień `sensor.battery_soc`, `sensor.pv_power`, `sensor.heat_pump_power`, `sensor.cwu_power` oraz identyfikatory EnergyPlan, jeśli HA nadał inne nazwy.
4. Jeśli nie masz jeszcze modułu strategii, karty planu i KPI będą pokazywały brak danych. To **zamierzone**, nie są generowane sztuczne rekomendacje.

## Zakres

- Wykres: historyczne stany ceny TGE z Recorder (wczoraj/dziś) i opublikowane ceny jutra z atrybutu sensora. Wymaga dostępnych danych i ApexCharts Card. TGE to surowa cena giełdowa, nie koszt całkowity energii.
- Plan: miejsca na przyszłe sensory ładowania magazynu, pompy ciepła, CWU i prognozy PV na 72 h.
- Wykonanie: historia rzeczywistych sensorów i miejsca na KPI plan vs wykonanie.
- Brak automatycznego sterowania i brak silnika strategii w v0.5.

### Uwaga o prognozie

Standardowa karta `history-graph` pokazuje historię encji, nie przyszły rozkład godzinowy PV. Do wizualizacji prognozy 72 h w przyszłej wersji potrzebna będzie encja z tablicą prognoz czasowych i oddzielna seria ApexCharts. Nie traktuj historycznego wykresu jako prognozy.

### Uwaga o czasie

Prosta seria jutra konwertuje godziny lokalne z TGE. W dniach zmiany czasu letniego/zimowego może wymagać korekty. Nie używaj tego wykresu do rozliczeń finansowych.
