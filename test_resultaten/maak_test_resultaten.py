"""Genereert testresultaten (grafieken + CSV-tabellen) voor de proeven.

Bron: de drie proefvluchten van 12 december 2026 die in de logs staan als
"Proef 1" t/m "Proef 3" (referentiebron in `flight_start.reference_fire`).

Methode (gelijk aan make_cone_graphs.py):
- Duplicaatframes (bevroren sensor) tellen niet mee.
- Alleen frames met een geldige dronepositie en AGL > 0 m.
- Brand theoretisch in beeld als de horizontale afstand van de drone tot de
  referentiebrand <= AGL * tan(55°) = AGL * 1,43 (MLX90640 FOV 110°,
  warmtecamera recht naar beneden).
- Hoogtebin: dichtstbijzijnde hele meter AGL (1 m bins).
- Gedetecteerd frame: thermal.n_fires > 0.
- GPS-fout: afstand (haversine) tussen de eerste gedetecteerde hotspot met
  coördinaten in dat frame en de referentiebrand; gemiddelde per hoogtebin.
"""

import csv
import json
import math
import os
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LOGS = os.path.join(ROOT, "logs")

FILES = [
    ("Proef 1", "flight-20261212-145606.jsonl"),
    ("Proef 2", "flight-20261212-145918.jsonl"),
    ("Proef 3", "flight-20261212-150517.jsonl"),
]

FOV_H_DEG = 110.0
TAN_HALF = math.tan(math.radians(FOV_H_DEG / 2.0))  # tan(55°) = 1,428


def hav(lat1, lon1, lat2, lon2):
    """Afstand in meters tussen twee WGS84-coördinaten (haversine)."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = (math.sin(dp / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2)
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def nl(value, decimals=1):
    """Getal met Nederlandse decimale komma."""
    return f"{value:.{decimals}f}".replace(".", ",")


def bin_edges(bin_mid):
    """Ruw AGL-bereik van de bin (dichtstbijzijnde meter)."""
    if bin_mid == 0:
        return 0.0, 0.5
    return bin_mid - 0.5, bin_mid + 0.5


def collect_flight(filename):
    """Verzamel per hoogtebin de aantallen en GPS-fouten van één vlucht."""
    rows = []
    reference = None
    with open(os.path.join(LOGS, filename), encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            if r.get("type") == "flight_start":
                reference = r["flight"]["reference_fire"]
            elif r.get("type") == "ingest" and not r.get("duplicate"):
                rows.append(r)

    bins = defaultdict(lambda: {
        "totaal": 0,
        "gedetecteerd": 0,
        "actuele_detectie": 0,
        "fouten": [],
    })

    for r in rows:
        drone = r.get("drone") or {}
        agl = r.get("agl_m")
        if not drone.get("lat") or agl is None or agl <= 0:
            continue
        afstand = hav(drone["lat"], drone["lon"],
                      reference["lat"], reference["lon"])
        if afstand > agl * TAN_HALF:
            continue

        b = int(math.floor(agl + 0.5))  # dichtstbijzijnde hele meter
        entry = bins[b]
        entry["totaal"] += 1

        detections = r.get("detections") or []
        if detections:
            entry["actuele_detectie"] += 1

        n_fires = (r.get("thermal") or {}).get("n_fires", 0)
        if n_fires > 0:
            entry["gedetecteerd"] += 1
            for det in detections:
                if det.get("hotspot_lat") is not None:
                    entry["fouten"].append(hav(
                        det["hotspot_lat"], det["hotspot_lon"],
                        reference["lat"], reference["lon"]))
                    break

    return reference, bins


def merge_bins(all_bins):
    merged = defaultdict(lambda: {
        "totaal": 0,
        "gedetecteerd": 0,
        "actuele_detectie": 0,
        "fouten": [],
    })
    for bins in all_bins:
        for k, v in bins.items():
            merged[k]["totaal"] += v["totaal"]
            merged[k]["gedetecteerd"] += v["gedetecteerd"]
            merged[k]["actuele_detectie"] += v["actuele_detectie"]
            merged[k]["fouten"].extend(v["fouten"])
    return merged


def max_bin(bins):
    used = [k for k, v in bins.items() if v["totaal"] > 0]
    return max(used) if used else 0


def csv_value(value, decimals=1):
    if value is None:
        return ""
    if isinstance(value, float):
        return nl(value, decimals)
    return str(value)


def write_bin_csv(path, bins):
    last = max_bin(bins)
    header = [
        "hoogte_m",
        "totaal_frames_brand_in_beeld",
        "gedetecteerde_frames",
        "detectiepercentage",
        "gemiddelde_gps_fout_m",
        "max_gps_fout_m",
        "aantal_binnen_5m",
        "percentage_binnen_5m",
    ]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(header)
        for k in range(0, last + 1):
            v = bins.get(k, {"totaal": 0, "gedetecteerd": 0,
                             "actuele_detectie": 0, "fouten": []})
            totaal = v["totaal"]
            gedet = v["gedetecteerd"]
            fouten = v["fouten"]
            pct = 100.0 * gedet / totaal if totaal else 0.0
            gem = sum(fouten) / len(fouten) if fouten else None
            mx = max(fouten) if fouten else None
            binnen = sum(1 for e in fouten if e <= 5.0)
            pct_binnen = 100.0 * binnen / len(fouten) if fouten else None
            w.writerow([
                k,
                totaal,
                gedet,
                nl(pct),
                csv_value(gem, 2),
                csv_value(mx, 2),
                binnen if fouten else "",
                csv_value(pct_binnen, 1),
            ])


def make_graph(title, bins, out_path, source_note):
    last = max_bin(bins)
    alts = list(range(0, last + 1))
    totals = [bins.get(a, {}).get("totaal", 0) for a in alts]
    dets = [bins.get(a, {}).get("gedetecteerd", 0) for a in alts]
    pcts = [(d / t * 100.0 if t else 0.0) for d, t in zip(dets, totals)]

    fig, ax = plt.subplots(figsize=(15, 8.2))
    ymax = max(totals) * 1.22 if totals and max(totals) else 10
    ax.set_ylim(0, ymax)

    ax.bar(alts, totals, width=0.78, color="#d1d5db", edgecolor="#6b7280",
           linewidth=0.8,
           label="Totaal frames met brand theoretisch in beeld")
    ax.bar(alts, dets, width=0.78, color="#2563eb", edgecolor="#1d4ed8",
           linewidth=0.6, alpha=0.92,
           label="Waarvan gedetecteerd (n_fires > 0), aantal en percentage")

    # Labels op de staven
    for a, t, d, p in zip(alts, totals, dets, pcts):
        if not t:
            continue
        ax.text(a, t + ymax * 0.022, str(t), ha="center", va="bottom",
                fontsize=8, color="#374151", fontweight="bold")
        if d:
            label = f"{d}\n({p:.0f}%)"
            if d >= ymax * 0.055:
                ax.text(a, d / 2.0, label, ha="center", va="center",
                        fontsize=8, color="white", fontweight="bold",
                        linespacing=0.95)
            else:
                ax.text(a, d + ymax * 0.008, label, ha="center", va="bottom",
                        fontsize=7, color="#1d4ed8", fontweight="bold",
                        linespacing=0.95)

    ax.set_xlabel("Vlieghoogte AGL (m)", fontsize=12)
    ax.set_ylabel("Aantal frames", fontsize=12)
    ax.set_xticks(alts)
    ax.tick_params(axis="x", labelsize=8)
    ax.grid(axis="y", alpha=0.28)
    ax.set_axisbelow(True)

    ax2 = ax.twinx()
    err_alts = [a for a in alts
                if bins.get(a, {}).get("fouten")]
    err_vals = [sum(bins[a]["fouten"]) / len(bins[a]["fouten"])
                for a in err_alts]
    err_n = [len(bins[a]["fouten"]) for a in err_alts]
    right_max = max(7.0, (max(err_vals) * 1.7) if err_vals else 0)
    ax2.set_ylim(0, right_max)
    ax2.yaxis.set_major_formatter(FuncFormatter(
        lambda x, _pos: nl(x, 1) if abs(x - round(x)) > 1e-9 else str(int(round(x)))))

    ax2.axhline(5.0, color="#dc2626", linestyle="--", linewidth=1.1, alpha=0.55,
                zorder=2)
    placed_anns = []
    if err_alts:
        ax2.plot(err_alts, err_vals, color="#dc2626", marker="D",
                 linewidth=2.5, markersize=7, zorder=5,
                 label="Gemiddelde GPS-afstand gedetecteerde brand tot echte brand (m)")
    else:
        ax2.text(0.5, 0.58,
                 "Geen gedetecteerde frames in de cone:\ngeen GPS-fout te bepalen",
                 transform=ax.transAxes, ha="center", va="center",
                 fontsize=11, color="#6b7280", fontweight="bold",
                 bbox=dict(boxstyle="round,pad=0.5", fc="white",
                           ec="#9ca3af", alpha=0.95))
    ax2.text(0.995, 5.0, "5 m nauwkeurigheidsgrens  ",
             transform=ax2.get_yaxis_transform(), ha="right", va="bottom",
             fontsize=8, color="#b91c1c", fontweight="bold")
    ax2.set_ylabel("Gemiddelde GPS-fout gedetecteerde brand (m)",
                   fontsize=11, color="#991b1b")
    ax2.tick_params(axis="y", labelcolor="#991b1b", labelsize=9)

    handles1, labels1 = ax.get_legend_handles_labels()
    handles2, labels2 = ax2.get_legend_handles_labels()
    legend = ax.legend(handles1 + handles2, labels1 + labels2, loc="upper right",
                       fontsize=9, framealpha=0.95)

    fig.suptitle(title, x=0.06, ha="left", fontsize=16, fontweight="bold",
                 y=0.975)
    fig.text(0.06, 0.925,
             "Cone: horizontale afstand tot brand ≤ hoogte × tan(55°) = "
             "hoogte × 1,43 (FOV 110°, warmtecamera recht naar beneden) · "
             "1 m bins (dichtstbijzijnde meter AGL)",
             fontsize=9.2, color="#374151")
    fig.text(0.06, 0.02, source_note, fontsize=8, color="#6b7280")

    fig.subplots_adjust(left=0.065, right=0.925, top=0.885, bottom=0.10)

    # Plaats de rode labels met botsingscontrole, zodat labels elkaar en de
    # staafteksten niet overlappen.
    if err_alts:
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        occupied = [t.get_window_extent(renderer).expanded(1.10, 1.25)
                    for t in ax.texts]
        occupied.append(legend.get_window_extent(renderer).expanded(1.05, 1.10))
        axes_bb = ax.get_window_extent(renderer)
        candidates = [
            (0, 16), (0, 36), (0, 56), (0, 76),
            (-58, 18), (58, 18), (-58, 40), (58, 40),
            (-58, 62), (58, 62),
            (0, -26), (-58, -22), (58, -22),
        ]
        pt_per_px = 72.0 / fig.dpi
        for a, v, n in zip(err_alts, err_vals, err_n):
            text = f"{nl(v)} m (n={n})"
            chosen = None
            for dx, dy in candidates:
                ann = ax2.annotate(
                    text, (a, v), textcoords="offset points",
                    xytext=(dx, dy), ha="center", va="bottom" if dy >= 0 else "top",
                    fontsize=7.5, color="#991b1b", fontweight="bold", zorder=6,
                    arrowprops=dict(arrowstyle="-", color="#dc2626", lw=0.7,
                                    alpha=0.55, shrinkA=0, shrinkB=2),
                    bbox=dict(boxstyle="round,pad=0.22", fc="white",
                              alpha=0.92, ec="#fca5a5", lw=0.8),
                )
                bb = ann.get_window_extent(renderer).expanded(1.04, 1.08)
                inside = (bb.x0 >= axes_bb.x0 + 2 and bb.x1 <= axes_bb.x1 - 2
                          and bb.y0 >= axes_bb.y0 + 2
                          and bb.y1 <= axes_bb.y1 - 2)
                overlap = any(
                    not (bb.x1 < o.x0 or bb.x0 > o.x1
                         or bb.y1 < o.y0 or bb.y0 > o.y1)
                    for o in occupied
                )
                if inside and not overlap:
                    chosen = ann
                    occupied.append(bb)
                    break
                ann.remove()
            if chosen is None:
                ann = ax2.annotate(
                    text, (a, v), textcoords="offset points", xytext=(0, 20),
                    ha="center", va="bottom", fontsize=7.5, color="#991b1b",
                    fontweight="bold", zorder=6,
                    bbox=dict(boxstyle="round,pad=0.22", fc="white",
                              alpha=0.92, ec="#fca5a5", lw=0.8),
                )
                occupied.append(ann.get_window_extent(renderer))
            placed_anns.append(chosen)

    fig.savefig(out_path, dpi=160)
    plt.close(fig)


def summary_row(label, bins):
    fouten = []
    totaal = gedet = actueel = 0
    for k, v in bins.items():
        totaal += v["totaal"]
        gedet += v["gedetecteerd"]
        actueel += v["actuele_detectie"]
        fouten.extend(v["fouten"])
    pct = 100.0 * gedet / totaal if totaal else 0.0
    gem = sum(fouten) / len(fouten) if fouten else None
    mx = max(fouten) if fouten else None
    binnen = sum(1 for e in fouten if e <= 5.0)
    pct_binnen = 100.0 * binnen / len(fouten) if fouten else None
    det_bins = [k for k, v in bins.items() if v["gedetecteerd"] > 0]
    act_bins = [k for k, v in bins.items() if v["actuele_detectie"] > 0]
    gps_bins = [k for k, v in bins.items() if v["fouten"]]
    return {
        "proef": label,
        "totaal_frames_brand_in_beeld": totaal,
        "gedetecteerde_frames": gedet,
        "detectiepercentage": pct,
        "frames_met_actuele_detectie": actueel,
        "gedetecteerde_frames_met_gps": len(fouten),
        "gemiddelde_gps_fout_m": gem,
        "max_gps_fout_m": mx,
        "aantal_binnen_5m": binnen,
        "percentage_binnen_5m": pct_binnen,
        "laagste_hoogte_met_detectie_m": min(det_bins) if det_bins else None,
        "hoogste_hoogte_met_detectie_m": max(det_bins) if det_bins else None,
        "hoogste_hoogte_met_actuele_detectie_m": max(act_bins) if act_bins else None,
        "hoogste_hoogte_met_gps_m": max(gps_bins) if gps_bins else None,
    }


def write_summary_csv(path, rows):
    header = [
        "proef",
        "totaal_frames_brand_in_beeld",
        "gedetecteerde_frames",
        "detectiepercentage",
        "gemiddelde_gps_fout_m",
        "max_gps_fout_m",
        "aantal_binnen_5m",
        "percentage_binnen_5m",
        "laagste_hoogte_met_detectie_m",
        "hoogste_hoogte_met_detectie_m",
        "hoogste_hoogte_met_actuele_detectie_m",
        "hoogste_hoogte_met_gps_m",
    ]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(header)
        for row in rows:
            w.writerow([
                row["proef"],
                row["totaal_frames_brand_in_beeld"],
                row["gedetecteerde_frames"],
                nl(row["detectiepercentage"]),
                csv_value(row["gemiddelde_gps_fout_m"], 2),
                csv_value(row["max_gps_fout_m"], 2),
                row["aantal_binnen_5m"],
                csv_value(row["percentage_binnen_5m"], 1),
                csv_value(row["laagste_hoogte_met_detectie_m"]),
                csv_value(row["hoogste_hoogte_met_detectie_m"]),
                csv_value(row["hoogste_hoogte_met_actuele_detectie_m"]),
                csv_value(row["hoogste_hoogte_met_gps_m"]),
            ])


def main():
    os.makedirs(HERE, exist_ok=True)
    all_bins = []
    summary_rows = []

    for label, filename in FILES:
        _, bins = collect_flight(filename)
        all_bins.append(bins)
        slug = label.lower().replace(" ", "_")
        csv_path = os.path.join(HERE, f"test_resultaten_{slug}.csv")
        png_path = os.path.join(HERE, f"test_resultaten_{slug}.png")
        write_bin_csv(csv_path, bins)
        source = (f"Bron: logs/{filename} · duplicaatframes uitgesloten · "
                  f"AGL > 0 m · {label}")
        make_graph(f"Test resultaten – {label}", bins, png_path, source)
        row = summary_row(label, bins)
        summary_rows.append(row)
        print(f"{label}: totaal={row['totaal_frames_brand_in_beeld']}, "
              f"gedetecteerd={row['gedetecteerde_frames']} "
              f"({nl(row['detectiepercentage'])}%), "
              f"met GPS={row['gedetecteerde_frames_met_gps']}, "
              f"gem. fout={csv_value(row['gemiddelde_gps_fout_m'], 2)} m, "
              f"max={csv_value(row['max_gps_fout_m'], 2)} m, "
              f"binnen 5 m={row['aantal_binnen_5m']}")
        print("  geschreven:", csv_path, png_path)

    merged = merge_bins(all_bins)
    avg_csv = os.path.join(HERE, "test_resultaten_gemiddelde.csv")
    avg_png = os.path.join(HERE, "test_resultaten_gemiddelde.png")
    write_bin_csv(avg_csv, merged)
    source_avg = ("Bron: Proef 1 t/m Proef 3 samengevoegd per hoogtebin · "
                  "duplicaatframes uitgesloten · AGL > 0 m")
    make_graph("Test resultaten – Gemiddelde van alle proeven",
               merged, avg_png, source_avg)
    avg_row = summary_row("Gemiddelde (alle proeven samen)", merged)
    summary_rows.append(avg_row)
    summary_csv = os.path.join(HERE, "samenvatting.csv")
    write_summary_csv(summary_csv, summary_rows)

    print(f"\nGemiddelde: totaal={avg_row['totaal_frames_brand_in_beeld']}, "
          f"gedetecteerd={avg_row['gedetecteerde_frames']} "
          f"({nl(avg_row['detectiepercentage'])}%), "
          f"met GPS={avg_row['gedetecteerde_frames_met_gps']}, "
          f"gem. fout={csv_value(avg_row['gemiddelde_gps_fout_m'], 2)} m, "
          f"max={csv_value(avg_row['max_gps_fout_m'], 2)} m, "
          f"binnen 5 m={avg_row['aantal_binnen_5m']} "
          f"({csv_value(avg_row['percentage_binnen_5m'])}%)")
    print("geschreven:", avg_csv, avg_png, summary_csv)


if __name__ == "__main__":
    main()
