# Base-map data

`basemap_seq.geojson.gz` holds the finished base-map layers for the South East
Queensland maps (coastline, state border, dams and lakes, rivers, main roads),
so the maps can be drawn without downloading anything. Rebuild it with
`python basemap.py --rebuild` (add `--fresh` to re-download OpenStreetMap data).

Sources and licences:

- Rivers, dams, lakes and roads: © OpenStreetMap contributors, from
  https://www.openstreetmap.org. These layers are made available under the
  Open Database License (ODbL) 1.0: https://opendatacommons.org/licenses/odbl/1-0/
- Coastline: GSHHG (Wessel and Smith), LGPL.
- QLD/NSW border: Natural Earth (public domain).
