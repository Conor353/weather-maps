"""Base-map layers for the SEQ maps: coastline, sea, state border, dams and
lakes, rivers and main roads.

The finished layers are committed as data/basemap_seq.geojson.gz (0.3 MB), so
drawing a map needs no downloads. Rebuild it from the sources below with
    .venv/bin/python basemap.py --rebuild          (reuses downloads in .cache/)
    .venv/bin/python basemap.py --rebuild --fresh  (downloads OSM data again)

Sources:
  coastline  GSHHG full resolution, via cartopy (shows Bribie Island,
             Pumicestone Passage and the Moreton Bay islands)
  border     Natural Earth 10m state boundary lines (border only, not coast)
  water      OpenStreetMap via Overpass: rivers, reservoirs and lakes
  roads      OpenStreetMap via Overpass: motorway, trunk and primary roads

OpenStreetMap data is (c) OpenStreetMap contributors, ODbL; the maps credit it,
and the committed data file is shared under the ODbL (see data/README.md).
"""

from __future__ import annotations

import argparse
import gzip
import json
import time
from functools import lru_cache
from pathlib import Path

import cartopy.crs as ccrs
import cartopy.feature as cfeature
import cartopy.io.shapereader as shpreader
import numpy as np
import requests
import shapely
from shapely.geometry import LineString, Polygon, box, shape
from shapely.ops import linemerge, polygonize, unary_union

HERE = Path(__file__).parent
CACHE = HERE / ".cache"                            # raw downloads (not committed)
DATA = HERE / "data" / "basemap_seq.geojson.gz"    # built layers (committed)
DATA_VERSION = 1
# Main Overpass server first, then public mirrors; any of them can be busy or down.
OVERPASS = ["https://overpass-api.de/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter",
            "https://overpass.private.coffee/api/interpreter"]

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
        for attempt in range(9):  # rotate servers, backing off as the servers ask
            url = OVERPASS[attempt % len(OVERPASS)]
            try:
                r = requests.post(url, data={"data": q}, timeout=300,
                                  headers={"User-Agent": "weather-maps-script/0.1"})
                if r.ok and r.text.lstrip().startswith("{"):
                    break
                status = r.status_code
            except requests.RequestException as e:
                status = type(e).__name__
            print(f"  {url.split('/')[2]} unavailable ({status}); retrying in {wait} s", flush=True)
            time.sleep(wait)
            wait = min(wait * 2, 120)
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

    print("Building base map from GSHHG, Natural Earth and OpenStreetMap...", flush=True)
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
    return {"land": land, "border": border, "water": water.simplify(SIMPLIFY),
            "rivers": rivers, **{f"roads_{k}": v for k, v in roads.items()}}


def save(geoms: dict, bounds) -> None:
    """Write the layers as gzipped GeoJSON, one feature per layer, ~1 m precision."""
    fc = {"type": "FeatureCollection",
          "metadata": {"version": DATA_VERSION, "bounds": list(bounds), "credit": CREDIT,
                       "license": "ODbL 1.0 (OpenStreetMap-derived layers); see data/README.md"},
          "features": [{"type": "Feature", "properties": {"layer": k},
                        "geometry": json.loads(shapely.to_geojson(shapely.set_precision(g, 1e-5)))}
                       for k, g in geoms.items()]}
    DATA.parent.mkdir(exist_ok=True)
    DATA.write_bytes(gzip.compress(json.dumps(fc, separators=(",", ":")).encode(), 9, mtime=0))


@lru_cache(maxsize=1)
def layers(bounds: tuple) -> dict:
    """Base-map geometries for bounds (lon0, lon1, lat0, lat1). Loads the committed data
    file; builds it from the online sources only if it is missing or for other bounds."""
    data = json.loads(gzip.decompress(DATA.read_bytes())) if DATA.exists() else None
    if not data or data["metadata"]["version"] != DATA_VERSION \
            or data["metadata"]["bounds"] != list(bounds):
        save(_build(bounds), bounds)
        data = json.loads(gzip.decompress(DATA.read_bytes()))
    g = {f["properties"]["layer"]: shape(f["geometry"]) for f in data["features"]}
    lon0, lon1, lat0, lat1 = bounds
    g["sea"] = box(lon0, lat0, lon1, lat1).difference(g["land"])
    g["roads"] = {k: g.pop(f"roads_{k}") for k in ("motorway", "trunk", "primary")}
    return g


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


if __name__ == "__main__":
    import comfort_map  # for the map bounds

    ap = argparse.ArgumentParser(description="Rebuild data/basemap_seq.geojson.gz")
    ap.add_argument("--rebuild", action="store_true", help="rebuild from the online sources")
    ap.add_argument("--fresh", action="store_true", help="re-download OpenStreetMap data too")
    args = ap.parse_args()
    if not args.rebuild:
        ap.error("nothing to do; pass --rebuild")
    if args.fresh:
        for f in CACHE.glob("osm_*.json"):
            f.unlink()
    bounds = comfort_map.BASEMAP_BOUNDS
    save(_build(bounds), bounds)
    print(f"Wrote {DATA} ({DATA.stat().st_size / 1e6:.2f} MB)")
