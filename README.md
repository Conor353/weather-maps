# South East Queensland comfort maps

Daily forecast maps of how comfortable it feels outdoors across South East
Queensland, from 11 am to 8 pm:

- **Dew point comfort**: how sticky the air feels (Dry, Comfortable, Alright,
  Uncomfortable, Very Uncomfortable).
- **Thermal comfort (UTCI)**: a "feels like" temperature for a person standing
  in the sun, using the official UTCI heat stress categories.

**Website:** https://conor353.github.io/weather-maps/ (updated automatically
around 5 am and 10:30 am AEST, with later backup attempts in case GitHub skips
a scheduled run).

These are automatically generated computer forecasts, not official forecasts
or warnings. For those, see the [Bureau of Meteorology](https://www.bom.gov.au/qld/).

## Running it locally

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

.venv/bin/python comfort_map.py                         # dew point map, today 2 pm (PNG)
.venv/bin/python comfort_map.py --hours 11-20           # 11 am to 8 pm, one map per PDF page
.venv/bin/python comfort_map.py --metric utci --hours 11-20
.venv/bin/python make_site.py                           # build the website in site/
```

Maps go to `output/`. The coastline, rivers, dams and roads come from
`data/basemap_seq.geojson.gz`, so nothing but the forecast is downloaded
(`python basemap.py --rebuild` refreshes that file).

| File | What it does |
|---|---|
| `comfort_map.py` | Fetches the forecast and draws the maps |
| `thermal.py` | Mean radiant temperature and UTCI calculations |
| `basemap.py` | Coastline, rivers, dams, roads and state border |
| `data/` | The built base map (OpenStreetMap-derived, ODbL) |
| `make_site.py` | Builds the static website from the day's maps |
| `.github/workflows/daily-maps.yml` | Makes and publishes the maps every morning |

## Data and credits

- Forecasts: ECMWF IFS 9 km via [Open-Meteo](https://open-meteo.com/) (CC BY 4.0).
  The free Open-Meteo API is for non-commercial use.
- Map data: © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors
  (ODbL), GSHHG coastline, Natural Earth.
- UTCI: [pythermalcomfort](https://github.com/CenterForTheBuiltEnvironment/pythermalcomfort);
  mean radiant temperature after Di Napoli et al. (2020).
- Dew point bands: from the "Temperature, Relative Humidity and Dew Point"
  comfort chart.
