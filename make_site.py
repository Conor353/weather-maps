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
GLANCE_HOUR = 14
THUMB_WIDTH = 360

CSS = """
body { font-family: Georgia, "Times New Roman", serif; max-width: 1000px; margin: 1em auto;
       padding: 0 12px; background: #fffff4; color: #111; line-height: 1.45; }
h1 { margin-bottom: 0.2em; }
h2 { border-bottom: 1px solid #999; padding-bottom: 2px; margin-top: 1.6em; }
img { max-width: 100%; height: auto; border: 1px solid #999; }
.pair a { display: inline-block; width: 49%; vertical-align: top; }
@media (max-width: 700px) { .pair a { width: 100%; } }
table { border-collapse: collapse; width: 100%; }
th, td { border: 1px solid #999; padding: 4px; text-align: center; }
th { background: #e8e8d6; }
td.hour { white-space: nowrap; font-weight: bold; }
.small { font-size: 0.85em; color: #333; }
a { color: #0000ee; } a:visited { color: #551a8b; }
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


def page(date: dt.date, found: dict, hours: list[int], run: str | None, updated: str,
         archive: list[str], prefix: str, home: str) -> str:
    """HTML for one day. prefix: path from the page to the day folder.
    home: path from the page to the site root."""
    e = html.escape
    p = lambda name: f"{prefix}{name}"

    glance = ""
    for key, heading in METRICS:
        if (key, GLANCE_HOUR) in found["png"]:
            name = found["png"][(key, GLANCE_HOUR)]
            glance += (f'<a href="{p(name)}"><img src="{p(name)}" alt="{e(heading)} map, '
                       f'{hour_label(GLANCE_HOUR)}" loading="lazy"></a>\n')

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
<p class="small">[ <a href="#glance">{hour_label(GLANCE_HOUR)} maps</a> |
<a href="#hours">Every hour</a> | <a href="#about">About the scales</a> |
<a href="#archive">Archive</a> | <a href="{home or "./"}">Latest</a> ]</p>

<h2 id="glance">{hour_label(GLANCE_HOUR)} at a glance</h2>
<div class="pair">
{glance}</div>

<h2 id="hours">{heading}</h2>
<p>Click a map for the full-size version. All hours in one file: {pdfs or "none"}</p>
<table>
<tr><th>Time</th>{"".join(f"<th>{e(h)}</th>" for _, h in METRICS)}</tr>
{rows}</table>

<h2 id="about">About the scales</h2>
<p><b>Dew point comfort</b> shows how sticky the air feels. The dew point measures
how much moisture is in the air: the higher it is, the harder it is for sweat to
dry. Bands: Dry 7&ndash;10&deg;, Comfortable 10&ndash;16&deg;, Alright 16&ndash;19&deg;,
Uncomfortable 19&ndash;22&deg;, Very Uncomfortable 22&ndash;29&deg; (dew point, &deg;C).</p>
<p><b>Thermal comfort (UTCI)</b> is the Universal Thermal Climate Index: a
&ldquo;feels like&rdquo; temperature for a person standing outdoors in the sun,
combining air temperature, humidity, wind and sunshine. Bands are the official UTCI
heat stress categories: Comfortable (no thermal stress) 9&ndash;26&deg;, Warm
26&ndash;32&deg;, Hot 32&ndash;38&deg;, Very hot 38&ndash;46&deg;, Extreme heat above 46&deg;.</p>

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
