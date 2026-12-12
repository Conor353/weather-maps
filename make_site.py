"""Build the static website from the day's maps.

Copies the PNGs and PDFs that comfort_map.py wrote to output/ into
<site>/<date>/, makes thumbnails, writes a plain HTML page for the day,
makes the front page (index.html) a copy of the latest day, and prunes days
older than --keep. Run after comfort_map.py has made both metrics, e.g.

    .venv/bin/python comfort_map.py --hours 11-20 --png --dpi 150
    .venv/bin/python comfort_map.py --metric utci --hours 11-20 --png --dpi 150
    .venv/bin/python make_site.py

then open site/index.html in a browser. The GitHub Actions workflow does the
same every morning and publishes site/ to GitHub Pages.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import shutil
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image

BRISBANE = ZoneInfo("Australia/Brisbane")
HERE = Path(__file__).parent
OUT = HERE / "output"

METRICS = [  # (file key from comfort_map.py, column heading)
    ("comfort", "Dew point comfort"),
    ("utci", "Thermal comfort (UTCI)"),
]
THUMB_WIDTH = 360

CSS = """
body { font-family: Georgia, "Times New Roman", serif; max-width: 1000px; margin: 1em auto;
       padding: 0 12px; background: #fffff4; color: #111; line-height: 1.45; }
h1 { margin-bottom: 0.2em; }
h2 { border-bottom: 1px solid #999; padding-bottom: 2px; margin-top: 1.6em; }
img { max-width: 100%; height: auto; border: 1px solid #999; }
table { border-collapse: collapse; width: 100%; }
th, td { border: 1px solid #999; padding: 4px; text-align: center; }
th { background: #e8e8d6; }
td.hour { white-space: nowrap; font-weight: bold; }
.small { font-size: 0.85em; color: #333; }
a { color: #0000ee; } a:visited { color: #551a8b; }
h3 { margin-bottom: 0.3em; }
.eq { text-align: center; margin: 0.8em 0; font-size: 1.05em; }
table.bands { width: auto; margin: 0.6em 0 1em; }
table.bands td { text-align: left; padding: 3px 10px; }
.sw { display: inline-block; width: 1.6em; height: 1em; border: 1px solid #777;
      vertical-align: middle; }
"""


def hour_label(h: int) -> str:
    return f"{h % 12 or 12} {'am' if h < 12 else 'pm'}"


def long_date(d: dt.date) -> str:
    return f"{d:%A} {d.day} {d:%B %Y}"


def mb(path: Path) -> str:
    return f"{path.stat().st_size / 1e6:.1f} MB"


def copy_day(date: str, model: str, hours: list[int], day_dir: Path) -> dict:
    """Copy this day's maps into day_dir; returns what was found."""
    day_dir.mkdir(parents=True, exist_ok=True)
    (day_dir / "thumbs").mkdir(exist_ok=True)
    found = {"png": {}, "pdf": {}}
    span = f"{hours[0]:02d}00-{hours[-1]:02d}00"
    for key, _ in METRICS:
        pdf = OUT / f"{key}_seq_{date}_{span}_{model}.pdf"
        if pdf.exists():
            shutil.copy2(pdf, day_dir / f"{key}_{date}.pdf")
            found["pdf"][key] = f"{key}_{date}.pdf"
        for h in hours:
            png = OUT / f"{key}_seq_{date}_{h:02d}00_{model}.png"
            if not png.exists():
                continue
            name = f"{key}_{h:02d}00.png"
            shutil.copy2(png, day_dir / name)
            with Image.open(png) as im:
                im = im.convert("RGB")
                im.thumbnail((THUMB_WIDTH, THUMB_WIDTH * 2))
                im.save(day_dir / "thumbs" / f"{key}_{h:02d}00.jpg", quality=82, optimize=True)
            found["png"][(key, h)] = name
    if not found["png"]:
        raise SystemExit(f"No maps for {date} in {OUT}; run comfort_map.py first.")
    return found


def band_table(metric) -> str:
    """Colour key for one metric, built from the same definitions the maps use."""
    rows = ""
    for it in metric.legend:
        swatch = "".join(f'<span class="sw" style="background:{metric.colours[c]}"></span>'
                         for c in it.classes)
        lines = it.note.split("\n")
        rng = lines[-1].replace("dew point ", "").replace("UTCI ", "")
        extra = f"<td>{html.escape(lines[0])}</td>" if len(lines) > 1 else ""
        rows += f"<tr><td>{swatch}</td><td>{html.escape(it.label)}</td>{extra}<td>{html.escape(rng)}</td></tr>\n"
    head = "<th>UTCI stress category</th>" if "\n" in metric.legend[0].note else ""
    return (f'<table class="bands"><tr><th>Colour</th><th>Band</th>{head}<th>Range</th></tr>\n'
            f"{rows}</table>")


def about_html() -> str:
    from comfort_map import dewpoint_metric, utci_metric
    return f"""<h2 id="about">About the scales</h2>

<h3>Dew point comfort</h3>
<p>The <b>dew point</b> is the temperature the air would have to cool to before its water
vapour starts condensing into dew. It measures how much moisture the air actually holds,
and unlike relative humidity it doesn't change just because the air warms up during the
day. That makes it a good guide to how sticky it feels: your body cools by evaporating
sweat, and evaporation slows down as the moisture in the air gets closer to the moisture
at the surface of your skin.</p>
<p>The forecast gives the dew point <i>T</i><sub>d</sub> directly. It is linked to the air
temperature <i>T</i> and relative humidity <i>RH</i> (in %) by the Magnus formula, with
temperatures in &deg;C:</p>
<div class="eq">&gamma; = ln(<i>RH</i>/100) + 17.67&thinsp;<i>T</i> / (<i>T</i> + 243.5)
&emsp;&emsp; <i>T</i><sub>d</sub> = 243.5&thinsp;&gamma; / (17.67 &minus; &gamma;)</div>
<p>and the vapour pressure <i>e</i> (the amount of moisture, in hectopascals) is</p>
<div class="eq"><i>e</i> = 6.112 exp[ 17.67&thinsp;<i>T</i><sub>d</sub> / (<i>T</i><sub>d</sub> + 243.5) ] hPa</div>
<p><i>Example:</i> 32&nbsp;&deg;C with 59% humidity (Brisbane, 2&nbsp;pm on 12 December 2026)
gives &gamma; = &minus;0.53 + 2.05 = 1.52 and a dew point of 23&nbsp;&deg;C: Very Uncomfortable.</p>
<p>The bands come from the &ldquo;Temperature, Relative Humidity and Dew Point&rdquo; comfort
chart. The chart is laid out as a temperature &times; humidity table, but its colours depend
only on the dew point, in 3&nbsp;&deg;C steps.</p>
{band_table(dewpoint_metric(False))}

<h3>Thermal comfort (UTCI)</h3>
<p>The <b>Universal Thermal Climate Index</b> (UTCI) is a &ldquo;feels like&rdquo;
temperature for a person outdoors. It is defined as the air temperature of a
<i>reference environment</i> that would put the same strain on the body as the actual
conditions. In the reference environment the wind is light (0.5&nbsp;m/s at 10&nbsp;m), the
relative humidity is 50% (capped at a vapour pressure of 20&nbsp;hPa) and there is no extra
radiation; the reference person walks at 4&nbsp;km/h in clothing suited to the weather.
So a UTCI of 38&deg; means &ldquo;as hard on the body as 38&nbsp;&deg;C in calm, shaded,
moderately humid air&rdquo;.</p>
<p>UTCI was developed by an international team (COST Action 730) from a detailed computer
model of how the body regulates its temperature. In practice it is calculated with a
polynomial fitted to that model:</p>
<div class="eq">UTCI = <i>T</i><sub>a</sub> + Offset(<i>T</i><sub>a</sub>,
<i>T</i><sub>mrt</sub> &minus; <i>T</i><sub>a</sub>, <i>v</i><sub>10</sub>, <i>e</i>)</div>
<p>where <i>T</i><sub>a</sub> is the air temperature, <i>v</i><sub>10</sub> the wind speed at
10&nbsp;m (0.5&ndash;17&nbsp;m/s), <i>e</i> the vapour pressure and <i>T</i><sub>mrt</sub> the
mean radiant temperature. The offset is a sixth-order polynomial with about 200 terms
(these maps use the <code>pythermalcomfort</code> implementation).</p>
<p><b>Mean radiant temperature</b> sums up all the radiation reaching the body: direct
sunshine, light scattered by the sky, sunlight reflected off the ground, and infrared
heat from the sky and the ground. On a clear summer afternoon it can be 25&nbsp;&deg;C or
more above the air temperature, which is why UTCI in the sun is often far higher than
the thermometer reading. Forecasts don't include it, so it is estimated with the method
used for ECMWF's ERA5-HEAT dataset (temperatures in kelvin):</p>
<div class="eq"><i>T</i><sub>mrt</sub> = [ (1/&sigma;) ( <i>f</i><sub>a</sub><i>L</i>&darr;
+ <i>f</i><sub>a</sub><i>L</i>&uarr; + (&alpha;<sub>ir</sub>/&epsilon;<sub>p</sub>)
( <i>f</i><sub>a</sub><i>D</i>&darr; + <i>f</i><sub>a</sub><i>S</i>&uarr;
+ <i>f</i><sub>p</sub><i>I</i>* ) ) ]<sup>1/4</sup></div>
<ul>
<li><i>I</i>* is direct sunshine measured facing the sun, <i>D</i>&darr; the scattered
sky light on a level surface, and <i>S</i>&uarr; = 0.2 &times; total sunlight, reflected by
the ground.</li>
<li><i>L</i>&darr; and <i>L</i>&uarr; are infrared heat from the sky and from the ground
(below).</li>
<li><i>f</i><sub>a</sub> = 0.5: half the body faces the sky and half the ground.
<i>f</i><sub>p</sub> = 0.308 cos[&beta;(0.998 &minus; &beta;<sup>2</sup>/50000)] is the share
of the body facing the sun, where &beta; is the sun's height above the horizon in
degrees.</li>
<li>&alpha;<sub>ir</sub> = 0.7 is the share of sunlight the body absorbs,
&epsilon;<sub>p</sub> = 0.97 the emissivity of skin and clothing, and
&sigma; = 5.67&times;10<sup>&minus;8</sup>&nbsp;W&nbsp;m<sup>&minus;2</sup>&nbsp;K<sup>&minus;4</sup>
the Stefan&ndash;Boltzmann constant.</li>
</ul>
<p>The forecast has no infrared radiation either, so that is estimated from the air
temperature, humidity, cloud cover <i>c</i> (0&ndash;1) and the forecast ground surface
temperature <i>T</i><sub>s</sub>:</p>
<div class="eq"><i>L</i>&darr; = &epsilon;<sub>sky</sub>&thinsp;&sigma;&thinsp;<i>T</i><sub>a</sub><sup>4</sup>,
&emsp; &epsilon;<sub>sky</sub> = &epsilon;<sub>clear</sub> + (1 &minus; &epsilon;<sub>clear</sub>)&thinsp;<i>c</i>,
&emsp; &epsilon;<sub>clear</sub> = 1.24&thinsp;(<i>e</i>/<i>T</i><sub>a</sub>)<sup>1/7</sup></div>
<div class="eq"><i>L</i>&uarr; = &epsilon;<sub>g</sub>&thinsp;&sigma;&thinsp;<i>T</i><sub>s</sub><sup>4</sup>
+ (1 &minus; &epsilon;<sub>g</sub>)&thinsp;<i>L</i>&darr;, &emsp; &epsilon;<sub>g</sub> = 0.95</div>
<p>with <i>e</i> in hPa. <i>Example:</i> Brisbane at 2&nbsp;pm on 12 December 2026 had air at
32&nbsp;&deg;C, ground at 37&nbsp;&deg;C, 43% cloud, 780&nbsp;W/m<sup>2</sup> of sunshine and a
3&nbsp;m/s breeze. That gives a mean radiant temperature of about 58&nbsp;&deg;C and a UTCI of
about 38&deg;: strong heat stress, on the edge of very strong.</p>
<p>The maps assume someone standing in full sun. In the shade the direct-sun term
<i>f</i><sub>p</sub><i>I</i>* drops out, and UTCI is usually 3&ndash;5&deg; lower at
midday. UTCI measures heat stress, not stickiness: after dark it can fall below the air
temperature as the body loses heat to a clear sky, so a humid evening can show
&ldquo;no thermal stress&rdquo; while the dew point map says Very Uncomfortable.</p>
{band_table(utci_metric(False))}

<p class="small"><b>References.</b> Br&ouml;de et al. (2012), Deriving the operational procedure
for the Universal Thermal Climate Index (UTCI), <i>Int. J. Biometeorology</i> 56, 481&ndash;494.
Di Napoli et al. (2020), Mean radiant temperature from global-scale numerical weather
prediction models, <i>Int. J. Biometeorology</i> 64, 1233&ndash;1245.
Brutsaert (1975), On a derivable formula for long-wave radiation from clear skies,
<i>Water Resources Research</i> 11, 742&ndash;744.
Bolton (1980), The computation of equivalent potential temperature,
<i>Monthly Weather Review</i> 108, 1046&ndash;1053.</p>
"""


def page(date: dt.date, found: dict, hours: list[int], run: str | None, updated: str,
         archive: list[str], prefix: str, home: str) -> str:
    """HTML for one day. prefix: path from the page to the day folder.
    home: path from the page to the site root."""
    e = html.escape
    p = lambda name: f"{prefix}{name}"

    rows = ""
    for h in hours:
        cells = ""
        for key, heading in METRICS:
            if (key, h) in found["png"]:
                name = found["png"][(key, h)]
                cells += (f'<td><a href="{p(name)}"><img src="{p("thumbs/" + name[:-4] + ".jpg")}" '
                          f'alt="{e(heading)}, {hour_label(h)}" width="{THUMB_WIDTH}" loading="lazy">'
                          f'</a></td>')
            else:
                cells += "<td>—</td>"
        rows += f'<tr><td class="hour">{hour_label(h)}</td>{cells}</tr>\n'

    pdfs = " &middot; ".join(
        f'<a href="{p(found["pdf"][key])}">{e(heading)}</a> '
        f'<span class="small">(PDF, {e(found["pdf_size"][key])})</span>'
        for key, heading in METRICS if key in found["pdf"])

    if home:  # a day's own page: old days are pruned, so point at the live list instead
        arch = f'<p>See the <a href="{home}#archive">archive on the front page</a>.</p>'
    else:
        arch = "<ul>\n" + "\n".join(
            f'<li><a href="{d}/">{e(long_date(dt.date.fromisoformat(d)))}</a></li>'
            for d in archive) + "\n</ul>"

    run_txt = f"ECMWF forecast run {e(run)} &middot; " if run else ""
    heading = "Every hour, " + hour_label(hours[0]) + " to " + hour_label(hours[-1])
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SEQ Comfort Maps &ndash; {e(long_date(date))}</title>
<style>{CSS}</style>
</head>
<body>
<h1>South East Queensland Comfort Maps</h1>
<p>Forecast maps for <b>{e(long_date(date))}</b>, {hour_label(hours[0])} to {hour_label(hours[-1])}.<br>
<span class="small">{run_txt}page updated {e(updated)}</span></p>
<p class="small">[ <a href="#hours">Every hour</a> | <a href="#about">About the scales</a> |
<a href="#archive">Archive</a> | <a href="{home or "./"}">Latest</a> ]</p>

<h2 id="hours">{heading}</h2>
<p>Click a map for the full-size version. All hours in one file: {pdfs or "none"}</p>
<table>
<tr><th>Time</th>{"".join(f"<th>{e(h)}</th>" for _, h in METRICS)}</tr>
{rows}</table>

{about_html()}

<h2 id="archive">Archive</h2>
{arch}

<hr>
<p class="small">These are automatically generated computer forecasts, not official
forecasts or warnings. For those, see the
<a href="https://www.bom.gov.au/qld/">Bureau of Meteorology</a>.<br>
Forecast data: ECMWF IFS via <a href="https://open-meteo.com/">Open-Meteo.com</a>
(CC BY 4.0). Map data &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>
contributors, GSHHG, Natural Earth. Dew point bands from the &ldquo;Temperature, Relative
Humidity and Dew Point&rdquo; comfort chart. Updated automatically every morning.</p>
</body>
</html>
"""


def main():
    today = dt.datetime.now(BRISBANE).date().isoformat()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--date", default=today, help="YYYY-MM-DD (default today, Brisbane time)")
    ap.add_argument("--model", default="ecmwf_ifs")
    ap.add_argument("--hours", default="11-20", help="hour range the maps cover (default 11-20)")
    ap.add_argument("--site", default=str(HERE / "site"), help="site folder (default site/)")
    ap.add_argument("--keep", type=int, default=7, help="days of archive to keep (default 7)")
    args = ap.parse_args()

    a, _, b = args.hours.partition("-")
    hours = list(range(int(a), int(b or a) + 1))
    site = Path(args.site)
    date = dt.date.fromisoformat(args.date)

    day_dir = site / args.date
    if day_dir.exists():  # a later run on the same day replaces the earlier maps
        shutil.rmtree(day_dir)
    found = copy_day(args.date, args.model, hours, day_dir)
    found["pdf_size"] = {k: mb(day_dir / v) for k, v in found["pdf"].items()}

    cache = OUT / f"forecast_seq_{args.date}_{args.model}_0.05.json"
    run = json.loads(cache.read_text()).get("run") if cache.exists() else None
    now = dt.datetime.now(BRISBANE)
    updated = f"{now:%a} {now.day} {now:%b}, {now.strftime('%I:%M').lstrip('0')} " \
              f"{'am' if now.hour < 12 else 'pm'} AEST"

    # Prune old days, then list what remains (newest first).
    days = sorted((d.name for d in site.iterdir()
                   if d.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d.name)), reverse=True)
    cutoff = date - dt.timedelta(days=args.keep - 1)
    for d in days:
        if dt.date.fromisoformat(d) < cutoff:
            shutil.rmtree(site / d)
    days = [d for d in days if dt.date.fromisoformat(d) >= cutoff]

    (day_dir / "index.html").write_text(
        page(date, found, hours, run, updated, days, prefix="", home="../"))
    if args.date == days[0]:  # front page shows the newest day
        (site / "index.html").write_text(
            page(date, found, hours, run, updated, days, prefix=f"{args.date}/", home=""))
    (site / ".nojekyll").touch()  # serve files as-is on GitHub Pages
    print(f"Site updated: {site / 'index.html'} ({len(days)} day(s) in archive)")


if __name__ == "__main__":
    main()
