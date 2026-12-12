"""Base-map layers for the SEQ maps: coastline, sea, state border, dams and
lakes, rivers and main roads.

Sources (downloaded once, then cached in .cache/):
  coastline  GSHHG full resolution, via cartopy (shows Bribie Island,
             Pumicestone Passage and the Moreton Bay islands)
  border     Natural Earth 10m state boundary lines (border only, not coast)
  water      OpenStreetMap via Overpass: rivers, reservoirs and lakes
  roads      OpenStreetMap via Overpass: motorway, trunk and primary roads

OpenStreetMap data is (c) OpenStreetMap contributors, ODbL; the maps credit it.
"""

from __future__ import annotations

import json
import pickle
import time
from functools import lru_cache
from pathlib import Path

import cartopy.crs as ccrs
import cartopy.feature as cfeature
import cartopy.io.shapereader as shpreader
import numpy as np
import requests
from shapely.geometry import LineString, MultiLineString, Polygon, box
from shapely.ops import linemerge, polygonize, unary_union

CACHE = Path(__file__).parent / ".cache"
OVERPASS = "https://overpass-api.de/api/interpreter"
CACHE_VERSION = 2

SEA = "#dfe9f2"
WATER_EDGE = "#2b7bba"
CREDIT = "Map data © OpenStreetMap contributors, GSHHG, Natural Earth."

MIN_WATER_KM2 = 0.5   # drop farm dams; keeps Wivenhoe, Somerset, Hinze, Borumba, etc.
SIMPLIFY = 0.0003     # degrees (~30 m), below one pixel at 300 dpi

QUERIES = {
    "rivers": 'way["waterway"="river"]({bb});',
    "water": '(way["natural"="water"]["water"~"^(reservoir|lake)$"]({bb});'
             'relation["natural"="water"]["water"~"^(reservoir|lake)$"]({bb});'
             'way["landuse"="reservoir"]({bb});relation["landuse"="reservoir"]({bb}););',
    "roads": 'way["highway"~"^(motorway|trunk|primary)$"]({bb});',
}


def overpass(name: str, bounds) -> list[dict]:
    """OSM elements for one query, cached as .cache/osm_<name>.json."""
    path = CACHE / f"osm_{name}.json"
    if not path.exists():
        lon0, lon1, lat0, lat1 = bounds
        q = f"[out:json][timeout:180];{QUERIES[name].format(bb=f'{lat0},{lon0},{lat1},{lon1}')}out geom;"
        wait = 10
        for _ in range(6):  # the public server asks for exponential backoff when busy
            r = requests.post(OVERPASS, data={"data": q}, timeout=300,
                              headers={"User-Agent": "weather-maps-script/0.1"})
            if r.ok and r.text.lstrip().startswith("{"):
                break
            print(f"  Overpass busy ({r.status_code}); retrying in {wait} s", flush=True)
            time.sleep(wait)
            wait *= 2
        else:
            raise RuntimeError(f"Overpass unavailable for {name}; try again later")
        CACHE.mkdir(exist_ok=True)
        path.write_text(r.text)
    return json.loads(path.read_text())["elements"]


def _line(geom) -> LineString | None:
    pts = [(p["lon"], p["lat"]) for p in geom if p]
    return LineString(pts) if len(pts) >= 2 else None


def _water_polygons(elements) -> list:
    polys = []
    for e in elements:
        if e["type"] == "way":
            pts = [(p["lon"], p["lat"]) for p in e.get("geometry", [])]
            if len(pts) >= 4 and pts[0] == pts[-1]:
                polys.append(Polygon(pts))
        else:  # multipolygon relation: assemble outer and inner rings from member ways
            ring = {"outer": [], "inner": []}
            for m in e.get("members", []):
                if m.get("type") == "way" and m.get("role") in ring and (ln := _line(m.get("geometry", []))):
                    ring[m["role"]].append(ln)
            outer = unary_union(list(polygonize(linemerge(ring["outer"])))) if ring["outer"] else None
            if outer is None or outer.is_empty:
                continue
            if ring["inner"]:
                outer = outer.difference(unary_union(list(polygonize(linemerge(ring["inner"])))))
            polys.append(outer)
    out = []
    for p in polys:
        p = p if p.is_valid else p.buffer(0)
        if not p.is_empty and p.area * 111.32**2 * np.cos(np.radians(p.centroid.y)) >= MIN_WATER_KM2:
            out.append(p)
    return out


def _merge_lines(lines, frame):
    merged = linemerge(unary_union([ln for ln in lines if ln is not None]))
    return merged.intersection(frame).simplify(SIMPLIFY)


def _build(bounds) -> dict:
    lon0, lon1, lat0, lat1 = bounds
    frame = box(lon0, lat0, lon1, lat1)

    print("Building base map (one-off; cached in .cache/)...", flush=True)
    coast = cfeature.GSHHSFeature(scale="f", levels=[1]).intersecting_geometries(list(bounds))
    land = unary_union([g.intersection(frame) for g in coast]).simplify(SIMPLIFY / 3)

    path = shpreader.natural_earth(resolution="10m", category="cultural",
                                   name="admin_1_states_provinces_lines")
    border = unary_union([r.geometry for r in shpreader.Reader(path).records()
                          if r.geometry is not None
                          and r.attributes.get("ADM0_A3") == "AUS"]).intersection(frame)

    water = unary_union(_water_polygons(overpass("water", bounds))).intersection(land)
    rivers = _merge_lines((_line(e.get("geometry", [])) for e in overpass("rivers", bounds)), frame)
    roads = {}
    elements = overpass("roads", bounds)
    for cls in ("motorway", "trunk", "primary"):
        roads[cls] = _merge_lines((_line(e.get("geometry", [])) for e in elements
                                   if e["tags"].get("highway") == cls), frame)
    return {"version": CACHE_VERSION, "bounds": list(bounds), "land": land,
            "sea": frame.difference(land), "border": border, "water": water.simplify(SIMPLIFY),
            "rivers": rivers, "roads": roads}


@lru_cache(maxsize=1)
def layers(bounds: tuple) -> dict:
    """All base-map geometries for bounds (lon0, lon1, lat0, lat1), cached on disk."""
    path = CACHE / "basemap.pkl"
    if path.exists():
        data = pickle.loads(path.read_bytes())
        if data.get("version") == CACHE_VERSION and data.get("bounds") == list(bounds):
            return data
    data = _build(bounds)
    CACHE.mkdir(exist_ok=True)
    path.write_bytes(pickle.dumps(data))
    return data


def draw(ax, bounds: tuple) -> None:
    """Draw the base map over the colour fill (which sits at zorder 1)."""
    L = layers(bounds)
    pc = ccrs.PlateCarree()
    ax.add_geometries([L["sea"]], pc, facecolor=SEA, edgecolor="none", zorder=2, rasterized=True)
    ax.add_geometries([L["water"]], pc, facecolor=SEA, edgecolor=WATER_EDGE, linewidth=0.4,
                      zorder=2.2)
    ax.add_geometries([L["rivers"]], pc, facecolor="none", edgecolor=WATER_EDGE, linewidth=0.6,
                      zorder=2.3)
    for cls, colour, lw in (("primary", "#7a6a5a", 0.3), ("trunk", "#4a4038", 0.65),
                            ("motorway", "#2e2824", 1.0)):
        ax.add_geometries([L["roads"][cls]], pc, facecolor="none", edgecolor=colour,
                          linewidth=lw, zorder=2.5)
    ax.add_geometries([L["land"]], pc, facecolor="none", edgecolor="#333", linewidth=0.6, zorder=3)
    ax.add_geometries([L["border"]], pc, facecolor="none", edgecolor="#555", linewidth=0.8,
                      linestyle=(0, (4, 2)), zorder=3)
