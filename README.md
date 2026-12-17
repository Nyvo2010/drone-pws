# Sauron — Drone PWS - Thermal Forest Fire Detection

**Formal title:** Bosbrand detectie drone (PWS).  
**Informal name:** Sauron.

Geïntegreerd systeem voor RGB/thermische dronebeelden, nauwkeurige
GPS-telemetrie en lokale bosbranddetectie op een laptop.

## Setup

Geen installatie nodig: alleen Python 3 (stdlib, werkt offline).

```bash
python3 tests/test_sauron.py   # alle tests moeten slagen
```

## Netwerk Architectures

### WiFi-only (één verbinding, alles via ESP32-gateway)

De laptop verbindt zich met het WiFi-access point van de ESP32-S3-CAM
(SSID `BosbrandDrone`, wachtwoord `12345678`, IP `192.168.4.1`).
De ESP32 fungeert als gateway: het leest de RGB-camera (OV5640 op het geteste bord),
de thermische sensor (MLX90640) én de GEP-M10-DQ GPS rechtstreeks uit en
serveert alles over WiFi aan de laptop.

Datastromen:
- **RGB**: MJPEG-stream `http://192.168.4.1:81/stream` (direct in browser `<img>`)
- **Thermal**: laptop pollt `http://192.168.4.1/api/data` op 4 Hz.
- **GPS**: laptop pollt `http://192.168.4.1/api/gps` op 1 Hz. UBX NAV-PVT
  levert naast positie/snelheid ook `h_acc_m`, `v_acc_m`, `speed_acc_mps`,
  `heading_acc_deg` en `pdop`.
  POST naar `http://<laptop>:8000/api/ingest` blijft beschikbaar voor tests
  en compatibiliteit met oudere firmware.

  Alleen `frame` is strikt verplicht. Kleine contractverschillen worden
  geaccepteerd (`temps` i.p.v. `frame`, `heading` i.p.v. `heading_deg`,
  `alt` i.p.v. `alt_msl`, of een genest 24x32-frame), en
  `gps_alt_launch` hoeft maar één keer per vlucht mee: de laptop onthoudt
  hem. Ontbreekt hij, dan gebruikt de laptop bij voorkeur de GPS-hoogte bij
  vluchtstart. Een pakket dat écht niet klopt verschijnt als
  `ingest afgewezen: ...` in het logboek, zodat je in het veld ziet wat
  er misgaat in plaats van alleen "niet verbonden".
- Geen separates telemetry-radiolink nodig: alles over één WiFi-verbinding.

### Dashboard (localhost, live view)

```bash
python3 dashboard.py --demo    # zonder hardware: gesimuleerde live-feed
python3 dashboard.py           # echt: pollt /api/data en /api/gps op de ESP32
python3 dashboard.py --ingest-mode post  # alternatief: POSTs ontvangen
```

Open daarna: http://localhost:8000 — live RGB + thermal-canvas + GPS +
branden + logboek. `POST /api/ingest` blijft alleen als test-/compatibiliteits-
endpoint bestaan; het normale veldpad is éénrichtings-polling vanaf de laptop.

De laptop adverteert zichzelf ook via UDP: de ESP32 broadcast `SAURON?` naar
poort 8001 en krijgt het ingest-adres terug (startup-regel
`ESP32-ontdekking op udp/8001 -> ...`). Zo hoeft het laptop-IP niet in de
firmware te staan als het netwerk verandert.

Bij het openen toont het dashboard alleen het startscherm: de titel, een
knop **start vlucht**, een veld **vluchtnaam** en hoeveel van de vier
systemen groen zijn (verbinding, GPS-fix, warmtecamera, RGB-camera). De
ESP32-data stroomt al binnen, maar er wordt nog niets gelogd.

Zodra je een vlucht start, verschijnt het volledige dashboard. De header
toont de vluchtnaam en de **duur**; met **stop vlucht** sluit je de vlucht
af. Het vluchtbestand wordt gewoon in `logs/` bewaard en bevat de
vluchtnaam in `flight_start` (en `flight_end`); daarna komt het startscherm
terug en zijn alle live-data gereset.

Rechtsonder volgt de **dronepositie** de GPS-ontvanger op een offline
topografische kaart van Arnhem en Elst. Met **regio** zie je beide plaatsen.
Met **volg drone** ga je terug naar de actuele positie op straatniveau.
De stip staat op de ontvangen coördinaten. De cirkel en de waarde in meters
tonen de geschatte horizontale GPS-onzekerheid. Bij ontbrekende nauwkeurigheid
of meer dan 10 m onzekerheid kleurt de stip oranje. Bij verlies van de fix
of een positie ouder dan 3 seconden verdwijnt hij. Buiten het kaartgebied
blijven de verse coördinaten leesbaar.

De kaart werkt zonder internet op het WiFi-netwerk van de drone. De lokale
uitsnede van de BRT Achtergrondkaart is omgezet naar WebP.
[Kadaster via PDOK](https://www.pdok.nl/introductie/-/article/basisregistratie-topografie-achtergrondkaarten-brt-a-) ·
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

Voor een testvlucht kun je bij het starten optioneel de bekende brandlocatie
invullen als decimale breedtegraad en lengtegraad, bijvoorbeeld
`51.909771, 5.827337`. Het vluchtbestand markeert de testvlucht en bewaart
de referentie in `flight_start` en `flight_end`. Bij nieuwe metingen bevat
`detections` de gedetecteerde bronnen; `location_error_m` geeft de afstand
in meters tot de referentie, alleen als de berekende locatie beschikbaar is.
Herhaalde frames krijgen geen nieuwe meting. De referentie beïnvloedt de
detectie en tracking niet; zonder referentie blijft het logformaat ongewijzigd.

Bij de start wordt de laatste verse GPS-hoogte met 3D-fix vastgelegd als
lanceerhoogte. De hoogte is de actuele GPS-hoogte minus die startwaarde.
Zonder geldige fix bij de start wordt de eerste latere 3D-fix gebruikt:
start daarom op de grond en wacht op GPS. Met `--launch-alt` kun je een vaste
referentie opgeven. GPS-ruis kan enkele meters fout geven; deze hoogte is
ten opzichte van het lanceerpunt, niet noodzakelijk het terrein onder de drone.

### Branden over meerdere frames

Dezelfde brand houdt hetzelfde ID (`B1`, `B2`, ...; per vlucht weer vanaf
`B1`) zolang hij binnen `track_match_radius_m` (standaard 8 m) terugkomt. Elke brand heeft
`first_seen`, `last_seen` (laatst gemeten tijdstip), `observations` en
`status` (`active`/`lost`). Valt een brand buiten beeld, dan blijft hij
`track_archive_after_s` (120 s) beschikbaar; komt hij binnen die tijd terug,
dan is het weer dezelfde `B1` in plaats van een duplicaat. De UI toont
"uit beeld" met het laatste tijdstip; de marker op het thermische beeld
verdwijnt zolang hij niet actief is. Stopt de datastroom helemaal, dan
markeert de watchdog de branden na de grace-periode als uit beeld en
archiveert ze na 120 s; de header zegt dan "niet verbonden".

Een brand geldt pas als **bevestigd** na twee metingen op dezelfde plek;
daarvoor staat hij als *verdacht* (amber, gestreept) in de UI en telt hij
niet als brandmelding. De hoofdregel is de **sprong boven de omgeving**: brand vanaf +40 °C,
verdacht vanaf +27 °C. Vlucht 12 dec 13:39: het vuur las 51-87 °C dichtbij en 40-41 °C
op 4 m; +40 °C vangt beide. Onder 5 m is afgesproken dat er geen mensen in beeld zijn.
Een vaste temperatuur als brandgrens werkt niet: een
echte brand las op 1 m 49-116 °C (velddata 11 nov), en op hoogte vult een
vlam soms minder dan één pixel, waardoor de gemeten waarde verder zakt — de
sprong blijft. Passieve oppervlakken (steen, dakpan, asfalt, 55-70 °C in de
zon) halen 40-50 °C boven de lucht en vallen af. Dichtbij, met de vlam vol
in beeld, geldt als tweede weg ≥ 90 °C én +45 °C. Een blob telt vanaf
3 pixels, of vanaf één pixel als hij ≥ 60 °C boven de omgeving uitkomt (of
≥ 200 °C leest): een vlam die kleiner is dan één pixel op 30 m telt dus wél
mee.

Daarnaast telt de **lokale sprong**: elke vlek wordt ook vergeleken met een
ring cellen direct eromheen, niet alleen met de mediaan van het hele beeld.
Een vlam die op hoogte maar één cel vult zakt in absolute temperatuur maar
blijft heter dan de grond naast hem; +16 °C lokaal (en ≥ 40 °C absoluut, en
vanaf 3 cellen een hete kern van ≥ 6 °C boven het vlek­gemiddelde) is een
brand. Zo werd een echt vuur dat 25 s op 45-66 °C stond (11 nov 14:50) niet
langer gemist. Een groot zonverwarmd dak heeft een ring die net zo warm isals het dak zelf, een steen is vlak van temperatuur: die vallen af. Vanaf
twee cellen met een hete kern geldt al +8 °C boven de ring (en +6 °C boven
de omgeving van het hele beeld) als brand: in de labvlucht van 12 nov zakte
één bron van 312 °C naar 43-66 °C bij grond van 22 °C en stond die 20 s lang
ongemeld in beeld. Twee cellen met een koude ring halen nu ook de
hotspotlijst; één pixel blijft streng (≥ 60 °C sprong of ≥ 200 °C).

Maar een harde grens blijft een grens: in de labvlucht van 12 nov 12:36 stond
één bron **80 van de 122 s** in beeld zonder één hotspot, omdat de heetste cel
onder +12 °C bleef. Daarom is er een tweede, gevoelige baan die *relatief*
kijkt: een cel telt mee als hij 4 °C boven de mediaan zit én zes keer de ruis
(MAD) van dít frame — en pas als dezelfde cel dat een paar frames achter
elkaar doet (`persistence.HeatMemory`, ca. 1,5 s). Die aanhoudendheid ís het
ruisfilter: ruis en reflecties verspringen, een brand blijft op zijn cellen
staan. De lokale sprong (≥ 6 °C boven de ring) houdt een vlak warm oppervlak
buiten, en op hoogte bepaalt `geo.flame_cell_cap` hoeveel cellen een puntbron
mag beslaan. Zo blijft een wegzwakkende bron gemeld zonder dat elke radiator
een alarm wordt.
Hete cellen met kleine koude gaten ertussen (rook, één cel net onder de drempel)
worden samengevoegd, zodat één vlam één hotspot is en niet drie losse
1-pixel-tracks. Een
frame met een mediaan buiten -15..70 °C of meer dan 15 % verzadigde pixels
is geen meting: dat geeft een sensorwaarschuwing en geen branden. Twee
exact identieke frames gelden als één meting (bevroren sensorread).

### Wanneer er géén coördinaten komen

De brand wordt altijd gemeld, de locatie alleen als die echt te berekenen
is. Zonder coördinaten (met uitleg in de waarschuwing en het logboek):

- GPS-fix is niet UBX-type 3/4 — 2D en time-only hebben geen bruikbare positie;
- horizontale GPS-onzekerheid (`h_acc_m`) ontbreekt of is groter dan 10 m;
- heading-onzekerheid ontbreekt of is groter dan 30 graden;
- GPS-koers ontbreekt tijdens hover (daarvoor is echte FC-yaw nodig);
- ongeldige dronepositie (0,0 of buiten -90..90 / -180..180);
- hoogte ontbreekt (geen `alt_msl` of `gps_alt_launch`);
- heading of 3D-fix ontbreekt;
- AGL <= 0 (drone niet boven het lanceerpunt);
- positie te oud: valt `/api/gps` weg (zwakke link), dan komt er na 3 s
  geen locatie meer bij; de leeftijd staat bij `gps` in de telemetrie.

Dode pixels van de MLX90640 en I2C-uitschieters (buiten -20..350 °C)
worden vóór detectie én vóór het canvas door de mediaan van het frame
vervangen. Anders wordt één kapot pixel een "brand" met coördinaten en
schaalt de kleurenkaart op 1200 °C, waardoor de rest van het veld ijs lijkt.
Uitzondering: een aaneengesloten gebied van minstens 6 cellen boven 350 °C
is geen leesfout maar een bron heter dan de sensor aankan (een vlam dichtbij
las 640 °C); dat gebied wordt op 350 °C geklemd en telt gewoon als heet.

Het warmtebeeld gebruikt een vaste kleurenschaal op absolute temperatuur
(onderkant mee met de omgeving, brandgrens bij 90 °C als harde overgang),
met een legenda onder het beeld. Tussen de omgeving en de brandgrens lopen
zes kleurstappen (blauw → cyaan → groen → geelgroen → amber), zodat zowel een
zwakke bron van +7..12 °C als een vlam van 45-60 °C op afstand zichtbaar boven
het veld staat in plaats van weg te vallen in één lange bleke overgang. Geen percentiel-autogain meer: daarmee
klipte elke hete pixel op rood en leken 80 °C en 130 °C hetzelfde.

Bij een hotspot toont het dashboard naast de GPS-locatie de grondafstand,
de verticale dronehoogte en de rechte 3D-afstand van drone naar hotspot.
De extra "vlam (schatting)" is bewust alleen een grove bandbreedte: de
MLX90640 is bedoeld voor objecttemperaturen tot ongeveer 300 °C en een
kleine vlam kan één pixel met achtergrond mengen. Een waarde zoals 30 °C
op 10 m wordt daarom niet als vuurtemperatuur gepresenteerd, maar als een
indicatieve band van ongeveer 1000-1400 °C. Dit is geen radiometrische
meting; emissiviteit, rook, hoek, transmissie en pixelmenging kunnen de
schatting sterk beïnvloeden.

Met **reset hoogte** in het telemetriepaneel wordt de laatst bekende GPS-
hoogte als grondreferentie opgeslagen. De AGL springt dan naar 0,0 m zodat
de volgende start vanaf het huidige maaiveld wordt berekend. Zonder geldige
GPS-hoogte wordt de reset geweigerd.

### Vluchtbestanden

Elke vlucht wordt lokaal gelogd als `logs/flight-YYYYMMDD-HHMMSS.jsonl`
(append-only, direct geflusht). Het bestand bevat `flight_start`, alle
`log`-regels, per frame een `ingest` met drone/thermal/branden, en
`fire_new` / `fire_lost` / `fire_reacquired` / `fire_archived` met de
volledige brandinfo. Zo is later per brand terug te vinden wat er gemeten
is. `--log-dir` kiest een andere map.

Daarnaast schrijft het dashboard `logs/dashboard-YYYYMMDD.log`: de start,
verbinding, camera-instellingen, linkstatistieken, fouten en elke regel
die ook in het logboek van de UI staat. Zo is achteraf zonder browser te
zien wat er gebeurde.

Standaard wordt ook elk ruw frame (768 waarden) in
het vluchtbestand bewaard. Daarmee hertune je achteraf de drempels op
echte velddata in plaats van opnieuw te moeten vliegen:

```bash
python3 dashboard.py --capture
python3 -m sauron.replay logs/flight-20261020-101500.jsonl
```

`--no-capture` laat frames weg. `replay` bekijkt maximaal de eerste 200 frames
en simuleert niet de volledige live-tracking of hoogte-afhankelijke detectie.
Het print een tabel van drempel (dT) × min-area tegen het aantal
frames met een brand, plus het aantal pixels buiten het geldige
temperatuurbereik (je dode-pixel-diagnose).

Met `python3 -m sauron.replay --live <vlucht.jsonl>` worden alle opgenomen
frames verwerkt met de gelogde AGL en tijd, aanhoudendheidsgeheugen en
tracking. Duplicaten tellen niet mee. De samenvatting telt detectieframes,
nieuwe/bevestigde tracks en bruikbare frames met een bron van minstens 90 °C.
Dit is een detectiereplay; GPS-grondreferentie en hardware worden niet opnieuw
gesimuleerd. De aantallen bewijzen zonder gelabelde beelden geen echte brand.

Alle classificatieroutes gebruiken hoogte-afhankelijke grenzen, inclusief
aanhoudende zwakke bronnen en nagloeien. Op 5 m en lager gelden de strenge
waarden; op 30 m (bovenkant vliegbereik) de losse waarden; daartussen volgt
`Config.for_agl` een genormaliseerde **1/h²-curve** (inverse-kwadratenwet:
straling verdunt met 1/r², een pixel beslaat op de grond h² m² zodat een
vlam kleiner dan een cel met 1/h² verdund raakt, en radiance mengt volgens
Stefan-Boltzmann L ∝ T⁴ — dus de schijnbare ΔT van zo'n vlam valt ook als
1/h², niet lineair). De strenge eindpunten op 5 m zijn ongewijzigd; de
losse eindpunten op 30 m zijn bewust bescheiden verlaagd (liever laag dan
een brand missen). Elke ΔT-drempel — ook verdacht, hete-kern-contrast,
de sprong-eis van de absolute route en de rand-eis — volgt dezelfde
1/h²-vorm; alleen de absolute bewakers (90 °C / 200 °C) en de
dimensieloze statistieken (6σ, ring-z) blijven vast, want die zijn al
relatief aan de ruis van dit frame. De oude curve (strikt ≤5 m, lineair
5–7 m, loosened vanaf 7 m) is vervangen.
De losse waarden volgen de meetreeks uit de veldvluchten van 12 dec
(grond 7 °C, heetste cel van het vuur): 2-4 m 30-79 °C, 4-6 m 30-41 °C,
6-8 m 19-32 °C, 8-10 m 16-24 °C, 10-12 m 12-20 °C en boven 12 m 11 °C,
gelijk aan de ruis. Daarom als eindpunten op 30 m, bewust laag:
hoofdregel +8 °C boven de omgeving, lokale route +5 °C lokaal én
minstens 12 °C absoluut, contrast-route +3 °C naast contrast en hete kern,
aanhoudende route minstens 12 °C én +4 °C globaal/lokaal, nagloeien +2 °C
met contrast tegenover de ringruis. Replay van de vluchten van 12 dec met
deze curve: bevestigde tracks blijven (1 resp. 2), maar het
aantal zwakke-detectieframes op afstand daalt t.o.v. de oude curve
(70→41 en 62→11 fire-frames) — veldherijking nodig
(`python3 make_threshold_graph.py` maakt de grafiek).

Twee extra regels komen uit dezelfde logs. De **buitenste rij en kolom van de
sensor warmen zelf op**: 30% van de frames had zijn heetste cel op de rand, tot
25,3 °C bij 7 °C grond, terwijl de echte brand op 9 m maar 23,9 °C was. Een
vlek met zijn heetste cel op de rand telt daarom pas als brand boven een
hoogte-geschaalde rand-eis (+25 °C laag, +18 °C op 30 m) boven de omgeving;
een vlam die de rand raakt is dichtbij en heet (50-87 °C).
En de **keep-alive-probe staat vast op de plek van de eerste meting** van een
track (`tracking.Track.anchor`), niet op de laatste detectie: die schuift per
meting een paar cellen op en liet de probe door het hele beeld wandelen
(13:39: 62 frames "brand" op cellen die niet de brand waren).

Zonder bruikbare hoogte gelden de strenge grenzen. Ook onder 5 m blijft
branddetectie actief; de melding zegt alleen dat dit buiten het gekalibreerde
bereik valt. Deze grenzen onderscheiden niet met zekerheid een mens van vuur;
op hoogte blijft veldkalibratie met bekende warmtebronnen nodig.

- `GET /api/flights` — lijst met beschikbare vluchtbestanden
- `GET /api/flights/<naam>` — download één bestand

Batterij en modus zijn placeholders ("—") tot de teamgenoot ze aanlevert.
Autonomie staat uit (stub in `sauron/autonomy.py`); de naad
(State -> suggest_action) ligt klaar voor later.

## Usage (zonder dashboard)

```bash
python3 main_demo.py            # demo met gesimuleerde brand + leeg veld
```

Eigen frame verwerken (768 floats, rij-majeur) + GPS:

```python
from sauron.pipeline import detect_event

resultaat = detect_event(
    frame_768, drone_lat=52.09, drone_lon=4.31, heading_deg=90.0,
    gps_alt_now=25.0, gps_alt_launch=10.0, gps_fix=3,
    horizontal_accuracy_m=1.5, heading_accuracy_deg=2.0,
)
print(resultaat["fires"][0]["hotspot_lat"], resultaat["fires"][0]["hotspot_lon"])
```

Zie `sauron/config.py` voor alle drempels en `sauron/gps_nmea.py` voor
NMEA-poortdetectie.
