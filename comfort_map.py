"""Comfort-scale map for South East Queensland.

Classifies forecast dew point using the bands in
comfort_scales/dew-point-chart-full.pdf and draws a colour-coded map.

The PDF chart looks like a temperature x humidity table, but every coloured
cell is decided by its dew point alone, in 3 degC steps:

    < 7    off chart (very dry, left blank in the PDF)
    7-10   Dry
    10-13  Comfortable (dark green)
    13-16  Comfortable (light green)
    16-19  Alright
    19-22  Uncomfortable
    22-25  Very Uncomfortable (orange)
    25-29  Very Uncomfortable (dark orange)
    >= 29  off chart (left blank in the PDF)

Data: ECMWF IFS 9 km forecast via Open-Meteo (free, no key, non-commercial).
Open-Meteo corrects temperature for each point's real elevation, so the
ranges and valleys show up even though the model grid is 9 km.

Usage:
    .venv/bin/python comfort_map.py                      # today, 2 pm Brisbane time (PNG)
    .venv/bin/python comfort_map.py --hours 11-20        # 11 am-8 pm, one map per PDF page
    .venv/bin/python comfort_map.py --hours 15 --date 2026-12-13
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import cartopy.crs as ccrs
import cartopy.feature as cfeature
import cartopy.io.shapereader as shpreader
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np
import requests
from scipy.interpolate import RegularGridInterpolator
from shapely.geometry import Point
from shapely.ops import unary_union
from shapely.prepared import prep

BRISBANE = ZoneInfo("Australia/Brisbane")
API = "https://api.open-meteo.com/v1/forecast"
HERE = Path(__file__).parent
OUT = HERE / "output"

# South East Queensland: Gympie/Noosa down to the NSW border, Toowoomba to the coast.
LON_MIN, LON_MAX = 151.70, 153.65
LAT_MIN, LAT_MAX = -28.45, -25.90

# Dew point band edges and the exact fill colours sampled from the PDF.
EDGES = [-60, 7, 10, 13, 16, 19, 22, 25, 29, 60]
COLOURS = [
    "#e6e6e6",  # < 7   off chart (dry)
    "#66ccff",  # Dry
    "#66ff00",  # Comfortable
    "#ccff66",  # Comfortable (upper)
    "#ffff99",  # Alright
    "#ffd320",  # Uncomfortable
    "#ff9900",  # Very Uncomfortable
    "#ff6600",  # Very Uncomfortable (upper)
    "#a50026",  # >= 29 off chart
]
LEGEND = [  # (label, dew point range, colour indices)
    ("Dry", "7–10°", [1]),
    ("Comfortable", "10–16°", [2, 3]),
    ("Alright", "16–19°", [4]),
    ("Uncomfortable", "19–22°", [5]),
    ("Very Uncomfortable", "22–29°", [6, 7]),
]

# Label side per town: "r" (right of dot, default), "l" (left), optional vertical nudge in points.
LABEL_POS = {"Brisbane": ("l", 9), "Nambour": ("l", 0), "Beaudesert": ("r", -6),
             "Coolangatta": ("l", -8), "Noosa": ("r", 0), "Maroochydore": ("r", 0),
             "Gold Coast": ("r", 0), "Cleveland": ("r", -4), "Redcliffe": ("r", 0)}

TOWNS = {
    "Brisbane": (-27.468, 153.028),
    "Ipswich": (-27.615, 152.760),
    "Toowoomba": (-27.561, 151.954),
    "Gold Coast": (-28.017, 153.400),
    "Coolangatta": (-28.168, 153.536),
    "Beaudesert": (-27.988, 152.997),
    "Gatton": (-27.557, 152.278),
    "Esk": (-27.240, 152.420),
    "Caboolture": (-27.085, 152.951),
    "Maroochydore": (-26.658, 153.090),
    "Noosa": (-26.394, 153.091),
    "Nambour": (-26.627, 152.959),
    "Gympie": (-26.190, 152.665),
    "Kilcoy": (-26.943, 152.565),
    "Boonah": (-27.997, 152.682),
    "Redcliffe": (-27.230, 153.110),
    "Cleveland": (-27.527, 153.265),
}


def fetch_points(lats, lons, date: str, model: str) -> list[dict]:
    """Hourly temperature, RH and dew point (24 values each) for the given points on one day."""
    out = []
    for i in range(0, len(lats), 100):
        params = {
            "latitude": ",".join(f"{v:.4f}" for v in lats[i:i + 100]),
            "longitude": ",".join(f"{v:.4f}" for v in lons[i:i + 100]),
            "hourly": "temperature_2m,relative_humidity_2m,dew_point_2m",
            "models": model,
            "timezone": "Australia/Brisbane",
            "start_date": date,
            "end_date": date,
        }
        for attempt in range(6):
            r = requests.get(API, params=params, timeout=60)
            if r.status_code == 429:  # minutely limit: back off and retry
                time.sleep(20 * (attempt + 1))
                continue
            r.raise_for_status()
            break
        else:
            raise RuntimeError("Open-Meteo kept rate-limiting; try again later")
        data = r.json()
        for d in data if isinstance(data, list) else [data]:
            h = d["hourly"]
            assert h["time"][0] == f"{date}T00:00" and len(h["time"]) == 24
            out.append({"t": h["temperature_2m"], "rh": h["relative_humidity_2m"],
                        "td": h["dew_point_2m"]})
        print(f"  fetched {min(i + 100, len(lats))}/{len(lats)} points", flush=True)
        time.sleep(1.0)
    return out


def land_geometry():
    path = shpreader.natural_earth(resolution="10m", category="physical", name="land")
    clip = Point((LON_MIN + LON_MAX) / 2, (LAT_MIN + LAT_MAX) / 2).buffer(3)
    return unary_union([g.intersection(clip) for g in shpreader.Reader(path).geometries()
                        if g.intersects(clip)])


def model_run(model: str) -> str | None:
    try:
        meta = requests.get(f"https://api.open-meteo.com/data/{model}/static/meta.json",
                            timeout=20).json()
        t = dt.datetime.fromtimestamp(meta["last_run_initialisation_time"], dt.UTC)
        return t.strftime("%H UTC %d %b")
    except Exception:
        return None


def parse_hours(text: str) -> list[int]:
    """'14' -> [14]; '11-20' -> [11..20]; '9,12,15' -> [9, 12, 15]."""
    hours = []
    for part in text.split(","):
        a, _, b = part.partition("-")
        hours += list(range(int(a), int(b or a) + 1))
    if not all(0 <= h <= 23 for h in hours):
        raise argparse.ArgumentTypeError("hours must be 0-23")
    return hours


def nan_none(values):
    return [np.nan if v is None else v for v in values]


def render(date: str, hour: int, saved: dict, td: np.ndarray, lats, lons) -> plt.Figure:
    """Draw the comfort map for one hour. td is the coarse dew point grid for that hour."""
    # Upsample dew point 5x (bilinear) so band edges are smooth rather than blocky.
    fine_lon = np.linspace(LON_MIN, lons[-1], (len(lons) - 1) * 5 + 1)
    fine_lat = np.linspace(LAT_MIN, lats[-1], (len(lats) - 1) * 5 + 1)
    interp = RegularGridInterpolator((lats, lons), td, bounds_error=False)
    FLAT, FLON = np.meshgrid(fine_lat, fine_lon, indexing="ij")
    td_fine = interp(np.stack([FLAT, FLON], axis=-1))

    proj = ccrs.PlateCarree()
    fig = plt.figure(figsize=(9.5, 12), dpi=150)
    ax = fig.add_axes([0.04, 0.13, 0.92, 0.77], projection=proj)
    ax.set_extent([LON_MIN, LON_MAX, LAT_MIN, LAT_MAX], crs=proj)
    cs = ax.contourf(FLON, FLAT, td_fine, levels=EDGES, colors=COLOURS, transform=proj)
    cs.set_rasterized(True)  # keeps the PDF small; text and coastlines stay vector
    ax.add_feature(cfeature.OCEAN.with_scale("10m"), facecolor="#dfe9f2", zorder=2, rasterized=True)
    ax.add_feature(cfeature.COASTLINE.with_scale("10m"), linewidth=0.7, edgecolor="#333", zorder=3)
    ax.add_feature(cfeature.STATES.with_scale("10m"), linewidth=0.8, edgecolor="#555",
                   linestyle=(0, (4, 2)), zorder=3)
    gl = ax.gridlines(draw_labels=True, linewidth=0.3, color="#888", alpha=0.5, zorder=4)
    gl.top_labels = gl.right_labels = False
    gl.xlabel_style = gl.ylabel_style = {"size": 8, "color": "#555"}

    for name, (lat, lon) in TOWNS.items():
        p = saved["towns"][name]
        t, rh, tdp = p["t"][hour], p["rh"][hour], p["td"][hour]
        ax.plot(lon, lat, "o", ms=4, mfc="#222", mec="white", mew=0.8, transform=proj, zorder=5)
        side, dy = LABEL_POS.get(name, ("r", 0))
        right = side == "r"
        label = f"{name}\n{t:.0f}° · {rh:.0f}% · Td {tdp:.0f}°" if tdp is not None else name
        ax.annotate(label, (lon, lat), xytext=(5 if right else -5, dy), textcoords="offset points",
                    ha="left" if right else "right", va="center", fontsize=7.2,
                    color="#111", zorder=6, linespacing=1.15,
                    bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.75))
    ax.text(153.62, -26.0, "Coral Sea", fontsize=9, style="italic", color="#6a8299",
            ha="right", transform=proj, zorder=4)
    ax.text(152.2, -28.36, "NSW", fontsize=9, color="#666", transform=proj, zorder=4)

    when = dt.datetime.fromisoformat(f"{date}T{hour:02d}:00")
    hr = when.strftime("%I").lstrip("0")
    ampm = "am" if hour < 12 else "pm"
    fig.text(0.04, 0.955, "Comfort scale — South East Queensland", fontsize=17, weight="bold")
    fig.text(0.04, 0.928, f"{when:%A} {when.day} {when:%B %Y}, {hr}:00 {ampm} AEST"
             "  ·  forecast dew point", fontsize=11.5, color="#333")

    # Legend styled after the PDF's key: split swatches for the two-shade bands.
    lx, ly, w, h, gap = 0.06, 0.075, 0.13, 0.018, 0.045
    present = set(np.unique(np.digitize(td_fine[~np.isnan(td_fine)], EDGES[1:-1])))
    items = list(LEGEND)
    if 0 in present:
        items.insert(0, ("Off chart (dry)", "< 7°", [0]))
    if 8 in present:
        items.append(("Off chart", "≥ 29°", [8]))
    w = min(w, (0.88 - gap * (len(items) - 1)) / len(items))
    for k, (label, rng, ci) in enumerate(items):
        x = lx + k * (w + gap)
        for m, c in enumerate(ci):
            fig.patches.append(mpatches.Rectangle((x + m * w / len(ci), ly), w / len(ci), h,
                                                  transform=fig.transFigure, fc=COLOURS[c], ec="none"))
        fig.text(x + w / 2, ly - 0.012, label, ha="center", va="top", fontsize=8.5)
        fig.text(x + w / 2, ly - 0.029, f"dew point {rng}", ha="center", va="top", fontsize=7.5,
                 color="#555")

    run = f" (run {saved['run']})" if saved.get("run") else ""
    fig.text(0.04, 0.015, f"Data: ECMWF IFS 9 km forecast{run} via Open-Meteo.com (CC BY 4.0), "
             "elevation-corrected.  Scale: dew-point-chart-full.pdf.\n"
             "Town labels: temperature · relative humidity · dew point (Td).",
             fontsize=7, color="#666")
    return fig


def main():
    today = dt.datetime.now(BRISBANE).date().isoformat()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--date", default=today, help="YYYY-MM-DD, Brisbane time (default today)")
    ap.add_argument("--hours", type=parse_hours, default=[14],
                    help="Brisbane-time hour(s): 14, 11-20 or 9,12,15 (default 14). "
                         "More than one hour makes a PDF with one map per page.")
    ap.add_argument("--png", action="store_true", help="with several hours, also save each as PNG")
    ap.add_argument("--model", default="ecmwf_ifs", help="Open-Meteo model (default ecmwf_ifs)")
    ap.add_argument("--res", type=float, default=0.05, help="fetch grid spacing in degrees")
    ap.add_argument("--refresh", action="store_true", help="ignore cached data")
    args = ap.parse_args()

    OUT.mkdir(exist_ok=True)
    cache = OUT / f"comfort_seq_{args.date}_{args.model}_{args.res}.json"

    lons = np.round(np.arange(LON_MIN, LON_MAX + 1e-9, args.res), 4)
    lats = np.round(np.arange(LAT_MIN, LAT_MAX + 1e-9, args.res), 4)
    LON, LAT = np.meshgrid(lons, lats)

    if cache.exists() and not args.refresh:
        saved = json.loads(cache.read_text())
    else:
        land = land_geometry()
        near_land = prep(land.buffer(args.res * 1.5))  # keep a margin so coast interpolates
        idx = np.flatnonzero([near_land.contains(Point(x, y))
                              for x, y in zip(LON.ravel(), LAT.ravel())])
        print(f"Fetching {len(idx)} grid points + {len(TOWNS)} towns from Open-Meteo "
              f"({args.model}, {args.date}, all hours)...")
        grid = fetch_points(LAT.ravel()[idx], LON.ravel()[idx], args.date, args.model)
        names = list(TOWNS)
        towns = fetch_points([TOWNS[n][0] for n in names], [TOWNS[n][1] for n in names],
                             args.date, args.model)
        saved = {"idx": idx.tolist(), "grid": grid, "towns": dict(zip(names, towns)),
                 "run": model_run(args.model)}
        cache.write_text(json.dumps(saved))

    grid_td = np.array([nan_none(p["td"]) for p in saved["grid"]])  # (points, 24)

    def td_at(hour):
        td = np.full(LON.size, np.nan)
        td[saved["idx"]] = grid_td[:, hour]
        if np.isnan(td).all():
            raise SystemExit(f"{args.model} returned no data for {hour:02d}:00.")
        return td.reshape(LON.shape)

    stem = f"comfort_seq_{args.date}"
    if len(args.hours) == 1:
        h = args.hours[0]
        fig = render(args.date, h, saved, td_at(h), lats, lons)
        png = OUT / f"{stem}_{h:02d}00_{args.model}.png"
        fig.savefig(png, dpi=150)
        print(f"Saved {png}")
        return

    span = f"{args.hours[0]:02d}00-{args.hours[-1]:02d}00"
    pdf_path = OUT / f"{stem}_{span}_{args.model}.pdf"
    with PdfPages(pdf_path) as pdf:
        for h in args.hours:
            fig = render(args.date, h, saved, td_at(h), lats, lons)
            pdf.savefig(fig, dpi=200)
            if args.png:
                fig.savefig(OUT / f"{stem}_{h:02d}00_{args.model}.png", dpi=150)
            plt.close(fig)
            print(f"  page {h:02d}:00 done", flush=True)
        d = pdf.infodict()
        d["Title"] = f"Comfort scale — South East Queensland, {args.date} {span}"
    print(f"Saved {pdf_path}")


if __name__ == "__main__":
    main()
