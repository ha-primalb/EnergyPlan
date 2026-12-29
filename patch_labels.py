import json,re
from pathlib import Path
root=Path('/mnt/data/ep/custom_components/energy_plan')
source=(root/'config_flow.py').read_text()
keys=set(re.findall(r'"([a-z][a-z0-9_]+)"',source))
keys={k for k in keys if any(t in k for t in ('tariff','provider','entity','model','valid','verified','dynamic','vat','battery','export','import','fee','sales','distribution','comparison','metering','deposit','uplift','settlement')) and not k.startswith(('grid_','invalid_'))}
labels={
'dynamic_contract_valid_from':('Data rozpoczęcia umowy dynamicznej','Wpisz rzeczywistą datę rozpoczęcia obowiązywania umowy sprzedaży w formacie RRRR-MM-DD, np. 2026-01-01. Nie wpisuj daty dzisiejszej, jeśli umowa jest starsza.'),
'dynamic_contract_verified':('Potwierdzenie warunków umowy','Zaznacz tylko po sprawdzeniu daty, narzutu, limitu i opłat w swojej umowie TAURON.'),
'dynamic_markup_net_per_kwh':('Narzut sprzedawcy netto [PLN/kWh]','Dodatkowa opłata do TGE Fixing I za każdą pobraną kWh. Wpisz stawkę z umowy, bez VAT.'),
'dynamic_max_weighted_cap_net_per_kwh':('Limit średniej ceny MAX netto [PLN/kWh]','Umowny limit średniej ważonej ceny energii, jeżeli rzeczywiście obowiązuje. Nie jest to limit ceny każdej godziny.'),
'dynamic_sales_monthly_net':('Stała opłata oferty dynamicznej netto [PLN/mies.]','Miesięczna opłata sprzedażowa z umowy, bez VAT.'),
'battery_degradation_pln_kwh':('Amortyzacja baterii [PLN/kWh]','Szacowany koszt degradacji magazynu na 1 kWh energii oddanej z baterii. Wartość do samodzielnego ustalenia.'),
'battery_roundtrip_efficiency':('Sprawność pełnego cyklu baterii','Liczba od 0 do 1, np. 0.90 oznacza 90% energii odzyskanej po ładowaniu i rozładowaniu.'),
'export_uplift_net_per_kwh':('Dodatek do eksportu [PLN/kWh]','Wyłącznie potwierdzony umową dodatek do wartości eksportu. Jeśli brak, pozostaw 0. Nie jest to VAT.'),
'additional_variable_fees_net_per_kwh':('Pozostałe opłaty zmienne netto [PLN/kWh]','Suma potwierdzonych opłat naliczanych za kWh, których nie zawiera już wybrana taryfa. Unikaj podwójnego naliczenia.'),
'sales_tariff':('Taryfa sprzedaży','Wybierz produkt sprzedawcy odpowiadający Twojej rzeczywistej umowie.'),
'distribution_tariff':('Taryfa dystrybucji','Wybierz taryfę operatora sieci, np. G12w. Jest niezależna od oferty sprzedaży.'),
'sales_provider':('Sprzedawca energii','Firma, z którą masz umowę sprzedaży energii.'),
'distribution_provider':('Operator dystrybucyjny','Operator sieci dystrybucyjnej, np. TAURON Dystrybucja.'),
'vat_percent':('VAT [%]','Stawka VAT do obliczeń brutto, np. 23.'),
'import_entity':('Licznik importu [kWh]','Encja narastającej energii pobranej z sieci, w kWh. Nie podawaj chwilowej mocy w W.'),
'export_entity':('Licznik eksportu [kWh]','Encja narastającej energii oddanej do sieci, w kWh.'),
'settlement_model':('Model rozliczenia prosumenta','Wybierz brak PV, net-metering lub net-billing godzinowy/15-minutowy zgodnie z umową.'),
'net_metering_ratio':('Współczynnik opustu','Np. 0.8 dla 80% odbioru energii w modelu net-metering. Nie dotyczy net-billingu.'),
'sales_fixed_monthly_net':('Stałe opłaty sprzedaży netto [PLN/mies.]','Stała miesięczna opłata sprzedaży energii, bez VAT.'),
'distribution_fixed_monthly_net':('Stałe opłaty dystrybucji netto [PLN/mies.]','Miesięczne składniki stałe dystrybucji, bez VAT. Nie dodawaj tu opłat za kWh.'),
}
for lang in ('strings.json','translations/en.json'):
 p=root/lang; d=json.loads(p.read_text())
 steps=d.setdefault('options',{}).setdefault('step',{})
 for step_name in ('init','sources'):
  step=steps.setdefault(step_name, {'title':'Ustawienia EnergyPlan'})
  step.setdefault('description','Wybierz źródła, taryfy i parametry umowy. Opisy pod polami podają format i jednostkę.')
  data=step.setdefault('data',{}); descriptions=step.setdefault('data_description',{})
  for key in sorted(keys):
   label,description=labels.get(key,(key.replace('_',' ').capitalize(), 'Ustaw wartość zgodną z umową lub danymi Home Assistant; nie wpisuj wartości przykładowych jako rzeczywistych.'))
   data[key]=label; descriptions[key]=description
 p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
(root/'translations/pl.json').write_text((root/'strings.json').read_text())
