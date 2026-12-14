"""Localhost-server: live view op RGB, thermal, GPS, branden en logs.

Alleen stdlib (http.server + json + threading): geen Flask, geen
internet nodig. Alle REKENKRACHT staat op de laptop: de ESP32 en FC
leveren alleen ruwe data aan; pipeline.detect_event draait hier.

Routes:
- GET  /                  dashboard (web/index.html)
- GET  /map/<z>/<x>/<y>.webp  lokale Kadaster-kaarttegels
- GET  /api/state         JSON-snapshot (drone, branden, logs, vlucht)
- GET  /api/frame         thermisch frame voor het canvas (768 floats)
- GET  /api/rgb           MJPEG van de ingestelde ESP32 via localhost
- POST /api/ingest        naad voor de ESP32/FC-forwarder
- POST /api/start-flight  start een gelogde vlucht (body: {"name": "..."})
- POST /api/stop-flight   sluit de vlucht af en bewaart het logbestand
- POST /api/reset-altitude zet de actuele GPS-hoogte als 0.0 m grondreferentie
- POST /api/new-flight    oude naam voor start-flight (API-compatibel)
- GET  /api/flights       lijst met lokale vluchtbestanden (JSONL)
- GET  /api/flights/<f>   download één vluchtbestand

Gebruik (veld):  python3 dashboard.py            # pollt ESP32 /api/data + /api/gps
Gebruik (demo):  python3 dashboard.py --demo     # gesimuleerde live-feed
Open daarna: http://localhost:8000

De server luistert standaard op 0.0.0.0: alleen zo kan de ESP32 (die het
WiFi-access point host) de laptop op zijn LAN-IP bereiken. Wil je hem
lokaal houden, start dan met --host 127.0.0.1.
"""

import errno
import json
import logging
import math
import re
import socket
import sqlite3
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote
from urllib.request import urlopen

from . import autonomy, discover, esp32, geo, gps_nmea, pipeline, thermal
from .config import DEFAULT
from .persistence import HeatMemory
from .state import State
from .tracking import FireTracker, _distance_m


def _reference_fire(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("gebruik breedtegraad, lengtegraad")
    if not value.strip():
        return None
    try:
        lat, lon = (float(part.strip()) for part in value.split(","))
    except ValueError:
        raise ValueError("gebruik breedtegraad, lengtegraad")
    if not (math.isfinite(lat) and math.isfinite(lon) and
            -90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("coördinaten buiten bereik")
    return {"lat": lat, "lon": lon}

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
MAP_DB = (WEB_DIR / "arnhem-elst.mbtiles").as_uri() + "?mode=ro"
WEB_ASSETS = {
    "/flight-map.js": "text/javascript",
    "/leaflet/leaflet.js": "text/javascript",
    "/leaflet/leaflet.css": "text/css",
}
with open(WEB_DIR / "index.html", "rb") as _f:
    _INDEX = _f.read()  # één keer laden: dashboard verandert niet tijdens vlucht

FIX_LABELS = {
    0: "geen",
    1: "dead reckoning",
    2: "2D",
    3: "3D",
    4: "3D + dead reckoning",
    5: "alleen tijd",
}

# Draadje naar het tekstlogbestand (sauron.applog zet de handlers). Alles
# wat de operator in de UI ziet komt zo ook op schijf terecht.
_LOG = logging.getLogger("sauron")


def _clock(ts):
    return time.strftime("%H:%M:%S", time.localtime(ts))


def _fix_label(fix):
    if fix is None:
        return "onbekend"
    return FIX_LABELS.get(fix, str(fix))


def _fix_nummer(fix):
    """Fix als getal (strings uit JSON mogen ook); -1 als het geen getal is."""
    try:
        return int(float(fix))
    except (TypeError, ValueError):
        return -1


def _first(obj, *namen):
    """Eerste niet-lege veld uit een dict (tolerant voor naamverschillen)."""
    for naam in namen:
        if obj.get(naam) is not None:
            return obj[naam]
    return None


def _flatten(frame):
    """Accepteer ook een genest 24x32-frame in plaats van 768 floats."""
    if frame and isinstance(frame[0], (list, tuple)):
        return [cel for rij in frame for cel in rij]
    return list(frame)


def _event_text(event):
    """Maak van een tracker-event één leesbare logregel."""
    brand = event["fire"]
    label = brand["id"]
    if event["type"] == "new":
        if brand.get("hotspot_lat") is None:
            return "nieuwe brand %s: %.1f C (locatie onbekend)" % (
                label, brand["max_temp"])
        afstand = brand.get("afstand_m")
        if afstand is None:
            return "nieuwe brand %s: %.1f C op %.6f, %.6f" % (
                label, brand["max_temp"],
                brand["hotspot_lat"], brand["hotspot_lon"])
        # Afstand ernaast: zo zie je meteen of een "brand" pal onder de
        # drone ligt terwijl het vuur meters verderop is (verkeerde GPS of
        # heading), in plaats van pas op de kaart achteraf.
        return "nieuwe brand %s: %.1f C op %.6f, %.6f (%.1f m van de drone)" % (
            label, brand["max_temp"],
            brand["hotspot_lat"], brand["hotspot_lon"], afstand)
    if event["type"] == "lost":
        return "brand %s uit beeld (laatst %.1f C om %s)" % (
            label, brand["max_temp"], _clock(brand["last_seen"]))
    if event["type"] == "reacquired":
        return "brand %s weer in beeld" % label
    if event["type"] == "confirmed":
        return "brand %s bevestigd na %d metingen" % (
            label, brand.get("observations", 0))
    if event["type"] == "archived":
        return "brand %s gearchiveerd" % label
    return "brand %s: %s" % (label, event["type"])


class App:
    """Houder van State + de enige schrijver. Thread-safe via lock."""

    def __init__(self, cfg=DEFAULT, recorder=None, allow_post_ingest=True):
        self.cfg = cfg
        self.state = State()
        self._lock = threading.RLock()
        self.tracker = FireTracker(cfg)
        # Aanhoudende warmte per cel: de enige staat in laag 1. Hiermee
        # overleeft een bron die op afstand onder de vaste drempel zakt.
        self.heat = HeatMemory(cfg)
        self.recorder = recorder
        self.allow_post_ingest = allow_post_ingest
        self._stale = False
        self._closed = False
        # Lanceerhoogte onthouden: de ESP32 hoeft hem niet bij elk frame
        # opnieuw te sturen (scheelt een 400 als hij hem maar één keer
        # meestuurt). Per vlucht weer leeg.
        self._launch_alt = None
        self._launch_alt_vast = None  # via --launch-alt; blijft over vluchten
        # AGL uit GPS-hoogte: mediaan + laagste gezien = grond. Zonder dit
        # maakte GPS-ruis van 3.9 m lanceerpunt 0..-6 m AGL, en dan krijgt
        # geen enkele brand coördinaten.
        self._height = geo.HeightReference(cfg)
        self._frame_seq = 0           # loopt op bij elke ingest (zie frame_seq)
        self._herhalingen = 0      # frames die identiek waren aan de vorige
        self._herhaling_log_at = 0.0  # laatste melding over een identiek frame
        self._warned = set()       # waarschuwingen die maar één keer loggen
        self._mislukt = 0          # aantal afgewezen POSTs
        self._laatste_melding = 0.0
        self.state.log_listener = self._on_log
        # Nog geen vlucht: het dashboard toont eerst het startscherm met de
        # systeemstatus. Data (ESP32) stroomt al binnen, maar er wordt pas
        # gelogd zodra de operator een vlucht start.
        self._reset_data()
        self.state.add_log("dashboard gestart — nog geen vlucht actief")

    # -- vlucht -----------------------------------------------------------
    def _on_log(self, bericht, tijd):
        # Ook naar het tekstlogbestand: de UI-logregel en het bestand horen
        # hetzelfde verhaal te vertellen.
        _LOG.info("%s", bericht)
        if self.recorder is not None:
            self.recorder.record({"type": "log", "message": bericht}, t=tijd)

    def _log_events(self, events, now):
        """Log + record tracker-events. Alleen aanroepen met de lock vast."""
        for event in events:
            self.state.add_log(_event_text(event))
            if self.recorder is not None and self.state.flight_active:
                self.recorder.record({
                    "type": "fire_" + event["type"],
                    "fire": event["fire"],
                }, t=now)

    def _reset_data(self):
        """Leeg alle live-data (tracker + state), zonder een vlucht te openen."""
        self.tracker.reset()
        self.heat.reset()
        self.state.reset()
        self._frame_seq = 0
        self._herhalingen = 0
        self._herhaling_log_at = 0.0
        self._launch_alt = self._launch_alt_vast
        self._height.reset(self._launch_alt_vast)
        self._warned = set()
        self._mislukt = 0
        self._laatste_melding = 0.0

    def _begin_flight(self, name=None, reference_fire=None):
        """Reset state + tracker en open (indien aanwezig) een nieuw bestand."""
        self._reset_data()
        if self.recorder is not None:
            self.state.flight = self.recorder.start(name, reference_fire)
        self._reference_fire = reference_fire
        self.state.flight_active = True
        naam = (self.state.flight or {}).get("name")
        self.state.add_log("vlucht gestart: " + naam if naam
                           else "vlucht gestart")

    def set_launch_alt(self, alt_msl):
        """Lanceerhoogte (MSL) alvast zetten.

        De firmware stuurt `gps_alt_launch` alleen mee als hij hem kent;
        met deze waarde komen er ook coördinaten bij een brand.
        """
        with self._lock:
            self._launch_alt_vast = alt_msl
            self._launch_alt = alt_msl
            self._height.set_ground(alt_msl)

    def note_link(self, link=None, drone=None):
        """Link- en GPS-signalen bijwerken als er (nog) geen warmtebeeld is.

        De firmware kan een kapotte MLX90640 hebben terwijl WiFi, GPS en de
        RGB-stream gewoon werken. Zonder deze route bleef het dashboard
        "niet verbonden" zeggen en was de GPS onzichtbaar, ook al antwoordde
        /api/gps elke keer. Er wordt geen frame verzonnen: `last_frame`
        blijft leeg, dus het warmtebeeld blijft eerlijk "geen frame".
        """
        with self._lock:
            st = self.state
            for sleutel, attribuut in (("lat", "drone_lat"),
                                       ("lon", "drone_lon"),
                                       ("alt_msl", "alt_msl"),
                                       ("heading_deg", "heading_deg"),
                                       ("speed_mps", "speed_mps"),
                                       ("h_acc_m", "position_accuracy_m"),
                                       ("v_acc_m", "vertical_accuracy_m"),
                                       ("speed_acc_mps", "speed_accuracy_mps"),
                                       ("heading_acc_deg", "heading_accuracy_deg"),
                                       ("heading_source", "heading_source"),
                                       ("fix", "fc_fix"),
                                       ("sats", "fc_sats"),
                                       ("hdop", "fc_hdop"),
                                       ("pdop", "fc_pdop"),
                                       ("age_s", "gps_age_s")):
                # Eén GPS-meting: combineer nooit een nieuwe fix of lengtegraad
                # met een breedtegraad of nauwkeurigheid uit een oudere meting.
                setattr(st, attribuut, drone.get(sleutel) if drone else None)
            if link is not None:
                st.link = dict(link)
            st.last_update = time.time()
            self._stale = False
        self._note_once(
            "link-zonder-frame",
            "link leeft (WiFi + GPS), maar de warmtecamera levert geen frames",
        )

    def start_flight(self, name=None, reference_fire=None):
        """Start een gelogde vlucht met naam en reset alle live-data."""
        reference_fire = _reference_fire(reference_fire)
        with self._lock:
            st = self.state
            vers = (st.last_update is not None
                    and time.time() - st.last_update <= self.cfg.max_position_age_s
                    and (st.gps_age_s is None or st.gps_age_s <= self.cfg.max_position_age_s)
                    and _fix_nummer(st.fc_fix) >= 2)
            start_alt = st.alt_msl if vers else None
            self._begin_flight(name, reference_fire)
            if self._launch_alt_vast is None and start_alt is not None:
                self._height.set_ground(start_alt)
                self._launch_alt = self._height.ground
                if self._launch_alt is not None:
                    self.state.add_log("lanceerhoogte bij start: %.1f m MSL" % self._launch_alt)
            self._stale = False
            return self.state.flight

    def new_flight(self, name=None):
        """Oude naam voor start_flight (blijft voor bestaande clients werken)."""
        return self.start_flight(name)

    def stop_flight(self):
        """Sluit de vlucht af, bewaar het logbestand en reset alle live-data."""
        with self._lock:
            vlucht = dict(self.state.flight) if self.state.flight else None
            naam = (vlucht or {}).get("name")
            if self.recorder is not None:
                self.recorder.end("vlucht gestopt")
            self._reset_data()
            self.state.add_log("vlucht gestopt: " + naam if naam
                               else "vlucht gestopt")
            self._stale = False
            return vlucht

    def reset_altitude(self):
        """Gebruik de laatst bekende GPS-hoogte als nieuwe 0.0 m AGL."""
        with self._lock:
            if self.state.alt_msl is None:
                raise ValueError("geen GPS-hoogte beschikbaar")
            try:
                hoogte = float(self.state.alt_msl)
            except (TypeError, ValueError):
                raise ValueError("ongeldige GPS-hoogte")
            if not (hoogte == hoogte and abs(hoogte) != float("inf")):
                raise ValueError("ongeldige GPS-hoogte")
            self._launch_alt = hoogte
            self._height.reset(hoogte)
            self.state.agl_m = 0.0
            self.state.add_log("hoogte gereset: grond = %.1f m MSL" % hoogte)
            return hoogte

    def close(self):
        """Sta de watchdog en de recorder netjes stil (server stopt)."""
        self._closed = True
        with self._lock:
            if self.recorder is not None:
                self.recorder.end("server gestopt")

    def start_watchdog(self, interval=1.0, stale_after=5.0):
        """Log één keer als de datastroom stilvalt (en hervat wordt in ingest)."""
        def loop():
            while not self._closed:
                time.sleep(interval)
                now = time.time()
                with self._lock:
                    laatste = self.state.last_update
                    if laatste is not None and now - laatste > stale_after:
                        if not self._stale:
                            self._stale = True
                            self.state.add_log(
                                "geen data van de drone (%.0f s)" % (now - laatste)
                            )
                        # Ook zonder frames verloopt de brandtijd: markeer
                        # tracks als uit beeld en archiveer ze na de timeout,
                        # zodat de UI en het logboek niet liegen.
                        tracked, events = self.tracker.update([], now)
                        self.state.fires = tracked
                        self._log_events(events, now)
        threading.Thread(target=loop, daemon=True).start()

    # -- data -------------------------------------------------------------
    def _note_once(self, sleutel, bericht):
        """Log een waarschuwing één keer per vlucht (geen log-spam per frame)."""
        with self._lock:
            if sleutel in self._warned:
                return
            self._warned.add(sleutel)
            self.state.add_log(bericht)

    def note_ingest_rejected(self, reden):
        """Zet een afgewezen POST in het logboek.

        Zonder dit is een verkeerd JSON-contract van de ESP32 onzichtbaar:
        de terminal is stil en het dashboard zegt alleen "niet verbonden".
        De eerste drie meldingen komen altijd, daarna hooguit één per 10 s.
        """
        now = time.time()
        with self._lock:
            self._mislukt += 1
            if self._mislukt > 3 and now - self._laatste_melding < 10.0:
                return
            self._laatste_melding = now
            self.state.add_log(
                "ingest afgewezen (%d totaal): %s" % (self._mislukt, reden)
            )
        _LOG.warning("ingest afgewezen: %s", reden)

    def ingest_body(self, body, link=None, meta=None):
        """Lees één ESP32-pakket tolerant uit en verwerk het.

        De firmware is van een teamgenoot en gaat morgen voor het eerst
        live. Kleine naamverschillen (frame/temps, alt/alt_msl,
        heading/yaw) of een genest 24x32-frame mogen geen 400 kosten.
        Wat echt ontbreekt (het frame) blijft een duidelijke fout die in
        het logboek zichtbaar wordt.
        """
        with self._lock:
            return self._ingest_body_locked(body, link, meta)

    def _ingest_body_locked(self, body, link=None, meta=None):
        if not isinstance(body, dict):
            raise ValueError("body moet een JSON-object zijn")

        frame = _first(body, "frame", "temps", "cells")
        if frame is None:
            raise ValueError("veld 'frame' ontbreekt (768 temperaturen)")
        frame = _flatten(frame)

        ruw = body.get("drone")
        if ruw is None:
            ruw = {}
        if not isinstance(ruw, dict):
            raise ValueError("veld 'drone' moet een object zijn")
        drone = {
            "lat": _first(ruw, "lat", "latitude"),
            "lon": _first(ruw, "lon", "lng", "longitude"),
            "alt_msl": _first(ruw, "alt_msl", "alt", "altitude"),
            "heading_deg": _first(ruw, "heading_deg", "heading", "yaw"),
            "speed_mps": _first(ruw, "speed_mps", "speed", "ground_speed"),
            "h_acc_m": _first(ruw, "h_acc_m", "horizontal_accuracy_m", "hacc"),
            "v_acc_m": _first(ruw, "v_acc_m", "vertical_accuracy_m", "vacc"),
            "speed_acc_mps": _first(ruw, "speed_acc_mps", "speed_accuracy_mps", "sacc"),
            "heading_acc_deg": _first(ruw, "heading_acc_deg", "heading_accuracy_deg", "head_acc"),
            "heading_source": ruw.get("heading_source"),
            "fix": ruw.get("fix"),
            "sats": ruw.get("sats"),
            "hdop": ruw.get("hdop"),
            "pdop": ruw.get("pdop"),
            # Leeftijd van de positie (s), gevuld door de poll-lus als de
            # positie uit de 1 Hz-/api/gps komt en niet per frame vers is.
            "age_s": ruw.get("age_s"),
        }

        # Ruwe NMEA is de eenvoudigste route voor de firmware: die geeft de
        # zinnen van de GPS gewoon door. Geparseerde velden hierboven
        # winnen; NMEA vult alleen aan wat ontbreekt. Zonder dit stuk werd
        # het veld `nmea` stil genegeerd en kwam er nooit een positie
        # binnen, terwijl de firmware-docs hem juist aanraden.
        nmea = _first(body, "nmea", "nmea_lines")
        if isinstance(nmea, str) and nmea.strip():
            parsed = gps_nmea.parse_nmea_block(nmea)
            if drone["lat"] is None or drone["lon"] is None:
                drone["lat"], drone["lon"] = parsed.get("lat"), parsed.get("lon")
            for sleutel, waarde in parsed.items():
                if drone.get(sleutel) is None:
                    drone[sleutel] = waarde
        if ruw.get("location_valid") is False:
            drone["lat"], drone["lon"] = None, None

        launch = _first(body, "gps_alt_launch", "alt_launch", "launch_alt_msl")
        if launch is not None and self._launch_alt is None:
            self._height.reset(launch)
            self._launch_alt = launch

        if self._launch_alt is None:
            # De firmware roept sauronSetLaunchMsl() nooit aan, dus
            # gps_alt_launch komt niet mee. De eerste bruikbare GPS-hoogte
            # is dan het lanceerpunt. Accepteer die referentie alleen wanneer
            # UBX ook een bruikbare hAcc meldt; NMEA-HDOP is geen afstand.
            hoogte = drone["alt_msl"]
            hacc = drone.get("h_acc_m")
            try:
                hacc_ok = (hacc is not None and
                           float(hacc) <= self.cfg.max_horizontal_accuracy_m)
            except (TypeError, ValueError):
                hacc_ok = False
            if (hoogte is not None and _fix_nummer(drone["fix"]) >= 3
                    and hacc_ok):
                try:
                    hoogte = float(hoogte)
                except (TypeError, ValueError):
                    hoogte = None
                if hoogte is not None:
                    self._launch_alt = hoogte
                    self._note_once(
                        "launch-auto",
                        "lanceerhoogte automatisch op %.1f m MSL gezet "
                        "(eerste 3D-fix; herstart op de grond of gebruik "
                        "--launch-alt voor een exacte AGL)" % hoogte,
                    )
            elif hacc is not None and not hacc_ok:
                self._note_once(
                    "launch-accuracy",
                    "lanceerhoogte nog niet gezet: GPS-onzekerheid is te groot",
                )

        launch = self._launch_alt
        if launch is not None:
            self._height.set_ground(launch)
        if launch is None:
            # Is er nog steeds niets, dan melden we de brand zonder
            # coördinaten in plaats van de hele frame te weigeren.
            self._note_once(
                "launch",
                "geen lanceerhoogte ontvangen: branden zonder coördinaten",
            )

        if drone["heading_deg"] is None:
            self._note_once(
                "heading",
                "betrouwbare heading ontbreekt: brand wel melden, geen "
                "hotspotcoördinaten gokken",
            )
        if drone["alt_msl"] is None:
            self._note_once("alt", "GPS-hoogte ontbreekt: geen AGL, geen locatie")

        return self.ingest(frame, drone, launch, link=link, meta=meta)

    def ingest(self, frame, drone, gps_alt_launch, link=None, meta=None):
        """Verwerk één meetmoment en werk de staat bij. Retourneert resultaat.

        'drone' bevat positie, hoogte, snelheid, ruwe UBX-fix en de
        kwaliteitsvelden hAcc/vAcc/sAcc/headAcc/pDOP van de ESP32-gateway.
        """
        with self._lock:
            return self._ingest_locked(frame, drone, gps_alt_launch, link, meta)

    def _ingest_locked(self, frame, drone, gps_alt_launch, link=None, meta=None):
        now = time.time()
        # Dode pixels en I2C-uitschieters wegfilteren vóór detectie én vóór
        # het canvas: anders schaalt de kleurenkaart op 1200 C en lijkt de
        # rest van het veld ijs. sanitize_frame valideert ook (400 bij
        # NaN/tekst/verkeerde lengte).
        raw_frame = thermal.validated_values(frame)
        frame = thermal.sanitize_frame(raw_frame, self.cfg)
        positie_leeftijd = drone.get("age_s")
        # Hoogte boven de grond uit een ruizige GPS-hoogte (mediaan +
        # laagste gezien = grond). De ruwe MSL-waarden gaan mee voor het
        # vluchtbestand, maar de geometrie rekent met deze AGL.
        geldig = (_fix_nummer(drone.get("fix")) >= 2
                  and (positie_leeftijd is None or
                       float(positie_leeftijd) <= self.cfg.max_position_age_s))
        if gps_alt_launch is not None:
            self._height.set_ground(gps_alt_launch)
        agl = self._height.update(drone["alt_msl"]) if geldig else None
        # Eerst het aanhoudendheidsgeheugen bijwerken: welke cellen zijn al
        # een paar frames warm? Dat gaat als invoer mee de detectie in,
        # zodat een bron die onder de vaste drempel zakt toch opvalt.
        persist = self.heat.observe(frame, self.cfg)
        # Waar stond een al gemeten brand? Rond die plek kijkt de detectie
        # of de cel nog boven de grond uitkomt, ook als hij onder de
        # drempels is gezakt. Alleen tracks die nog actief zijn: een oude,
        # al uitgevallen track mag geen nieuwe melding opwekken (dat gaf in
        # de labvluchten losse tracks verspreid over het beeld).
        with self._lock:
            # De ankerplek van de track (eerste meting), niet de laatste:
            # die schuift op en liet de probe door het beeld wandelen.
            bekend = [
                (t.get("anchor_x", t["x"]), t.get("anchor_y", t["y"]))
                for t in self.tracker.snapshot(now)
                if t.get("active") and t.get("x") is not None
                and t.get("y") is not None
            ]
        resultaat = pipeline.detect_event(
            raw_frame, drone["lat"], drone["lon"], drone["heading_deg"],
            drone["alt_msl"] if geldig else None, gps_alt_launch if geldig else None,
            gps_fix=drone.get("fix"), position_age_s=positie_leeftijd,
            horizontal_accuracy_m=drone.get("h_acc_m"),
            heading_accuracy_deg=drone.get("heading_acc_deg"),
            agl_m=agl, cfg=self.cfg, persist=persist, known=bekend,
        )

        with self._lock:
            # Een identiek frame is geen nieuwe meting: een bevroren
            # sensorread of een dubbel afgeleverd antwoord mag een brand
            # niet bevestigen. Voor de weergave telt het frame wel mee.
            herhaling = (self.state.last_frame is not None
                         and frame == self.state.last_frame)
            if herhaling:
                self._herhalingen += 1
                tracked = self.tracker.snapshot(now)
                events = []
                # Een vastgelopen sensor levert vier identieke frames per
                # seconde; log dus niet bij elke reeks opnieuw. Eerste keer,
                # daarna pas bij 20/100/500 en hooguit één keer per 30 s.
                if ((self._herhalingen == 1
                     and now - self._herhaling_log_at >= 30.0)
                        or self._herhalingen in (20, 100)
                        or self._herhalingen % 500 == 0):
                    self._herhaling_log_at = now
                    self.state.add_log(
                        "identiek frame (%d×): telt niet als nieuwe meting"
                        % self._herhalingen)
            else:
                self._herhalingen = 0
                tracked, events = self.tracker.update(resultaat["fires"], now)
            # Alleen bevestigde tracks zijn een brandmelding; een track die
            # nog maar één frame gezien is, blijft "verdacht" in de lijst.
            bevestigd = [b for b in tracked if b["active"]
                         and b.get("confirmed", True)]
            verdacht = [b for b in tracked if b["active"]
                        and not b.get("confirmed", True)]
            active = len(bevestigd)
            self._frame_seq += 1
            seq = self._frame_seq

            st = self.state
            vorige_update = st.last_update
            if vorige_update is None:
                st.add_log("eerste frame van de ESP32 ontvangen")
            elif now - vorige_update > 3.5:
                st.add_log("data hervat na %.0f s" % (now - vorige_update))
            self._stale = False

            nieuwe_fix = drone.get("fix")
            if nieuwe_fix != st.fc_fix:
                st.add_log("GPS-fix: " + _fix_label(nieuwe_fix))

            # Hoogte en ontbrekende locatie zijn aparte meldingen; toon
            # ze allebei in plaats van de één door de ander te verbergen.
            waarschuwingen = [w for w in (resultaat["height_warning"],
                                          resultaat.get("location_warning"),
                                          resultaat.get("sensor_warning")) if w]
            # Een sensor die hetzelfde frame blijft herhalen is vastgelopen
            # of kapot. Zeg dat tegen de operator: zonder deze regel ziet hij
            # een rustig beeld en denkt hij dat het veld koud is.
            if self._herhalingen >= 10:
                waarschuwingen.append(
                    "warmtecamera levert een vastgelopen frame (%d× identiek)"
                    % self._herhalingen)
            waarschuwing = " · ".join(waarschuwingen) or None
            if waarschuwing != st.warning:
                if waarschuwing:
                    st.add_log("LET OP: " + waarschuwing)
                else:
                    st.add_log("waarschuwing opgeheven")

            st.drone_lat = drone["lat"]
            st.drone_lon = drone["lon"]
            st.alt_msl = drone["alt_msl"]
            st.agl_m = resultaat["agl_m"]
            st.heading_deg = drone["heading_deg"]
            st.speed_mps = drone.get("speed_mps")
            st.position_accuracy_m = drone.get("h_acc_m")
            st.vertical_accuracy_m = drone.get("v_acc_m")
            st.speed_accuracy_mps = drone.get("speed_acc_mps")
            st.heading_accuracy_deg = drone.get("heading_acc_deg")
            st.heading_source = drone.get("heading_source")
            st.fc_fix = nieuwe_fix
            st.fc_sats = drone.get("sats")
            st.fc_hdop = drone.get("hdop")
            st.fc_pdop = drone.get("pdop")
            st.gps_age_s = positie_leeftijd
            st.ambient = resultaat["ambient"]
            st.threshold = resultaat["threshold"]
            st.hotspots = resultaat["hotspots"]
            st.fires = tracked
            st.last_frame = list(frame)
            st.last_update = now
            st.frame_seq = seq
            st.frame_time = now
            if link is not None:
                st.link = dict(link)
            st.warning = waarschuwing

            self._log_events(events, now)

            # Autonomie-haak: nu uit -> alleen vastleggen dat hij uit staat.
            if st.autonomy_enabled:
                st.autonomy_advice = autonomy.suggest_action(st)

            if self.recorder is not None and self.state.flight_active:
                regel = {
                    "type": "ingest",
                    "seq": seq,
                    "frame_time": now,
                    "duplicate": herhaling,
                    "gps_alt_launch": gps_alt_launch,
                    "drone": {
                        "lat": drone["lat"], "lon": drone["lon"],
                        "alt_msl": drone["alt_msl"],
                        "heading_deg": drone["heading_deg"],
                        "speed_mps": drone.get("speed_mps"),
                        "h_acc_m": drone.get("h_acc_m"),
                        "v_acc_m": drone.get("v_acc_m"),
                        "speed_acc_mps": drone.get("speed_acc_mps"),
                        "heading_acc_deg": drone.get("heading_acc_deg"),
                        "heading_source": drone.get("heading_source"),
                        "fix": nieuwe_fix,
                        "sats": drone.get("sats"),
                        "hdop": drone.get("hdop"),
                        "pdop": drone.get("pdop"),
                        "age_s": positie_leeftijd,
                    },
                    "link": link,
                    "esp32": meta,
                    "thermal": {
                        "ambient": resultaat["ambient"],
                        "threshold": resultaat["threshold"],
                        "n_hotspots": len(resultaat["hotspots"]),
                        "n_fires": active,
                        "n_suspects": len(verdacht),
                    },
                    "agl_m": resultaat["agl_m"],
                    "ground_alt_msl": self._height.ground,
                    "height_warning": resultaat["height_warning"],
                    "location_warning": resultaat.get("location_warning"),
                    "sensor_warning": resultaat.get("sensor_warning"),
                    "warning": waarschuwing,
                    "hotspots": resultaat["hotspots"],
                    "fires": tracked,
                }
                reference = getattr(self, "_reference_fire", None)
                if reference is not None and not herhaling:
                    detections = []
                    for detection in resultaat["fires"]:
                        item = dict(detection)
                        lat, lon = item.get("hotspot_lat"), item.get("hotspot_lon")
                        if (isinstance(lat, (int, float)) and isinstance(lon, (int, float))
                                and math.isfinite(lat) and math.isfinite(lon)
                                and -90 <= lat <= 90 and -180 <= lon <= 180):
                            item["location_error_m"] = round(_distance_m(
                                reference["lat"], reference["lon"], lat, lon), 2)
                        detections.append(item)
                    regel["detections"] = detections
                if getattr(self.recorder, "capture_frames", False):
                    # Ruw frame bewaren: hiermee kun je na de vlucht
                    # drempels hertunen zonder opnieuw te vliegen.
                    regel["cells"] = raw_frame
                self.recorder.record(regel, t=now)

        return {**resultaat, "fires": tracked, "n_fires": active,
                "n_suspects": len(verdacht), "seq": seq,
                "duplicate": herhaling}

    def snapshot(self):
        """Thread-veilige kopie voor GET /api/state.

        De brandstatus wordt bij elk verzoek opnieuw uit de tracker
        afgeleid: zo wordt een brand ook 'uit beeld' als de datastroom
        helemaal stopt (de watchdog hoeft dan niet elk frame te wachten).
        """
        with self._lock:
            now = time.time()
            self.state.fires = self.tracker.snapshot(now)
            snapshot = self.state.public_dict()
            # Resterende geldigheid op de serverklok, ook als alleen het
            # dashboard nog antwoordt en de telemetrie is stilgevallen.
            remaining = 0.0
            if self.state.last_update is not None:
                try:
                    age = float(self.state.gps_age_s or 0)
                    if math.isfinite(age) and age >= 0:
                        remaining = self.cfg.max_position_age_s - age - max(
                            0.0, now - self.state.last_update)
                except (TypeError, ValueError):
                    pass
            snapshot["drone"]["position_ttl_s"] = max(0.0, remaining)
            return snapshot

    def frame_payload(self):
        """Thread-veilige kopie voor GET /api/frame (afgerond = kleiner)."""
        with self._lock:
            frame = self.state.last_frame
            seq = self.state.frame_seq
            tijd = self.state.frame_time
        if frame is None:
            return {"width": self.cfg.width, "height": self.cfg.height,
                    "cells": None, "seq": seq, "t": tijd}
        return {"width": self.cfg.width, "height": self.cfg.height,
                "cells": [round(v, 1) for v in frame],
                "seq": seq, "t": tijd}

    def list_flights(self):
        if self.recorder is None:
            return []
        return self.recorder.list_flights()

    def read_flight(self, name):
        if self.recorder is None:
            return None
        path = self.recorder.path_for(name)
        return path.read_bytes() if path is not None else None


def make_handler(app):
    """Handler-fabriek: elke serverinstantie krijgt zijn eigen App."""

    class Handler(BaseHTTPRequestHandler):
        # Stil in het veld: geen logregel per request naar stdout.
        def log_message(self, *args):
            pass

        def _send(self, payload, content_type="application/json", headers=None):
            if isinstance(payload, str):
                payload = payload.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            for sleutel, waarde in (headers or {}).items():
                self.send_header(sleutel, waarde)
            self.end_headers()
            self.wfile.write(payload)

        def _send_json(self, obj):
            self._send(json.dumps(obj))

        def _rgb_stream(self):
            # Browser requests stay on localhost; Python makes the LAN request.
            # Use only the configured source, never a URL supplied by a client.
            try:
                upstream = urlopen(app.state.rgb_url, timeout=4)
            except (OSError, ValueError) as exc:
                _LOG.debug("RGB-bron niet bereikbaar: %s", exc)
                self.send_error(502, "RGB-stream niet bereikbaar")
                return
            with upstream:
                content_type = upstream.headers.get("Content-Type", "")
                if not content_type.lower().startswith("multipart/x-mixed-replace"):
                    self.send_error(502, "RGB-bron levert geen MJPEG")
                    return
                self.connection.settimeout(4)
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    while True:
                        # read1 forwards available bytes immediately, including
                        # small JPEGs; read(size) can wait for many whole frames.
                        chunk = upstream.read1(16384)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        self.wfile.flush()
                except OSError:
                    pass  # Lost WiFi or closed browser: close upstream too.
                finally:
                    self.close_connection = True

        def do_GET(self):
            if self.path == "/" or self.path.startswith("/?"):
                self._send(_INDEX, "text/html; charset=utf-8")
            elif self.path in WEB_ASSETS:
                self._send((WEB_DIR / self.path[1:]).read_bytes(), WEB_ASSETS[self.path])
            elif tile := re.fullmatch(r"/map/(1[0-5])/([0-9]{1,5})/([0-9]{1,5})\.webp", self.path):
                z, x, y = map(int, tile.groups())
                # XYZ telt vanaf het noorden, MBTiles vanaf het zuiden.
                with closing(sqlite3.connect(MAP_DB, uri=True)) as db:
                    row = db.execute(
                        "SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                        (z, x, (1 << z) - 1 - y)).fetchone()
                if row is None:
                    self.send_error(404, "buiten kaartgebied")
                else:
                    self._send(row[0], "image/webp", {"Cache-Control": "public, max-age=86400"})
            elif self.path == "/api/state":
                self._send_json(app.snapshot())
            elif self.path == "/api/frame":
                self._send_json(app.frame_payload())
            elif self.path == "/api/rgb":
                self._rgb_stream()
            elif self.path == "/api/flights":
                self._send_json({"flights": app.list_flights()})
            elif self.path.startswith("/api/flights/"):
                naam = unquote(self.path[len("/api/flights/"):])
                data = app.read_flight(naam)
                if data is None:
                    self.send_error(404, "vluchtbestand niet gevonden")
                    return
                self._send(data, "application/x-ndjson", {
                    "Content-Disposition": 'attachment; filename="%s"' % naam,
                })
            else:
                self.send_error(404, "onbekend pad")

        def _json_body(self):
            """Optionele JSON-body; leeg telt als {}."""
            lengte = int(self.headers.get("Content-Length", 0) or 0)
            if lengte <= 0:
                return {}
            body = json.loads(self.rfile.read(lengte).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("body moet een JSON-object zijn")
            return body

        def do_POST(self):
            if self.path == "/api/ingest":
                if not app.allow_post_ingest:
                    self.send_error(409, "POST ingest uit: dashboard pollt de ESP32")
                    return
                try:
                    lengte = int(self.headers.get("Content-Length", 0))
                    if lengte <= 0:
                        raise ValueError("lege body")
                    body = json.loads(self.rfile.read(lengte).decode("utf-8"))
                    if isinstance(body, dict) and app.cfg.mirror_frame_x:
                        naam = next((k for k in ("frame", "temps", "cells")
                                     if body.get(k) is not None), None)
                        if naam is not None:
                            frame = _flatten(body[naam])
                            if len(frame) == app.cfg.width * app.cfg.height:
                                body[naam] = esp32.spiegel_frame_x(frame, app.cfg.width, app.cfg.height)
                    resultaat = app.ingest_body(body)
                except (ValueError, KeyError, TypeError, IndexError) as fout:
                    # Ook in het dashboard zetten: anders is een verkeerd
                    # contract van de ESP32 onzichtbaar in het veld.
                    app.note_ingest_rejected(str(fout))
                    self.send_error(400, "ongeldige ingest-body: %s" % fout)
                    return
                self._send_json({"ok": True,
                                 "n_fires": resultaat["n_fires"],
                                 "n_suspects": resultaat.get("n_suspects", 0),
                                 "seq": resultaat.get("seq"),
                                 "location_warning":
                                     resultaat.get("location_warning"),
                                 "fires": resultaat["fires"]})
            elif self.path in ("/api/start-flight", "/api/new-flight"):
                try:
                    body = self._json_body()
                    vlucht = app.start_flight(body.get("name"), body.get("reference_fire"))
                except (ValueError, TypeError) as fout:
                    self.send_error(400, "ongeldige invoer: %s" % fout)
                    return
                except OSError as fout:
                    self.send_error(500, "vlucht starten mislukt: %s" % fout)
                    return
                self._send_json({"ok": True, "flight": vlucht,
                                 "flight_active": True})
            elif self.path == "/api/stop-flight":
                vlucht = app.stop_flight()
                self._send_json({"ok": True, "flight": vlucht,
                                 "flight_active": False})
            elif self.path == "/api/reset-altitude":
                try:
                    hoogte = app.reset_altitude()
                except ValueError as fout:
                    self.send_error(409, str(fout))
                    return
                self._send_json({"ok": True, "ground_alt_msl": hoogte,
                                 "agl_m": 0.0})
            else:
                self.send_error(404, "POST-pad niet gevonden")

    return Handler


def lan_ip():
    """Best-effort LAN-IP van deze laptop (voor de URL die de ESP32 post).

    Een UDP-connect verzendt niets; hij laat de kernel alleen de route
    kiezen. Zonder netwerk (offline demo) geven we None terug.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.168.4.1", 81))
            return sock.getsockname()[0]
    except OSError:
        return None


def run(app=None, host="0.0.0.0", port=8000):
    """Start de server (blokkeert).

    host="0.0.0.0" is bewust: de ESP32 moet de laptop over WiFi kunnen
    bereiken. Gebruik "127.0.0.1" om de server lokaal te houden.
    """
    app = app or App()
    try:
        server = ThreadingHTTPServer((host, port), make_handler(app))
    except OSError as fout:
        # In het veld is dit de meest voorkomende startfout: er draait nog
        # een dashboard (van een eerdere sessie) op deze poort. Een kale
        # traceback zegt dan niets bruikbaars, dus leg uit wat er aan de
        # hand is en wat je eraan doet.
        app.close()
        if fout.errno == errno.EADDRINUSE:
            melding = ("poort %d is al in gebruik: er draait waarschijnlijk "
                       "nog een dashboard. Stop dat venster (Ctrl+C) of "
                       "start met een andere poort: python3 dashboard.py "
                       "--port %d" % (port, port + 1))
        elif fout.errno == errno.EACCES:
            melding = ("poort %d mag niet (poorten onder 1024 zijn "
                       "voorbehouden). Gebruik bijvoorbeeld --port 8000."
                       % port)
        else:
            melding = "kon niet luisteren op %s:%d: %s" % (host, port, fout)
        print("Sauron start niet: " + melding)
        _LOG.critical("starten mislukt: %s", melding)
        raise SystemExit(2)
    print("Sauron dashboard op http://localhost:%d  (Ctrl+C om te stoppen)"
          % port)
    _LOG.info("dashboard luistert op %s:%d", host, port)
    ip = lan_ip() if host in ("0.0.0.0", "::") else None
    if ip:
        print("Vanaf ESP32/andere apparaten: http://%s:%d" % (ip, port))
        _LOG.info("LAN-adres voor de ESP32: http://%s:%d", ip, port)

    # UDP-ontdekking: de ESP32 stuurt "SAURON?" naar poort 8001 en krijgt
    # het ingest-adres terug. Zonder dit moet het laptop-IP in de firmware
    # hardgecodeerd staan, en dat IP verandert per netwerk (thuis, drone-AP).
    adres = ip if ip else (host if host not in ("0.0.0.0", "::")
                           else "127.0.0.1")
    ingest_url = "http://%s:%d/api/ingest" % (adres, port)

    def _meld_zoeker(zoeker, url):
        bericht = "ESP32 gevonden vanaf %s -> %s" % (zoeker, url)
        print(bericht)
        _LOG.info(bericht)
        app.state.add_log(bericht)

    ontvanger = discover.Ontvanger(ingest_url, on_zoeker=_meld_zoeker)
    if ontvanger.start():
        print("ESP32-ontdekking op udp/%d -> %s"
              % (ontvanger.poort, ingest_url))
        _LOG.info("ESP32-ontdekking op udp/%d -> %s",
                  ontvanger.poort, ingest_url)
    else:
        melding = ("udp/%d bezet: ESP32-ontdekking uit (draait er nog een "
                   "dashboard?)" % ontvanger.poort)
        print(melding)
        _LOG.warning(melding)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nSauron gestopt.")
    finally:
        ontvanger.stop()
        server.server_close()
        app.close()
