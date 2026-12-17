"""Minimale tests voor Sauron — draaien zonder pytest/hardware.

Starten:  python3 tests/test_sauron.py
Bij falen: AssertionError + exit 1. Bij slagen: "ALLE TESTS OK".

Elke test gebruikt gesimuleerde data (nooit echte hardware), zodat ze
ook offline op elke laptop werken.
"""

import json
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, ".")  # run vanaf repo-root: import sauron...

from sauron import (autonomy, classify, discover, esp32, geo, gps_nmea,
                    persistence, pipeline, replay, server, sim, state, thermal)
from sauron.config import DEFAULT
from sauron.flightlog import FlightRecorder
from sauron.tracking import FireTracker


def test_matrix_vorm_en_validatie():
    m = thermal.frame_to_matrix(sim.make_frame())
    assert len(m) == 24 and len(m[0]) == 32, "matrix moet 24x32 zijn"
    try:
        thermal.frame_to_matrix([1.0] * 10)
        raise SystemExit("FAIL: korte lijst moet ValueError geven")
    except ValueError:
        pass  # verwacht: kapotte pakketten nooit stil accepteren


def test_ambient_is_mediaan():
    # Eén hete pixel mag de mediaan niet meetrekken (wel het gemiddelde).
    # Exact uniforme lijst (geen ruis) voor een exacte assert.
    frame = [20.0] * (DEFAULT.width * DEFAULT.height)
    frame[0] = 500.0
    m = thermal.frame_to_matrix(frame)
    assert thermal.estimate_ambient(m) == 20.0, "mediaan moet 20.0 blijven"


def test_vlek_wordt_gevonden():
    ambient, drempel, hotspots = thermal.find_hotspots(
        sim.make_frame(vlekken=[(20, 8, 250.0, 2.0)]))
    assert len(hotspots) >= 1, "vlek van 85 C moet gevonden worden"
    heetste = hotspots[0]
    assert abs(heetste["x"] - 20) <= 1 and abs(heetste["y"] - 8) <= 1
    assert heetste["max_temp"] > 80.0
    assert ambient < 25.0, "ambient mag niet door de brand omhoog"


def test_leeg_veld_geen_hotspot():
    # Uniform warm (28 C zomerdag) maar nergens een UITschieter -> niets.
    _, _, hotspots = thermal.find_hotspots(sim.make_frame(ambient=28.0))
    assert hotspots == [], "uniform veld mag geen hotspots geven"


def test_classificatie_brand_en_geen_brand():
    # Echte brandtemperatuur: een kampvuur op 15 m AGL leest honderden
    # graden in de heetste pixel.
    brand = classify.classify_hotspot({"max_temp": 250.0, "area": 10}, 22.0)
    assert brand["is_fire"], "250 C bij 22 C omgeving = brand"
    assert brand["level"] == "fire"
    assert set(brand["reasons"]) == {"sprong_boven_omgeving",
                                     "absoluut_heet", "lokale_sprong",
                                     "lokale_contrast", "aanhoudend",
                                     "nagloeien", "hete_kern", "geen_ruis",
                                     "niet_op_sensorrand"}
    koud = classify.classify_hotspot({"max_temp": 30.0, "area": 10}, 22.0)
    assert not koud["is_fire"], "8 C stijging is te weinig voor brand"
    assert koud["level"] == "noise"


def test_steen_is_geen_brand():
    # Dit is de veldfout van 30 okt: een zonverwarmde steen (43 C bij een
    # omgeving van 26 C) werd als brand gemeld. Zonverwarmde stenen,
    # dakpannen en asfalt halen 55-70 C, dus alleen absolute hitte plus
    # een grote sprong boven de omgeving telt als brand.
    steen = classify.classify_hotspot({"max_temp": 43.1, "area": 3}, 25.9)
    assert not steen["is_fire"], "steen van 43 C is geen brand"
    assert steen["level"] == "noise"

    warme_steen = classify.classify_hotspot({"max_temp": 64.0, "area": 9}, 25.0)
    assert not warme_steen["is_fire"], "zonverwarmde steen van 64 C is geen brand"
    assert warme_steen["level"] == "suspect", "wel een verdacht warm voorwerp"

    # Een echt brandje dichtbij (bijna volle pixel) is wel een brand.
    vuur = classify.classify_hotspot({"max_temp": 180.0, "area": 4}, 25.0)
    assert vuur["is_fire"]


def test_echte_brand_onder_90_c_is_toch_brand():
    # Velddata 11 nov: een kampvuur op 1 m las 49-116 C in de heetste pixel
    # (hoogste meting van een hele vlucht: 89.4 C). Met alleen de 90 C-regel
    # bleef dat 34 frames lang "verdacht" en kwam er geen brandmelding. Een
    # sprong van 60 C boven de omgeving kan geen steen of dakpan maken.
    heet = classify.classify_hotspot({"max_temp": 89.4, "area": 6}, 10.2)
    assert heet["is_fire"], heet
    assert heet["reasons"]["absoluut_heet"] is False
    assert heet["reasons"]["sprong_boven_omgeving"] is True

    # Zonverwarmde steen bij 20 C lucht: 44 C sprong is nog steeds geen vuur.
    steen = classify.classify_hotspot({"max_temp": 64.0, "area": 9}, 20.0)
    assert steen["level"] == "suspect", steen

    # Hoogte: een vlam die minder dan een cel vult leest maar ~85 C, terwijl
    # het veld 12 C is. Die sprong is een vuur, ook met één pixel en zonder
    # dat de absolute 90 C-grens gehaald wordt.
    pixel = classify.classify_hotspot({"max_temp": 85.0, "area": 1}, 12.0)
    assert pixel["is_fire"], pixel
    assert pixel["reasons"]["geen_ruis"] is True
    assert pixel["reasons"]["absoluut_heet"] is False

    # Een enkele cel die maar 25 C boven de omgeving zit blijft ruis.
    lauw = classify.classify_hotspot({"max_temp": 37.0, "area": 1}, 12.0)
    assert lauw["level"] == "noise", lauw


def test_heet_gebied_boven_sensorgrens_is_geen_leesfout():
    # Log 11 nov 14:07: het heetste frame van een echte brand bevatte 640 C
    # (heter dan de sensor kan uitdrukken). Dat werd door de mediaan
    # vervangen en leverde nul hotspots op, terwijl het bord zelf "fire"
    # meldde. Een groot aaneengesloten gebied is een bron, geen leesfout.
    frame = [10.0] * 768
    for y in (10, 11, 12):
        for x in (14, 15, 16):
            frame[y * DEFAULT.width + x] = 640.0
    ambient, _, hotspots = thermal.find_hotspots(frame)
    assert len(hotspots) == 1, hotspots
    assert hotspots[0]["max_temp"] == DEFAULT.valid_temp_max_c
    assert hotspots[0]["area"] == 9
    assert classify.classify_hotspot(hotspots[0], ambient)["is_fire"]

    # Drie losse cellen (de flarden van 30 okt) blijven sensorruis.
    flard = [10.0] * 768
    for x, y in ((10, 10), (11, 10), (10, 11)):
        flard[y * DEFAULT.width + x] = 640.0
    assert thermal.find_hotspots(flard)[2] == []


def test_meerdere_hotspots_gesorteerd():
    frame = sim.make_frame(vlekken=[(10, 10, 60.0, 2.0), (25, 15, 95.0, 2.0)])
    _, _, hotspots = thermal.find_hotspots(frame)
    assert len(hotspots) >= 2, "twee vlekken = twee hotspots"
    assert hotspots[0]["max_temp"] >= hotspots[1]["max_temp"], "heetste eerst"


def test_nmea_gga():
    zin = "$GPGGA,123519,5205.4000,N,00418.6000,E,1,08,0.9,25.0,M,0.0,M,,*47"
    p = gps_nmea.parse_line(zin)
    assert p is not None
    assert abs(p["lat"] - (52 + 5.4 / 60)) < 1e-6, "52d05.4' N"
    assert abs(p["lon"] - (4 + 18.6 / 60)) < 1e-6, "4d18.6' E"
    assert p["alt_msl"] == 25.0


def test_agl_en_hoogtewaarschuwing():
    assert geo.agl_from_gps(25.0, 10.0) == 15.0, "25 - 10 = 15 m AGL"
    assert geo.check_height(15.0) is None, "15 m is binnen bereik"
    assert geo.check_height(3.0) is not None, "3 m moet waarschuwen"
    assert geo.check_height(40.0) is not None, "40 m moet waarschuwen"


def test_recht_erboven_is_dronepositie():
    # Centrum-pixel -> hoeken ~0 -> hotspot vrijwel gelijk aan drone.
    loc = geo.locate_hotspot(52.0, 4.3, 90.0, 15.0, 16, 12)
    assert loc["afstand_m"] < 1.0, "centrum zit (bijna) recht onder de drone"
    dlat = abs(loc["hotspot_lat"] - 52.0)
    dlon = abs(loc["hotspot_lon"] - 4.3)
    assert dlat < 1e-5 and dlon < 1e-5


def test_pixel_vooruit_schuift_noord():
    # Pixel aan de voorrand (rij 0), heading noord: hotspot noordelijker.
    loc = geo.locate_hotspot(52.0, 4.3, 0.0, 15.0, 16, 0)
    assert loc["noord_m"] > 5.0, "voorrand moet meters vooruit liggen"
    assert loc["hotspot_lat"] > 52.0


def test_pipeline_eind_tot_eind():
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.0)])
    r = pipeline.detect_event(
        frame, 52.09, 4.31, 90.0, 25.0, 10.0, gps_fix=3,
        horizontal_accuracy_m=1.5, heading_accuracy_deg=2.0,
    )
    assert r["n_fires"] == 1, "verwacht precies 1 brand, kreeg %d" % r["n_fires"]
    brand = r["fires"][0]
    assert "hotspot_lat" in brand and "hotspot_lon" in brand
    assert brand["afstand_m"] > 0, "vlek zit niet in het centrum"
    r2 = pipeline.detect_event(sim.make_frame(ambient=28.0),
                               52.09, 4.31, 90.0, 25.0, 10.0)
    assert r2["n_fires"] == 0, "leeg veld mag geen brand geven"


def test_frame_met_ongeldige_waarden_is_fout():
    # Een kapot ESP32-pakket (NaN, inf, tekst) mag nooit stil als
    # "geen brand" doorgaan: de server moet er een 400 van maken.
    for waarde in (float("nan"), float("inf"), "heet"):
        frame = sim.make_frame()
        frame[10] = waarde
        try:
            thermal.find_hotspots(frame)
            raise SystemExit("FAIL: ongeldige waarde %r geaccepteerd" % (waarde,))
        except ValueError:
            pass  # verwacht


def test_agl_nul_meldt_brand_zonder_locatie():
    # Op de grond is er geen geldige driehoek. De brand moet wel gemeld
    # worden (met waarschuwing), maar zonder verzonnen coördinaten.
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.0)])
    r = pipeline.detect_event(frame, 52.09, 4.31, 90.0, 10.0, 10.0)
    assert r["n_fires"] == 1, "brand blijft zichtbaar op AGL 0"
    brand = r["fires"][0]
    assert brand["hotspot_lat"] is None and brand["hotspot_lon"] is None
    assert brand["afstand_m"] is None
    assert r["location_warning"], "operator krijgt uitleg waarom locatie mist"
    assert r["height_warning"], "AGL 0 valt buiten het testbereik"


def test_state_legt_tijdstippen_vast():
    # De UI toont per logregel het echte tijdstip; beide lijsten blijven
    # even lang, ook als de ringbuffer vol raakt.
    st = state.State()
    for i in range(70):
        st.add_log("regel %d" % i)
    assert len(st._log_times) == 50
    assert st._log_times == sorted(st._log_times)
    assert len(st._log_times) == len(st._logs)


def _brand(offset_lat=0.0):
    """Eén geclassificeerde brand uit de echte pipeline (vaste seed)."""
    resultaat = pipeline.detect_event(
        sim.make_frame(vlekken=[(20, 8, 250.0, 2.5)]),
        52.09, 4.31, 90.0, 25.0, 10.0, gps_fix=3,
        horizontal_accuracy_m=1.5, heading_accuracy_deg=2.0,
    )
    brand = dict(resultaat["fires"][0])
    brand["hotspot_lat"] += offset_lat
    return brand


def test_tracking_zelfde_brand_geen_duplicaat():
    tracker = FireTracker()
    brand = _brand()
    eerste, events = tracker.update([brand], now=0.0)
    assert len(eerste) == 1
    assert eerste[0]["id"] == "B1"
    assert eerste[0]["observations"] == 1
    assert eerste[0]["confirmed"] is False, "één frame is nog niet bevestigd"
    assert [e["type"] for e in events] == ["new"]

    # Zelfde brand, volgende frame: dezelfde track, geen nieuw ID, en na
    # twee metingen is de track bevestigd.
    tweede, events = tracker.update([dict(brand)], now=1.0)
    assert len(tweede) == 1
    assert tweede[0]["id"] == "B1"
    assert tweede[0]["observations"] == 2
    assert tweede[0]["confirmed"] is True
    assert [e["type"] for e in events] == ["confirmed"]


def test_tracking_uit_beeld_en_terug():
    tracker = FireTracker()
    brand = _brand()
    tracker.update([brand], now=0.0)

    # Eén gemiste frame is nog binnen de grace-periode: geen "lost".
    binnen, events = tracker.update([], now=1.0)
    assert binnen[0]["status"] == "active"
    assert events == []

    # Na de grace-periode wel uit beeld, met het laatste tijdstip.
    uit, events = tracker.update([], now=3.0)
    assert uit[0]["status"] == "lost"
    assert uit[0]["last_seen"] == 0.0
    assert [e["type"] for e in events] == ["lost"]

    # Terug in beeld: dezelfde B1, geen nieuwe brand.
    terug, events = tracker.update([dict(brand)], now=4.0)
    assert len(terug) == 1
    assert terug[0]["id"] == "B1"
    assert terug[0]["status"] == "active"
    assert terug[0]["confirmed"] is False
    assert [e["type"] for e in events] == ["reacquired"]


def test_tracking_andere_locatie_is_nieuwe_brand():
    tracker = FireTracker()
    tracker.update([_brand()], now=0.0)
    ver_weg = _brand(offset_lat=0.001)  # ~111 m: ruim buiten de matchstraal
    ver_weg["x"] += 10                 # ook ver in beeld: echt een andere plek
    ver_weg["y"] += 5
    branden, _ = tracker.update([ver_weg], now=1.0)
    assert {b["id"] for b in branden} == {"B1", "B2"}


def test_tracking_geo_jitter_matcht_op_pixel():
    # De heetste pixel kan binnen een grote brand verspringen: de geo-locatie
    # schuift dan mee, maar de pixelpositie blijft dichtbij. Dat mag geen
    # nieuwe brand opleveren.
    tracker = FireTracker()
    brand = _brand()
    tracker.update([brand], now=0.0)
    verschoven = dict(brand)
    verschoven["hotspot_lat"] += 0.0002   # ~22 m: buiten de geo-matchstraal
    branden, _ = tracker.update([verschoven], now=1.0)
    assert {b["id"] for b in branden} == {"B1", "B2"}


def test_tracking_zonder_locatie_matcht_op_pixel():
    tracker = FireTracker()
    brand = _brand()
    brand["hotspot_lat"] = None
    brand["hotspot_lon"] = None
    tracker.update([brand], now=0.0)
    tweede, _ = tracker.update([dict(brand)], now=1.0)
    assert len(tweede) == 1
    assert tweede[0]["id"] == "B1"


def test_tracking_archiveert_na_timeout():
    tracker = FireTracker()
    tracker.update([_brand()], now=0.0)
    over, events = tracker.update([], now=130.0)  # > 120 s archief-timeout
    assert over == []
    assert [e["type"] for e in events] == ["lost", "archived"]
    assert tracker.snapshot(131.0) == [], "gearchiveerd spoor niet meer tonen"


def test_state_telt_alleen_zichtbare_branden():
    # Een uit-beeld-track blijft voor herdetectie in de lijst staan, maar
    # telt niet mee als actieve brand in de thermische samenvatting.
    st = state.State()
    st.fires = [{"id": "B1", "active": True}, {"id": "B2", "active": False}]
    assert st.public_dict()["thermal"]["n_fires"] == 1


def test_vlucht_recorder_jsonl():
    with tempfile.TemporaryDirectory() as map_naam:
        recorder = FlightRecorder(map_naam)
        vlucht = recorder.start()
        assert Path(vlucht["file"]).is_file()
        recorder.record({"type": "log", "message": "hallo"})
        recorder.end("test")

        vluchten = recorder.list_flights()
        assert len(vluchten) == 1
        pad = recorder.path_for(vluchten[0]["name"])
        assert pad is not None
        regels = [json.loads(r) for r in pad.read_text().splitlines()]
        assert [r["type"] for r in regels] == [
            "flight_start", "log", "flight_end"]
        assert recorder.path_for("../evil.jsonl") is None


def _ander(frame, delta=0.1):
    """Kopie met één cel iets anders: een échte nieuwe meting.

    Twee identieke frames gelden bewust niet als twee metingen (bevroren
    sensorread of dubbel afgeleverd antwoord), dus tests die bevestiging
    willen moeten een nieuwe meting sturen — precies zoals de sensor dat
    zelf doet.
    """
    kopie = list(frame)
    kopie[0] = kopie[0] + delta
    return kopie


def test_app_logt_vlucht_en_reset():
    with tempfile.TemporaryDirectory() as map_naam:
        recorder = FlightRecorder(map_naam)
        app = server.App(recorder=recorder)
        assert app.snapshot()["flight_active"] is False, \
            "nog geen vlucht tot de operator er een start"
        app.start_flight("testvlucht")
        frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.5)])
        drone = {"lat": 52.09, "lon": 4.31, "alt_msl": 25.0,
                 "heading_deg": 90.0, "fix": 3, "sats": 9, "hdop": 0.8}
        eerste = app.ingest(frame, drone, 10.0)
        assert eerste["n_fires"] == 0, "één frame is nog niet bevestigd"
        assert eerste["fires"][0]["confirmed"] is False
        uit = app.ingest(_ander(frame), drone, 10.0)
        assert uit["n_fires"] == 1
        assert uit["fires"][0]["id"] == "B1"
        assert uit["fires"][0]["confirmed"] is True
        assert uit["seq"] == 2, "elk frame krijgt een volgnummer"
        vlucht = app.snapshot()["flight"]
        assert vlucht is not None
        assert vlucht["name"] == "testvlucht"

        app.stop_flight()
        gestopt = app.snapshot()
        assert gestopt["flight_active"] is False, "stoppen sluit de vlucht"
        assert gestopt["flight"] is None
        assert any("vlucht gestopt: testvlucht" in regel
                   for regel in gestopt["logs"])

        app.new_flight("tweede vlucht")
        staat = app.snapshot()
        assert staat["flight_active"] is True
        assert staat["drone"]["lat"] is None
        assert staat["fires"] == []
        assert any("vlucht gestart: tweede vlucht" in regel
                   for regel in staat["logs"])
        app.close()

        types = []
        namen = []
        for bestand in Path(map_naam).glob("*.jsonl"):
            regels = [json.loads(r) for r in bestand.read_text().splitlines()]
            types += [r["type"] for r in regels]
            namen += [r.get("flight", {}).get("name") for r in regels
                      if r["type"] == "flight_start"]
        assert "flight_start" in types
        assert "ingest" in types
        assert "flight_end" in types
        assert sorted(namen) == ["testvlucht", "tweede vlucht"], \
            "de vluchtnaam staat in het logbestand"
        assert len(recorder.list_flights()) == 2


def test_server_api_eind_tot_eind():
    from http.server import ThreadingHTTPServer
    # Server op een vrije poort, in een thread, met echte HTTP-aanroepen.
    app = server.App()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(app))
    poort = srv.server_address[1]
    draad = threading.Thread(target=srv.serve_forever, daemon=True)
    draad.start()
    basis = "http://127.0.0.1:%d" % poort
    try:
        with urllib.request.urlopen(basis + "/") as r:
            assert "Sauron" in r.read().decode("utf-8"), "dashboard-HTML"
        # XYZ op zoom 15, gecontroleerd tegen de PDOK-WMTS voor de
        # binnenstad van Arnhem en het centrum van Elst.
        for x, y in ((16920, 10825), (16915, 10835)):
            with urllib.request.urlopen(f"{basis}/map/15/{x}/{y}.webp") as r:
                assert r.headers["Content-Type"] == "image/webp"
                assert r.read(12)[8:] == b"WEBP"
        thermisch = sim.make_frame(vlekken=[(20, 8, 250.0, 2.5)])
        drone = {"lat": 52.09, "lon": 4.31,
                 "alt_msl": 25.0, "heading_deg": 90.0}
        # Twee frames: een brand is pas bevestigd na twee metingen, en het
        # tweede frame is een nieuwe meting (identieke frames tellen niet).
        antwoord = None
        for meting_nr in range(2):
            meting = list(thermisch)
            meting[0] += 0.1 * meting_nr
            body = json.dumps({"frame": meting, "drone": drone,
                               "gps_alt_launch": 10.0}).encode("utf-8")
            req = urllib.request.Request(
                basis + "/api/ingest", data=body,
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req) as r:
                antwoord = json.loads(r.read().decode("utf-8"))
        assert antwoord["ok"] and antwoord["n_fires"] == 1
        with urllib.request.urlopen(basis + "/api/state") as r:
            staat = json.loads(r.read().decode("utf-8"))
        assert staat["thermal"]["n_fires"] == 1, "staat bevat de brand"
        assert staat["battery"] is None, "batterij is placeholder (None)"
        assert staat["autonomy"]["enabled"] is False, "autonomie uit"
        assert len(staat["logs"]) >= 1, "brand is gelogd"
        assert staat["last_update"] is not None, "UI kan versheid tonen"
        assert len(staat["log_times"]) == len(staat["logs"]), \
            "tijdstippen horen bij de logregels"
        with urllib.request.urlopen(basis + "/api/frame") as r:
            frame = json.loads(r.read().decode("utf-8"))
        assert len(frame["cells"]) == 768, "frame voor canvas"

        # Meting op de grond (AGL 0): brand melden zonder locatie mag
        # geen serverfout geven (de logregel crashte hier eerder op).
        laag = list(thermisch)
        laag[0] += 0.2
        body2 = json.dumps({
            "frame": laag,
            "drone": {"lat": 52.09, "lon": 4.31,
                      "alt_msl": 10.0, "heading_deg": 90.0},
            "gps_alt_launch": 10.0,
        }).encode("utf-8")
        req2 = urllib.request.Request(basis + "/api/ingest", data=body2,
                                      headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req2) as r:
            antwoord2 = json.loads(r.read().decode("utf-8"))
        assert antwoord2["ok"] and antwoord2["n_fires"] == 1
        assert antwoord2["fires"][0]["hotspot_lat"] is None
        with urllib.request.urlopen(basis + "/api/state") as r:
            staat2 = json.loads(r.read().decode("utf-8"))
        assert staat2["warning"], "locatiewaarschuwing zichtbaar voor de UI"
        assert any("geen locatie" in line for line in staat2["logs"]), \
            "waarschuwing staat ook in het logboek"

        # Nieuwe vlucht: alles leeg, inclusief frame en branden.
        req3 = urllib.request.Request(basis + "/api/new-flight",
                                      data=b"", method="POST")
        with urllib.request.urlopen(req3) as r:
            antwoord3 = json.loads(r.read().decode("utf-8"))
        assert antwoord3["ok"]
        with urllib.request.urlopen(basis + "/api/state") as r:
            staat3 = json.loads(r.read().decode("utf-8"))
        assert staat3["drone"]["lat"] is None
        assert staat3["thermal"]["n_fires"] == 0
        assert staat3["fires"] == []
        assert any("vlucht gestart" in line for line in staat3["logs"])
        with urllib.request.urlopen(basis + "/api/flights") as r:
            vluchten = json.loads(r.read().decode("utf-8"))
        assert vluchten["flights"] == [], "geen recorder = geen bestanden"
    finally:
        srv.shutdown()


def test_note_link_zonder_warmtebeeld():
    # De warmtecamera kan stuk zijn terwijl WiFi en GPS leven. Dan moet het
    # dashboard tóch "verbonden" zijn en de positie/fix tonen; er mag geen
    # frame verzonnen worden.
    app = server.App()
    try:
        assert app.state.last_update is None
        app.note_link(
            link={"latency_ms": 11.0, "ok_pct": 100.0},
            drone={"lat": 52.09, "lon": 4.31, "fix": 0, "sats": 0,
                   "speed_mps": 3.141, "age_s": 0.4},
        )
        staat = app.snapshot()
        assert staat["last_update"] is not None, "link-update = verbonden"
        assert staat["drone"]["lat"] == 52.09
        assert staat["drone"]["fc_sats"] == 0
        assert staat["drone"]["speed_mps"] == 3.141
        assert staat["link"]["latency_ms"] == 11.0
        assert app.frame_payload()["cells"] is None, "geen frame verzinnen"
        assert any("warmtecamera" in line for line in staat["logs"]), \
            "de reden staat in het logboek"
    finally:
        app.close()


def test_gps_aanvullen_uit_status():
    # De firmware zet fix_type ook als de gnssFixOK-bit laag is (live gezien:
    # fix_type 3, satellites 4, location_valid false). Alleen bij
    # location_valid=true mag die fix overgenomen worden; het aantal
    # satellieten is ook zonder fix eerlijk.
    gps = {"data_seen": True, "location_valid": False, "fix": 0, "sats": -1,
           "lat": None, "lon": None}
    geen_fix = {"fix_type": 3, "satellites": 4, "location_valid": False}
    uit = esp32.gps_aanvullen(gps, geen_fix)
    assert uit["fix"] == 0, "geen geldige fix: geen 3D tonen"
    assert uit["sats"] == 4, "satellieten tellen wel"
    assert uit["lat"] is None, "geen coördinaten verzinnen"
    # Met location_valid neemt het dashboard de ruwe UBX-fix over.
    wel = dict(geen_fix, location_valid=True)
    uit = esp32.gps_aanvullen(gps, wel)
    assert uit["fix"] == 3, "ruwe UBX-waarde"
    assert esp32.gps_velden(uit)["fix"] == 3, "schema 2 bewaart UBX fixType"
    # Een echte positie in /api/gps wint van de status.
    echt = {"fix": 2, "sats": 9}
    assert esp32.gps_aanvullen(echt, geen_fix) == echt


def test_geen_verse_gps_wordt_geen_fix():
    # /api/gps geeft fix -1 zodra de laatste update > 2 s oud is. Dat mag de
    # UI niet als "-1" tonen en zeker niet als fix tellen.
    assert esp32.normaliseer_fix(-1) == 0
    assert esp32.gps_velden({"fix": -1, "sats": -1})["fix"] == 0


def test_gps_velden_bewaart_ubx_fix():
    # Schema 2 gebruikt overal de echte UBX-schaal: 2 = 2D, 3 = 3D.
    assert esp32.gps_velden({"fix": 3})["fix"] == 3
    assert esp32.gps_velden({"fix": "2"})["fix"] == 2
    assert esp32.gps_velden({"fix": 3}, normaliseer=True)["fix"] == 2
    assert esp32.gps_velden({"age_ms": 250})["age_s"] == 0.25
    assert esp32.gps_velden(None) == {}


def test_kaartpositie_bewaart_precisie_en_verloopt_zonder_warmtebeeld():
    app = server.App()
    gps = {"lat": 51.9097713, "lon": 5.8273376, "fix": 3,
           "age_ms": 1200, "h_acc_m": 2.7}
    try:
        velden = esp32.gps_velden(gps, cache_age_s=0.5)
        app.note_link(drone=velden)
        d = app.snapshot()["drone"]
        assert (d["lat"], d["lon"]) == (gps["lat"], gps["lon"])
        assert d["gps_age_s"] == 1.7
        assert 0 < d["position_ttl_s"] <= DEFAULT.max_position_age_s - 1.7
        app.state.last_update -= 2
        assert app.snapshot()["drone"]["position_ttl_s"] == 0
        app.note_link(drone=esp32.gps_velden(dict(gps, location_valid=False)))
        d = app.snapshot()["drone"]
        assert d["lat"] is None and d["lon"] is None
        app.note_link(drone={"lat": 51.99, "fix": 3})
        assert app.snapshot()["drone"]["lon"] is None
        assert app.snapshot()["drone"]["position_accuracy_m"] is None
    finally:
        app.close()


def test_kaartpositie_combineert_geen_halve_gps_metingen():
    frame = sim.make_frame()
    gps = {"lat": 51.9097713, "lon": 5.8273376, "age_s": 4.0, "fix": 3}
    d = esp32.parse_data({"frame": frame, "drone": {"lon": 5.91, "age_s": 0}}, gps)["drone"]
    assert (d["lat"], d["lon"], d["age_s"]) == (gps["lat"], gps["lon"], 4.0)
    nieuw = {"lat": 51.9851787, "lon": 5.8987654, "age_s": 0.125}
    d = esp32.parse_data({"frame": frame, "drone": nieuw}, gps)["drone"]
    assert (d["lat"], d["lon"], d["age_s"]) == (nieuw["lat"], nieuw["lon"], 0.125)


def test_gps_onzekerheid_en_heading_blokkeren_locatie():
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.0)])
    slecht = pipeline.detect_event(
        frame, 52.09, 4.31, 90.0, 25.0, 10.0, gps_fix=3,
        horizontal_accuracy_m=18.0,
    )
    assert slecht["fires"][0]["hotspot_lat"] is None
    assert "GPS-onzekerheid" in slecht["location_warning"]

    geen_hacc = pipeline.detect_event(
        frame, 52.09, 4.31, 90.0, 25.0, 10.0, gps_fix=3,
        heading_accuracy_deg=2.0,
    )
    assert geen_hacc["fires"][0]["hotspot_lat"] is None
    assert "hAcc" in geen_hacc["location_warning"]

    geen_heading = pipeline.detect_event(
        frame, 52.09, 4.31, None, 25.0, 10.0, gps_fix=3,
        horizontal_accuracy_m=1.5, heading_accuracy_deg=2.0,
    )
    assert geen_heading["fires"][0]["hotspot_lat"] is None
    assert "heading" in geen_heading["location_warning"]

    geen_heading_acc = pipeline.detect_event(
        frame, 52.09, 4.31, 90.0, 25.0, 10.0, gps_fix=3,
        horizontal_accuracy_m=1.5,
    )
    assert geen_heading_acc["fires"][0]["hotspot_lat"] is None
    assert "heading-onzekerheid" in geen_heading_acc["location_warning"]


def test_state_log_is_ringbuffer():
    st = state.State()
    for i in range(70):
        st.add_log("regel %d" % i)
    assert len(st._logs) == 50, "max 50 regels bewaard"
    assert st._logs[-1] == "regel 69"


def test_dode_pixels_worden_geen_brand():
    # De MLX90640 heeft altijd een paar dode pixels (en een mislukte
    # I2C-read geeft uitschieters). Drie naast elkaar liggende kapotte
    # cellen mogen nooit als brand met coördinaten doorgaan. 565 C is de
    # waarde die op 30 okt in het echt als "brand" doorkwam; 1200 C is de
    # klassieke I2C-flard.
    for waarde in (565.0, 1200.0):
        frame = sim.make_frame()
        for x, y in ((10, 10), (11, 10), (10, 11)):
            frame[y * DEFAULT.width + x] = waarde
        ambient, _, hotspots = thermal.find_hotspots(frame)
        assert ambient < 25.0, "kapotte cellen mogen de mediaan niet opblazen"
        assert hotspots == [], "dode pixels horen geen hotspot te zijn"

        # Ook het canvas krijgt de opgeschoonde waarden: anders schaalt de
        # kleurenkaart op 1200 C en lijkt de rest van het veld ijs.
        schoon = thermal.sanitize_frame(frame)
        assert max(schoon) < 100.0, "uitschieter is vervangen door de mediaan"
        assert len(schoon) == DEFAULT.width * DEFAULT.height

    # Een echte brand naast een dood pixel blijft gewoon gevonden worden.
    frame = sim.make_frame()
    frame[0] = 1200.0
    frame[20 * DEFAULT.width + 20] = 250.0
    frame[19 * DEFAULT.width + 20] = 180.0
    frame[20 * DEFAULT.width + 21] = 150.0
    _, _, hotspots = thermal.find_hotspots(frame)
    assert len(hotspots) == 1, "echte brand blijft zichtbaar"


def test_zwakke_fix_geeft_geen_locatie():
    # fix 0/1 = geen betrouwbare 3D-positie. De brand moet wel gemeld
    # worden, maar zonder verzonnen coördinaten.
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.0)])
    for fix in (0, 1, 2, 5):
        r = pipeline.detect_event(frame, 52.09, 4.31, 90.0, 25.0, 10.0,
                                  gps_fix=fix)
        assert r["n_fires"] == 1
        assert r["fires"][0]["hotspot_lat"] is None
        assert "fix" in r["location_warning"]
    # Met een 3D-fix komt de locatie gewoon terug.
    r = pipeline.detect_event(
        frame, 52.09, 4.31, 90.0, 25.0, 10.0, gps_fix=3,
        horizontal_accuracy_m=1.5, heading_accuracy_deg=2.0,
    )
    assert r["fires"][0]["hotspot_lat"] is not None


def test_ongeldige_positie_geeft_geen_locatie():
    # Zonder fix stuurt de firmware vaak 0.0/0.0: geldige getallen, maar
    # geen positie. Die mag nooit coördinaten bij de Gulf of Guinea geven.
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.0)])
    r = pipeline.detect_event(frame, 0.0, 0.0, 90.0, 25.0, 10.0)
    assert r["fires"][0]["hotspot_lat"] is None
    assert r["location_warning"], "operator krijgt uitleg"


def test_ontbrekende_hoogte_is_geen_crash():
    # Een packet zonder GPS-hoogte mag de frame niet weggooien: de
    # detectie werkt door, alleen de locatie ontbreekt.
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.0)])
    r = pipeline.detect_event(frame, 52.09, 4.31, 90.0, None, None)
    assert r["n_fires"] == 1
    assert r["agl_m"] is None and r["height_warning"] is None
    assert r["fires"][0]["hotspot_lat"] is None
    assert "hoogte" in r["location_warning"]


def test_ingest_tolerant_voor_firmware_verschillen():
    # De firmware is van een teamgenoot en gaat morgen voor het eerst
    # live: kleine naamverschillen en een genest frame mogen geen 400 zijn.
    app = server.App()
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.5)])
    genest = [frame[r * 32:(r + 1) * 32] for r in range(24)]

    # Geen lanceerhoogte, andere veldnamen, genest frame.
    uit = app.ingest_body({
        "temps": genest,
        "drone": {"latitude": 52.09, "longitude": 4.31,
                  "alt": 25.0, "yaw": 90.0, "fix": 3},
    })
    assert len(uit["fires"]) == 1, "frame is verwerkt, niet geweigerd"
    assert uit["n_fires"] == 0, "nog niet bevestigd na één frame"
    assert uit["fires"][0]["hotspot_lat"] is None, "zonder hoogte geen locatie"
    assert any("lanceerhoogte" in regel for regel in app.state._logs)

    # Tweede frame mét hoogte: nu wel coördinaten.
    uit = app.ingest_body({
        "frame": _ander(frame), "gps_alt_launch": 10.0,
        "drone": {"lat": 52.09, "lon": 4.31, "alt_msl": 25.0,
                  "heading_deg": 90.0, "heading_acc_deg": 2.0,
                  "h_acc_m": 1.5, "fix": 3},
    })
    assert uit["fires"][0]["hotspot_lat"] is not None

    # Derde frame zonder hoogte: de eerder ontvangen waarde wordt hergebruikt.
    uit = app.ingest_body({
        "frame": _ander(frame, 0.2),
        "drone": {"lat": 52.09, "lon": 4.31, "alt_msl": 25.0,
                  "heading_deg": 90.0, "heading_acc_deg": 2.0,
                  "h_acc_m": 1.5, "fix": 3},
    })
    assert uit["fires"][0]["hotspot_lat"] is not None


def test_server_logt_afgewezen_ingest():
    # Zonder deze melding zie je in het veld alleen "niet verbonden"
    # terwijl de ESP32 intussen 400's staat te vangen.
    from http.server import ThreadingHTTPServer
    from urllib.error import HTTPError

    app = server.App()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(app))
    draad = threading.Thread(target=srv.serve_forever, daemon=True)
    draad.start()
    basis = "http://127.0.0.1:%d" % srv.server_address[1]
    try:
        req = urllib.request.Request(basis + "/api/ingest",
                                     data=b'{"drone": {}}',
                                     headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req)
            raise SystemExit("FAIL: ingest zonder frame moet 400 geven")
        except HTTPError as fout:
            assert fout.code == 400
        with urllib.request.urlopen(basis + "/api/state") as r:
            staat = json.loads(r.read().decode("utf-8"))
        assert any("ingest afgewezen" in regel for regel in staat["logs"]), \
            "afwijzing staat in het logboek"
    finally:
        srv.shutdown()


def test_capture_bewaart_ruwe_frames():
    with tempfile.TemporaryDirectory() as map_naam:
        recorder = FlightRecorder(map_naam, capture_frames=True)
        app = server.App(recorder=recorder)
        app.start_flight("capture")
        app.ingest(sim.make_frame(vlekken=[(20, 8, 250.0, 2.5)]),
                   {"lat": 52.09, "lon": 4.31, "alt_msl": 25.0,
                    "heading_deg": 90.0, "fix": 3}, 10.0)
        app.close()
        pad = Path(map_naam) / recorder.list_flights()[0]["name"]
        frames = replay.load_frames(str(pad))
        assert len(frames) == 1, "ingest-regel met cells is leesbaar"
        assert len(frames[0]) == 768
        assert replay.tel_buiten_bereik(frames[0]) == 0


def test_esp32_contract_van_de_firmware():
    # Exact het antwoord van de firmware in "Info from esp PWS (temporary)":
    # UBX fixType, JSON-null voor dode pixels, en gps_alt_launch die nooit
    # wordt meegestuurd (sauronSetLaunchMsl wordt niet aangeroepen).
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.5)])
    frame[400] = None
    data = {
        "thermal_available": True,
        "frame": frame,
        "thermal": {"min_c": 12.0, "max_c": 85.0,
                    "hotspot": {"x": 20, "y": 8}},
        "drone": {"lat": 52.09, "lon": 4.31, "alt_msl": 25.0,
                  "heading_deg": 90.0, "fix": 3, "sats": 12, "hdop": 0.9},
    }
    gps = {"data_seen": True, "location_valid": True, "lat": 52.09,
           "lon": 4.31, "alt_msl": 25.0, "heading_deg": 90.0,
           "heading_source": "course", "heading_acc_deg": 2.5,
           "speed_mps": 2.0, "speed_acc_mps": 0.05,
           "h_acc_m": 1.4, "v_acc_m": 2.8, "pdop": 1.2,
           "fix": 3, "sats": 12, "hdop": None, "age_ms": 80}

    body = esp32.parse_data(data, gps)
    assert body is not None, "null-cel mag het frame niet weggooien"
    assert body["drone"]["fix"] == 3, "schema 2 bewaart UBX 3D-fix"
    assert body["drone"]["speed_mps"] == 2.0
    assert body["drone"]["h_acc_m"] == 1.4
    assert body["drone"]["age_s"] == 0.08

    app = server.App()
    # Eerste 3D-fix = lanceerpunt: AGL 0, dus nog geen coördinaten. Eén
    # frame is nog niet genoeg: de track blijft "verdacht".
    uit = app.ingest_body(body)
    assert app.snapshot()["drone"]["speed_mps"] == 2.0
    assert app.snapshot()["drone"]["position_accuracy_m"] == 1.4
    assert app.snapshot()["drone"]["fc_pdop"] == 1.2
    assert len(uit["fires"]) == 1
    assert uit["n_fires"] == 0
    assert uit["fires"][0]["confirmed"] is False
    assert uit["agl_m"] == 0.0
    assert any("lanceerhoogte automatisch" in regel
               for regel in app.state._logs)

    # Tweede frame met dezelfde vlek: nu pas bevestigd.
    uit = app.ingest_body(dict(body, frame=_ander(body["frame"])))
    assert uit["n_fires"] == 1

    # Tien meter hoger: dezelfde brand krijgt nu wel coördinaten.
    hoger = dict(data, drone=dict(data["drone"], alt_msl=35.0),
                 frame=_ander(data["frame"], 0.2))
    uit = app.ingest_body(esp32.parse_data(hoger, dict(gps, alt_msl=35.0)))
    assert uit["agl_m"] == 10.0
    assert uit["fires"][0]["hotspot_lat"] is not None

    # 2D-fix (UBX fixType 2) heeft geen bruikbare hoogte: geen coördinaten.
    twee_d = dict(data, drone=dict(data["drone"], fix=2, alt_msl=35.0),
                  frame=_ander(data["frame"], 0.3))
    uit = app.ingest_body(
        esp32.parse_data(twee_d, dict(gps, fix=2, alt_msl=35.0)))
    assert uit["fires"][0]["hotspot_lat"] is None
    assert "fix" in uit["location_warning"]


def test_firmware_nav_pvt_contract_blijft_gelijk_met_dashboard():
    root = Path(__file__).resolve().parent.parent
    ino = (root / "firmware" / "integrated" /
           "CameraWebServer_integrated.ino").read_text(encoding="utf-8")
    poster = (root / "firmware" / "integrated" /
              "sauron_poster.h").read_text(encoding="utf-8")

    # Offsets uit UBX NAV-PVT. Vooral +76 is pDOP, niet HDOP.
    for regel in (
        "horizontalAccuracyMm = gpsUbxU32(payload + 40)",
        "verticalAccuracyMm = gpsUbxU32(payload + 44)",
        "groundSpeedMmS = gpsUbxI32(payload + 60)",
        "speedAccuracyMmS = gpsUbxU32(payload + 68)",
        "headingAccuracyE5 = gpsUbxU32(payload + 72)",
        "pdopHundredths = gpsUbxU16(payload + 76)",
        "gpsState.fixType == 3 || gpsState.fixType == 4",
    ):
        assert regel in ino, regel
    assert "hdopHundredths" not in ino
    assert "\\\"schema_version\\\":2" in poster
    for veld in ("h_acc_m", "v_acc_m", "speed_acc_mps",
                 "heading_acc_deg", "pdop", "age_ms"):
        assert veld in poster, veld


def test_branddetectie_met_echte_sensorwaarden():
    # Realistische MLX90640-waarden: een veld op 27 C met een vlek van 95 C
    # over 2x2 cellen. Dat moet een brand zijn (>= 90 C en >= 45 C boven de
    # omgeving); een steen van 65 C hooguit verdacht.
    cfg = DEFAULT
    frame = [27.0] * 768
    for y in (10, 11):
        for x in (16, 17):
            frame[y * 32 + x] = 95.0
    ambient, threshold, hotspots = thermal.find_hotspots(frame, cfg)
    assert len(hotspots) == 1, "één vlek, één hotspot"
    assert hotspots[0]["max_temp"] == 95.0
    assert hotspots[0]["area"] == 4
    assert threshold > ambient
    oordeel = classify.classify_hotspot(hotspots[0], ambient, cfg)
    assert oordeel["level"] == "fire", oordeel
    assert oordeel["delta_t"] == 68.0
    steen = dict(hotspots[0], max_temp=65.0)
    assert classify.classify_hotspot(steen, ambient, cfg)["level"] == "suspect"


def test_vastgelopen_frame_bevestigt_geen_brand():
    # Een sensor die hetzelfde frame blijft herhalen mag nooit een brand
    # bevestigen — twee identieke beelden zijn geen twee metingen — en de
    # operator moet zien dat het beeld vastzit.
    app = server.App()
    drone = {"lat": 52.09, "lon": 4.31, "alt_msl": 25.0,
             "heading_deg": 90.0, "fix": 3}
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.0)])
    app.ingest(list(frame), drone, 10.0)
    for _ in range(12):
        app.ingest(list(frame), drone, 10.0)
    staat = app.snapshot()
    assert staat["thermal"]["n_fires"] == 0, "identieke frames bevestigen niets"
    assert "vastgelopen" in (staat["warning"] or ""), staat["warning"]
    # Eén écht nieuwe meting (heter) bevestigt de brand wel.
    heter = list(frame)
    heter[8 * 32 + 20] += 5.0
    app.ingest(heter, drone, 10.0)
    staat = app.snapshot()
    assert staat["thermal"]["n_fires"] == 1, staat["thermal"]


def test_spiegel_frame_x():
    # Oriëntatie op één plek: kolom x wordt 31 - x, rijen blijven staan.
    assert esp32.spiegel_frame_x(list(range(6)), 3, 2) == [2, 1, 0, 5, 4, 3]
    frame = list(range(768))
    gespiegeld = esp32.spiegel_frame_x(frame)
    assert gespiegeld[0] == 31 and gespiegeld[31] == 0
    assert gespiegeld[32] == 63, "rij 1 begint weer links"
    assert esp32.spiegel_frame_x(gespiegeld) == frame, "twee keer = origineel"
    assert esp32.spiegel_frame_y(list(range(6)), 3, 2) == [3, 4, 5, 0, 1, 2]
    assert esp32.spiegel_frame_y(esp32.spiegel_frame_y(frame)) == frame


def test_firmware_json_met_fix_geeft_coordinaten():
    # Precies zoals de ESP32 het stuurt zodra de GPS een positie heeft:
    # /api/data met frame + thermal + drone en /api/gps met dezelfde velden.
    app = server.App()
    frame = sim.make_frame(vlekken=[(4, 12, 260.0, 2.0)])  # links van midden
    drone = {"lat": 52.09, "lon": 4.31, "alt_msl": 45.0,
             "heading_deg": 0.0, "heading_source": "course",
             "heading_acc_deg": 2.0, "speed_mps": 2.0,
             "h_acc_m": 1.5, "v_acc_m": 3.0, "pdop": 1.2,
             "fix": 3, "sats": 12, "hdop": 0.8}
    data = {"frame": frame, "thermal_available": True,
            "thermal": {"min_c": 24.0, "max_c": 260.0, "fire": True,
                        "hotspot": {"x": 4, "y": 12}},
            "drone": dict(drone)}
    gps = dict(drone, data_seen=True, location_valid=True)

    # Eerste meting op lanceerhoogte: 45 m MSL wordt het lanceerpunt, dus
    # AGL 0 en nog geen coördinaten. Dat is correct gedrag, geen fout.
    uit = app.ingest_body(esp32.parse_data(data, gps))
    assert app._launch_alt == 45.0, "eerste 3D-fix zet het lanceerpunt"
    # Eén meting is nog geen bevestigde brand: verdacht, geen vuur.
    assert uit["n_suspects"] == 1 and uit["n_fires"] == 0, uit["fires"]
    assert uit["fires"][0]["hotspot_lat"] is None
    assert "AGL" in uit["location_warning"]

    # Klim naar 60 m MSL (AGL 15) met een nieuwe meting: nu wél coördinaten.
    hoger = dict(drone, alt_msl=60.0)
    frame2 = list(frame)
    frame2[12 * 32 + 4] += 1.0
    data2 = dict(data, frame=frame2, drone=hoger)
    uit2 = app.ingest_body(esp32.parse_data(data2, dict(gps, alt_msl=60.0)))
    assert uit2["n_fires"] == 1, "tweede meting bevestigt de brand"
    brand = uit2["fires"][0]
    assert brand["hotspot_lat"] is not None, uit2["location_warning"]
    assert abs(uit2["agl_m"] - 15.0) < 1e-6, uit2["agl_m"]
    # Pixel links van het midden bij heading 0 ligt westelijk van de drone.
    assert brand["hotspot_lon"] < 4.31, brand["hotspot_lon"]
    assert abs(brand["hotspot_lat"] - 52.09) < 1e-4
    assert 0.0 < brand["afstand_m"] < 25.0, brand["afstand_m"]

    # De staat gebruikt dezelfde UBX-schaal als firmware en dashboard.
    snap = app.snapshot()
    assert snap["drone"]["fc_fix"] == 3, snap["drone"]
    assert snap["drone"]["fc_sats"] == 12


def test_hete_enkele_pixel_is_geen_ruis():
    # Op 30 m is één pixel ~2,6 x 1,9 m: een vlam die kleiner is levert één
    # cel van honderden graden. Die mag niet als ruis verdwijnen.
    frame = [27.0] * 768
    frame[10 * 32 + 16] = 250.0
    ambient, _thr, hotspots = thermal.find_hotspots(frame, DEFAULT)
    assert len(hotspots) == 1, "hete cel telt mee"
    assert hotspots[0]["area"] == 1
    oordeel = classify.classify_hotspot(hotspots[0], ambient, DEFAULT)
    assert oordeel["level"] == "fire", oordeel
    # Klein én lauw (dode pixel, reflectie): nog steeds geen hotspot.
    lauw = [27.0] * 768
    lauw[10 * 32 + 16] = 70.0
    _amb, _thr, geen = thermal.find_hotspots(lauw, DEFAULT)
    assert geen == [], geen


def test_autonomie_stub_is_uit():
    advies = autonomy.suggest_action(state.State())
    assert advies["enabled"] is False, "stub meldt zichzelf als uit"
    assert advies["action"] == "hold", "veilige default: hold"


def test_bevestiging_filtert_eenmalige_uitschieter():
    # Eén frame met een hete vlek is nog geen brand: pas als dezelfde plek
    # in twee opeenvolgende frames heet is, telt hij als bevestigd. Zo
    # verdwijnen losse sensorflarden uit het waarschuwingsbeeld.
    tracker = FireTracker()
    tracker.update([_brand()], now=0.0)
    _, events = tracker.update([], now=1.0)
    assert events == []
    uit, events = tracker.update([], now=3.0)
    assert [e["type"] for e in events] == ["lost"]
    assert uit[0]["confirmed"] is False


def test_onwaarschijnlijke_omgeving_geeft_geen_brand():
    # Log 30 okt: de sensor was niet op temperatuur (mediaan 486 C) en de
    # laptop meldde 137 branden in één vlucht. Zo'n frame is onbruikbaar:
    # waarschuwen, geen alarmering, en de hotspots blijven als diagnose.
    frame = [400.0] * 768
    frame[100] = 560.0
    r = pipeline.detect_event(frame, 52.09, 4.31, 90.0, 25.0, 10.0)
    assert r["sensor_warning"], "operator krijgt uitleg over de sensor"
    assert r["n_fires"] == 0, "geen branden uit een onbruikbaar frame"

    # Ook een vlek van brandformaat in een onbruikbaar frame (mediaan 80 C:
    # sensor niet op temperatuur) wordt niet als brand gemeld. De vlek
    # blijft wel als hotspot zichtbaar voor de diagnose.
    warm = [80.0] * 768
    for x, y in ((10, 10), (11, 10), (10, 11), (11, 11)):
        warm[y * DEFAULT.width + x] = 150.0
    r = pipeline.detect_event(warm, 52.09, 4.31, 90.0, 25.0, 10.0)
    assert r["sensor_warning"]
    assert r["n_fires"] == 0
    assert r["hotspots"], "de vlek blijft zichtbaar als diagnose"


def test_verdachte_track_telt_niet_als_brand():
    app = server.App()
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.5)])
    drone = {"lat": 52.09, "lon": 4.31, "alt_msl": 25.0,
             "heading_deg": 90.0, "fix": 3}
    uit = app.ingest(frame, drone, 10.0)
    assert uit["fires"][0]["confirmed"] is False
    assert uit["n_fires"] == 0
    assert uit["n_suspects"] == 1
    assert app.snapshot()["thermal"]["n_fires"] == 0
    app.close()


def test_frame_sequentie_loopt_op():
    # De UI tekent alleen nieuwe frames en toont de leeftijd van het beeld.
    app = server.App()
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.5)])
    drone = {"lat": 52.09, "lon": 4.31, "alt_msl": 25.0,
             "heading_deg": 90.0, "fix": 3}
    app.ingest(frame, drone, 10.0)
    app.ingest(frame, drone, 10.0)
    payload = app.frame_payload()
    assert payload["seq"] == 2
    assert payload["t"] is not None
    assert app.snapshot()["frame"]["seq"] == 2
    assert len(payload["cells"]) == 768
    app.close()


def test_identiek_frame_telt_niet_als_meting():
    # Een bevroren sensorread of een dubbel afgeleverd antwoord stuurt exact
    # dezelfde 768 waarden. Dat is geen tweede meting: een brand mag daar
    # niet door bevestigd worden.
    app = server.App()
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.5)])
    drone = {"lat": 52.09, "lon": 4.31, "alt_msl": 25.0,
             "heading_deg": 90.0, "fix": 3}
    eerste = app.ingest(frame, drone, 10.0)
    tweede = app.ingest(list(frame), drone, 10.0)
    assert eerste["duplicate"] is False
    assert tweede["duplicate"] is True
    assert tweede["n_fires"] == 0, "identiek frame bevestigt niets"
    assert tweede["n_suspects"] == 1
    assert any("identiek frame" in regel for regel in app.state._logs)
    app.close()


def test_oude_positie_geeft_geen_coordinaten():
    # /api/gps valt weg terwijl het warmtebeeld doorkomt: de laatst bekende
    # positie mag geen coördinaten meer opleveren (die kloppen niet meer).
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.0)])
    r = pipeline.detect_event(frame, 52.09, 4.31, 90.0, 25.0, 10.0,
                              gps_fix=3, position_age_s=12.0)
    assert r["n_fires"] == 1, "de brand zelf wordt nog steeds gemeld"
    assert r["fires"][0]["hotspot_lat"] is None
    assert "oud" in r["location_warning"]

    # Verse positie: wel coördinaten.
    r = pipeline.detect_event(
        frame, 52.09, 4.31, 90.0, 25.0, 10.0,
        gps_fix=3, position_age_s=0.4,
        horizontal_accuracy_m=1.5, heading_accuracy_deg=2.0,
    )
    assert r["fires"][0]["hotspot_lat"] is not None


def test_verse_drone_wint_van_oude_gps():
    # /api/data levert per frame een verse positie, /api/gps maar 1 Hz. De
    # verse moet winnen, anders rekent het dashboard met een oude positie.
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.5)])
    data = {"frame": frame,
            "drone": {"lat": 52.10, "lon": 4.32, "alt_msl": 30.0,
                      "heading_deg": 10.0, "fix": 3}}
    gps = {"lat": 52.09, "lon": 4.31, "alt_msl": 25.0}
    body = esp32.parse_data(data, gps)
    assert body["drone"]["lat"] == 52.10
    assert body["drone"]["alt_msl"] == 30.0
    # Zonder per-frame-drone vult /api/gps de positie.
    body = esp32.parse_data({"frame": frame}, gps)
    assert body["drone"]["lat"] == 52.09


def test_afgekapt_frame_is_geen_meting():
    # Een half antwoord mag geen ingest of een halve detectie worden: de
    # poll-lus vraagt het frame dan gewoon opnieuw.
    assert esp32.parse_data({"frame": [22.0] * 700}) is None
    assert esp32.parse_data({"frame": [22.0] * 768}) is not None


def test_lokale_sprong_detecteert_vlam_op_hoogte():
    # Velddata 11 nov 14:50: een echte brand stond 25 s lang op 45-66 C
    # (+38..+59 boven de omgeving) en werd pas "brand" toen de drone laag
    # genoeg hing. De ring naast de vlam is grond van 8 C: +47 C lokaal is
    # een vlam, ook al haalt hij de globale +60 C niet.
    oordeel = classify.classify_hotspot(
        {"max_temp": 53.0, "area": 5, "local_delta": 45.0,
         "core_contrast": 9.0}, 8.0)
    assert oordeel["is_fire"], oordeel
    assert oordeel["reasons"]["lokale_sprong"] is True
    assert oordeel["reasons"]["sprong_boven_omgeving"] is False


def test_steen_met_vlakke_kern_blijft_verdacht():
    # Zelfde absolute waarde en lokale sprong, maar een vlakke vlek: dat
    # is een zonverwarmde steen of dakpan, geen vlam.
    oordeel = classify.classify_hotspot(
        {"max_temp": 64.0, "area": 9, "local_delta": 48.0,
         "core_contrast": 2.0}, 20.0)
    assert not oordeel["is_fire"], oordeel
    assert oordeel["level"] == "suspect"


def test_vlam_op_afstand_met_klein_contrast_is_brand():
    # Vlucht 12 nov 12:25 ("Binnen Lab 1"): één warmtebron, dichtbij 312 C,
    # op enkele meters 43-66 C bij een ring van 21-23 C. Frames als 47.9 C
    # (sprong 25.7 C, 5 cellen, hete kern 6.5 C) bleven "ruis" en de bron
    # stond 20 s lang ongemeld in beeld. Zo'n vlek is dezelfde vlam.
    oordeel = classify.classify_hotspot(
        {"max_temp": 47.9, "area": 5, "local_delta": 25.7,
         "core_contrast": 6.5}, 22.3)
    assert oordeel["is_fire"], oordeel
    assert oordeel["reasons"]["lokale_contrast"] is True
    assert oordeel["reasons"]["sprong_boven_omgeving"] is False

    # De vlakke rand van dezelfde bron (geen hete kern) blijft ruis: dit is
    # de wazige overgang, geen vlam.
    vlak = classify.classify_hotspot(
        {"max_temp": 43.6, "area": 3, "local_delta": 21.6,
         "core_contrast": 3.4}, 22.0)
    assert vlak["level"] == "noise", vlak


def test_twee_cellen_met_contrast_is_een_hotspot():
    # Zelfde vlucht: op afstand werd de bron 1-2 cellen. Die viel buiten de
    # hotspotlijst (min_area_pixels = 3) en werd dus nooit beoordeeld.
    frame = [22.0] * (DEFAULT.width * DEFAULT.height)
    for x in (14, 15):
        frame[10 * DEFAULT.width + x] = 48.0
    _, _, hotspots = thermal.find_hotspots(frame)
    assert len(hotspots) == 1, hotspots
    assert hotspots[0]["area"] == 2
    assert classify.classify_hotspot(hotspots[0], 22.0)["is_fire"]


def test_aanhoudende_zwakke_bron_wordt_een_brand():
    # Vlucht 12 nov 12:36 ("Binnen Lab 2"): één bron bleef 80 van de 122 s
    # in beeld zonder één hotspot, omdat de heetste cel onder ambient + 12 C
    # bleef. Zo'n bron blijft wél secondenlang op dezelfde cellen warm. Na
    # een paar frames is dat een brand, ook bij +8 C.
    # Zwakke bronnen krijgen deze gevoeligheid alleen bij bekende hoogte.
    cfg = DEFAULT.for_agl(30.0)
    mem = persistence.HeatMemory(cfg)
    frames = [sim.make_frame(ambient=22.0, vlekken=[(16, 12, 30.0, 1.2)],
                             ruis=0.3, seed=i + 1) for i in range(12)]
    _, _, eerste = thermal.find_hotspots(frames[0], DEFAULT,
                                         mem.observe(frames[0]))
    # Het frame mag nu wel een gewone hotspot geven (de drempel ligt lager),
    # maar nog geen AANHOUDENDE bron: daar zijn meerdere frames voor nodig.
    assert not [h for h in eerste if h.get("persistent")], \
        "één frame is nog geen aanhoudende bron"
    oordeel = None
    for frame in frames[1:]:
        ambient, _, hotspots = thermal.find_hotspots(frame, DEFAULT,
                                                     mem.observe(frame))
        for hotspot in hotspots:
            if hotspot.get("persistent"):
                oordeel = classify.classify_hotspot(hotspot, ambient, cfg)
                break
        if oordeel and oordeel["is_fire"]:
            break
    assert oordeel and oordeel["is_fire"], oordeel
    assert oordeel["reasons"]["aanhoudend"] is True


def test_verspringende_warmte_wordt_geen_aanhoudende_bron():
    # Een reflectie of zonnevlek die per frame van cel verspringt is geen
    # bron: alleen warmte die op DEZELFDE cel blijft staan telt.
    mem = persistence.HeatMemory()
    for i in range(15):
        frame = sim.make_frame(ambient=22.0,
                               vlekken=[(4 + (i % 12), 12, 32.0, 0.8)],
                               ruis=0.2, seed=i)
        _, _, hotspots = thermal.find_hotspots(frame, DEFAULT,
                                               mem.observe(frame))
        assert not [h for h in hotspots if h.get("persistent")], (i, hotspots)


def test_groot_aanhoudend_vlak_is_geen_puntbron():
    # Een warme vloer is groot en blijft warm, maar is geen vlam: de
    # gevoelige baan slaat hem over (area > candidate_max_area_cells).
    mem = persistence.HeatMemory()
    basis = [22.0] * (DEFAULT.width * DEFAULT.height)
    for y in range(6, 18):
        for x in range(4, 28):
            basis[y * DEFAULT.width + x] = 28.0
    for i in range(10):
        frame = list(basis)
        frame[0] = 22.0 + i * 0.01  # niet identiek: telt als nieuwe meting
        _, _, hotspots = thermal.find_hotspots(frame, DEFAULT,
                                               mem.observe(frame))
        assert not [h for h in hotspots if h.get("persistent")], hotspots


def test_aanhoudend_zonder_lokaal_contrast_is_geen_brand():
    # Een radiator of warme muur is aanhoudend, maar overal even warm: geen
    # lokale sprong, dus geen melding.
    oordeel = classify.classify_hotspot(
        {"max_temp": 30.4, "area": 2, "local_delta": 1.5,
         "core_contrast": 0.5, "persistent": True}, 22.0)
    assert not oordeel["is_fire"], oordeel
    assert oordeel["reasons"]["aanhoudend"] is False


def test_hoogte_bepaalt_hoeveel_cellen_een_puntbron_mag_hebben():
    # Op hoogte beslaat dezelfde brand minder cellen: boven die grens is
    # het een warm oppervlak. Zonder hoogte geldt de vaste bovengrens.
    assert geo.flame_cell_cap(None) == DEFAULT.candidate_max_area_cells
    dichtbij = geo.flame_cell_cap(5.0)
    veraf = geo.flame_cell_cap(30.0)
    assert dichtbij > veraf, (dichtbij, veraf)
    assert veraf >= 4
    assert dichtbij <= DEFAULT.candidate_max_area_cells


def test_verspreide_hete_cellen_worden_een_vlam():
    # Log 15:35: één vlam op hoogte kwam binnen als drie losse cellen
    # (328/185/79 C) met koude cellen ertussen. Die horen bij elkaar; als
    # losse blobs verdwenen ze elk na één frame en werden nooit bevestigd.
    frame = sim.make_frame(ambient=8.0, ruis=0.2)
    for x, y, temp in ((4, 7, 328.7), (6, 7, 79.3), (8, 7, 185.0)):
        frame[y * DEFAULT.width + x] = temp
    _, _, hotspots = thermal.find_hotspots(frame)
    assert len(hotspots) == 1, hotspots
    assert hotspots[0]["area"] >= 3


def test_groot_warm_vlak_is_geen_vlam():
    # Een dak of asfaltveld is zelf groot: de ring eromheen is net zo warm,
    # dus de lokale sprong is klein. De globale mediaan zou hier juist een
    # groot verschil zien.
    frame = [40.0] * (DEFAULT.width * DEFAULT.height)
    for y in range(8, 16):
        for x in range(8, 24):
            frame[y * DEFAULT.width + x] = 55.0
    _, _, hotspots = thermal.find_hotspots(frame)
    assert hotspots, "het warme vlak is heter dan de drempel"
    oordeel = classify.classify_hotspot(hotspots[0], 25.0)
    assert not oordeel["is_fire"], oordeel


def test_agl_referentie_negeert_gps_ruis():
    # Het lanceerpunt mag door GPS-ruis tijdens de vlucht niet verschuiven.
    ref = geo.HeightReference()
    for alt in (3.9, -0.4, -2.5, -2.4, -2.5, -2.5, -2.5):
        agl = ref.update(alt)
    assert ref.ground == 3.9, ref.ground
    for _ in range(7):
        agl = ref.update(6.3)
    assert abs(agl - 2.4) < 0.001, agl
    ref.update(-20.0)
    assert ref.ground == 3.9, ref.ground


def test_vlam_op_hoogte_krijgt_coordinaten():
    # Kleine vlam (één cel) op 15 m AGL: moet brand zijn én coördinaten
    # krijgen. Dit is de combinatie die in de vlucht van 15:26 ontbrak.
    frame = sim.make_frame(ambient=8.0, vlekken=[(20, 8, 58.0, 1.2)])
    r = pipeline.detect_event(
        frame, 52.09, 4.31, 0.0, 20.0, 5.0, gps_fix=3,
        horizontal_accuracy_m=1.5, heading_accuracy_deg=2.0,
    )
    assert r["n_fires"] == 1, r["hotspots"]
    brand = r["fires"][0]
    assert brand["hotspot_lat"] is not None
    assert brand["local_delta"] >= 45.0
    assert brand["hoogte_m"] == 15.0
    assert brand["afstand_drone_m"] >= brand["hoogte_m"]
    schatting = brand["bron_temperatuur_schatting"]
    assert schatting["laag_c"] < schatting["hoog_c"]


def test_reset_altitude_legt_huidige_gps_als_nul():
    app = server.App()
    try:
        app.note_link(drone={"alt_msl": 42.5})
        assert app.reset_altitude() == 42.5
        assert app._launch_alt == 42.5
        assert app._height.ground == 42.5
        assert app.snapshot()["drone"]["agl_m"] == 0.0
    finally:
        app.close()


def test_drempels_schalen_met_de_hoogte():
    # Op hoogte vult een vlam minder dan een cel en leest hij +6..+12 C;
    # dichtbij vult hij de cel en leest hij tientallen graden. Zonder
    # meeschalende drempels mist de drone op hoogte een echte brand of
    # wordt een warm voorwerp dichtbij een melding.
    laag = DEFAULT.for_agl(5.0)
    hoog = DEFAULT.for_agl(30.0)
    assert laag == DEFAULT, "op 5 m gelden de strenge waarden"
    assert DEFAULT.for_agl(None) == DEFAULT, "zonder AGL niets verzinnen"
    for veld in ("fire_delta_c", "fire_local_delta_c",
                 "fire_contrast_delta_c", "fire_local_abs_c",
                 "threshold_above_ambient", "small_blob_delta_c",
                 "small_blob_local_delta_c"):
        assert getattr(hoog, veld) < getattr(laag, veld), veld
    # Midden van de schaal (genormaliseerde 1/h^2-curve tussen 5 en 30 m).
    midden = DEFAULT.for_agl(6.0)
    assert hoog.fire_delta_c < midden.fire_delta_c < laag.fire_delta_c

    # +13 C op één cel: op 30 m is dat een vlam (de cel vult een fractie),
    # op 5 m is het een warm voorwerp dichtbij en blijft het ruis. Dichtbij
    # eist de lokale route minstens 40 C absoluut (vuur op 4 m: 40-41 C).
    zwak = {"max_temp": 35.0, "area": 1, "local_delta": 20.0,
            "local_sigma": 1.0, "core_contrast": 0.0}
    assert classify.classify_hotspot(zwak, 22.0, hoog)["is_fire"]
    assert not classify.classify_hotspot(zwak, 22.0, laag)["is_fire"]


def test_pipeline_gebruikt_de_hoogte_voor_de_drempel():
    # Dezelfde zwakke bron: op 30 m AGL een brand, op 5 m AGL ruis.
    frame = sim.make_frame(ambient=22.0, vlekken=[(20, 8, 35.0, 1.2)], seed=5)
    laag = pipeline.detect_event(frame, 52.09, 4.31, 0.0, 10.0, 5.0)
    hoog = pipeline.detect_event(frame, 52.09, 4.31, 0.0, 35.0, 5.0)
    assert laag["n_fires"] == 0, laag["hotspots"]
    assert hoog["n_fires"] >= 1, hoog["hotspots"]


def test_nagloeien_houdt_een_afgekoelde_brand_vast():
    # Labvlucht 13 nov 12:29: het vuur bleef in het midden van beeld staan,
    # maar zakte naar +2..+8 C boven de grond. Rond de bekende plek is dat
    # nog een meting; op een willekeurige andere plek niet.
    oordeel = classify.classify_hotspot(
        {"max_temp": 24.0, "area": 1, "local_delta": 2.0,
         "local_sigma": 0.7, "core_contrast": 0.0,
         "continuation": True, "persistent": True}, 22.0,
        DEFAULT.for_agl(30.0))
    assert oordeel["is_fire"], oordeel
    assert oordeel["reasons"]["nagloeien"] is True
    # Zonder de hint van een bestaande track is dezelfde cel ruis.
    kaal = {"max_temp": 24.0, "area": 1, "local_delta": 2.0,
            "local_sigma": 0.7, "core_contrast": 0.0,
            "persistent": True}
    assert classify.classify_hotspot(kaal, 22.0)["level"] == "noise"


def test_keep_alive_probe_meet_alleen_rond_de_brand():
    # De probe kijkt in een klein venster rond de bekende plek en meet de
    # warmste cel tegen zijn eigen ring.
    frame = sim.make_frame(ambient=22.0, vlekken=[(16, 12, 26.0, 1.0)],
                           ruis=0.2, seed=7)
    matrix = thermal.frame_to_matrix(frame)
    ambient = thermal.estimate_ambient(matrix)
    info = thermal.continuation_hotspot(matrix, 16, 12, ambient)
    assert info is not None
    assert info["continuation"] and info["persistent"]
    assert abs(info["x"] - 16) <= 2 and abs(info["y"] - 12) <= 2
    assert info["local_delta"] >= 1.0
    assert classify.classify_hotspot(info, ambient, DEFAULT.for_agl(30.0))["is_fire"]


def test_pipeline_houdt_brand_vast_met_known():
    # Dezelfde zwakke cel is zonder bekende plek geen hotspot, maar rond
    # een bestaande track is het nagloeien.
    frame = sim.make_frame(ambient=22.0, vlekken=[(16, 12, 26.0, 1.0)],
                           ruis=0.25, seed=9)
    zonder = pipeline.detect_event(frame, 52.09, 4.31, 0.0, 10.0, 5.0)
    assert zonder["n_fires"] == 0, zonder["hotspots"]
    met = pipeline.detect_event(frame, 52.09, 4.31, 0.0, 35.0, 5.0,
                                known=[(16, 12)])
    assert met["n_fires"] == 1, met["hotspots"]
    assert met["fires"][0]["reasons"]["nagloeien"] is True


def test_server_houdt_nagloeiende_brand_vast():
    # Eerst heet (bevestigd), daarna nog maar +3 C op dezelfde plek: de
    # track blijft brand en gaat niet "uit beeld" na de grace-periode.
    app = server.App()
    drone = {"lat": 52.09, "lon": 4.31, "alt_msl": 40.0,
             "heading_deg": 90.0, "fix": 3}
    heet = sim.make_frame(vlekken=[(16, 12, 250.0, 1.5)], seed=3)
    app.ingest(heet, drone, 10.0)
    app.ingest(_ander(heet), drone, 10.0)
    assert app.snapshot()["thermal"]["n_fires"] == 1

    zwak = sim.make_frame(ambient=22.0, vlekken=[(16, 12, 25.0, 1.0)], seed=4)
    for i in range(6):
        app.ingest(_ander(zwak, 0.1 * i), drone, 10.0)
    staat = app.snapshot()
    assert staat["thermal"]["n_fires"] == 1, staat["thermal"]
    assert staat["fires"][0]["reasons"]["nagloeien"] is True
    assert staat["fires"][0]["observations"] == 8
    app.close()


def test_hoogte_drempels_voor_zwakke_en_bestaande_bronnen():
    velden = ("weak_min_delta_c", "weak_local_delta_c", "weak_min_abs_c",
              "continue_local_delta_c", "continue_min_delta_c",
              "fire_contrast_min_delta_c", "fire_contrast_min_abs_c")
    for veld in velden:
        waarden = [getattr(DEFAULT.for_agl(h), veld)
                   for h in (0, 1, 3, 5, 10, 20, 30, 40)]
        assert waarden == sorted(waarden, reverse=True), (veld, waarden)
        assert waarden[0] > waarden[-1]
    for ongeldig in (None, -10, float('nan'), float('inf'), 'onbekend'):
        assert DEFAULT.for_agl(ongeldig) == DEFAULT


def test_echte_brand_detecteert_onder_vijf_meter_met_waarschuwing():
    # Ook laag moet een echte hete bron door de gehele pipeline komen.
    frame = sim.make_frame(ambient=8.0, vlekken=[(16, 12, 120.0, 1.5)])
    for hoogte in (0, 1, 3, 4.99, 5, 15, 30):
        r = pipeline.detect_event(frame, 52.09, 4.31, 90, 10 + hoogte, 10,
                                  gps_fix=3, horizontal_accuracy_m=1,
                                  heading_accuracy_deg=2)
        assert r['n_fires'] >= 1, hoogte
        if 0 < hoogte < 5:
            assert 'detectie actief' in r['height_warning']
            assert r['fires'][0]['hotspot_lat'] is not None


def test_lichaamswarmte_blijft_laag_geen_brand_ook_na_aanhouden():
    # Een object van 35 C op koude grond mag door aanhoudendheid of
    # de 2-celroute niet alsnog een brand worden.
    for hoogte in (None, 0, 1, 3, 5):
        mem = persistence.HeatMemory()
        for i in range(16):
            frame = sim.make_frame(ambient=8, vlekken=[(16, 12, 35, 1.2)],
                                   ruis=0.2, seed=i)
            r = pipeline.detect_event(frame, 52.09, 4.31, 0, None, None,
                                      agl_m=hoogte, persist=mem.observe(frame))
            assert r['n_fires'] == 0, (hoogte, r['hotspots'])
    body = dict(max_temp=35, area=2, local_delta=27, core_contrast=0,
                persistent=True)
    assert not classify.classify_hotspot(body, 8)['is_fire']
    # Dit simuleert een verdunde bron, geen bewijs dat warmte vuur is.
    diluted = dict(max_temp=18, area=1, local_delta=10, core_contrast=0,
                   persistent=True)
    assert not classify.classify_hotspot(diluted, 8)['is_fire']
    assert classify.classify_hotspot(diluted, 8, DEFAULT.for_agl(30))['is_fire']


def test_nagloeien_pakt_laag_geen_lauwe_achtergrond_over():
    bron = dict(max_temp=15, area=1, local_delta=7, local_sigma=0.3,
                core_contrast=0, persistent=True, continuation=True)
    assert not classify.classify_hotspot(bron, 8)['is_fire']
    assert classify.classify_hotspot(bron, 8, DEFAULT.for_agl(30))['is_fire']


def test_live_replay_gebruikt_alle_frames_en_slaat_duplicaten_over():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'flight.jsonl'
        frames = [sim.make_frame(ambient=8, vlekken=[(16, 12, 120, 1.5)],
                                 seed=i) for i in range(2)]
        records = [dict(type='ingest', cells=f, agl_m=3, t=100 + i * .25)
                   for i, f in enumerate((frames[0], frames[0], frames[1]))]
        path.write_text('\n'.join(json.dumps(r) for r in records), encoding='utf-8')
        counts = replay.replay_live(path)
        assert counts['frames'] == 2
        assert counts['low_fire_frames'] == counts['strong_detected'] == 2
        assert counts['new_tracks'] == counts['confirmed_tracks'] == 1


def test_ontdekking_geeft_ingest_url_terug():
    # De ESP32 kent het laptop-IP niet: hij broadcast "SAURON?" naar udp/8001
    # en moet het ingest-adres terugkrijgen. Dit is dezelfde route die
    # fake_drone.py gebruikt, dus hiermee blijft de ontvanger echt getest.
    gezien = []
    klaar = threading.Event()

    def on_zoeker(ip, url):
        gezien.append((ip, url))
        klaar.set()

    ontvanger = discover.Ontvanger(
        "http://192.168.4.2:8000/api/ingest", poort=0, on_zoeker=on_zoeker)
    try:
        assert ontvanger.start(), "vrije UDP-poort moet lukken"
        url = discover.vind_dashboard(poort=ontvanger.poort, timeout=1.0)
        assert url == "http://192.168.4.2:8000/api/ingest", url
        assert klaar.wait(1.0), "callback hoort de zoeker te melden"
        assert gezien, "callback hoort minstens één zoeker te melden"
        assert all(url == "http://192.168.4.2:8000/api/ingest"
                   for _, url in gezien)
        assert ontvanger.laatste_zoeker in {ip for ip, _ in gezien}
    finally:
        ontvanger.stop()


def test_ontdekking_meldt_zoeker_maar_een_keer():
    # De firmware vraagt 1×/s opnieuw; het logboek mag niet vollopen.
    gezien = []
    ontvanger = discover.Ontvanger(
        "http://192.168.4.2:8000/api/ingest", poort=0,
        on_zoeker=lambda ip, url: gezien.append(ip))
    try:
        assert ontvanger.start()
        for _ in range(3):
            discover.vind_dashboard(poort=ontvanger.poort, timeout=1.0)
        for _ in range(100):
            if gezien:
                break
            time.sleep(0.01)
        assert gezien, "alleen nieuwe zoekers melden"
        assert len(gezien) == len(set(gezien)), "geen dubbele melding per zoeker"
    finally:
        ontvanger.stop()


def test_ontdekking_op_bezet_poort_start_niet():
    # Twee dashboards op één laptop: de tweede moet stil doorgaan zonder
    # ontvanger, niet crashen of de eerste antwoorden afpakken.
    import socket as _socket
    bezet = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
    try:
        bezet.bind(("", 0))
        poort = bezet.getsockname()[1]
        ontvanger = discover.Ontvanger("http://x/api/ingest", poort=poort)
        try:
            assert ontvanger.start() is False
        finally:
            ontvanger.stop()
    finally:
        bezet.close()


def test_vlucht_hoogte_gebruikt_verse_startfix_en_blijft_vast():
    app = server.App()
    app.note_link(drone={"lat": 52.0, "lon": 4.0, "alt_msl": 100.0,
                         "fix": 2, "age_s": 0})
    app.start_flight()
    drone = {"lat": 52.0, "lon": 4.0, "alt_msl": 110.0,
             "heading_deg": 0.0, "fix": 2, "age_s": 0}
    frame = sim.make_frame()
    assert app.ingest_body({"frame": frame, "drone": drone})["agl_m"] == 10
    drone["alt_msl"] = 95.0
    app.ingest_body({"frame": _ander(frame), "drone": drone})
    drone["alt_msl"] = 110.0
    assert app.ingest_body({"frame": _ander(frame, 0.2), "drone": drone})["agl_m"] == 10


def test_ongeldige_fix_mag_grondreferentie_niet_zetten():
    app = server.App()
    frame = sim.make_frame()
    drone = {"lat": 52.0, "lon": 4.0, "alt_msl": 30.0,
             "heading_deg": 0.0, "fix": 0}
    app.ingest_body({"frame": frame, "drone": drone})
    drone.update(alt_msl=100.0, fix=2)
    assert app.ingest_body({"frame": _ander(frame), "drone": drone})["agl_m"] == 0


def test_geen_heading_of_fix_geeft_geen_coordinaten():
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.5)])
    for heading, fix in ((None, 2), (0, None)):
        r = pipeline.detect_event(frame, 52.0, 4.0, heading, 25, 10, gps_fix=fix)
        assert r["fires"] and r["fires"][0]["hotspot_lat"] is None
        assert r["location_warning"]


def test_capture_bewaart_ongeldige_ruwe_pixel():
    with tempfile.TemporaryDirectory() as directory:
        recorder = FlightRecorder(directory)
        app = server.App(recorder=recorder)
        app.start_flight()
        frame = sim.make_frame()
        frame[0] = 999.123
        app.ingest(frame, {"lat": None, "lon": None, "alt_msl": None,
                           "heading_deg": None, "fix": 0}, None)
        app.close()
        recorded = replay.load_frames(Path(directory) / recorder.list_flights()[0]["name"])
        assert recorded[0][0] == 999.123
        assert app.state.last_frame[0] != 999.123


def test_veel_kapotte_pixels_geeft_sensorwaarschuwing():
    frame = [20.0] * 768
    frame[:200] = [-999.0] * 200
    frame[400] = 200.0
    app = server.App()
    result = app.ingest_body({"frame": frame})
    assert result["sensor_warning"]
    assert not result["fires"]


def test_pollmodus_weigert_gelijktijdige_post_frames():
    from http.server import ThreadingHTTPServer
    from urllib.error import HTTPError
    app = server.App(allow_post_ingest=False)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(app))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = "http://127.0.0.1:%d/api/ingest" % srv.server_address[1]
        req = urllib.request.Request(url, data=json.dumps({"frame": sim.make_frame()}).encode())
        try:
            urllib.request.urlopen(req)
            assert False, "POST mag polling niet mengen"
        except HTTPError as exc:
            assert exc.code == 409
        assert app.state.frame_seq == 0
    finally:
        srv.shutdown()
        srv.server_close()


def test_onbevestigde_track_bevestigt_niet_na_lange_onderbreking():
    tracker = FireTracker()
    brand = _brand()
    tracker.update([brand], now=0)
    result, _ = tracker.update([brand], now=10)
    assert not result[0]["confirmed"]


def test_onjuist_frame_wist_geen_oude_brand_als_verse_meting():
    app = server.App()
    frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.5)])
    app.ingest_body({"frame": frame})
    kapot = list(frame)
    kapot[:200] = [-999.0] * 200
    result = app.ingest_body({"frame": kapot})
    assert result["sensor_warning"]
    assert result["n_fires"] == 0


def test_start_zonder_verse_gps_neemt_geen_oude_starthoogte():
    app = server.App()
    app.note_link(drone={"lat": 52, "lon": 4, "alt_msl": 50,
                         "fix": 2, "age_s": 10})
    app.start_flight()
    drone = {"lat": 52, "lon": 4, "alt_msl": 100, "heading_deg": 0, "fix": 2}
    assert app.ingest_body({"frame": sim.make_frame(), "drone": drone})["agl_m"] == 0


def test_starthoogte_wordt_niet_overschreven_door_later_pakket():
    app = server.App()
    app.note_link(drone={"lat": 52, "lon": 4, "alt_msl": 100, "fix": 2, "age_s": 0})
    app.start_flight()
    drone = {"lat": 52, "lon": 4, "alt_msl": 110, "heading_deg": 0, "fix": 2}
    result = app.ingest_body({"frame": sim.make_frame(), "drone": drone, "gps_alt_launch": 80})
    assert result["agl_m"] == 10


def test_testvlucht_locatiefout_en_validatie():
    with tempfile.TemporaryDirectory() as directory:
        app = server.App(recorder=FlightRecorder(directory))
        app.start_flight("test", "52.0, 4.0")
        flight = dict(app.state.flight)
        for bad in ("52", "91, 4", "52, nan", "52, 181", "a, b"):
            try:
                app.start_flight("fout", bad)
                assert False, bad
            except ValueError:
                pass
            assert app.state.flight == flight and app.state.flight_active
        frame = sim.make_frame(vlekken=[(20, 8, 250.0, 2.5)])
        drone = {"lat": 52.0, "lon": 4.0, "alt_msl": 25.0,
                 "heading_deg": 0, "heading_acc_deg": 2.0,
                 "h_acc_m": 1.5, "fix": 3}
        app.ingest_body({"frame": frame, "drone": drone, "gps_alt_launch": 10})
        app.ingest_body({"frame": frame, "drone": drone})
        app.stop_flight()
        rows = [json.loads(x) for x in Path(flight["file"]).read_text().splitlines()]
        assert rows[0]["flight"]["test_flight"] is True
        assert rows[-1]["flight"]["reference_fire"] == {"lat": 52.0, "lon": 4.0}
        measurements = [r for r in rows if r["type"] == "ingest"]
        det = measurements[0]["detections"][0]
        assert 0 < det["location_error_m"] < 20
        assert "detections" not in measurements[1]


def test_testvlucht_zonder_locatie_en_normale_vlucht():
    with tempfile.TemporaryDirectory() as directory:
        app = server.App(recorder=FlightRecorder(directory))
        for reference in ("52, 4", None):
            flight = app.start_flight("vlucht", reference)
            app.ingest_body({"frame": sim.make_frame(vlekken=[(20, 8, 250, 2.5)])})
            app.stop_flight()
            rows = [json.loads(x) for x in Path(flight["file"]).read_text().splitlines()]
            ingest = next(r for r in rows if r["type"] == "ingest")
            if reference:
                assert "location_error_m" not in ingest["detections"][0]
            else:
                assert "test_flight" not in rows[0]["flight"]
                assert "detections" not in ingest


def test_rgb_proxy_streamt_direct_en_meldt_onbereikbare_bron():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.error import HTTPError

    payload = b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 4\r\n\r\n\xff\xd8\xff\xd9\r\n"
    release = threading.Event()

    class Camera(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path != "/stream":
                self.send_error(503)
                return
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace;boundary=frame")
            self.end_headers()
            self.wfile.write(payload)
            self.wfile.flush()
            # Keep the source open: the proxy must forward this first frame
            # without waiting for EOF or a full 16 KB read buffer.
            release.wait(5)

    camera = ThreadingHTTPServer(("127.0.0.1", 0), Camera)
    app = server.App()
    app.state.rgb_url = "http://127.0.0.1:%d/stream" % camera.server_address[1]
    local = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(app))
    for srv in (camera, local):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d/api/rgb" % local.server_address[1]
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            assert response.headers["Content-Type"] == "multipart/x-mixed-replace;boundary=frame"
            assert response.headers["Cache-Control"] == "no-store"
            assert response.read(len(payload)) == payload
        release.set()
        app.state.rgb_url = app.state.rgb_url.replace("/stream", "/missing")
        try:
            urllib.request.urlopen(url, timeout=2)
            assert False, "kapotte camerabron moet HTTP 502 geven"
        except HTTPError as exc:
            assert exc.code == 502
    finally:
        release.set()
        for srv in (local, camera):
            srv.shutdown()
            srv.server_close()
        app.close()


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]


def main():
    for test in TESTS:
        test()
        print("ok - %s" % test.__name__)
    print("ALLE TESTS OK (%d)" % len(TESTS))


if __name__ == "__main__":
    main()
