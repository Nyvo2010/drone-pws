"""Dunne lijm: frame + GPS -> compleet detectieresultaat.

Eén functie, geen I/O: alle hardwarepraat (WiFi, serieel, camera) blijft
buiten dit pakket bij de teamgenoot / main_demo. Daardoor is de hele
keten testbaar met gesimuleerde lijsten.

Volgorde = de drie teamstappen:
1. thermal.assess_frame   (is dit frame bruikbaar? sensor op temperatuur?)
2. thermal.find_hotspots  (laag 1: grootste warmtepunten)
3. classify               (laag 2: brand, verdacht of ruis)
4. geo.locate_hotspot     (per brand: echte coördinaten via hoogte +
                           pixelverschuiving + heading)

Locatie is een voorrecht, geen recht: zonder bruikbare hoogte, zonder
geldige dronepositie of met een te zwakke GPS-fix melden we de brand wél,
maar verzinnen we geen coördinaten. Dat is in het veld het verschil
tussen "geen brand" en "brand, locatie onbekend".

Een onbruikbaar frame (sensor net aan, verzadigd beeld) levert NOOIT een
brand op: de temperaturen zijn dan geen meting. De operator ziet de
waarschuwing en de hotspots als diagnose, geen alarmering.
"""

import math

from . import classify, geo, thermal
from .config import DEFAULT

# Ruwe UBX NAV-PVT-fixType: 3 = 3D, 4 = GNSS + dead reckoning.
# Type 5 is alleen tijd en mag dus nooit als positie worden geaccepteerd.
POSITION_FIX_TYPES = (3, 4)


def _valid_position(lat, lon):
    """True als (lat, lon) een echte dronepositie kan zijn.

    De ESP32 stuurt bij een ontbrekende fix vaak 0.0/0.0. Dat is een
    geldig getal maar geen positie; coördinaten bij de Gulf of Guinea
    zouden de operator alleen maar op het verkeerde been zetten.
    """
    if lat is None or lon is None:
        return False
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return False
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return False
    return not (lat == 0.0 and lon == 0.0)


def _location_blocker(lat, lon, agl, heading_deg, gps_fix,
                      position_age_s=None, horizontal_accuracy_m=None,
                      heading_accuracy_deg=None, cfg=DEFAULT):
    """Waarom er géén locatie berekend kan worden (None = wel berekenen)."""
    if position_age_s is not None:
        try:
            ouder = float(position_age_s)
        except (TypeError, ValueError):
            ouder = None
        if ouder is not None and ouder > cfg.max_position_age_s:
            # Op een zwakke link komt het warmtebeeld door terwijl /api/gps
            # wegvalt. De oude positie blijft in beeld (met leeftijd, zie
            # drone.gps_age_s), maar levert geen coördinaten meer op: die
            # zouden niet meer kloppen. De tekst is bewust constant (geen
            # seconden erin): anders verandert de waarschuwing elk frame en
            # loopt het logboek vol met dezelfde regel.
            return "geen locatie: positie te oud (GPS valt weg)"
    if agl is None:
        return "geen locatie: hoogte ontbreekt (GPS nog geen 3D-fix)"
    if agl <= 0:
        return "geen locatie: AGL %.1f m (drone niet boven lanceerpunt)" % agl
    if not _valid_position(lat, lon):
        return ("geen locatie: ongeldige dronepositie (%s, %s)"
                % (lat, lon))
    try:
        fix_nummer = int(float(gps_fix))
    except (TypeError, ValueError):
        fix_nummer = None
    if fix_nummer not in POSITION_FIX_TYPES:
        return ("geen locatie: GPS-fix niet positioneel 3D (fix %s)"
                % gps_fix)
    if horizontal_accuracy_m is None:
        return ("geen locatie: GPS-onzekerheid in meters ontbreekt "
                "(hAcc is verplicht)")
    try:
        hacc = float(horizontal_accuracy_m)
    except (TypeError, ValueError):
        hacc = None
    if hacc is None or not math.isfinite(hacc) or hacc < 0:
        return "geen locatie: ongeldige GPS-onzekerheid (hAcc)"
    if hacc > cfg.max_horizontal_accuracy_m:
        return ("geen locatie: GPS-onzekerheid %.1f m (max %.1f m)"
                % (hacc, cfg.max_horizontal_accuracy_m))
    if heading_deg is None:
        return ("geen locatie: betrouwbare heading ontbreekt "
                "(GPS-koers werkt niet tijdens hover)")
    if heading_accuracy_deg is None:
        return ("geen locatie: heading-onzekerheid ontbreekt "
                "(heading accuracy is verplicht)")
    try:
        heading_acc = float(heading_accuracy_deg)
    except (TypeError, ValueError):
        heading_acc = None
    if heading_acc is None or not math.isfinite(heading_acc) or heading_acc < 0:
        return "geen locatie: ongeldige heading-onzekerheid"
    if heading_acc > cfg.max_heading_accuracy_deg:
        return ("geen locatie: heading-onzekerheid %.1f° (max %.1f°)"
                % (heading_acc, cfg.max_heading_accuracy_deg))
    return None


def _locatie_pixel(brand):
    """Kijkrichting van een brand: centroid (stabiel) of heetste cel.

    De heetste cel verspringt bij een vlam makkelijk een paar cellen
    tussen twee frames; op 15 m AGL is dat meters. Het centroid van de
    hele blob is dezelfde brand met minder ruis, dus die gebruiken we
    voor de coördinaten (de UI markeert nog steeds de heetste cel).
    """
    x = brand.get("centroid_x")
    y = brand.get("centroid_y")
    if x is None or y is None:
        return brand["x"], brand["y"]
    return x, y


def _schat_bron_temperatuur(apparent_c, afstand_drone_m, ambient_c):
    """Geef een grove vlamtemperatuur-bandbreedte, nooit een meting.

    Een MLX90640 meet radiantie in een gemengde pixel en is gespecificeerd
    voor objecttemperaturen tot 300 C. Daarom is een hete bron achter een
    koudere pixel niet radiometrisch terug te rekenen; dit is alleen een
    veldschatting voor triage, gebaseerd op een emissieve vlam en extra
    achtergrondmenging op afstand.
    """
    afstand = max(0.0, float(afstand_drone_m or 0.0))
    basis = max(float(apparent_c), float(ambient_c)) + 900.0
    correctie = min(300.0, afstand * 10.0)
    laag = round(basis + correctie)
    hoog = round(laag + 400.0)
    return {"laag_c": laag, "hoog_c": hoog, "methode": "grove vlam-bandbreedte"}


def detect_event(frame, drone_lat, drone_lon, heading_deg,
                 gps_alt_now, gps_alt_launch, gps_fix=None,
                 position_age_s=None, horizontal_accuracy_m=None,
                 heading_accuracy_deg=None, agl_m=None, cfg=DEFAULT,
                 persist=None, known=None):
    """Verwerk één meetmoment. Retourneert een plat dict (JSON-klaar).

    - 'fires' bevat alleen geclassificeerde branden, elk verrijkt met
      locatie (hotspot_lat/lon, afstand) als die te berekenen is.
    - 'hotspots' bevat ALLE blobs met hun oordeel (brand/verdacht/ruis),
      voor diagnose en voor de "waarom" in de UI.
    - 'sensor_warning' legt uit waarom een frame onbruikbaar is.
    - 'location_warning' legt uit waarom coördinaten ontbreken.
    - Ontbrekende hoogte (gps_alt_now/launch None) is geen crash: AGL
      wordt None en de brand komt zonder locatie in de lijst.
    - `agl_m` overschrijft de ruwe GPS-berekening: de server geeft hier
      de gedempte hoogte boven de grond uit `geo.HeightReference`, omdat
      GPS-hoogte enkele meters ruist en AGL daar direct van afhangt.
    - `persist` is de aanhoudendheidskaart uit persistence.HeatMemory
      ({celindex: score}). Zonder die kaart werkt de gewone detectie
      precies zoals voorheen; met de kaart komen ook zwakke bronnen mee
      die al een paar frames op dezelfde cellen warm zijn.
    - `known` is een lijst (x, y) van al gemeten branden (de tracker).
      Daar rond wordt per frame gekeken of de cel nog boven zijn eigen
      grond uitkomt (nagloeien); elders worden de drempels niet verlaagd.    """
    ambient, problemen = thermal.assess_frame(frame, cfg)

    if agl_m is not None:
        agl = float(agl_m)
    elif gps_alt_now is None or gps_alt_launch is None:
        agl = None
    else:
        agl = geo.agl_from_gps(gps_alt_now, gps_alt_launch)

    # Drempels voor déze hoogte: op hoogte leest een vlam zwakker dan
    # dichtbij. Zonder AGL (geen GPS) blijven de strenge waarden staan en
    # doet de detectie gewoon haar best met wat ze heeft.
    cfg = cfg.for_agl(agl)

    # Hoogte gaat mee naar laag 1: op hoogte beslaat een puntbron minder
    # cellen, dus een groot warm vlak is daar geen vlam.
    _, threshold, hotspots = thermal.find_hotspots(frame, cfg, persist=persist,
                                                   agl=agl)

    # Keep-alive rond een al gemeten brand: een vlam die onder de drempels
    # zakt maar op dezelfde plek nog boven zijn eigen grond uitkomt, is nog
    # steeds een meting. Alleen dáár kijken (niet wereldwijd) houdt een
    # lauwe steen of laptop buiten de meldingen.
    if known:
        matrix = thermal.to_matrix(thermal.sanitize_values(frame, cfg))
        sigma = thermal.frame_sigma(matrix, ambient)
        bezet = [(h["x"], h["y"]) for h in hotspots]
        for positie in known:
            try:
                kx, ky = int(positie[0]), int(positie[1])
            except (TypeError, ValueError, IndexError):
                continue
            kandidaat = thermal.continuation_hotspot(
                matrix, kx, ky, ambient, sigma, cfg)
            if kandidaat is None:
                continue
            # Al door de gewone baan gevonden? Dan is dat dezelfde vlek
            # (bijv. een vlakke rand die als ruis werd beoordeeld): geef
            # die blob de keep-alive-hint in plaats van hem dubbel te
            # melden.
            dichtbij = [h for h in hotspots
                        if abs(h["x"] - kandidaat["x"]) <= 1
                        and abs(h["y"] - kandidaat["y"]) <= 1]
            if dichtbij:
                for h in dichtbij:
                    h["continuation"] = True
                continue
            hotspots.append(kandidaat)
            bezet.append((kandidaat["x"], kandidaat["y"]))
        hotspots.sort(key=lambda h: h["max_temp"], reverse=True)

    heading = None if heading_deg is None else float(heading_deg)
    if heading is not None:
        # Montage-offset van de warmtecamera t.o.v. het kompas (config).
        heading = (heading + cfg.heading_offset_deg) % 360.0

    beoordeeld = [
        {**hotspot, **classify.classify_hotspot(hotspot, ambient, cfg)}
        for hotspot in hotspots
    ]
    fires = [] if problemen else [dict(b) for b in beoordeeld
                                  if b["level"] == "fire"]

    warning = _location_blocker(
        drone_lat, drone_lon, agl, heading, gps_fix, position_age_s,
        horizontal_accuracy_m, heading_accuracy_deg, cfg,
    )
    for brand in fires:
        if warning is not None:
            brand.update({"hotspot_lat": None, "hotspot_lon": None,
                          "afstand_m": None})
            continue
        # Centroid bepaalt de kijkrichting: stabieler dan de heetste cel
        # en bij een grote brand precies het midden van het vuur.
        x, y = _locatie_pixel(brand)
        brand.update(geo.locate_hotspot(
            drone_lat, drone_lon, heading, agl, x, y, cfg,
        ))
        brand["gps_accuracy_m"] = horizontal_accuracy_m
        brand["heading_accuracy_deg"] = heading_accuracy_deg
        brand["bron_temperatuur_schatting"] = _schat_bron_temperatuur(
            brand["max_temp"], brand["afstand_drone_m"], ambient,
        )

    return {
        "ambient": round(ambient, 1),
        "threshold": round(threshold, 1),
        "agl_m": None if agl is None else round(agl, 1),
        "height_warning": None if agl is None else geo.check_height(agl, cfg),
        "location_warning": warning,
        "sensor_warning": ("sensor: " + "; ".join(problemen)
                           if problemen else None),
        "n_hotspots": len(hotspots),
        "n_fires": len(fires),
        "n_suspects": sum(1 for b in beoordeeld if b["level"] == "suspect"),
        "hotspots": beoordeeld,
        "fires": fires,
    }
