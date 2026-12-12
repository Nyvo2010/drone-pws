# Geïntegreerde ESP32-firmware

De enige actuele, flashbare firmware staat in [`integrated/`](integrated/):

- `CameraWebServer_integrated.ino` — camera, WiFi-AP, HTTP, UBX/NMEA GPS;
- `integrated.ino` — Arduino-entrytab (nodig omdat de sketchmap zo heet);
- `sauron_poster.h` — MLX90640 en het JSON-contract;
- `board_config.h` en `camera_pins.h` — bord- en pinconfiguratie;
- `elst_map.h` — offline kaart voor de diagnosepagina op de ESP32.

`firmware/sauron_poster.h` is alleen een wrapper naar deze map. Er zijn dus
niet langer twee verschillende firmwarevarianten om bij te houden.

## Architectuur

De ESP32 is de sensorgateway; detectie en logging draaien op de laptop.
Er is één productiepad:

1. laptop verbindt met WiFi `BosbrandDrone` (`192.168.4.1`);
2. `dashboard.py` pollt `/api/data` op 4 Hz en `/api/gps` op 1 Hz;
3. de browser leest de RGB-stream op poort 81;
4. Python valideert het frame, detecteert branden en berekent alleen een
   locatie wanneer GPS en heading betrouwbaar genoeg zijn.

De oude UDP-discovery/HTTP-pushroute staat standaard uit
(`SAURON_ENABLE_PUSH=0`). `POST /api/ingest` op de laptop blijft bestaan voor
tests en compatibiliteit, maar hoort niet bij het normale veldpad.

## Endpoints

- `GET /api/data` — schema 2, laatste verse 32×24 thermische frame en GPS;
- `GET /api/gps` — schema 2, verse GPS-meting plus nauwkeurigheid;
- `GET /api/status` — WiFi-, camera-, thermal-, GPS- en streamdiagnose;
- `GET /` — lokale diagnosepagina met offline kaart;
- `GET :81/stream` — MJPEG RGB-stream.

Een GPS-meting ouder dan 2 seconden wordt niet als locatie gepubliceerd.

Voorbeeld van `/api/gps`:

```json
{
  "schema_version": 2,
  "data_seen": true,
  "location_valid": true,
  "lat": 51.908700,
  "lon": 5.828000,
  "alt_msl": 12.4,
  "heading_deg": 83.2,
  "speed_mps": 4.18,
  "fix": 3,
  "sats": 17,
  "hdop": null,
  "pdop": 1.24,
  "h_acc_m": 1.45,
  "v_acc_m": 2.80,
  "speed_acc_mps": 0.05,
  "heading_acc_deg": 2.10,
  "heading_source": "course",
  "age_ms": 84
}
```

Let op: NAV-PVT offset 76 is **pDOP**, niet HDOP. `h_acc_m` is de nuttige
per-fix schatting voor horizontale nauwkeurigheid. Zes decimalen in lat/lon
zijn alleen uitvoerresolutie en betekenen geen nauwkeurigheid van 0,1 meter.

`heading_deg` is bij deze bedrading GPS course-over-ground (`headMot`). Die is
pas geldig wanneer de drone beweegt (firmwaregrens 0,5 m/s) en is geen yaw van
de neus tijdens hover. Tijdens hover publiceert de firmware daarom `null` en
geeft het dashboard geen verzonnen hotspotcoördinaten. Voor locaties tijdens
hover moet later echte FC-yaw/kompasheading in hetzelfde veld worden geleverd.

## Bedrading

MLX90640:

- VIN → 3V3
- GND → GND
- SDA → GPIO47
- SCL → GPIO48

GEP-M10-DQ:

- TX → ESP32 `GPS_RX_GPIO` (momenteel GPIO45)
- GND → GND
- voeding volgens de module/bordbedrading (3,3–5 V ondersteund)

GPIO45 is op de ESP32-S3 een strapping-pin. De huidige hardware gebruikt hem,
maar voor maximale bootbetrouwbaarheid verdient een vrije, fysiek beschikbare
GPIO de voorkeur. Wijzig dan alleen `GPS_RX_GPIO` in `board_config.h` en verplaats
de draad. De RX-buffer is 2048 bytes en wordt vóór `Serial.begin()` ingesteld.

## Flashen

1. Open `integrated/CameraWebServer_integrated.ino` in Arduino IDE.
2. Installeer de ESP32 board package, `Adafruit MLX90640` en `TinyGPSPlus`.
3. Kies het ESP32-S3-bord met PSRAM en een partitieschema met minimaal 3 MB app.
4. Controleer `CAMERA_MODEL_HEEMOL_S3_CAM` in `board_config.h`.
5. Compileer en flash; open daarna Serial Monitor op 115200 baud.

De geverifieerde CLI-build is:

```powershell
arduino-cli compile --jobs 1 --fqbn `
  "esp32:esp32:esp32s3:PSRAM=opi,PartitionScheme=huge_app" `
  firmware\integrated
```

Verwachte opstartregels noemen WiFi, GPS-baud/GPIO/buffergrootte, MLX90640 en
de twee HTTP-servers. Start op de laptop vervolgens:

```bash
python dashboard.py
```

## Betrouwbaarheid

- Voor WiFi start neemt de camera vijf JPEG-frames op. De seriele monitor
  (115200 baud) toont per frame formaat/grootte en `RGB self-test: PASS/FAIL`.
  Camera-initialisatie of een mislukte opnametest krijgt maximaal drie pogingen;
  de driver wordt alleen voor de start van de HTTP-servers opnieuw gestart.
  De tweede poging gebruikt QVGA, 10 MHz en een enkele framebuffer met de
  standaard sensortiming; de derde gebruikt bovendien DRAM in plaats van PSRAM.
  In beide herstelstanden wordt directe PSRAM-DMA uitgeschakeld indien actief.
- Via de USB/UART-kabel kan `CAMTEST` gevolgd door newline een echte opname
  opvragen, zonder WiFi-verbinding van de pc. Het antwoord is een ASCII-regel
  `RGB_JPEG <bytes> <breedte> <hoogte>`, exact dat aantal binaire JPEG-bytes,
  en daarna `RGB_END`. Lees de payload op lengte, niet per regel. Dit is een
  diagnosefunctie, geen USB-webcam. `RGB_ERROR` geeft een mislukte opname aan.
- De opstartlog vermeldt de resetreden en sensor-PID. Een succesvolle
  USB-opname bewijst de camera/uitlezing; WiFi-streaming moet daarna apart
  worden gecontroleerd. De kabel moet als CH340-seriele poort zichtbaar zijn;
  alleen een brandende voedings-led is hiervoor niet voldoende.
- GPS-UART wordt vóór de blokkerende thermische read leeggemaakt.
- MLX90640-herinitialisatie test alleen adres `0x33` met 20 ms timeout; er is
  geen scan van alle 126 I²C-adressen meer.
- Een 2D UBX-fix wordt nooit via een oude NMEA-cache tot 3D opgewaardeerd.
- NAV-PVT levert `hAcc`, `vAcc`, `sAcc`, `headAcc` en pDOP end-to-end.
- De firmware levert ruwe sensorvolgorde; thermische oriëntatie gebeurt één
  keer op de laptop voor weergave, detectie én geolocatie.
- De API- en streamserver gebruiken geen LRU socket-purge; een request wordt
  daardoor niet stil weggegooid om plaats te maken voor een andere client.

## Veldcontrole vóór vertrouwen in coördinaten

1. Wacht op 3D-fix en `h_acc_m ≤ 10` (liefst ≤3 m).
2. Reset de hoogte op het lanceerpunt.
3. Plaats één warmtebron op een exact bekende locatie.
4. Controleer met de drone 10 m ernaast of GPS-pin, thermische hoek en kaartpunt
   dezelfde kant op wijzen.
5. Test heading tijdens beweging. Tijdens hover is zonder FC-yaw bewust geen
   hotspotcoördinaat beschikbaar.

De fabrikantclaim van circa 1,5 m CEP is geen garantie voor iedere meting.
De echte systeemnauwkeurigheid moet met bovenstaande veldtest worden gemeten.
