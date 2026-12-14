import json, math, os
from collections import defaultdict
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

def hav(lat1, lon1, lat2, lon2):
    R = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2-lat1); dl = math.radians(lon2-lon1)
    a = math.sin(dp/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2*R*math.atan2(math.sqrt(a), math.sqrt(1-a))

FOV_H = 110.0
TAN_HALF = math.tan(math.radians(FOV_H/2))  # 1.428

LOC = {
 'Locatie 1': ['flight-20261212-145606.jsonl','flight-20261212-145918.jsonl','flight-20261212-150517.jsonl','flight-20261212-151019.jsonl'],
 'Locatie 2': ['flight-20261212-151909.jsonl','flight-20261212-152318.jsonl','flight-20261212-152642.jsonl'],
 'Locatie 3': ['flight-20261212-154944.jsonl','flight-20261212-155409.jsonl','flight-20261212-155754.jsonl'],
}
ALL = [f for v in LOC.values() for f in v]

def collect(files):
    bins = defaultdict(lambda: {'total':0,'det':0,'errs':[]})
    per_flight = []
    for fn in files:
        ref = None; rows = []
        with open('logs/'+fn) as f:
            for line in f:
                r = json.loads(line)
                if r.get('type')=='flight_start':
                    ref = r['flight']['reference_fire']
                elif r.get('type')=='ingest' and not r.get('duplicate'):
                    rows.append(r)
        ft = fd = 0; ferrs = []
        for r in rows:
            d = r.get('drone', {}); agl = r.get('agl_m')
            if not d.get('lat') or agl is None or agl <= 0:
                continue
            cone_r = agl * TAN_HALF
            if hav(d['lat'], d['lon'], ref['lat'], ref['lon']) > cone_r:
                continue
            b = round(agl)
            bins[b]['total'] += 1; ft += 1
            if r.get('thermal',{}).get('n_fires',0) > 0:
                bins[b]['det'] += 1; fd += 1
                for det in (r.get('detections') or []):
                    if det.get('hotspot_lat') is not None:
                        e = hav(det['hotspot_lat'], det['hotspot_lon'], ref['lat'], ref['lon'])
                        bins[b]['errs'].append(e); ferrs.append(e)
                        break
        per_flight.append((fn, ft, fd, ferrs))
    return bins, per_flight

def make_graph(title, bins, outname, color):
    XMAX = 20
    alts = list(range(0, XMAX+1))
    totals = [bins[a]['total'] for a in alts]
    dets   = [bins[a]['det'] for a in alts]
    rates  = [(d/t*100 if t else 0) for d,t in zip(dets,totals)]

    fig, ax = plt.subplots(figsize=(13,7))
    ax.bar(alts, totals, width=0.75, color='#d1d5db', edgecolor='#9ca3af',
           label='Total frames (fire theoretically in cone)')
    ax.bar(alts, dets, width=0.75, color='#2563eb', alpha=0.85,
           label='Of those: frames with fire detected (n_fires>0)')
    for a,t,d in zip(alts,totals,dets):
        if t:
            ax.text(a, t+max(totals)*0.015, str(t), ha='center', va='bottom', fontsize=8, color='#374151', fontweight='bold')
            if d:
                ax.text(a, d/2, str(d), ha='center', va='center', fontsize=8, color='white', fontweight='bold')
    ax.set_xlabel('Drone altitude AGL (m)')
    ax.set_ylabel('Frames')
    ax.set_xlim(-0.8, XMAX+0.8)
    ax.grid(axis='y', alpha=0.25)
    ax.set_ylim(0, max(totals)*1.18 if totals and max(totals) else 10)

    ax2 = ax.twinx()
    err_alts = [a for a in alts if bins[a]['errs']]
    err_vals = [sum(bins[a]['errs'])/len(bins[a]['errs']) for a in err_alts]
    if err_alts:
        ax2.plot(err_alts, err_vals, 'D-', color='#dc2626', linewidth=2.5, markersize=7,
                 label='Avg deviation detected->real fire (m), geolocated detections only', zorder=5)
        for a,v in zip(err_alts,err_vals):
            n=len(bins[a]['errs']); det=bins[a]['det']
            ax2.annotate(f"{v:.1f}m\n(pos {n}/{det})", (a,v), textcoords='offset points', xytext=(0,10),
                         ha='center', fontsize=8, color='#991b1b', fontweight='bold',
                         bbox=dict(boxstyle='round,pad=0.2', fc='white', alpha=0.85, ec='#fca5a5'))
    ax2.set_ylabel('Avg deviation (m)', fontsize=11, color='#991b1b')
    ax2.tick_params(axis='y', labelcolor='#991b1b')
    ax2.set_ylim(0, max(err_vals)*1.6 if err_vals else 10)

    h1,l1 = ax.get_legend_handles_labels(); h2,l2 = ax2.get_legend_handles_labels()
    ax.legend(h1+h2, l1+l2, loc='upper right', fontsize=9, framealpha=0.95)
    plt.title(title + "\nCone: horizontal distance <= altitude x tan(55°) = altitude x 1.43 (FOVh 110°, camera nadir)",
              fontsize=13, fontweight='bold', loc='left')
    plt.tight_layout()
    plt.savefig(outname, dpi=150)
    plt.close()

os.makedirs('flight_graphs', exist_ok=True)

summary = {}
for loc, files in LOC.items():
    bins, per_flight = collect(files)
    summary[loc] = (bins, per_flight)
    T = sum(b['total'] for b in bins.values()); D = sum(b['det'] for b in bins.values())
    E = [e for b in bins.values() for e in b['errs']]
    print(f"\n{loc}: in-cone frames={T}, detected={D}, rate={D/T*100 if T else 0:.1f}%, "
          f"with_pos={len(E)}, avg_dev={sum(E)/len(E):.2f}m" if E else f"\n{loc}: in-cone={T}, detected={D}, no positioned detections")
    for fn,t,d,errs in per_flight:
        print(f"  {fn}: total={t} det={d} rate={d/t*100 if t else 0:.1f}% avg_dev={sum(errs)/len(errs):.2f}m (pos {len(errs)}/{d})" if errs else
              f"  {fn}: total={t} det={d} rate={d/t*100 if t else 0:.1f}% no geolocated positions")
    fname = 'flight_graphs/cone_' + loc.lower().replace(' ','_') + '.png'
    make_graph(loc, bins, fname, LOC[loc] and '#2563eb')
    print("  saved", fname)

bins_all, pf_all = collect(ALL)
T = sum(b['total'] for b in bins_all.values()); D = sum(b['det'] for b in bins_all.values())
E = [e for b in bins_all.values() for e in b['errs']]
print(f"\nALL FLIGHTS pooled: in-cone={T}, detected={D}, rate={D/T*100 if T else 0:.1f}%, with_pos={len(E)}, avg_dev={sum(E)/len(E):.2f}m" if E else "ALL: none")
make_graph('All flights pooled (Locatie 1+2+3)', bins_all, 'flight_graphs/cone_all_flights.png', '#2563eb')
print("saved flight_graphs/cone_all_flights.png")

print("\nCone radius per altitude: " + ", ".join(f"{a}m={a*TAN_HALF:.1f}m" for a in [1,2,3,5,10,15,20]))
