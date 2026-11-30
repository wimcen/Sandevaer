#!/usr/bin/env python3
"""Henter målte timeverdier fra MET (Frost) for Stavanger-Sola (SN44560)
og lagrer dem som data/sola/ÅÅÅÅ-MM.json, gruppert per lokal dato (Europe/Oslo).

Bruk:
  FROST_CLIENT_ID=... python3 scripts/hent_sola.py              # forrige og inneværende måned
  FROST_CLIENT_ID=... python3 scripts/hent_sola.py 2005-01 2026-11
"""
import base64, json, os, sys, time, urllib.parse, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

STATION = "SN44560"
TZ = ZoneInfo("Europe/Oslo")
ELEMENTS = {
    "air_temperature": "t",
    "wind_speed": "ws",
    "wind_from_direction": "wd",
    "max(wind_speed_of_gust PT1H)": "wg",
    "sum(precipitation_amount PT1H)": "p",
    "cloud_area_fraction": "c",
    "air_pressure_at_sea_level": "pr",
    "relative_humidity": "rh",
}
OUT = os.path.join(os.path.dirname(__file__), "..", "data", "sola")


def months(a, b):
    y, m = map(int, a.split("-"))
    y2, m2 = map(int, b.split("-"))
    while (y, m) <= (y2, m2):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def fetch(client_id, start, end):
    q = urllib.parse.urlencode({
        "sources": STATION,
        "referencetime": f"{start:%Y-%m-%dT%H:%M:%SZ}/{end:%Y-%m-%dT%H:%M:%SZ}",
        "elements": ",".join(ELEMENTS),
        "timeresolutions": "PT1H",
        "levels": "default",
        "timeoffsets": "default",
    })
    req = urllib.request.Request("https://frost.met.no/observations/v0.jsonld?" + q)
    req.add_header("Authorization", "Basic " + base64.b64encode(f"{client_id}:".encode()).decode())
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r).get("data", [])
        except urllib.error.HTTPError as e:
            if e.code in (404, 412):  # ingen data for perioden
                return []
            if attempt == 3:
                raise
        except urllib.error.URLError:
            if attempt == 3:
                raise
        time.sleep(5 * (attempt + 1))
    return []


def convert(el, v):
    if v is None:
        return None
    if el == "c":  # åttendedeler -> prosent; 9 = himmel ikke synlig (tåke)
        if v < 0:
            return None
        return 100 if v >= 8 else round(v / 8 * 100)
    if el in ("wd", "rh", "pr"):
        return round(v)
    return round(v, 1)


def build_month(client_id, y, m):
    first = datetime(y, m, 1, tzinfo=TZ)
    nxt = datetime(y + (m == 12), 1 if m == 12 else m + 1, 1, tzinfo=TZ)
    rows = fetch(client_id, first.astimezone(timezone.utc), nxt.astimezone(timezone.utc))
    days = {}
    for row in rows:
        t = datetime.fromisoformat(row["referenceTime"].replace("Z", "+00:00")).astimezone(TZ)
        key = t.strftime("%Y-%m-%d")
        if not key.startswith(f"{y:04d}-{m:02d}"):
            continue
        day = days.setdefault(key, {k: [None] * 24 for k in ELEMENTS.values()})
        for o in row.get("observations", []):
            k = ELEMENTS.get(o.get("elementId"))
            if k:
                day[k][t.hour] = convert(k, o.get("value"))
    return dict(sorted(days.items()))


def main():
    client_id = os.environ.get("FROST_CLIENT_ID", "").strip()
    if not client_id:
        sys.exit("Mangler FROST_CLIENT_ID")
    now = datetime.now(TZ)
    prev = (now.replace(day=1) - timedelta(days=1))
    a = sys.argv[1] if len(sys.argv) > 1 else f"{prev:%Y-%m}"
    b = sys.argv[2] if len(sys.argv) > 2 else f"{now:%Y-%m}"
    os.makedirs(OUT, exist_ok=True)
    for y, m in months(a, b):
        days = build_month(client_id, y, m)
        path = os.path.join(OUT, f"{y:04d}-{m:02d}.json")
        if not days:
            print(f"{y:04d}-{m:02d}: ingen data")
            continue
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"s": STATION, "navn": "Stavanger - Sola", "d": days}, f, separators=(",", ":"))
        print(f"{y:04d}-{m:02d}: {len(days)} dager")
        time.sleep(0.5)


if __name__ == "__main__":
    main()
