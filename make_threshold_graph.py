"""Graph: thermal fire threshold vs altitude — one curve, physics-shaped.

Main red curve: the fire_delta threshold from sauron/config.py
(Config.for_agl). Between 5 m (strict value, +46 C) and 30 m
(loosened value, +8 C) it follows a normalised 1/h^2 shape:

    thr(h) = 8 + 38 * (1/h^2 - 1/30^2) / (1/5^2 - 1/30^2)

clamped to [8, 46] outside 5-30 m. The strict endpoint is unchanged
from the previous code; the loosened endpoint was deliberately
lowered a little (10 -> 8 C). Every other Delta-T threshold in
Config.for_agl uses the same normalised 1/h^2 factor between its
own strict and loosened endpoints.

Why 1/h^2 and not linear (the physics, shape only):
- a point-like source spreads its power over a sphere whose area
  grows with r^2, so irradiance falls as 1/r^2 (inverse-square law);
- a camera pixel covers ground area proportional to h^2 (fixed FOV),
  so the fraction of a pixel filled by a small flame falls as 1/h^2;
- the sensor averages radiance over the pixel and radiance follows
  Stefan-Boltzmann (L ~ T^4), so for a weak/sub-pixel source the
  apparent temperature jump also falls as 1/h^2.
A straight line and the old flat-linear-flat curve are drawn only
for comparison.

Orange bars: measured hottest-cell temperature jump (Delta-T above
the ~7 C ground) of a real fire, field flights 12 Dec.

Run: python3 make_threshold_graph.py
Output: flight_graphs/thermal_threshold_vs_altitude.png (+ .svg)
"""
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from sauron.config import DEFAULT as CFG

LO, HI = CFG.agl_scale_low_m, CFG.agl_scale_high_m      # 5 m, 30 m
TMAX = CFG.fire_delta_c                                # 46 (strict end)
TMIN = CFG.fire_delta_high_c                           # 8 (loosened end, lowered)
OLD_TMIN = 10.0                                        # loosened end in the previous code

# Measured Delta-T of the hottest fire cell (absolute minus ~7 C ground),
# field flights 12 Dec: (bin low, bin high, min dT, max dT)
MEASURED = [
    (2, 4, 23, 72),
    (4, 6, 23, 34),
    (6, 8, 12, 25),
    (8, 10, 9, 17),
    (10, 12, 5, 13),
]

alts = [x / 4 for x in range(0, 121)]                  # 0..30 m
new_curve = [CFG.for_agl(a).fire_delta_c for a in alts]
old_curve = [TMAX if a <= 5 else OLD_TMIN if a >= 7
             else TMAX + (OLD_TMIN - TMAX) * (a - 5) / 2 for a in alts]
linear = [TMAX if a <= LO else TMIN if a >= HI
          else TMAX + (TMIN - TMAX) * (a - LO) / (HI - LO) for a in alts]

fig, ax = plt.subplots(figsize=(12, 7.5))

ax.plot(alts, linear, color="#9ca3af", linestyle=":", linewidth=1.8,
        label="Linear between the same endpoints (rejected: not the physics)")
ax.plot(alts, old_curve, color="#6b7280", linestyle="--", linewidth=1.8,
        label="Previous code curve (flat ≤5 m, linear 5–7 m, flat ≥7 m)")
ax.plot(alts, new_curve, color="#dc2626", linewidth=3,
        label="Fire threshold now: normalised 1/h² curve (Config.for_agl)")
ax.plot([LO, HI], [TMAX, TMIN], "o", color="#dc2626", markersize=7, zorder=5)
ax.annotate(f"{TMAX:g} °C at {LO:g} m\n(strict value, unchanged)",
            (LO, TMAX), xytext=(8, 10), textcoords="offset points",
            fontsize=10, color="#991b1b", fontweight="bold")
ax.annotate(f"{TMIN:g} °C at {HI:g} m\n(loosened value, lowered from {OLD_TMIN:g} °C)",
            (HI, TMIN), xytext=(-8, 26), textcoords="offset points",
            fontsize=10, color="#991b1b", fontweight="bold", ha="right")

for lo_, hi_, dmin, dmax in MEASURED:
    ax.bar((lo_ + hi_) / 2, dmax - dmin, width=1.7, bottom=dmin,
           color="#f97316", alpha=0.75, edgecolor="#9a3412", linewidth=1,
           zorder=3)
    if (lo_ + hi_) / 2 == 3:
        ax.text(3, dmax + 1.5, f"{dmin}–{dmax}", ha="center", va="bottom",
                fontsize=9, fontweight="bold", color="#9a3412")
    else:
        ax.text((lo_ + hi_) / 2, (dmin + dmax) / 2, f"{dmin}–{dmax}",
                ha="center", va="center", fontsize=9, fontweight="bold",
                color="white", zorder=6)
ax.plot(14, 4, "o", color="#f97316", markersize=9,
        markeredgecolor="#9a3412", markeredgewidth=1.2, zorder=4)
ax.text(15.2, 0.7, "measured fire ΔT\n>12 m: ~4 °C\n= sensor noise",
        ha="left", va="bottom", fontsize=9.5, color="#9a3412",
        fontweight="bold")

ax.axvspan(0, LO, color="#dbeafe", alpha=0.5, zorder=0)
ax.text(2.5, 81, "cap: strict value\n(flame fills the pixel)", ha="center",
        va="top", fontsize=9, color="#1e40af")

formula = (f"thr(h) = {TMIN:g} + ({TMAX:g}−{TMIN:g})·"
           f"(1/h² − 1/{HI:g}²) / (1/{LO:g}² − 1/{HI:g}²)\n"
           f"clamped to [{TMIN:g}, {TMAX:g}] °C — strict end unchanged,\n"
           "loosened end lowered; shape from the inverse-square law (∝ 1/h²)")
ax.text(0.98, 0.62, formula, transform=ax.transAxes, ha="right", va="top",
        fontsize=10, color="#374151",
        bbox=dict(boxstyle="round,pad=0.4", fc="white", ec="#9ca3af", alpha=0.95))

ax.set_xlabel("Drone altitude above ground, AGL (m)", fontsize=12)
ax.set_ylabel("ΔT above surroundings (°C)", fontsize=12)
ax.set_title("Thermal fire threshold vs altitude — one curve (∝ 1/h²), "
             "Sauron MLX90640", fontsize=15, fontweight="bold", loc="left")
ax.set_xlim(0, 30)
ax.set_ylim(0, 82)
ax.grid(axis="y", alpha=0.25)
ax.legend(loc="upper right", bbox_to_anchor=(1.0, 0.52), fontsize=10,
          framealpha=0.95)

fig.text(0.01, 0.005,
         "Threshold: sauron/config.py Config.for_agl (strict ≤5 m unchanged, loosened ≥30 m lowered; all ΔT thresholds use this shape). Shape: inverse-square law + pixel fill ∝1/h² +\n"
         "Stefan–Boltzmann radiance mixing (L∝T⁴) ⇒ apparent ΔT ∝1/h² for a sub-pixel flame. Orange: measured fire ΔT, 12 Dec flights, ground ~7 °C.",
         fontsize=8.5, color="#4b5563", ha="left", va="bottom")

os.makedirs("flight_graphs", exist_ok=True)
fig.subplots_adjust(left=0.08, right=0.98, top=0.92, bottom=0.11)
plt.savefig("flight_graphs/thermal_threshold_vs_altitude.png", dpi=200)
plt.savefig("flight_graphs/thermal_threshold_vs_altitude.svg")
plt.close()

print("New main threshold fire_delta_c per altitude:")
for a in (0, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30):
    print(f"  {a:>2} m: {CFG.for_agl(a).fire_delta_c:g} °C")
print("saved flight_graphs/thermal_threshold_vs_altitude.png (+ .svg)")
