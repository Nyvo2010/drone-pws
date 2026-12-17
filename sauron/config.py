"""Centrale instellingen voor Sauron.

Alles wat tijdens veldtesten nog gekalibreerd moet worden staat hier,
zodat er nooit "magische getallen" verspreid in de code staan.

Vastgelegde hardware-aannames (van het team):
- Warmtecamera (MLX90640) kijkt RECHT NAAR BENEDEN (pitch vast -90 graden).
- RGB-camera kijkt VOORUIT (horizontaal) en doet dus NIET mee in de
  geometrie-berekening: er is geen RGB-thermal overlay mogelijk omdat de
  kijkrichtingen verschillen.
- MLX90640 wide-variant: FOV 110 graden horizontaal, 75 verticaal.
  ("110" uit de teamafstemming; aanpasbaar als ander type blijkt.)
- GPS levert NMEA-zinnen; seriële poort is nog onbekend -> zie gps_nmea.
- Vlieghoogte boven lanceerpunt: 5 tot 30 meter, bijna geen wind.

Waarom deze drempels (dit is de kern van "geen brand op een steen"):

- De MLX90640 meet een schijnbare temperatuur per pixel. Op 15 m AGL is
  een pixel ongeveer 1,3 x 1,0 m grond. Een bosbrand van 1 m2 vult zo'n
  pixel bijna helemaal en leest dan honderden graden.
- Zonverwarmde stenen, asfalt en daken halen in de praktijk 55-70 C,
  ook als de lucht maar 25 C is. Een regel als "omgeving + 10 C" maakt
  daar dus een brand van. Daarom is de SPRONG boven de omgeving de
  hoofdregel (>= 46 C): die is onafhankelijk van de luchttemperatuur, van
  de hoogte en van hoeveel van de pixel gevuld is. Een vaste absolute
  grens (zoals 90 C) werkt niet: een echte brand las op 1 m 49-116 C, en
  op hoogte vult een vlam soms maar één pixel van 100 C. Absolute hitte
  (>= 90 C) blijft als tweede weg staan voor een vlam die de pixel vult.
  Wat tussen 27 en 46 C boven de omgeving zit is "verdacht", geen brand.
- De sensor is gespecificeerd tot 300 C. Metingen boven 350 C zijn
  leesfouten (dode pixel, I2C-flard) en worden door de mediaan vervangen.
- Een frame waarvan de mediaan buiten -15..70 C ligt, is geen beeld van
  de grond: de sensor is dan niet op temperatuur (net aangezet) of het
  frame is kapot. Zo'n frame geeft een waarschuwing en geen branden.
- Eén frame is nog geen brand: dezelfde plek moet in twee opeenvolgende
  frames heet zijn voordat de melding "bevestigd" is. Losse flarden
  verdwijnen daardoor uit het waarschuwingsbeeld.
"""

import math
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Config:
    """Alle drempels en hardware-parameters op één plek."""

    # -- MLX90640 sensorgeometrie -------------------------------------
    width: int = 32          # pixels horizontaal (vast voor MLX90640)
    height: int = 24         # pixels verticaal (vast voor MLX90640)
    fov_h_deg: float = 110.0  # horizontale openingshoek (wide-variant)
    fov_v_deg: float = 75.0   # verticale openingshoek (wide-variant)
    # Rij 0 van het frame = voorkant (neus) van de drone. Als de sensor
    # 180 graden gedraaid is gemonteerd, zet dit op False.
    row0_is_forward: bool = True
    # De geïntegreerde firmware levert ruwe sensorvolgorde. De laptop past de
    # historische veldoriëntatie toe: niet horizontaal, wel verticaal spiegelen.
    # Dit gebeurt vóór detectie én weergave, dus kaders en coördinaten gebruiken
    # exact hetzelfde frame. Na montage altijd met één warme hoek valideren.
    mirror_frame_x: bool = False
    mirror_frame_y: bool = True

    # -- Validatie van meetwaarden --------------------------------------
    # Dode pixels en I2C-flarden van de MLX90640 geven waarden als -273 of
    # 1000+ C, en een beschadigde read kan ook 400-600 C geven. Buiten dit
    # bereik is het geen temperatuur maar een sensorfout: zo'n cel wordt
    # door de mediaan van het frame vervangen voordat we blobs zoeken.
    # 350 C = bovengrens van de sensor (300 C) plus marge.
    valid_temp_min_c: float = -20.0
    valid_temp_max_c: float = 350.0
    # Een echt vuur dichtbij is heter dan de sensor kan uitdrukken (log 11 nov
    # 14:07: één frame met 640 C in de rauwe waarden). Zo'n gebied is geen
    # kapotte pixel: alleen een aaneengesloten groep van minstens dit aantal
    # cellen boven de grens wordt als heet voorwerp behandeld en op
    # valid_temp_max_c geklemd. Kleinere clusters (de 3-pixel flarden van
    # 30 okt, 565 C) blijven sensorruis en worden door de mediaan vervangen.
    min_saturated_pixels: int = 6

    # -- Plausibiliteit van het hele frame ------------------------------
    # Mediaan buiten deze band = geen geloofwaardig beeld van de grond.
    # (Log 30 okt: mediaan 486 C en 137 "branden" uit één vlucht.)
    ambient_min_c: float = -15.0
    ambient_max_c: float = 70.0
    # Meer dan dit deel van de pixels op de sensorgrens = verzadigd beeld
    # (sensor kijkt in de zon, of de read is mislukt).
    max_saturated_fraction: float = 0.15

    # -- Laag 1: heat point identificatie ------------------------------
    # Drempel = omgevingstemperatuur + deze marge. Bepaalt welke pixels
    # überhaupt als "warm punt" meetellen; de classificatie hieronder
    # beslist of het ook een brand is. Was 10; 60% lager na de vlucht van
    # 12 dec, waar het vuur op hoogte maar +2..+6 C boven de grond kwam.
    threshold_above_ambient: float = 4.0
    # Kleinste blob die we serieus nemen, in pixels. Eén pixel is ruis
    # (dode pixel, reflectie); 3 aaneengesloten pixels is een echt voorwerp.
    min_area_pixels: int = 3
    # ... maar grootte is niet de enige regel: een bron die gloeiend heet is,
    # telt altijd mee. Op 30 m AGL is één pixel ~2,6 x 1,9 m, dus een vlam
    # die kleiner is dan dat levert één pixel van honderden graden. Zo'n cel
    # is geen ruis (dode pixels halen de mediaan niet, zonverwarmde stenen
    # blijven onder 70 C, een spiegelreflectie haalt geen 200 C).
    small_blob_max_c: float = 200.0
    # ... en de relatieve variant daarvan: één pixel die ver boven de
    # omgeving uitkomt is ook een vlam. Op hoogte vult een vlam minder dan
    # een cel en leest hij bijvoorbeeld 115 C bij een veld van 12 C; 200 C
    # als enige uitzondering zou die vlam als ruis wegzetten.
    small_blob_delta_c: float = 60.0
    # Ook twee cellen tellen mee als ze duidelijk heter zijn dan de ring
    # eromheen. Vlucht 12 nov ("Binnen Lab 1"): een vlam op enkele meters
    # stond als 2 cellen van 48 C op grond van 22 C (+26) en kwam niet eens
    # in de hotspotlijst, omdat alleen 3+ cellen, 200 C of +60 C doorkwamen.
    # Eén pixel blijft ongewijzigd streng: daar is geen vorm te meten.
    small_blob_local_delta_c: float = 8.0
    # Kleine gaten tussen hete cellen (rook, één cel net onder de drempel)
    # horen bij dezelfde vlam. Zonder samenvoegen werd één vlam op hoogte
    # drie losse 1-pixel-tracks (15:35: 328/185/79 C op (4,7), (8,7),
    # (6,7)) die elk na één frame verdwenen en dus nooit bevestigd werden.
    # Radius in cellen; overbrugt gaten tot 2x deze radius.
    blob_merge_radius: int = 1

    # -- Lokale vergelijking: de hoogte-onafhankelijke kern --------------
    # De mediaan van het HELE frame is een grove omgeving: op 15 m AGL is
    # de vlam één of twee cellen, terwijl de mediaan door koude grond en
    # schaduw wordt bepaald. Daarom vergelijkt elke blob ook met een ring
    # cellen direct om zich heen: "hoeveel heter is dit dan de dingen
    # eromheen". Dat is de maat die blijft kloppen als de vlam maar een
    # halve cel vult, want de grond naast de vlam blijft koud.
    local_ring_px: int = 4
    # Vlam dichtbij zijn eigen omgeving. Passieve oppervlakken halen in de
    # zon 17-39 C boven de lucht (steen 30 okt, dakpan 11 nov); +16 C
    # lokaal is met geen steen, dakpan of asfalt te maken.
    fire_local_delta_c: float = 16.0
    # ... maar de bron moet ook zelf warm zijn: een schaduwrand van 10 C
    # boven een veld van 2 C is geen brand. Veldlucht 11 nov was 7-10 C.
    # Was 47 C. Vlucht 12 dec 13:39: op 4 m las het vuur 40-41 C met +16 C
    # of meer lokaal; 47 C liet die frames alleen als "verdacht" staan.
    # 40 C vangt ze. In de logs van 12 dec staat geen mens die los van het
    # vuur boven 30 C komt; onder 5 m is afgesproken dat er geen mensen in
    # beeld zijn, dus deze grens mag daar omlaag.
    fire_local_abs_c: float = 40.0
    # Een vlam heeft een hete kern: de heetste cel steekt duidelijk boven
    # het gemiddelde van de blob uit. Een zonverwarmde steen is vlak van
    # temperatuur (contrast ~0-3 C). Alleen geëist vanaf 3 cellen; bij 1-2
    # cellen is er geen structuur te meten en telt de lokale sprong alleen.
    fire_core_contrast_c: float = 6.0
    # De buitenste rij/kolom van de MLX90640 warmt zelf op. In de veldlogs
    # van 12 dec had 30% van de frames zijn heetste cel op de rand (tot
    # 25,3 C bij 7 C grond), terwijl de echte brand op 9 m maar 23,9 C was.
    # Een vlek met zijn heetste cel op de rand telt daarom pas als brand
    # boven deze sprong: een vlam die de rand raakt is dichtbij en heet
    # (veldframes: 50-87 C, dus +43..+80 C), randruis haalt +20 C niet.
    edge_min_delta_c: float = 25.0

    # -- Laag 1, gevoelige baan: relatief t.o.v. het frame ----------------
    # Een vlam op grotere afstand zakt naar +6..+12 C boven de grond en
    # haalt `threshold_above_ambient` (12) dus nooit. Toch is zo'n cel in
    # DIT beeld een enorme uitschieter: de ruis van een MLX90640-frame is
    # een paar tienden van een graad. Daarom een tweede, relatieve baan:
    # een cel telt mee als hij `candidate_delta_c` boven de mediaan zit EN
    # `candidate_sigma` keer de ruis (MAD) van het frame.
    # Bewust laag (was 4): deze vloer is alleen de ingang van de
    # aanhoudendheidsbaan; de 6-sigma-eis hieronder en de
    # classificatieroutes beslissen pas of het een brand is.
    candidate_delta_c: float = 3.0
    candidate_sigma: float = 6.0
    # Een puntbron is klein. Een groot, gelijkmatig warm vlak (vloer, dak,
    # asfalt in de zon) is geen vlam, ook al is het aanhoudend warm. Deze
    # bovengrens geldt alleen voor de gevoelige baan; de gewone baan heeft
    # zijn eigen kern-contrastregel.
    candidate_max_area_cells: int = 40
    # Als de hoogte bekend is, weet je hoe groot een cel op de grond is en
    # dus hoeveel cellen een brand van `flame_max_m2` kan vullen. Boven die
    # grens is het warm oppervlak, geen puntbron.
    flame_max_m2: float = 4.0
    # Niet meer dan dit aantal zwakke kandidaten per frame: bij een warme
    # muur blijven er anders tientallen in de lijst staan.
    persist_max_candidates: int = 4

    # -- Aanhoudendheid: dezelfde cel warm over meerdere frames ----------
    # Een bron die op dezelfde cellen blijft staan, is geen ruis. Per frame
    # geldt: score = decay * score + (1 - decay) * opwarmte. Met 4 Hz is
    # een score van 0,6 na ongeveer 1,5 s bereikt; een flard die verspringt
    # haalt dat nooit.
    persist_decay: float = 0.85
    persist_min_score: float = 0.6
    # Een aanhoudende bron is pas brand als hij ook LOKAAL boven de grond
    # eromheen uitkomt: een warme vloer is overal even warm (contrast ~0),
    # een brand heeft koude grond naast zich. Zonder deze regel zou elke
    # radiator of laptop in het lab een melding worden.
    # Dichtbij is aanhoudende lichaams-/oppervlaktewarmte onvoldoende.
    # Op hoogte worden deze grenzen verlaagd door for_agl.
    weak_local_delta_c: float = 30.0
    weak_min_delta_c: float = 30.0
    weak_min_abs_c: float = 50.0

    # -- Laag 2, vierde route: contrast op afstand ----------------------
    # Vlucht 12 nov 12:25 ("Binnen Lab 1", 92 s, één warmtebron): dichtbij
    # 312 C, daarna op enkele meters 43-66 C boven een ring van 21-23 C.
    # Die sprong van +20..+45 C haalde geen enkele route (+45 lokaal is net
    # te hoog, +60 globaal helemaal), dus stond de bron 20 s lang in beeld
    # zonder melding. Vanaf 2 cellen met een hete kern is +20 C boven de
    # grond eromheen genoeg: een vlam, geen passief oppervlak (dat is vlak,
    # core_contrast 0-3 C).
    fire_contrast_delta_c: float = 8.0
    # De vlek moet ook boven de omgeving van het HELE beeld uitkomen, anders
    # wordt de rand van een koude schaduw (ring kouder dan de mediaan) een
    # brand. Dit staat los van de brandgrens van +60 C.
    fire_contrast_min_delta_c: float = 6.0
    fire_contrast_min_abs_c: float = 40.0

    # -- Laag 2: classificatie (relatief, niet absoluut) ----------------
    # Hoofdregel: de sprong boven de omgeving. Een brand is niet "boven een
    # vaste temperatuur", maar heter dan de grond eromheen. Die sprong is
    # het enige signaal dat blijft kloppen als de drone hoog vliegt (de
    # vlam vult dan minder dan een pixel en leest lager) en als de lucht
    # zelf warm is. Passieve oppervlakken (steen, asfalt, dakpan) halen in
    # de zon 40-50 C boven de lucht; 52 C boven de mediaan is alleen met
    # een vuur te maken. Velddata 11 nov: een echte brand op 1 m gaf 44-105
    # C sprong, een steen 17 C en een warme dakpan 39 C.
    # Vlucht 12 dec 13:39: het vuur las 51-87 C dichtbij en op 4 m nog 40-41 C.
    # Een sprong van 44 C kan ook een zonverwarmde steen zijn, dus deze grens
    # blijft 46 C. De 40-41 C op 4 m komen binnen via de lokale routes, met
    # de absolute grens op 40 C (was 47).
    fire_delta_c: float = 46.0
    # "verdacht": interessant om te bekijken, geen brandmelding.
    suspect_delta_c: float = 27.0
    # Tweede weg naar "brand": dichtbij en vol in beeld is de absolute
    # waarde zelf hoog. Nodig voor een vuur in een al heet veld (lucht 40 C,
    # vlam 100 C: sprong 60 C zit precies op de rand).
    fire_min_abs_c: float = 90.0
    fire_min_abs_delta_c: float = 45.0

    # -- Hoogte-afhankelijke drempels ------------------------------------
    # Dezelfde vlam leest anders op verschillende hoogtes: op 1 m vult hij
    # de cel (44-105 C sprong, 11 nov) en op afstand vult hij minder dan
    # een pixel (+6..+12 C, 12 nov). Eén vaste drempel is dus altijd ergens
    # fout: te hoog op hoogte (brand gemist) of te laag dichtbij (steen,
    # dakpan of laptop wordt brand).
    #
    # Daarom schalen de drempels mee met de AGL: op `agl_scale_low_m` en
    # lager gelden de strenge waarden hierboven, op `agl_scale_high_m` en
    # hoger de losse waarden hieronder. Zonder AGL (geen 3D-fix) blijven
    # de strenge waarden staan: dan is er niets te rekenen en mag een
    # warm voorwerp dichtbij geen brand worden.
    #
    # De vorm ertussen is NIET lineair en heeft geen plateau's (de oude
    # curve was strikt tot 5 m, lineair 5-7 m, loosened vanaf 7 m; dat is
    # een codegemak, geen fysica). Voor een vlam kleiner dan een cel:
    # - straling van een (bijna-)puntbron verdunt met 1/r^2
    #   (inverse-kwadratenwet: zelfde vermogen over een boloppervlak
    #   dat met r^2 groeit);
    # - een pixel beslaat op de grond een oppervlak dat met h^2 groeit
    #   (constante FOV), dus hoeveel van de cel de vlam vult is
    #   evenredig met 1/h^2;
    # - de sensor middelt radiance over de cel; met Stefan-Boltzmann
    #   (L evenredig met T^4) is voor een zwakke bron de schijnbare
    #   sprong Delta-T ook evenredig met 1/h^2.
    # Dus: drempel(h) = strikt + (los - strikt) * p(h), met p de
    # genormaliseerde 1/h^2-vorm tussen 5 en 30 m:
    #   p(h) = (1/5^2 - 1/h^2) / (1/5^2 - 1/30^2), geklemd op [0, 1].
    # De strenge eindpunten blijven de bestaande waarden op 5 m (de
    # onderkant van het vliegbereik; dichtbij vult een vlam de cel
    # bijna en mogen steen/dakpan/lichaamswarmte geen brand worden).
    # De losse eindpunten op 30 m zijn bewust bescheiden verlaagd
    # (zie hieronder): liever laag dan een brand missen. Daarboven zou
    # 1/h^2 verder zakken maar de ruisvloer van de sensor ligt bij de
    # losse waarden. Elke Delta-T-drempel schaalt met dezelfde p(h);
    # absolute bewakers en dimensieloze statistieken niet (zie onder).
    agl_scale_low_m: float = 5.0
    agl_scale_high_m: float = 30.0
    # Op 10 m vult een vlam minder dan een cel en zakt hij naar +2..+6 C
    # boven de grond. Deze waarden zitten op de onderkant van wat de
    # sensor aan ruis heeft (frame-sigma 0,3-1,3 C); lager maakt van ruis
    # een brand. Het zijn de eindpunten op 30 m van de 1/h^2-curve
    # hierboven. Bewust aan de lage kant gehouden (liever een valse
    # melding dan een gemiste brand): de strenge waarden dichtbij
    # blijven staan, dus een warme steen/mens op 5 m wordt geen brand,
    # maar op hoogte telt elke route al bij een kleine sprong.
    # Ankerpunten uit de literatuur/praktijk: operationele
    # bosbrand-algoritmes (MODIS/VIIRS-contextual) gebruiken ~10 K
    # boven de achtergrond als potentiele-branddrempel; onze lokale en
    # aanhoudende routes zitten daaronder omdat ze extra eisen stellen
    # (ringcontrast, hete kern, aanhoudendheid) die een vlak warm
    # oppervlak niet heeft.
    # Waarden uit de veldlogs van 12 dec (grond 7 C), heetste cel van het
    # vuur per hoogte: 2-4 m 30-79 C, 4-6 m 30-41 C, 6-8 m 19-32 C,
    # 8-10 m 16-24 C, 10-12 m 12-20 C. Boven 12 m zakt het vuur naar
    # 11 C, gelijk aan de ruis (binnen cellen max 11 C), dus daar houdt
    # het op. De eindpunten hieronder volgen die meetreeks: een brand
    # moet uiteindelijk (op 30 m) boven +8 C globaal en +5 C lokaal
    # uitkomen en minstens 12 C absoluut zijn.
    # De rand van de sensor (tot ~+18 C sprong) valt af via de
    # geschaalde edge_min_delta_c (25 -> 18 C).
    # NIET meegeschaald, bewust: absolute bewakers fire_min_abs_c (90 C)
    # en small_blob_max_c (200 C) — een pixelvullend heet dak verdunt
    # niet met de hoogte, en een losse 565 C-cel is een leesfout; en de
    # dimensieloze statistieken (candidate_sigma, continue_local_z,
    # persistentiescores) — die zijn al relatief aan de ruis van dit
    # frame en dus hoogte-onafhankelijk.
    fire_delta_high_c: float = 8.0
    fire_local_delta_high_c: float = 5.0
    fire_contrast_delta_high_c: float = 3.0
    fire_local_abs_high_c: float = 12.0
    small_blob_delta_high_c: float = 6.0
    small_blob_local_delta_high_c: float = 3.0
    threshold_above_ambient_high_c: float = 2.5
    weak_local_delta_high_c: float = 4.0
    weak_min_delta_high_c: float = 4.0
    weak_min_abs_high_c: float = 12.0
    fire_contrast_min_delta_high_c: float = 3.0
    fire_contrast_min_abs_high_c: float = 12.0
    # Alle overige Delta-T-grenzen schalen nu mee met dezelfde p(h):
    # het zijn ook contrasten (verdacht-drempel, hete-kern-contrast,
    # sprong-eis van de absolute route, rand-eis). De rand-eis zakt
    # maar tot 18 C: dat is de grootste zelfopwarming van de sensorrand
    # uit de veldlogs (+18 C), lager wordt randruis een brand.
    suspect_delta_high_c: float = 8.0
    fire_core_contrast_high_c: float = 3.0
    fire_min_abs_delta_high_c: float = 15.0
    edge_min_delta_high_c: float = 18.0
    # Nagloeien op hoogte blijft laag: het vuur houdt daar maar +2..+8 C
    # lokaal over (labvlucht 13 nov) en is de enige route die een aflopend
    # vuur vasthoudt. Dat 0,8 C eerst 62 frames 'brand' gaf op cellen die
    # niet de brand waren, kwam niet van deze grens maar van de probe: die
    # schoof mee met elke meting en wandelde zo door het beeld. De probe
    # staat nu vast op de ankerplek van de track (tracking.Track.anchor).
    continue_local_delta_high_c: float = 2.0
    continue_min_delta_high_c: float = 2.0

    # -- Nagloeien: een gemeten brand blijft op dezelfde plek -------------
    # Labvlucht 13 nov 12:29 ("Binnen Lab 7"): het vuur stond van begin tot
    # einde in het midden van beeld, maar zakte na ~7 s naar +2..+8 C boven
    # de grond. Dat haalt geen enkele drempel hierboven, terwijl dezelfde
    # cel meetbaar heter bleef dan de ring eromheen (z 3-7 t.o.v. de
    # ringruis). Die lage grens geldt nu alleen op grotere hoogte; dichtbij
    # is minstens +10 C globaal EN lokaal nodig. Wereldwijd verlagen maakt
    # elke lauwe plek een brand; daarom kijkt de keep-alive-probe rond de plek waar al
    # een actieve track staat. Zodra de track uit beeld is, houdt het
    # nagloeien op: een oude plek mag geen nieuwe melding opwekken.
    continue_local_delta_c: float = 10.0
    continue_min_delta_c: float = 10.0
    continue_local_z: float = 2.5
    continue_search_px: int = 3

    # -- Tijdsconsistentie ---------------------------------------------
    # Aantal metingen (frames) voordat een brand "bevestigd" is. Met 4 Hz
    # means dit een halve seconde: snel genoeg voor het veld, langzaam
    # genoeg om een losse sensorflard geen melding te laten worden.
    confirm_observations: int = 2

    # -- Brand-tracking over frames -------------------------------------
    # Zelfde brand binnen deze straal (wereldcoördinaten) = zelfde track.
    track_match_radius_m: float = 8.0
    # Zonder geldige locatie (AGL <= 0) matchen we op pixelafstand.
    track_pixel_radius: int = 4
    # Na deze stilte (seconden) is een brand "uit beeld".
    track_lost_after_s: float = 2.5
    # Uit-beeld-tracks blijven zo lang beschikbaar voor herdetectie.
    track_archive_after_s: float = 120.0

    # -- Geometrie: hoogte ----------------------------------------------
    # Verwacht vliegbereik boven het lanceerpunt. Buiten deze band geven
    # we een waarschuwing (geen harde fout: liever een melding dan crash).
    agl_min_m: float = 5.0
    agl_max_m: float = 30.0
    # GPS-hoogte ruist enkele meters. Mediaan over dit aantal samples (4 Hz
    # -> ca. 0,5 s) dempt een losse uitschieter; de laagste mediaan die we
    # zien is de grond. Kort houden: bij een klim mag AGL niet achterlopen
    # (25 -> 35 m moet meteen 10 m zijn). Zonder dit werd AGL in de vlucht
    # van 15:26 0 tot -6 m en verloor ELKE brand zijn coördinaten.
    alt_window_samples: int = 3

    # -- Kompas / cameramontage ------------------------------------------
    # Offset tussen de kompasheading en de montage van de warmtecamera:
    # 0 = aanname "rij 0 = neus". Staat de sensor gedraaid gemonteerd, zet
    # hier het verschil. Zonder deze knop draaien alle coördinaten mee de
    # verkeerde kant op en is dat niet te corrigeren zonder code.
    heading_offset_deg: float = 0.0

    # Omrekening meters -> graden (platte-aarde benadering, geldig voor
    # afstanden < enkele honderden meters, dus ruim genoeg hier).
    meters_per_deg_lat: float = 111320.0

    # -- Camera en link --------------------------------------------------
    # 480x320 met kwaliteit 4 (beste JPEG-kwaliteit). Alleen van
    # toepassing op de stock CameraWebServer (/status + /control); de
    # eigen firmware van de drone heeft die endpoints niet.
    camera_width: int = 480
    camera_height: int = 320
    camera_quality: int = 4
    # Poll-cadans van /api/data. De sensor leest op 16 Hz; 4 Hz is vloeiend
    # en laat genoeg band over voor de RGB-stream.
    poll_interval_s: float = 0.25
    # Een positie ouder dan dit levert geen brandcoördinaten meer op.
    # /api/gps komt op 1 Hz; valt die weg (zwakke link) dan komt het
    # warmtebeeld vaak wél door. Rekenen met een oude positie geeft
    # coördinaten die niet meer kloppen, dus na 3 s zeggen we "positie te
    # oud" in plaats van te gokken.
    max_position_age_s: float = 3.0
    # UBX NAV-PVT hAcc is de door de ontvanger geschatte horizontale fout.
    # Boven 10 m melden we de brand wel, maar publiceren we geen misleidende
    # hotspotcoördinaten. Oudere/NMEA-firmware zonder hAcc blijft werken.
    max_horizontal_accuracy_m: float = 10.0
    # `heading_deg` uit NAV-PVT is bewegingsrichting (headMot), geen kompas.
    # Als de ontvanger zelf een grotere onzekerheid meldt, is draaien van de
    # pixeloffset naar de wereldkaart niet verantwoord.
    max_heading_accuracy_deg: float = 30.0

    def for_agl(self, agl):
        """Kopie met drempels die bij deze hoogte horen.

        None (geen 3D-fix) of AGL <= `agl_scale_low_m` geeft de strenge
        configuratie ongewijzigd terug; daarboven worden alleen de
        temperatuurdrempels losser volgens de genormaliseerde
        1/h^2-vorm tussen `agl_scale_low_m` en `agl_scale_high_m`
        (zie het commentaar bij die velden), tot `agl_scale_high_m`.
        De geometrie en alle andere instellingen blijven gelijk.
        """
        if agl is None:
            return self
        try:
            hoogte = float(agl)
        except (TypeError, ValueError):
            return self
        if not math.isfinite(hoogte) or hoogte <= self.agl_scale_low_m:
            return self
        laag, ver = self.agl_scale_low_m, self.agl_scale_high_m
        if hoogte >= ver:
            deel = 1.0
        else:
            # 1/h^2-kwadratic voor een sub-pixel bron, genormaliseerd
            # zodat deel == 0 op `laag` en deel == 1 op `ver`.
            deel = ((1 / laag ** 2 - 1 / hoogte ** 2)
                    / (1 / laag ** 2 - 1 / ver ** 2))

        def tussen(streng, los):
            return round(streng + (los - streng) * deel, 2)

        return replace(
            self,
            threshold_above_ambient=tussen(
                self.threshold_above_ambient,
                self.threshold_above_ambient_high_c),
            fire_delta_c=tussen(self.fire_delta_c,
                                self.fire_delta_high_c),
            fire_local_delta_c=tussen(self.fire_local_delta_c,
                                      self.fire_local_delta_high_c),
            fire_contrast_delta_c=tussen(self.fire_contrast_delta_c,
                                         self.fire_contrast_delta_high_c),
            fire_local_abs_c=tussen(self.fire_local_abs_c,
                                    self.fire_local_abs_high_c),
            small_blob_delta_c=tussen(self.small_blob_delta_c,
                                      self.small_blob_delta_high_c),
            small_blob_local_delta_c=tussen(
                self.small_blob_local_delta_c,
                self.small_blob_local_delta_high_c),
            fire_contrast_min_delta_c=tussen(
                self.fire_contrast_min_delta_c,
                self.fire_contrast_min_delta_high_c),
            fire_contrast_min_abs_c=tussen(
                self.fire_contrast_min_abs_c,
                self.fire_contrast_min_abs_high_c),
            weak_local_delta_c=tussen(self.weak_local_delta_c,
                                      self.weak_local_delta_high_c),
            weak_min_delta_c=tussen(self.weak_min_delta_c,
                                    self.weak_min_delta_high_c),
            weak_min_abs_c=tussen(self.weak_min_abs_c,
                                  self.weak_min_abs_high_c),
            continue_local_delta_c=tussen(self.continue_local_delta_c,
                                          self.continue_local_delta_high_c),
            continue_min_delta_c=tussen(self.continue_min_delta_c,
                                        self.continue_min_delta_high_c),
            suspect_delta_c=tussen(self.suspect_delta_c,
                                   self.suspect_delta_high_c),
            fire_core_contrast_c=tussen(self.fire_core_contrast_c,
                                        self.fire_core_contrast_high_c),
            fire_min_abs_delta_c=tussen(self.fire_min_abs_delta_c,
                                        self.fire_min_abs_delta_high_c),
            edge_min_delta_c=tussen(self.edge_min_delta_c,
                                    self.edge_min_delta_high_c),
        )


# Eén gedeelde standaardconfiguratie voor het hele programma.
DEFAULT = Config()


def groot_genoeg(area, max_temp, cfg=DEFAULT, ambient=None, local_delta=None):
    """Is deze blob een echt voorwerp en geen sensorruis?

    Drie aaneengesloten pixels is de normale ondergrens. Daarnaast telt een
    bron die ver boven de omgeving uitkomt altijd mee, ook als het maar één
    pixel is: op hoogte vult een vlam soms minder dan een cel en leest hij
    bijvoorbeeld 115 C in een veld van 12 C. Die relatieve uitzondering is
    beter dan een vaste 200 C, want een kleine vlam op hoogte haalt die
    200 C niet en zou dan als ruis verdwijnen.

    `local_delta` (sprong boven de ring om de vlek) doet hetzelfde voor twee
    cellen: op afstand is een vlam kleiner dan de minimale blob, maar de
    grond naast hem blijft koud. Zonder deze regel kwam zo'n vlek nooit bij
    de classificatie terecht.
    """
    if area >= cfg.min_area_pixels:
        return True
    if max_temp >= cfg.small_blob_max_c:
        return True
    if ambient is not None and (max_temp - ambient) >= cfg.small_blob_delta_c:
        return True
    return bool(local_delta is not None and area >= 2
                and local_delta >= cfg.small_blob_local_delta_c)
