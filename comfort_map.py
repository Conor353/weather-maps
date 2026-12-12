"""Comfort maps for South East Queensland.

Two metrics, each drawn with discrete, labelled colour bands:

dewpoint (default)
    Forecast dew point classified with the "Temperature, Relative Humidity and
    Dew Point" comfort chart (kept locally in comfort_scales/, not published).
    The chart looks like a temperature x humidity table, but every coloured
    cell is decided by its dew point alone, in 3 degC steps:
        < 7 off chart (blank) | 7-10 Dry | 10-13, 13-16 Comfortable |
        16-19 Alright | 19-22 Uncomfortable | 22-25, 25-29 Very Uncomfortable |
        >= 29 off chart (blank)

utci
    Universal Thermal Climate Index: a "feels like" temperature for a person
    outdoors, from air temperature, humidity, wind and the heat absorbed from
    sun, sky and ground (see thermal.py). Classified with the 10 official UTCI
    thermal stress categories (Broede et al. 2012). Default: standing in the
    sun; --shade for out of direct sun.

Data: ECMWF IFS 9 km forecast via Open-Meteo (free, no key, non-commercial).
Open-Meteo corrects temperature for each point's real elevation, so the
ranges and valleys show up even though the model grid is 9 km.

Usage:
    .venv/bin/python comfort_map.py                           # dew point, today 2 pm (PNG)
    .venv/bin/python comfort_map.py --hours 11-20             # 11 am-8 pm, one map per PDF page
    .venv/bin/python comfort_map.py --metric utci --hours 11-20
    .venv/bin/python comfort_map.py --metric utci --shade --hours 15 --date 2026-12-13
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

import cartopy.crs as ccrs
import cartopy.io.shapereader as shpreader
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np
import requests
from matplotlib.backends.backend_pdf import PdfPages
from scipy import ndimage
from scipy.interpolate import RegularGridInterpolator
from shapely.geometry import Point
from shapely.ops import unary_union
from shapely.prepared import prep

import basemap
import thermal

BRISBANE = ZoneInfo("Australia/Brisbane")
API = "https://api.open-meteo.com/v1/forecast"
HERE = Path(__file__).parent
OUT = HERE / "output"
DPI = 300      # default PNG resolution, and of the colour fill inside PDFs (--dpi)
UPSAMPLE = 10  # draw on a grid 10x finer than the forecast grid (0.005 deg, ~500 m)

# South East Queensland: Gympie/Noosa down to the NSW border, Toowoomba to the coast.
LON_MIN, LON_MAX = 151.70, 153.65
LAT_MIN, LAT_MAX = -28.45, -25.90
BASEMAP_BOUNDS = (LON_MIN - 0.1, LON_MAX + 0.1, LAT_MIN - 0.1, LAT_MAX + 0.1)

# Hourly fields fetched once per day and shared by all metrics. Keep this at
# 10 or fewer: Open-Meteo counts more than 10 variables as extra API calls.
VARS = [
    "temperature_2m", "relative_humidity_2m", "dew_point_2m", "wind_speed_10m",
    "cloud_cover", "surface_temperature", "shortwave_radiation_instant",
    "direct_normal_irradiance_instant", "diffuse_radiation_instant",
    "direct_radiation_instant",
]

# Label side per town: "r" (right of dot, default), "l" (left), optional vertical nudge in points.
LABEL_POS = {"Brisbane": ("l", 9), "Nambour": ("r", 14), "Beaudesert": ("r", -6),
             "Kenilworth": ("l", 0), "Imbil": ("r", 0),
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
    "Imbil": (-26.459, 152.678),
    "Kenilworth": (-26.597, 152.729),
    "Kilcoy": (-26.943, 152.565),
    "Boonah": (-27.997, 152.682),
    "Redcliffe": (-27.230, 153.110),
    "Cleveland": (-27.527, 153.265),
}


# ---- metrics -----------------------------------------------------------------

@dataclass
class LegendItem:
    label: str
    note: str            # smaller text under the label; may contain "\n"
    classes: list[int]   # colour indices; two classes give a split swatch
    always: bool = True  # False: only shown when the map contains these classes


@dataclass
class Metric:
    key: str
    title: str
    subtitle: str
    edges: list[float]
    colours: list[str]
    legend: list[LegendItem]
    compute: Callable[[dict], np.ndarray]           # fields (N, 24) -> values (N, 24)
    town_label: Callable[[dict, np.ndarray], str]   # fields at one hour, value -> label
    source_note: str


def dewpoint_metric(shade: bool) -> Metric:
    return Metric(
        key="comfort",
        title="Comfort scale — South East Queensland",
        subtitle="forecast dew point",
        edges=[-60, 7, 10, 13, 16, 19, 22, 25, 29, 60],
        colours=[  # exact fill colours sampled from the PDF, plus two off-chart colours
            "#e6e6e6", "#66ccff", "#66ff00", "#ccff66", "#ffff99",
            "#ffd320", "#ff9900", "#ff6600", "#a50026",
        ],
        legend=[
            LegendItem("Off chart (dry)", "dew point < 7°", [0], always=False),
            LegendItem("Dry", "dew point 7–10°", [1]),
            LegendItem("Comfortable", "dew point 10–16°", [2, 3]),
            LegendItem("Alright", "dew point 16–19°", [4]),
            LegendItem("Uncomfortable", "dew point 19–22°", [5]),
            LegendItem("Very Uncomfortable", "dew point 22–29°", [6, 7]),
            LegendItem("Off chart", "dew point ≥ 29°", [8], always=False),
        ],
        compute=lambda f: f["dew_point_2m"],
        town_label=lambda f, v: f"{f['temperature_2m']:.0f}° · {f['relative_humidity_2m']:.0f}%"
                                f" · Td {v:.0f}°",
        source_note="Bands: Temperature, Relative Humidity and Dew Point comfort chart.  "
                    "Town labels: temperature · relative humidity · dew point (Td).",
    )


def utci_metric(shade: bool) -> Metric:
    def compute(f):
        tr = thermal.mean_radiant_temperature(
            f["temperature_2m"], f["dew_point_2m"], f["cloud_cover"],
            f["shortwave_radiation_instant"], f["direct_normal_irradiance_instant"],
            f["diffuse_radiation_instant"], f["direct_radiation_instant"],
            f["surface_temperature"], shade=shade)
        return thermal.utci(f["temperature_2m"], tr, f["wind_speed_10m"],
                            f["relative_humidity_2m"])

    where = "in the shade" if shade else "in the sun"
    return Metric(
        key="utci_shade" if shade else "utci",
        title="Thermal comfort (UTCI) — South East Queensland",
        subtitle=f"feels-like temperature for a person outdoors {where}",
        edges=[-100, -40, -27, -13, 0, 9, 26, 32, 38, 46, 100],
        colours=[
            "#1d3f8f", "#2f6fbd", "#4f9be0", "#8cc8f0", "#c9e8fa",  # cold stress
            "#ccff66",                                              # no thermal stress
            "#ffd320", "#ff9900", "#ff4a00", "#b0002a",              # heat stress
        ],
        legend=[
            LegendItem("Extreme cold", "extreme cold stress\nUTCI below −40°", [0], always=False),
            LegendItem("Severe cold", "very strong cold stress\nUTCI −40 to −27°", [1], always=False),
            LegendItem("Very cold", "strong cold stress\nUTCI −27 to −13°", [2], always=False),
            LegendItem("Cold", "moderate cold stress\nUTCI −13 to 0°", [3], always=False),
            LegendItem("Cool", "slight cold stress\nUTCI 0–9°", [4]),
            LegendItem("Comfortable", "no thermal stress\nUTCI 9–26°", [5]),
            LegendItem("Warm", "moderate heat stress\nUTCI 26–32°", [6]),
            LegendItem("Hot", "strong heat stress\nUTCI 32–38°", [7]),
            LegendItem("Very hot", "very strong heat stress\nUTCI 38–46°", [8]),
            LegendItem("Extreme heat", "extreme heat stress\nUTCI above 46°", [9]),
        ],
        compute=compute,
        town_label=lambda f, v: f"air {f['temperature_2m']:.0f}° · UTCI {v:.0f}°",
        source_note="UTCI via pythermalcomfort. Mean radiant temperature estimated from solar "
                    "radiation, cloud and ground temperature (after Di Napoli et al. 2020).\n"
                    f"Assumes a person standing {where}.  Categories: official UTCI "
                    "thermal stress scale (Bröde et al. 2012).",
    )


METRICS = {"dewpoint": dewpoint_metric, "utci": utci_metric}


# ---- data --------------------------------------------------------------------

def fetch_points(lats, lons, date: str, model: str) -> list[dict]:
    """All VARS, 24 hourly values each, for the given points on one day."""
    out = []
    for i in range(0, len(lats), 100):
        params = {
            "latitude": ",".join(f"{v:.4f}" for v in lats[i:i + 100]),
            "longitude": ",".join(f"{v:.4f}" for v in lons[i:i + 100]),
            "hourly": ",".join(VARS),
            "models": model,
            "timezone": "Australia/Brisbane",
            "wind_speed_unit": "ms",
            "start_date": date,
            "end_date": date,
        }
        for attempt in range(10):
            try:
                r = requests.get(API, params=params, timeout=90)
            except (requests.Timeout, requests.ConnectionError) as e:
                wait = min(15 * 2**attempt, 300)  # network hiccup: back off and retry
                print(f"  {type(e).__name__}; retrying in {wait} s", flush=True)
                time.sleep(wait)
                continue
            if r.status_code == 429:  # rate limit: wait for the minute to roll over
                print(f"  rate-limited ({r.json().get('reason', '')}); waiting 60 s", flush=True)
                time.sleep(60)
                continue
            if r.status_code >= 500:  # server trouble: back off and retry
                wait = min(15 * 2**attempt, 300)
                print(f"  server error {r.status_code}; retrying in {wait} s", flush=True)
                time.sleep(wait)
                continue
            r.raise_for_status()
            break
        else:
            raise RuntimeError("Open-Meteo kept failing after 10 attempts; try again later")
        data = r.json()
        for d in data if isinstance(data, list) else [data]:
            h = d["hourly"]
            assert h["time"][0] == f"{date}T00:00" and len(h["time"]) == 24
            out.append({v: h[v] for v in VARS})
        print(f"  fetched {min(i + 100, len(lats))}/{len(lats)} points", flush=True)
        # Each location counts as one call; stay under Open-Meteo's 600 calls/minute.
        if i + 100 < len(lats):
            time.sleep(len(lats[i:i + 100]) * 60 / 550)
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


def as_fields(points: list[dict]) -> dict[str, np.ndarray]:
    """List of per-point dicts -> {var: float array (points, 24)}, None -> NaN."""
    return {v: np.array([[np.nan if x is None else x for x in p[v]] for p in points])
            for v in VARS}


def parse_hours(text: str) -> list[int]:
    """'14' -> [14]; '11-20' -> [11..20]; '9,12,15' -> [9, 12, 15]."""
    hours = []
    for part in text.split(","):
        a, _, b = part.partition("-")
        hours += list(range(int(a), int(b or a) + 1))
    if not all(0 <= h <= 23 for h in hours):
        raise argparse.ArgumentTypeError("hours must be 0-23")
    return hours


# ---- plotting ----------------------------------------------------------------

def fill_nearest(a: np.ndarray) -> np.ndarray:
    """Replace NaNs with the value of the nearest non-NaN cell."""
    mask = np.isnan(a)
    if not mask.any():
        return a
    idx = ndimage.distance_transform_edt(mask, return_distances=False, return_indices=True)
    return a[tuple(idx)]



def render(metric: Metric, date: str, hour: int, grid: np.ndarray, towns: dict,
           run: str | None, lats, lons) -> plt.Figure:
    """Draw one map. grid: coarse 2-D field of metric values for that hour.
    towns: {name: (fields at that hour, metric value)}."""
    # Draw on a much finer grid with smooth (cubic) interpolation, so band
    # edges are curves rather than steps. This adds no detail beyond the forecast data;
    # it only stops the map looking pixelated. Sea points (no data) are filled with the
    # nearest land value first; the sea is painted over afterwards anyway.
    fine_lon = np.linspace(LON_MIN, lons[-1], (len(lons) - 1) * UPSAMPLE + 1)
    fine_lat = np.linspace(LAT_MIN, lats[-1], (len(lats) - 1) * UPSAMPLE + 1)
    interp = RegularGridInterpolator((lats, lons), fill_nearest(grid), method="cubic",
                                     bounds_error=False)
    FLAT, FLON = np.meshgrid(fine_lat, fine_lon, indexing="ij")
    fine = interp(np.stack([FLAT, FLON], axis=-1))

    proj = ccrs.PlateCarree()
    fig = plt.figure(figsize=(9.5, 12), dpi=150)
    ax = fig.add_axes([0.04, 0.15, 0.92, 0.75], projection=proj)
    ax.set_extent([LON_MIN, LON_MAX, LAT_MIN, LAT_MAX], crs=proj)
    cs = ax.contourf(FLON, FLAT, fine, levels=metric.edges, colors=metric.colours, transform=proj)
    cs.set_rasterized(True)  # keeps the PDF small; text and coastlines stay vector
    basemap.draw(ax, BASEMAP_BOUNDS)  # sea, dams, rivers, roads, coastline, state border
    gl = ax.gridlines(draw_labels=True, linewidth=0.3, color="#888", alpha=0.5, zorder=4)
    gl.top_labels = gl.right_labels = False
    gl.xlabel_style = gl.ylabel_style = {"size": 8, "color": "#555"}

    for name, (lat, lon) in TOWNS.items():
        f, v = towns[name]
        ax.plot(lon, lat, "o", ms=4, mfc="#222", mec="white", mew=0.8, transform=proj, zorder=5)
        side, dy = LABEL_POS.get(name, ("r", 0))
        right = side == "r"
        label = f"{name}\n{metric.town_label(f, v)}" if np.isfinite(v) else name
        ax.annotate(label, (lon, lat), xytext=(5 if right else -5, dy), textcoords="offset points",
                    ha="left" if right else "right", va="center", fontsize=7.2,
                    color="#111", zorder=6, linespacing=1.15,
                    bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.75))
    ax.text(153.62, -26.0, "Coral Sea", fontsize=9, style="italic", color="#6a8299",
            ha="right", transform=proj, zorder=4)
    ax.text(152.85, -28.425, "NSW", fontsize=9, color="#555", ha="center", transform=proj, zorder=4)

    when = dt.datetime.fromisoformat(f"{date}T{hour:02d}:00")
    hr = when.strftime("%I").lstrip("0")
    ampm = "am" if hour < 12 else "pm"
    fig.text(0.04, 0.955, metric.title, fontsize=17, weight="bold")
    fig.text(0.04, 0.928, f"{when:%A} {when.day} {when:%B %Y}, {hr}:00 {ampm} AEST"
             f"  ·  {metric.subtitle}", fontsize=11.5, color="#333")

    # Legend styled after the PDF's key: split swatches for the two-shade bands.
    present = set(np.unique(np.digitize(fine[~np.isnan(fine)], metric.edges[1:-1])))
    items = [it for it in metric.legend if it.always or present & set(it.classes)]
    lx, ly, h, gap = 0.05, 0.102, 0.018, 0.022
    w = min(0.15, (0.90 - gap * (len(items) - 1)) / len(items))
    for k, it in enumerate(items):
        x = lx + k * (w + gap)
        n = len(it.classes)
        for m, c in enumerate(it.classes):
            fig.patches.append(mpatches.Rectangle((x + m * w / n, ly), w / n, h,
                                                  transform=fig.transFigure,
                                                  fc=metric.colours[c], ec="none"))
        fig.text(x + w / 2, ly - 0.008, it.label, ha="center", va="top", fontsize=8.5)
        fig.text(x + w / 2, ly - 0.024, it.note, ha="center", va="top", fontsize=7,
                 color="#555", linespacing=1.3)

    run_txt = f" (run {run})" if run else ""
    fig.text(0.04, 0.010, f"Data: ECMWF IFS 9 km forecast{run_txt} via Open-Meteo.com (CC BY 4.0), "
             f"elevation-corrected.  {basemap.CREDIT}\n{metric.source_note}", fontsize=6.8, color="#666",
             linespacing=1.4, va="bottom")
    return fig


# ---- main --------------------------------------------------------------------

def main():
    today = dt.datetime.now(BRISBANE).date().isoformat()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--metric", choices=METRICS, default="dewpoint",
                    help="what to map (default dewpoint)")
    ap.add_argument("--shade", action="store_true",
                    help="utci: person out of direct sun (default: in the sun)")
    ap.add_argument("--date", default=today, help="YYYY-MM-DD, Brisbane time (default today)")
    ap.add_argument("--hours", type=parse_hours, default=[14],
                    help="Brisbane-time hour(s): 14, 11-20 or 9,12,15 (default 14). "
                         "More than one hour makes a PDF with one map per page.")
    ap.add_argument("--png", action="store_true", help="with several hours, also save each as PNG")
    ap.add_argument("--dpi", type=int, default=DPI,
                    help=f"PNG resolution and PDF colour-fill resolution (default {DPI}; "
                         "about 150 suits the web)")
    ap.add_argument("--model", default="ecmwf_ifs", help="Open-Meteo model (default ecmwf_ifs)")
    ap.add_argument("--res", type=float, default=0.05, help="fetch grid spacing in degrees")
    ap.add_argument("--refresh", action="store_true", help="ignore cached data")
    args = ap.parse_args()
    metric = METRICS[args.metric](args.shade)

    OUT.mkdir(exist_ok=True)
    cache = OUT / f"forecast_seq_{args.date}_{args.model}_{args.res}.json"

    lons = np.round(np.arange(LON_MIN, LON_MAX + 1e-9, args.res), 4)
    lats = np.round(np.arange(LAT_MIN, LAT_MAX + 1e-9, args.res), 4)
    LON, LAT = np.meshgrid(lons, lats)

    saved = json.loads(cache.read_text()) if cache.exists() and not args.refresh else None
    if saved is None or saved.get("vars") != VARS:
        land = land_geometry()
        near_land = prep(land.buffer(args.res * 1.5))  # keep a margin so coast interpolates
        idx = np.flatnonzero([near_land.contains(Point(x, y))
                              for x, y in zip(LON.ravel(), LAT.ravel())])
        print(f"Fetching {len(idx)} grid points + {len(TOWNS)} towns from Open-Meteo "
              f"({args.model}, {args.date}, all hours)...")
        grid_pts = fetch_points(LAT.ravel()[idx], LON.ravel()[idx], args.date, args.model)
        names = list(TOWNS)
        town_pts = fetch_points([TOWNS[n][0] for n in names], [TOWNS[n][1] for n in names],
                                args.date, args.model)
        saved = {"vars": VARS, "idx": idx.tolist(), "grid": grid_pts,
                 "towns": dict(zip(names, town_pts)), "run": model_run(args.model)}
        cache.write_text(json.dumps(saved))

    missing = [n for n in TOWNS if n not in saved["towns"]]
    if missing:  # towns added since the data was cached: fetch just those points
        run_now = model_run(args.model)
        if saved.get("run") and run_now and run_now != saved["run"]:
            print(f"Note: new towns come from the {run_now} run, the map from {saved['run']}; "
                  "use --refresh to put everything on the latest run.")
        print(f"Fetching {len(missing)} new town(s): {', '.join(missing)}")
        pts = fetch_points([TOWNS[n][0] for n in missing], [TOWNS[n][1] for n in missing],
                           args.date, args.model)
        saved["towns"].update(zip(missing, pts))
        cache.write_text(json.dumps(saved))

    grid_fields = as_fields(saved["grid"])
    grid_vals = metric.compute(grid_fields)                       # (points, 24)
    names = list(TOWNS)
    town_fields = as_fields([saved["towns"][n] for n in names])
    town_vals = metric.compute(town_fields)                       # (towns, 24)

    def draw(hour):
        grid = np.full(LON.size, np.nan)
        grid[saved["idx"]] = grid_vals[:, hour]
        if np.isnan(grid).all():
            raise SystemExit(f"{args.model} returned no data for {hour:02d}:00.")
        towns = {n: ({v: town_fields[v][i, hour] for v in VARS}, town_vals[i, hour])
                 for i, n in enumerate(names)}
        return render(metric, args.date, hour, grid.reshape(LON.shape), towns, saved["run"],
                      lats, lons)

    stem = f"{metric.key}_seq_{args.date}"
    if len(args.hours) == 1:
        h = args.hours[0]
        png = OUT / f"{stem}_{h:02d}00_{args.model}.png"
        draw(h).savefig(png, dpi=args.dpi)
        print(f"Saved {png}")
        return

    span = f"{args.hours[0]:02d}00-{args.hours[-1]:02d}00"
    pdf_path = OUT / f"{stem}_{span}_{args.model}.pdf"
    with PdfPages(pdf_path) as pdf:
        for h in args.hours:
            fig = draw(h)
            pdf.savefig(fig, dpi=args.dpi)
            if args.png:
                fig.savefig(OUT / f"{stem}_{h:02d}00_{args.model}.png", dpi=args.dpi)
            plt.close(fig)
            print(f"  page {h:02d}:00 done", flush=True)
        pdf.infodict()["Title"] = f"{metric.title}, {args.date} {span}"
    print(f"Saved {pdf_path}")


if __name__ == "__main__":
    main()
