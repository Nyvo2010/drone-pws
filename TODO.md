# TODO

- [x] Componentfoto's onderzocht en explosietekening herzien met ESP32 in het
      frame, 18650 onderop, Waveshare MLX90640-D55 en GoPro HERO12.

## Lopend: bosbranddetectie laptopkant (onze scope)

- [x] Lage hoogte (<= 5 m): absolute grens van de lokale routes 47 -> 40 C,
      zodat het 4 m-vuur (40-41 C) een brandmelding wordt. De globale grens
      blijft 46 C (een steen van 44 C sprong mag geen brand worden). In de
      logs van 12 dec is geen mens los van het vuur boven 30 C te zien.
- [x] Hoogtedrempels ook voor aanhoudende bronnen, contrast en nagloeien;
      onder 5 m blijft detectie actief. Volledige detectiereplay via
      `python -m sauron.replay --live <vlucht.jsonl>` en regressietests.

- [x] Laag 1: heat point identificatie (MLX90640 32x24, threshold + blobs)
- [x] Laag 2: classificatie mogelijke bosbrand (delta-T, absolute temp, score)
- [x] Locatie: AGL = GPS(nu) - GPS(lancering) + pixel -> lat/lon (camera recht omlaag)
- [x] NMEA-parsing (GGA/RMC) + poortdetectie-hulp
- [x] Demo + 63 tests (alleen stdlib, offline)
- [x] Gedeelde staat (`sauron/state.py`) als enige aanspreekpunt
- [x] Autonomie-stub (`sauron/autonomy.py`, uit; naad ligt klaar voor later)
- [x] Localhost-dashboard (`dashboard.py` + `web/index.html`): live RGB + thermal
      + GPS + branden + logs; batterij/modus als placeholders
- [x] Pollingnaad voor ESP32-gateway (`/api/data` + `/api/gps`, alles over WiFi)
- [x] GPS-status en nauwkeurigheid (fix, sats, hAcc/vAcc/sAcc/headAcc/pDOP)
      in State + `/api/state`
- [x] Offline kaart van Arnhem en Elst rechtsonder met live dronepositie,
      GPS-onzekerheid, regioweergave en straatniveau.
- [x] Brand-tracking: stabiele ID's, laatste meting, uit/terug in beeld zonder duplicaten
- [x] Vluchtlogging: JSONL per vlucht, alle logs + brandinfo, /api/flights download
- [x] Header: Sauron, verbonden ja/nee, nieuwe-vlucht-knop die alles reset
- [x] Frontend: offline mono-UI, logs met echte tijdstippen, live/stale-indicator,
      brandkaarten met status, laatste meting en coördinaten kopiëren
- [x] Server luistert op 0.0.0.0 zodat de ESP32 de laptop over WiFi kan bereiken
- [x] UDP-ontdekking (`sauron/discover.py` in `server.run()`): ESP32 broadcast
      "SAURON?" naar udp/8001, laptop antwoordt met het ingest-URL; nieuwe
      zoeker komt in het logboek, poort bezet = duidelijke melding
- [x] AGL <= 0: brand melden zonder coördinaten (geen crash/400) + waarschuwing
- [x] Detectie op hoogte: lokale ringvergelijking (+45 C lokaal, >= 50 C
      absoluut, hete kern vanaf 3 cellen) naast +60 C globaal en 90 C EN +45 C;
      koude gaten tot 2 cellen worden samengevoegd tot één hotspot
- [x] AGL: verse GPS-hoogte bij vluchtstart als vaste referentie; actuele
       GPS-hoogte minus lanceerhoogte (eerste latere 3D-fix als fallback)
- [x] Coördinaten uit het blob-centroid i.p.v. de heetste cel +
      `Config.heading_offset_deg` voor de montage-offset van de camera
- [ ] Veldkalibratie: resterende drempels (`fire_local_delta_c`,
      `fire_core_contrast_c`, `fire_contrast_delta_c`) op een nieuwe vlucht met
      bekende warmtebronnen + FOV-check 110x75 (na de vlucht:
      `python3 dashboard.py --capture` + `python3 -m sauron.replay <bestand>`)
- [x] Hoogtedrempels op de meetreeks van 12 dec: vuur leest 30-79 C op 2-4 m,
      30-41 C op 4-6 m, 19-32 C op 6-8 m, 16-24 C op 8-10 m, 12-20 C op
      10-12 m en 11 C (= ruis) boven 12 m; schaalcurve is nu genormaliseerde
      1/h^2 tussen 5 m (strikt, ongewijzigd) en 30 m (loosened, bewust
      verlaagd); alle Delta-T-drempels schalen mee, absolute bewakers
      (90/200 C) en statistieken (6-sigma/z) niet
- [ ] Veldherijking van de 1/h^2-drempelcurve: replay op 12-dec-vluchten
      houdt de bevestigde tracks (1 resp. 2), maar verliest zwakke frames
      op 8-17 m t.o.v. de oude curve (13:39: 70->41 fire-frames; 13:20:
      62->11), omdat de losse waarden nu pas op 30 m volledig gelden.
      Nieuwe vlucht met bekende bron op meerdere hoogtes om de curve
      echt te kalibreren.
- [x] Sensorrand (buitenste rij/kolom) telt alleen als brand boven +25 C
      boven de omgeving (`edge_min_delta_c`): randruis tot 25,3 C bij 7 C grond
      gaf valse meldingen op 12,6 en 14 m
- [x] Keep-alive-probe vast op de ankerplek van de track (`Track.anchor`):
      de probe wandelde mee met elke meting en gaf 62 frames "brand" op
      cellen die niet de brand waren)
- [ ] GPS-positie/kompas nalopen: gelogde dronepositie lag 127 m van het
      opgegeven vuur terwijl de hotspot ~2 m van de drone berekend werd;
      op 13 m AGL kan dat vuur niet in beeld zijn geweest. Brand op bekende
      plek, 10 m ernaast hoveren en de afstand in het logboek vergelijken.
- [x] Brandgrens herijkt op velddata 11 nov 14:07-14:10 (1 m van een echte
      brand): de SPRONG boven de omgeving (+60 C) is nu de hoofdregel i.p.v.
      een vaste 90 C, want de brand las 49-116 C en op hoogte vult een vlam
      soms maar 1 pixel; 640 C-gebied boven de sensorgrens wordt geklemd
      i.p.v. weggepoetst; kleurenschaal op absolute temperatuur met legenda
- [x] Detectie op afstand herijkt op de labvlucht van 12 nov 12:25: één
      bron zakte van 312 C naar 43-66 C bij grond van 22 C. +20 C lokaal met
      hete kern (vanaf 2 cellen) is nu ook brand, een 2-celblob met koude ring
      haalt de hotspotlijst, en de kleurschaal heeft vier stappen onder 90 C
- [x] Detectie op afstand, tweede ronde: labvlucht 12 nov 12:36 stond 80 van
      de 122 s blind. Gevoelige baan op z-score tegen de frame-ruis +
      aanhoudendheid (`persistence.HeatMemory`), lokale sprong blijft eis,
      hoogte begrenst de blobgrootte (`geo.flame_cell_cap`)
- [x] Nagloeien: een gemeten brand die onder de drempels zakt blijft gemeld
      zolang dezelfde plek boven zijn eigen ring uitkomt (labvlucht 13 nov
      12:29: vuur 40 s in beeld, +2..+8 C). Keep-alive-probe rond de track,
      geen wereldwijde drempelverlaging
- [x] Hoogte-afhankelijke drempels (`Config.for_agl`): op 30 m AGL losser dan
      op 5 m, zodat een vlam op hoogte niet gemist wordt en een warm voorwerp
      dichtbij geen brand wordt
- [x] Ruwe frames standaard in het vluchtbestand (`--no-capture` laat ze weg):
      zonder frames kun je een gemiste melding achteraf niet terugkijken
- [x] Dode pixels / I2C-uitschieters filteren (-20..600 C -> mediaan), ook voor het canvas
- [x] Locatie alleen bij UBX-fix 3/4, geldige positie, bekende hoogte, hAcc <= 10 m
      en heading-onzekerheid <= 30 graden (anders brand zonder coördinaten)
- [x] Ingest tolerant voor het firmware-contract + afgewezen POSTs in het logboek
- [x] Ruwe frames opnemen (`--capture`) + offline replay om drempels te hertunen
- [x] Realistische drempels: brand = 90 C EN +45 C boven omgeving; steen/asfalt
      (55-70 C) valt af als "verdacht" i.p.v. vals alarm
- [x] Frame-plausibiliteit: mediaan -15..70 C en max 15% verzadigd, anders
      sensorwaarschuwing zonder branden (log 30 okt: mediaan 486 C, 137 "branden")
- [x] Tijdsconsistentie: track pas "bevestigd" na 2 metingen; eenmalige
      uitschieters blijven "verdacht"
- [x] Lokale logging: `logs/dashboard-YYYYMMDD.log` (alle regels, camera, link,
      fouten, excepthooks) + JSONL met `seq`, `frame_time`, `link` en `esp32`-meta
- [x] Keep-alive naar de ESP32, camera-opzet (480x320/kwaliteit 4), backoff en
      diagnose bij wegvallen
- [x] Dashboard tekent alleen nieuwe frames (seq) en toont de leeftijd van het beeld
- [x] `nmea`-veld in /api/ingest wordt nu echt geparseerd (was stil genegeerd)
- [x] Zwakke link: aparte lees-timeout, afgekapt frame = meteen opnieuw vragen,
      oude positie (> 3 s) geeft geen coördinaten, verse /api/data-positie wint
      van de 1 Hz-cache
- [x] Identiek frame telt niet als nieuwe meting (bevroren sensor bevestigt
      geen brand); `duplicate` staat in het vluchtbestand
- [x] Diagnose bij uitval op een eigen thread (blokkeert het pollen niet) en
      linkkwaliteit (`ok_pct`) zichtbaar in de telemetrie
- [x] Dashboard toont link + GPS ook zonder warmtebeeld (`note_link`), zonder
      een frame te verzinnen
- [x] Desktopknop voor hoogte-reset naar 0,0 m + hotspothoogte, 3D-afstand
      en expliciete grove vlamtemperatuur-bandbreedte naast GPS-locatie
- [x] Zelftest meet elk signaal apart: latentie (mediaan/p95/max), warmtebeeld,
      GPS-bytes per seconde, stream-fps/kB/s en RSSI
- [x] GPS-snelheid: verse UBX NAV-PVT-grondsnelheid met 0,01 m/s-resolutie
      doorgeven, loggen en groot naast de AGL-hoogte tonen (ook in km/h)
- [x] Firmware + dashboard schema 2: UBX `hAcc`/`vAcc`/`sAcc`/`headAcc` en
      pDOP end-to-end; geen hotspotcoördinaten bij >10 m onzekerheid
- [x] Eén productiepad: laptop pollt `/api/data` + `/api/gps`; oude
      UDP/HTTP-push standaard uit en geïntegreerde firmware is bron van waarheid
- [ ] 30 fps valideren voor de adaptieve RGB-stream over drone-WiFi.
      Log de werkelijk ontvangen JPEG-afmetingen en fps naast `/api/status`.
- [ ] Bord herstart herhaaldelijk (uptime springt terug naar 0, AP verdwijnt,
      thermal per boot ok/`mlx90640_initialization_error`): eigen 5V-voeding of
      dikke BEC voor ESP32 + camera's, gemeenschappelijke GND
- [ ] GPS-UART levert per boot 0/10/11001 bytes (fix 0, 0 sat): GPS-TX op
      GPIO45 en de 5V van de module nalopen; baud hoeft niet anders
      (0 checksumfouten bij 57600)
- [ ] Pollfrequentie niet verhogen: 8 Hz op /api/data legde de webserver van
      de ESP32 plat en daarna verdween de AP (zie KNOWLEDGE.md, 11 nov)
- [x] Firmware (github.com/CasperBoi14/CameraWebServer_integrated):
      `streamHandler` is een `while(true)` zonder client-check en stopt alleen
      bij een send-fout of als één frame >= 150 ms kost; poort 80 en 81 delen
      één `httpd_config_t` met `lru_purge_enable = true` en het IDF-default
      `max_open_sockets = 7`. Voorstel: socket-check + tijdslimiet,
      `lru_purge_enable = false`, `max_open_sockets = 3`
- [x] Firmware: geen volledige I2C-scan meer; alleen MLX90640-adres 0x33 met
      20 ms timeout, zodat sensorherstel de GPS-UART niet seconden blokkeert
- [x] Firmware: GPS-UART vóór de I2C-read leegmaken en RX-buffer naar 2048 bytes
- [ ] GPS-RX fysiek van GPIO45 (strapping-pin) naar een vrij, bereikbaar GPIO
      verplaatsen; daarna alleen `GPS_RX_GPIO` in `board_config.h` aanpassen
- [ ] Echte FC-yaw/kompasheading aanleveren voor hotspotcoördinaten tijdens
      hover; GPS `headMot` is alleen bewegingsrichting en wordt <0,5 m/s geweigerd
- [ ] Seriële poort bepalen zodra FC is aangesloten (`gps_nmea.list_candidate_ports`)
- [x] ESP32 JSON-formaat + GPS-forwarding geïntegreerd (schema 2, 768 floats,
      rij-majeur, GPS via ESP32-UART)

## Veldtest-checklist (morgen)

- [x] RGB-diagnose via USB/UART: echte JPEG-opnametest voor WiFi, `CAMTEST`
      voor een binaire foto via de kabel, en maximaal drie startpogingen.
- [x] RGB-camera via USB bevestigd na modulewissel: OV3660 (PID 0x3660),
      vijf geldige VGA-opstartframes en drie verschillende JPEG-foto's via
      COM17/CAMTEST. Dezelfde firmware gaf met de eerdere OV5640 geen frames.
- [ ] WiFi-stream met de nieuwe OV3660 bevestigen; USB-opnamen zijn geslaagd,
      maar bewijzen de MJPEG-overdracht via poort 81 nog niet.
- [ ] Laptop verbinden met WiFi-AP `BosbrandDrone` (192.168.4.1)
- [ ] `python3 dashboard.py` starten; LAN-IP uit de startup-regel noteren
- [ ] Controleren dat het dashboard `/api/data` (4 Hz) en `/api/gps` (1 Hz) pollt
- [ ] Header op `verbonden` controleren (niet verbonden = geen frames meer)
- [ ] RGB-stream `http://192.168.4.1:81/stream` in het dashboard controleren
- [ ] GPS-fix/sats/hAcc/pDOP en AGL 5-30 m controleren
- [ ] Oriëntatie-check: verwarm één hoek van het beeld, hotspot moet in diezelfde hoek staan
      (90 graden gedraaid gemonteerd = alle coördinaten 90 graden fout)
- [ ] Dode-pixel-check: `replay` op een leeg veld, "buiten bereik" moet 0-2 zijn
- [ ] Testbrand/heatgun: hotspot, classificatie, coördinaten en afstand checken
- [ ] Brand even buiten beeld laten vallen: status wordt "uit beeld", geen duplicaat
- [ ] Nieuwe-vlucht-knop testen: reset + nieuw bestand in `logs/`
- [ ] Na de test `logs/flight-*.jsonl` controleren op logs en brandinfo
- [ ] Drempels en FOV noteren die in het veld echt werken

## Buiten de software-scope

- [ ] Vluchtbesturing / autonoom vliegen

## Laatste controle (11 nov)

- [ ] Veldcheck oriëntatie: één warmtebron in een hoek → hotspot-kader én
      kaartpunt moeten dezelfde kant op wijzen. Zo niet: `Config.mirror_frame_x`
      of `Config.row0_is_forward` omzetten (instelling, geen codewijziging)
- [ ] `python3 selftest.py` faalt bewust op twee echte punten: GPS-UART levert
      0 bytes (module stil → bedrading/voeding/antenne) en de stream op :81 is
      bezet door een andere client. Beide zijn hardware/clients, geen laptopcode;
      `/capture` en `/control` staan als "niet ondersteund" en tellen niet meer
      als fout
