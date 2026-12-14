"""Hertun de drempels op opgenomen veldframes (na de vlucht, offline).

Gebruik:
    python3 dashboard.py                    # ruwe frames staan standaard in
                                            # het vluchtbestand
    python3 -m sauron.replay logs/flight-20261020-101500.jsonl
    python3 -m sauron.replay --live logs/flight-20261020-101500.jsonl

Waarom: de drempels in config.py zijn startwaarden. Met een gewone
vluchtlog kun je ze niet meer testen zonder opnieuw te vliegen; met
--capture staat elk frame in het bestand en rekent dit script de
verschillende drempels door. Zo kies je 's avonds de waarde die op echte
data werkt.

Het script is puur lezen: het verandert niets aan de config of het log.
"""

import json
import sys
from dataclasses import replace

from . import classify, thermal, pipeline, persistence, tracking
from .config import DEFAULT

# Waarden die in het veld redelijk zijn om te proberen.
DEEP_DREMPELS = (8.0, 10.0, 12.0, 15.0, 20.0)
AREA_DREMPELS = (2, 3, 5)
MAX_FRAMES = 200  # eerste 200 frames is genoeg om een drempel te kiezen


def load_frames(path):
    """Alle opgenomen ruwe frames uit één JSONL-vluchtbestand."""
    frames = []
    with open(path, encoding="utf-8") as bestand:
        for regel in bestand:
            regel = regel.strip()
            if not regel:
                continue
            try:
                item = json.loads(regel)
            except json.JSONDecodeError:
                continue  # half geschreven laatste regel na een crash
            cells = item.get("cells")
            if item.get("type") == "ingest" and isinstance(cells, list):
                frames.append(cells)
            if len(frames) >= MAX_FRAMES:
                break
    return frames


def tel_buiten_bereik(frame, cfg=DEFAULT):
    """Aantal cellen buiten het geldige temperatuurbereik (dode pixels)."""
    lo, hi = cfg.valid_temp_min_c, cfg.valid_temp_max_c
    return sum(1 for v in frame if not (lo <= v <= hi))


def replay_live(path, cfg=DEFAULT):
    """Replay alle frames met gelogde AGL/tijd, geheugen en tracking.

    Cells zijn al georienteerd; niet nogmaals spiegelen. Dit reproduceert
    detectie, geen hardware-polling of GPS-referentiebepaling.
    """
    memory = persistence.HeatMemory(cfg)
    tracker = tracking.FireTracker(cfg)
    counts = dict(frames=0, fire_frames=0, low_fire_frames=0,
                  weak_only_frames=0, strong_frames=0, strong_detected=0,
                  new_tracks=0, confirmed_tracks=0)
    previous = None
    with open(path, encoding="utf-8") as source:
        for line in source:
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            frame = item.get("cells")
            if item.get("type") != "ingest" or not isinstance(frame, list):
                continue
            now = item["t"]
            agl = item.get("agl_m")
            clean = thermal.sanitize_frame(frame, cfg)
            scores = memory.observe(clean, cfg.for_agl(agl))
            if item.get("duplicate") or clean == previous:
                continue
            previous = clean
            known = [(f.get("anchor_x", f["x"]), f.get("anchor_y", f["y"]))
                     for f in tracker.snapshot(now) if f.get("active")]
            drone = item.get("drone", {})
            result = pipeline.detect_event(
                frame, drone.get("lat"), drone.get("lon"),
                drone.get("heading_deg"), None, None,
                gps_fix=drone.get("fix"),
                position_age_s=drone.get("age_s"),
                horizontal_accuracy_m=drone.get("h_acc_m"),
                heading_accuracy_deg=drone.get("heading_acc_deg"),
                agl_m=agl, cfg=cfg,
                persist=scores, known=known)
            _, events = tracker.update(result["fires"], now)
            counts["frames"] += 1
            fire = bool(result["fires"])
            counts["fire_frames"] += fire
            counts["low_fire_frames"] += fire and agl is not None and agl < 5
            counts["weak_only_frames"] += fire and max(
                f["max_temp"] for f in result["fires"]) < 40
            strong = not result["sensor_warning"] and max(clean) >= 90
            counts["strong_frames"] += strong
            counts["strong_detected"] += strong and fire
            counts["new_tracks"] += sum(e["type"] == "new" for e in events)
            counts["confirmed_tracks"] += sum(
                e["type"] == "confirmed" for e in events)
    return counts


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) == 2 and argv[0] == "--live":
        print(json.dumps(replay_live(argv[1]), indent=2))
        return 0
    if len(argv) != 1:
        print("gebruik: python3 -m sauron.replay [--live] <vlucht.jsonl>")
        return 2

    frames = load_frames(argv[0])
    if not frames:
        print("geen ruwe frames in dit bestand.")
        print("dit bestand is opgenomen met --no-capture; start de volgende "
              "vlucht zonder die vlag")
        return 1

    buiten = [tel_buiten_bereik(f) for f in frames]
    print("%d frames, %d waarden per frame" % (len(frames), len(frames[0])))
    print("buiten bereik (dode/rare pixels): gemiddeld %.2f, max %d"
          % (sum(buiten) / len(buiten), max(buiten)))
    print()
    print("%-6s %-6s %-10s %-10s %s"
          % ("dT", "minpx", "frames*", "hotspots", "heetste C"))
    for dt in DEEP_DREMPELS:
        for area in AREA_DREMPELS:
            cfg = replace(DEFAULT, threshold_above_ambient=dt,
                          min_area_pixels=area)
            met_brand = 0
            hotspots = 0
            heetste = 0.0
            for frame in frames:
                ambient, _, gevonden = thermal.find_hotspots(frame, cfg)
                hotspots += len(gevonden)
                branden = classify.classify_all(gevonden, ambient, cfg)
                if branden:
                    met_brand += 1
                    heetste = max(heetste, branden[0]["max_temp"])
            print("%-6.1f %-6d %-10d %-10d %.1f"
                  % (dt, area, met_brand, hotspots, heetste))
    print("\nframes* = frames met minstens één geclassificeerde brand")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
