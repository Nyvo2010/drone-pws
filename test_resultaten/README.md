# Testresultaten – branddetectie en GPS-nauwkeurigheid per hoogte

Deze map bevat grafieken (PNG) en tabellen (CSV) van de drie proefvluchten van 12 december 2026 (Proef 1 t/m Proef 3) en van alle drie de proeven samen.

## Bestanden

| Bestand | Inhoud |
| --- | --- |
| `test_resultaten_proef_1.png` / `.csv` | Proef 1 |
| `test_resultaten_proef_2.png` / `.csv` | Proef 2 |
| `test_resultaten_proef_3.png` / `.csv` | Proef 3 |
| `test_resultaten_gemiddelde.png` / `.csv` | Alle proeven samengevoegd per hoogte |
| `samenvatting.csv` | Totalen per proef en van alle proeven samen |
| `maak_test_resultaten.py` | Script dat alle PNG's en CSV's opnieuw genereert |

Opnieuw genereren (vanuit de hoofdmap van de repo):

```bash
python3 test_resultaten/maak_test_resultaten.py
```

## Hoe de grafieken gelezen worden

Elke grafiek heeft twee assen:

- **Grijze balken (linker as):** aantal frames waarin de brand theoretisch binnen het blikveld van de warmtecamera valt.
- **Blauwe balken (linker as):** aantal van die frames waarin de brand daadwerkelijk is gedetecteerd. Boven de balk staat het aantal en het detectiepercentage.
- **Rode lijn (rechter as):** gemiddelde GPS-fout in meters per hoogte, dus de afstand tussen de berekende brandlocatie en de werkelijke referentiebrand.
- **Rode stippellijn:** de grens van 5 meter nauwkeurigheid.

De hoogte is de AGL-hoogte (hoogte boven de grond) in meter, ingedeeld in bins van 1 meter rond de dichtstbijzijnde hele meter (bijv. 2,5–3,5 m bij hoogte 3).

## Gebruikte methode

- **Frames:** alle niet-duplicaat frames met een geldige dronepositie en AGL > 0 m.
- **Brand theoretisch in beeld:** de horizontale afstand van de drone tot de referentiebrand is kleiner dan of gelijk aan `AGL × tan(55°)` (= `AGL × 1,43`). Dit komt overeen met de 110° horizontale FOV van de MLX90640-warmtecamera die recht naar beneden kijkt.
- **Gedetecteerde frame:** `thermal.n_fires > 0`.
- **GPS-fout:** haversine-afstand tussen de eerste hotspot met coördinaten in het frame en `flight_start.flight.reference_fire`. Per hoogtebin is daarvan het gemiddelde en maximum genomen.
- **Kolommen in de CSV's:** `hoogte_m`, `totaal_frames_brand_in_beeld`, `gedetecteerde_frames`, `detectiepercentage`, `gemiddelde_gps_fout_m`, `max_gps_fout_m`, `aantal_binnen_5m` en `percentage_binnen_5m`.
- **Gemiddelde:** alle drie de proeven zijn per hoogtebin samengevoegd; het is dus een gewogen gemiddelde over alle frames.

Let op: `n_fires` bevat ook kort nog actieve sporen nadat de brand niet meer in het huidige frame is gezien. Daarom kan het aantal gedetecteerde frames boven de 11 m hoger zijn dan het aantal frames met een actuele detectie en GPS-coördinaten.

## Samenvatting

| Proef | Frames brand in beeld | Gedetecteerd | Detectie % | Met GPS | Gem. GPS-fout | Max. GPS-fout | ≤ 5 m |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Proef 1 | 418 | 118 | 28,2% | 38 | 1,35 m | 3,09 m | 38 (100%) |
| Proef 2 | 238 | 147 | 61,8% | 50 | 1,78 m | 4,50 m | 50 (100%) |
| Proef 3 | 671 | 73 | 10,9% | 18 | 2,08 m | 2,59 m | 18 (100%) |
| **Alle proeven samen** | **1327** | **338** | **25,5%** | **106** | **1,68 m** | **4,50 m** | **106 (100%)** |

## Antwoord op de onderzoeksvraag

De vraag was: *vanaf welke hoogte kan een zelfgebouwde drone met warmtecamera de GPS-coördinaten van een gesimuleerde brand berekenen met een nauwkeurigheid van 5 meter?*

- In de proeven zijn branddetecties met GPS-coördinaten binnen de camera-cone gemeten van **1 m tot en met 11 m AGL**.
- Alle 106 gemeten GPS-locaties in dat bereik hadden een fout van **maximaal 4,50 m** (gemiddeld 1,68 m); dus **100% viel binnen de 5 meter**.
- Vanaf **12 m AGL en hoger** waren er alleen nog korte nalevingen van actieve sporen (`n_fires > 0`) zonder detectie in het huidige frame en zonder GPS-coördinaten. Of de drone daar ook daadwerkelijk kan detecteren en lokaliseren is met deze proeven niet vast te stellen.
- Praktische conclusie: in deze testopstelling lukte detectie én lokalisatie binnen 5 meter vanaf **1 m AGL tot 11 m AGL**, mits de brand binnen de camera-cone valt (horizontale afstand ≤ 1,43 × hoogte). Voor hogere vluchten zijn geen geldige GPS-metingen beschikbaar.
