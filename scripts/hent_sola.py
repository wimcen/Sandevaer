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
DAILY = {
    "max(air_temperature P1D)": "tx",
    "min(air_temperature P1D)": "tn",
    "mean(air_temperature P1D)": "tm",
    "max(wind_speed P1D)": "ws",
    "mean(wind_speed P1D)": "wm",
    "max(wind_speed_of_gust P1D)": "wg",
    "sum(precipitation_amount P1D)": "p",
    "mean(cloud_area_fraction P1D)": "c",
    "sum(duration_of_sunshine P1D)": "sol",
}
OUT = os.path.join(os.path.dirname(__file__), "..", "data", "sola")


def months(a, b):
    y, m = map(int, a.split("-"))
    y2, m2 = map(int, b.split("-"))
    while (y, m) <= (y2, m2):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def fetch(client_id, start, end, elements=None, hourly=True):
    params = {
        "sources": STATION,
        "referencetime": f"{start:%Y-%m-%dT%H:%M:%SZ}/{end:%Y-%m-%dT%H:%M:%SZ}",
        "elements": ",".join(elements or ELEMENTS),
        "timeoffsets": "default",
    }
    if hourly:
        params["timeresolutions"] = "PT1H"
        params["levels"] = "default"
    q = urllib.parse.urlencode(params)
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
    rows = fetch(client_id, first.astimezone(timezone.utc), nxt.astimezone(timezone.utc)) if y >= 2005 else []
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
    # døgnverdier (finnes fra 1953)
    d0 = datetime(y, m, 1, tzinfo=timezone.utc)
    d1 = datetime(y + (m == 12), 1 if m == 12 else m + 1, 1, tzinfo=timezone.utc)
    for row in fetch(client_id, d0, d1, DAILY, hourly=False):
        key = row["referenceTime"][:10]
        if not key.startswith(f"{y:04d}-{m:02d}"):
            continue
        dg = days.setdefault(key, {}).setdefault("dg", {})
        for o in row.get("observations", []):
            k = DAILY.get(o.get("elementId"))
            v = o.get("value")
            if not k or v is None or k in dg:
                continue
            if k == "c":
                v = None if v < 0 else min(100, round(v / 8 * 100))
            elif k == "p" and v < 0:
                v = 0.0
            dg[k] = None if v is None else round(v, 1)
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
    feil = 0
    for y, m in months(a, b):
        try:
            days = build_month(client_id, y, m)
        except Exception as e:  # en måned som feiler skal ikke stoppe resten
            feil += 1
            print(f"{y:04d}-{m:02d}: FEIL {e}")
            continue
        path = os.path.join(OUT, f"{y:04d}-{m:02d}.json")
        if not days:
            print(f"{y:04d}-{m:02d}: ingen data")
            continue
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"s": STATION, "navn": "Stavanger - Sola", "d": days}, f, separators=(",", ":"))
        print(f"{y:04d}-{m:02d}: {len(days)} dager")
        time.sleep(0.3)
    print(f"Ferdig. Måneder med feil: {feil}")
    build_records()


def top(rows, k, n=5):
    """De n kraftigste, men bare én dag per storm (dager innen 2 døgn regnes som samme storm)."""
    from datetime import date
    res = []
    for r in sorted([r for r in rows if r[k] is not None], key=lambda r: -r[k]):
        d = date.fromisoformat(r["d"])
        if any(abs((d - date.fromisoformat(x["d"])).days) <= 2 for x in res):
            continue
        res.append(r)
        if len(res) == n:
            break
    return res


def build_records():
    """Lager data/sola/rekorder.json: de kraftigste vinddagene per kalendermåned, alle år."""
    import glob
    per = {m: [] for m in range(1, 13)}
    for f in sorted(glob.glob(os.path.join(OUT, "[0-9][0-9][0-9][0-9]-[0-9][0-9].json"))):
        with open(f, encoding="utf-8") as fh:
            days = json.load(fh).get("d", {})
        for key, day in days.items():
            dg = day.get("dg") or {}
            ws_l, wg_l, wd_l = day.get("ws") or [], day.get("wg") or [], day.get("wd") or []
            # timeverdier: et kast teller bare hvis det passer med middelvinden samme time
            ok = [(i, g) for i, g in enumerate(wg_l)
                  if g is not None and i < len(ws_l) and ws_l[i] is not None and g <= 2.5 * ws_l[i] + 4]
            ws_h = [v for v in ws_l if v is not None]
            if len(ws_h) >= 18:
                ws = max(ws_h)
                if ok:
                    i, wg = max(ok, key=lambda t: t[1])
                    wd = wd_l[i] if i < len(wd_l) else None
                else:
                    wg, wd = None, None
            else:  # før 2005: bare døgnverdier
                ws, wg, wd = dg.get("ws"), dg.get("wg"), None
                if wg is not None and ws is not None and wg > 2.5 * ws + 4:
                    wg = None
            if wg is None and ws is None:
                continue
            per[int(key[5:7])].append({"d": key, "wg": wg, "ws": ws, "wd": wd})
    out = {}
    for m, rows in per.items():
        kast = top(rows, "wg")
        vind = top(rows, "ws")
        out[str(m)] = {"kast": kast, "vind": vind,
                       "fra_kast": min((r["d"][:4] for r in rows if r["wg"] is not None), default=None),
                       "fra_vind": min((r["d"][:4] for r in rows if r["ws"] is not None), default=None)}
    with open(os.path.join(OUT, "rekorder.json"), "w", encoding="utf-8") as fh:
        json.dump({"s": STATION, "m": out}, fh, separators=(",", ":"))
    print("rekorder.json oppdatert")


if __name__ == "__main__":
    main()
