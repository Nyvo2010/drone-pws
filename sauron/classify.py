"""Laag 2: classificatie — is een hotspot een (mogelijke) bosbrand?

Drie routes naar "brand", omdat één drempel in de praktijk niet werkt:

  verdacht <=>  stijging >= suspect_delta_c (globaal OF lokaal)
  brand    <=>  stijging >= fire_delta_c
             OF  (max_temp >= fire_min_abs_c EN
                  stijging >= fire_min_abs_delta_c)
             OF  (lokale sprong >= fire_local_delta_c EN
                  max_temp >= fire_local_abs_c EN
                  hete kern (vanaf 3 cellen))
             OF  (contrast op afstand: lokale sprong >= fire_contrast_delta_c
                  EN globale sprong >= fire_contrast_min_delta_c
                  EN hete kern, vanaf 2 cellen)
             OF  (aanhoudend: dezelfde cellen zijn al meerdere frames warm
                  EN lokaal contrast >= weak_local_delta_c)
             OF  (nagloeien: een al gemeten brand blijft op dezelfde plek
                  nog boven zijn ring uitkomen)

Waarom relatief en niet absoluut? Een brand is niet "warmer dan een
vaste temperatuur", maar heter dan de grond eromheen. De absolute waarde
hangt af van de vlieghoogte (een vlam die een halve pixel vult leest
lager), van rook en van de luchttemperatuur; de sprong boven de omgeving
blijft. Velddata 11 nov (brand op 1 m): 49-116 C gemeten, 44-105 C sprong,
en met een 90 C-grens bleef 34 frames van een echte brand "verdacht".

Waarom dan toch een absolute tweede weg? Dichtbij vult een vlam de pixel
en is de absolute waarde zelf hoog; die weg vangt een vuur in een al heet
veld, waar de relatieve sprong minder ruimte heeft. Hij is nooit de
hoofdregel: een zonverwarmde steen van 43 C bij 26 C omgeving (de valse
melding van 30 okt) heeft een sprong van 17 C en blijft "ruis".

Waarom de derde weg (lokaal)? De mediaan van het hele frame is een
grove omgeving en de vaste +60 C grens ligt op hoogte te hoog: in de
vlucht van 14:50 stond een echte brand 25 s lang op 45-66 C (+38 tot
+59 boven de omgeving) en werd pas "brand" op het moment dat de drone
laag genoeg hing. De ring direct rond de vlam is de grond naast hem, en
die blijft koud. Een vlam heeft bovendien een hete kern (heetste cel
flink boven het gemiddelde van de vlek); een zonverwarmde steen, dakpan
of asfaltvlak is juist vlak van temperatuur. Samen houdt dat passieve
oppervlakken buiten en telt een vlam die maar één cel vult toch mee.

Daarnaast een score 0..1 voor rangschikking bij meerdere hotspots:
65% temperatuurstijging, 35% oppervlakte.

Nog NIET hier (bewust):
- RGB-bevestiging (RGB kijkt vooruit, thermal omlaag — geen overlap);
- rookdetectie op RGB.
"""

from .config import DEFAULT, Config, groot_genoeg


def _klem_0_1(waarde):
    """Klem een getal tussen 0 en 1 voor de deelscores."""
    return max(0.0, min(1.0, waarde))


def classify_hotspot(hotspot, ambient, cfg=DEFAULT):
    """Classificeer één hotspot. Retourneert dict met oordeel + uitleg.

    'level' is "fire", "suspect" of "noise". De 'reasons' maken het
    oordeel navolgbaar in het veld: de operator ziet WAAROM iets wel of
    niet als brand geldt.
    """
    if not isinstance(cfg, Config):
        raise TypeError("cfg moet een Config zijn")
    max_temp = hotspot["max_temp"]
    area = hotspot["area"]
    delta_t = max_temp - ambient
    # Zonder ring (bijv. een handmatige hotspot in een test) valt de lokale
    # maat terug op de globale sprong; er wordt niets verzonnen.
    local_delta = hotspot.get("local_delta")
    if local_delta is None:
        local_delta = delta_t
    core_contrast = hotspot.get("core_contrast")
    # Zelfde regel als in thermal.find_hotspots: groot, of een sprong die
    # alleen een vlam maakt (één pixel op hoogte telt dus mee).
    groot = hotspot.get("persistent") or groot_genoeg(
        area, max_temp, cfg, ambient, local_delta)

    # Hoofdregel: de sprong boven de omgeving. for_agl verlaagt de grens
    # bij grotere hoogte, omdat pixelmenging ook het contrast verlaagt.
    vuur_relatief = delta_t >= cfg.fire_delta_c
    # Tweede weg: dichtbij vult de vlam de pixel, dus de absolute waarde is
    # zelf hoog. Vangt een vuur in een veld dat al warm is (lucht 40 C).
    heet_absoluut = (max_temp >= cfg.fire_min_abs_c
                     and delta_t >= cfg.fire_min_abs_delta_c)
    # Derde weg: lokale sprong tegen de grond naast de vlam. Dit is de
    # route die op hoogte blijft werken, want de vlam zakt in absolute
    # waarde maar niet onder zijn eigen omgeving.
    lokaal = local_delta >= cfg.fire_local_delta_c
    # Vanaf 3 cellen moet de vlek een hete kern hebben (vlam), niet vlak
    # zijn zoals een zonverwarmde steen. Bij 1-2 cellen is er geen vorm te
    # meten en telt de lokale sprong alleen.
    kern = area <= 2 or (core_contrast is not None
                         and core_contrast >= cfg.fire_core_contrast_c)
    vuur_lokaal = bool(lokaal and kern and max_temp >= cfg.fire_local_abs_c)
    # Vierde weg: contrast op afstand. In de vlucht van 12 nov zakte één
    # warmtebron van 312 C naar 43-66 C bij grond van 22 C; die +20..+45 C
    # haalde geen van de drie routes hierboven en de vlek stond 20 s lang
    # ongemeld in beeld. Vanaf 2 cellen met een hete kern is dat een vlam:
    # een steen of dakpan is vlak (core_contrast 0-3 C), een vlam niet.
    vuur_contrast = bool(area >= 2
                         and max_temp >= cfg.fire_contrast_min_abs_c
                         and local_delta >= cfg.fire_contrast_delta_c
                         and delta_t >= cfg.fire_contrast_min_delta_c
                         and kern)
    # Vijfde weg: een aanhoudende bron op dezelfde cellen. Op afstand
    # blijft er van een vlam soms maar +6..+12 C boven de grond over; die
    # haalt geen enkele drempel hierboven, terwijl dezelfde cellen wel
    # secondenlang warm blijven (vlucht 12 nov 12:36: 80 s blind). De
    # aanhoudendheid komt uit persistence.HeatMemory: één frame is geen
    # bron, zes opeenvolgende frames op dezelfde cel wel. De lokale
    # sprong blijft geeist, zodat een warme vloer (overal even warm) geen
    # melding wordt.
    aanhoudend = bool(hotspot.get("persistent")
                      and max_temp >= cfg.weak_min_abs_c
                      and delta_t >= cfg.weak_min_delta_c
                      and local_delta >= cfg.weak_local_delta_c)
    # Zesde weg: een al gemeten brand die op dezelfde plek blijft nagloeien.
    # In de labvlucht van 13 nov stond het vuur de hele run in het midden
    # van beeld, maar zakte het na 7 s naar +2..+8 C boven de grond: onder
    # elke drempel hierboven, terwijl dezelfde cel meetbaar heter bleef dan
    # de ring eromheen (z 3-7 t.o.v. de ringruis). De hint `continuation`
    # komt alleen van de keep-alive-probe rond een bestaande track; zonder
    # die hint wordt dezelfde cel nog steeds als ruis beoordeeld.
    local_sigma = hotspot.get("local_sigma")
    nagloeit = bool(hotspot.get("continuation")
                    and delta_t >= cfg.continue_min_delta_c
                    and local_delta >= cfg.continue_local_delta_c
                    and (local_delta / max(local_sigma or 0.0, 0.1))
                    >= cfg.continue_local_z)
    brand = bool(((vuur_relatief or heet_absoluut) and groot)
                 or vuur_lokaal or vuur_contrast or aanhoudend or nagloeit)
    # De buitenste rij/kolom van de sensor warmt zelf op (veldframes 12 dec:
    # 30% van de frames had zijn heetste cel op de rand, tot +18 C bij 7 C
    # grond). Zo'n randvlek telt alleen als brand boven `edge_min_delta_c`:
    # een vlam die de rand raakt is dichtbij en heet (50-87 C gemeten),
    # randruis haalt +30 C nooit.
    rand_heet = (not hotspot.get("edge")
                 or delta_t >= cfg.edge_min_delta_c)
    if not rand_heet:
        brand = False
    verdacht = bool((delta_t >= cfg.suspect_delta_c
                     or local_delta >= cfg.suspect_delta_c) and groot)

    # Deelscores: een sprong van 1,6x de branddrempel = vol punt,
    # 12 pixels = vol punt. Kalibratieknoppen, geen natuurconstanten.
    sprong = max(delta_t, local_delta)
    delta_score = _klem_0_1(sprong / (cfg.fire_delta_c * 1.6))
    area_score = _klem_0_1(area / 12.0)
    score = round(0.65 * delta_score + 0.35 * area_score, 3)

    return {
        "level": "fire" if brand else ("suspect" if verdacht else "noise"),
        "is_fire": bool(brand),
        "is_suspect": bool(verdacht),
        "score": score,
        "delta_t": round(delta_t, 1),
        "max_temp": round(max_temp, 1),
        "area": area,
        "reasons": {
            # Elk criterium apart zichtbaar voor de operator.
            "sprong_boven_omgeving": bool(vuur_relatief),
            "absoluut_heet": bool(heet_absoluut),
            "lokale_sprong": bool(vuur_lokaal),
            "lokale_contrast": bool(vuur_contrast),
            "aanhoudend": bool(aanhoudend),
            "nagloeien": bool(nagloeit),
            "hete_kern": bool(area >= 3 and core_contrast is not None
                              and core_contrast >= cfg.fire_core_contrast_c),
            "niet_op_sensorrand": bool(rand_heet),
            "geen_ruis": bool(groot),
        },
    }


def classify_all(hotspots, ambient, cfg=DEFAULT):
    """Classificeer alle hotspots; retourneert alleen de branden.

    Niet-branden vallen weg (ze blijven wel in de pipeline-output onder
    'hotspots' staan voor diagnose). Volgorde: heetste brand eerst.
    """
    branden = []
    for hotspot in hotspots:
        oordeel = classify_hotspot(hotspot, ambient, cfg)
        if oordeel["is_fire"]:
            # Voeg positie-info toe zodat geo.py direct verder kan.
            branden.append({**hotspot, **oordeel})
    branden.sort(key=lambda b: b["max_temp"], reverse=True)
    return branden
