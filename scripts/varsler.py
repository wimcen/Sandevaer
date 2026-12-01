#!/usr/bin/env python3
"""Værvarsler for Sande (Randaberg) til ntfy.

Kjøres hver time av GitHub Actions. Sjekker værvarselet og sender push-varsel
når en regel slår til (én gang per hendelse), og en morgenmelding hver dag.

Miljø:  NTFY_TOPIC  (hemmelig kanalnavn)
Bruk:   python3 scripts/varsler.py            vanlig kjøring
        python3 scripts/varsler.py test       sender testmelding + morgenmelding nå
"""
import json, os, sys, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Oslo")
LAT, LON = 59.013, 5.600          # Randaberg / Sande
SLAT, SLON = 59.02, 5.575         # sjøen utenfor Sandestranden
APP = "https://vaer.willemkooyman.com/"
STATE = os.path.join(os.path.dirname(__file__), "..", "data", "varsler-state.json")
DIRS = ["N", "NØ", "Ø", "SØ", "S", "SV", "V", "NV"]
MON = ["jan.", "feb.", "mars", "april", "mai", "juni", "juli", "aug.", "sep.", "okt.", "nov.", "des."]
WD = ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"]

# ---- grenser (kan justeres) ----
FINT_DAGER, FINT_NEDBOR, FINT_SKY, FINT_VIND = 3, 1.0, 40, 8
REGN_DOGN, REGN_6T = 25, 12
SEN_KVELD = 18                    # etter dette varsles ikke lenger om «i dag»
VIND_MIDDEL, VIND_KAST = 15, 20
STORM_MIDDEL, STORM_KAST = 20, 28
KALDT = -5
SNO_CM = 5
FLO_OVER, FLO_MIN = 40, 120       # cm over beregnet tidevann, og minst så høyt (sjøkartnull)
BAD_SJO, BAD_LUFT, BAD_SKY, BAD_VIND = 17, 18, 40, 6
MORGEN_TIME = 7


def get(url, as_json=True, forsok=4):
    import time
    req = urllib.request.Request(url, headers={"User-Agent": "sandevaer-varsler/1.0 (vaer.willemkooyman.com)"})
    for i in range(forsok):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                b = r.read()
            return json.loads(b) if as_json else b.decode()
        except Exception as e:
            print(f"Forsøk {i + 1} feilet for {url.split('?')[0]}: {e}")
            if i == forsok - 1:
                raise
            time.sleep(10 * (i + 1))


def cmp(d):
    return "–" if d is None else DIRS[round(d / 45) % 8]


def fmt_dag(iso, idag):
    d = datetime.fromisoformat(iso).date()
    if d == idag:
        return "i dag"
    if d == idag + timedelta(days=1):
        return "i morgen"
    return f"{WD[d.weekday()]} {d.day}. {MON[d.month - 1]}"


def sky(cl):
    return "sol" if cl < 25 else "sol og skyer" if cl < 50 else "mest skyet" if cl < 75 else "overskyet"


def send(topic, title, msg, tags, prio=3, dato=None):
    msg = msg.replace("..", ".").replace("-", "−") if msg else msg
    body = {"topic": topic, "title": title, "message": msg, "tags": tags, "priority": prio,
            "actions": [{"action": "view", "label": "Åpne værappen", "url": APP + (f"#{dato}" if dato else "")}],
            "attach": APP + "icon-192.png", "filename": "sandevaer.png"}
    req = urllib.request.Request("https://ntfy.sh/", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=30).read()
    print("Sendt:", title)


def load_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"sendt": {}, "morgen": ""}


def save_state(st, idag):
    grense = (idag - timedelta(days=14)).isoformat()
    st["sendt"] = {k: v for k, v in st["sendt"].items() if v >= grense}
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)


def met_data():
    """Værvarsel fra MET/yr (Locationforecast) omgjort til samme format som Open-Meteo."""
    from collections import defaultdict
    from math import atan2, cos, radians, sin, degrees
    j = get(f"https://api.met.no/weatherapi/locationforecast/2.0/complete?lat={LAT}&lon={LON}")
    per_dag = defaultdict(lambda: {"t": [], "p": 0.0, "sno": 0.0, "ws": [], "wg": [], "wx": 0.0, "wy": 0.0, "c": [], "n": 0})
    h = {"time": [], "precipitation": [], "wind_speed_10m": [], "wind_gusts_10m": [], "wind_direction_10m": [],
         "temperature_2m": [], "cloud_cover": []}
    for e in j["properties"]["timeseries"]:
        t = datetime.fromisoformat(e["time"].replace("Z", "+00:00")).astimezone(TZ)
        det = e["data"]["instant"]["details"]
        nxt = e["data"].get("next_1_hours") or e["data"].get("next_6_hours") or {}
        p = (nxt.get("details") or {}).get("precipitation_amount") or 0.0
        dag = per_dag[t.date().isoformat()]
        temp, ws, wd = det.get("air_temperature"), det.get("wind_speed"), det.get("wind_from_direction")
        wg = det.get("wind_speed_of_gust", ws)
        dag["n"] += 1
        if temp is not None:
            dag["t"].append(temp)
        dag["p"] += p
        if temp is not None and temp <= 0.5:
            dag["sno"] += p            # ca. 1 cm snø per mm nedbør
        if ws is not None:
            dag["ws"].append(ws); dag["wg"].append(wg or ws)
            if wd is not None:
                dag["wx"] += sin(radians(wd)) * ws; dag["wy"] += cos(radians(wd)) * ws
        if det.get("cloud_area_fraction") is not None:
            dag["c"].append(det["cloud_area_fraction"])
        h["time"].append(t.strftime("%Y-%m-%dT%H:00")); h["precipitation"].append(p)
        h["wind_speed_10m"].append(ws); h["wind_gusts_10m"].append(wg); h["wind_direction_10m"].append(wd)
        h["temperature_2m"].append(temp); h["cloud_cover"].append(det.get("cloud_area_fraction"))
    dager = [d for d in sorted(per_dag) if per_dag[d]["n"] >= 3][:8]
    D = {k: [] for k in ["time", "temperature_2m_min", "temperature_2m_max", "precipitation_sum", "snowfall_sum",
                         "wind_speed_10m_max", "wind_gusts_10m_max", "wind_direction_10m_dominant",
                         "cloud_cover_mean", "sunshine_duration", "sunrise", "sunset"]}
    for d in dager:
        x = per_dag[d]
        D["time"].append(d)
        D["temperature_2m_min"].append(min(x["t"]) if x["t"] else None)
        D["temperature_2m_max"].append(max(x["t"]) if x["t"] else None)
        D["precipitation_sum"].append(round(x["p"], 1))
        D["snowfall_sum"].append(round(x["sno"], 1))
        D["wind_speed_10m_max"].append(max(x["ws"]) if x["ws"] else None)
        D["wind_gusts_10m_max"].append(max(x["wg"]) if x["wg"] else None)
        D["wind_direction_10m_dominant"].append((degrees(atan2(x["wx"], x["wy"])) + 360) % 360 if (x["wx"] or x["wy"]) else None)
        D["cloud_cover_mean"].append(sum(x["c"]) / len(x["c"]) if x["c"] else None)
        D["sunshine_duration"].append(None)
        D["sunrise"].append(None); D["sunset"].append(None)
    try:  # soloppgang og -nedgang for i dag
        sol = get(f"https://api.met.no/weatherapi/sunrise/3.0/sun?lat={LAT}&lon={LON}&date={dager[0]}&offset=+01:00", forsok=2)
        pr = sol["properties"]
        D["sunrise"][0] = pr["sunrise"]["time"][:16]; D["sunset"][0] = pr["sunset"]["time"][:16]
    except Exception as e:
        print("Fikk ikke soloppgang:", e)
    return {"daily": D, "hourly": h, "kilde": "MET/yr"}


def varsel_data():
    q = urllib.parse.urlencode({
        "latitude": LAT, "longitude": LON, "timezone": "Europe/Oslo", "wind_speed_unit": "ms",
        "forecast_days": 8,
        "hourly": "precipitation,wind_speed_10m,wind_gusts_10m,wind_direction_10m,temperature_2m,cloud_cover",
        "daily": "temperature_2m_min,temperature_2m_max,precipitation_sum,snowfall_sum,"
                 "wind_speed_10m_max,wind_gusts_10m_max,wind_direction_10m_dominant,"
                 "cloud_cover_mean,sunshine_duration,sunrise,sunset",
    })
    try:
        w = met_data()
    except Exception as e:
        print("MET/yr feilet, prøver Open-Meteo:", e)
        w = get("https://api.open-meteo.com/v1/forecast?" + q, forsok=2)
    try:
        m = get("https://marine-api.open-meteo.com/v1/marine?" + urllib.parse.urlencode({
            "latitude": SLAT, "longitude": SLON, "timezone": "Europe/Oslo", "forecast_days": 8,
            "daily": "wave_height_max", "hourly": "sea_surface_temperature", "cell_selection": "sea"}), forsok=2)
    except Exception:
        m = None
    return w, m


def tidevann(fra, til):
    """Returnerer (høyvann/lavvann i dag, liste over (tid, varslet, beregnet))."""
    base = ("https://vannstand.kartverket.no/tideapi.php?" + urllib.parse.urlencode({
        "lat": SLAT, "lon": SLON, "fromtime": fra.strftime("%Y-%m-%dT%H:%M"),
        "totime": til.strftime("%Y-%m-%dT%H:%M"), "refcode": "cd", "lang": "nb",
        "tzone": 1, "dst": 1, "tide_request": "locationdata"}))
    out_tab, serier = [], {}
    try:
        for x in ET.fromstring(get(base + "&datatype=tab", False)).iter("waterlevel"):
            out_tab.append((x.get("time"), x.get("flag"), float(x.get("value"))))
        for d in ET.fromstring(get(base + "&datatype=all&interval=60", False)).iter("data"):
            serier[d.get("type")] = {w.get("time"): float(w.get("value")) for w in d.iter("waterlevel")}
    except Exception as e:
        print("Kartverket feilet:", e)
    rows = []
    pre, fc = serier.get("prediction", {}), serier.get("forecast", {})
    for t, v in fc.items():
        if t in pre:
            rows.append((t, v, pre[t]))
    return out_tab, rows


def regler(w, m, flo, idag, time=12):
    """Gir liste over (nøkkel, tittel, melding, tags, prioritet, dato)."""
    d = w["daily"]
    dager = d["time"]
    ut = []
    # --- per dag, de neste 3 døgnene ---
    for i, dato in enumerate(dager[:3]):
        if dato == idag.isoformat() and time >= SEN_KVELD:
            continue
        navn = fmt_dag(dato, idag)
        tmin, tmax = d["temperature_2m_min"][i], d["temperature_2m_max"][i]
        p, sno = d["precipitation_sum"][i] or 0, d["snowfall_sum"][i] or 0
        ws, wg = d["wind_speed_10m_max"][i] or 0, d["wind_gusts_10m_max"][i] or 0
        retn = cmp(d["wind_direction_10m_dominant"][i])
        # 6-timers nedbør
        h = w["hourly"]
        idx = [j for j, t in enumerate(h["time"]) if t.startswith(dato)]
        maks6 = max((sum((h["precipitation"][k] or 0) for k in idx[j:j + 6]) for j in range(max(1, len(idx) - 5))), default=0)
        if ws >= STORM_MIDDEL or wg >= STORM_KAST:
            ut.append((f"storm-{dato}", f"Ekstra sterk vind {navn}",
                       f"Middelvind opptil {ws:.0f} m/s og kast opptil {wg:.0f} m/s fra {retn}. Sikre løse ting ute.",
                       ["tornado", "warning"], 5, dato))
        elif ws >= VIND_MIDDEL or wg >= VIND_KAST:
            ut.append((f"vind-{dato}", f"Mye vind {navn}",
                       f"Middelvind opptil {ws:.0f} m/s og kast opptil {wg:.0f} m/s fra {retn}.",
                       ["dash"], 4, dato))
        if p >= REGN_DOGN or maks6 >= REGN_6T:
            ut.append((f"regn-{dato}", f"Mye regn {navn}",
                       f"{p:.0f} mm på hele døgnet, opptil {maks6:.0f} mm på 6 timer.",
                       ["cloud_with_rain"], 4, dato))
        if tmin is not None and tmin <= KALDT:
            ut.append((f"kaldt-{dato}", f"Veldig kaldt {navn}",
                       f"Ned mot {tmin:.0f} °C (høyest {tmax:.0f} °C).", ["cold_face"], 3, dato))
        if sno >= SNO_CM:
            ut.append((f"sno-{dato}", f"Mye snø {navn}", f"Rundt {sno:.0f} cm nysnø.", ["snowflake"], 4, dato))
        # badevær
        if m and datetime.fromisoformat(dato).month in (6, 7, 8):
            sst = [v for t, v in zip(m["hourly"]["time"], m["hourly"]["sea_surface_temperature"]) if t.startswith(dato) and v is not None]
            cl = d["cloud_cover_mean"][i] or 100
            if sst and sum(sst) / len(sst) >= BAD_SJO and (tmax or 0) >= BAD_LUFT and cl < BAD_SKY and ws < BAD_VIND:
                ut.append((f"bad-{dato}", f"Badevær {navn}",
                           f"Sjøen rundt {sum(sst) / len(sst):.0f} °C, opptil {tmax:.0f} °C i lufta, {sky(cl)} og lite vind.",
                           ["beach_umbrella"], 3, dato))
    # --- høy vannstand ---
    for t, fc, pre in flo:
        if t[:10] == idag.isoformat() and int(t[11:13]) < time:
            continue
        if fc - pre >= FLO_OVER and fc >= FLO_MIN:
            dato = t[:10]
            ut.append((f"flo-{dato}", f"Høy vannstand {fmt_dag(dato, idag)}",
                       f"Varslet {fc:.0f} cm kl. {t[11:16]}, {fc - pre:.0f} cm over vanlig tidevann. Sjekk båt og naust.",
                       ["ocean", "warning"], 4, dato))
            break
    # --- fint vær: minst 3 dager på rad, de neste 8 døgnene ---
    rekke = []
    for i, dato in enumerate(dager):
        fin = ((d["precipitation_sum"][i] or 0) < FINT_NEDBOR and (d["cloud_cover_mean"][i] or 100) < FINT_SKY
               and (d["wind_speed_10m_max"][i] or 99) < FINT_VIND)
        if fin:
            rekke.append(i)
            continue
        if len(rekke) >= FINT_DAGER:
            break
        rekke = []
    if len(rekke) >= FINT_DAGER:
        a, b = dager[rekke[0]], dager[rekke[-1]]
        tmax = max(d["temperature_2m_max"][i] for i in rekke)
        ut.append((f"fint-{a}", "Fint vær på vei",
                   f"{len(rekke)} dager på rad med lite skyer, lite vind og opphold, fra {fmt_dag(a, idag)} til {fmt_dag(b, idag)}. Opptil {tmax:.0f} °C.",
                   ["sunny"], 3, a))
    return ut


RETNING = {"N": "nord", "NØ": "nordøst", "Ø": "øst", "SØ": "sørøst", "S": "sør", "SV": "sørvest", "V": "vest", "NV": "nordvest"}
BF = [(0.3, "stille"), (1.6, "flau vind"), (3.4, "svak vind"), (5.5, "lett bris"), (8, "laber bris"), (10.8, "frisk bris"),
      (13.9, "liten kuling"), (17.2, "stiv kuling"), (20.8, "sterk kuling"), (24.5, "liten storm"), (28.5, "full storm"),
      (32.7, "sterk storm"), (999, "orkan")]


def bf(v):
    return next(n for g, n in BF if v < g)


def oppsummering(w, idag):
    """Kort setning om dagen (kl. 07–23) basert på timeverdier."""
    h = w["hourly"]
    rows = [(int(t[11:13]), h["precipitation"][i] or 0, h["wind_speed_10m"][i], h["wind_direction_10m"][i],
             (h.get("temperature_2m") or [None] * len(h["time"]))[i], (h.get("cloud_cover") or [None] * len(h["time"]))[i])
            for i, t in enumerate(h["time"]) if t.startswith(idag.isoformat()) and 7 <= int(t[11:13]) <= 23]
    if len(rows) < 4:
        return ""
    deler = []
    # nedbør
    vat = [r for r in rows if r[1] >= 0.3]
    kald = all((r[4] is not None and r[4] <= 0.5) for r in vat) if vat else False
    ord_ = "snø" if kald else "regn"
    if not vat:
        sky = [r[5] for r in rows if r[5] is not None and 9 <= r[0] <= 16]
        snitt = sum(sky) / len(sky) if sky else 50
        deler.append("Opphold hele dagen" + (" og mye sol" if snitt < 25 else " med sol og skyer" if snitt < 60 else ", men skyet"))
    elif len(vat) >= 0.75 * len(rows):
        deler.append(f"{ord_.capitalize()} det meste av dagen")
    else:
        forst, sist = vat[0][0], vat[-1][0]
        if forst <= rows[0][0] + 1 and sist < rows[-1][0] - 2:
            deler.append(f"{ord_.capitalize()} fram til rundt kl. {sist + 1:02d}, deretter opphold")
        elif forst > rows[0][0] + 2 and sist >= rows[-1][0] - 1:
            deler.append(f"Opphold først, {ord_} fra rundt kl. {forst:02d}")
        elif sist - forst <= 4:
            deler.append(f"Mest opphold, men {ord_} rundt kl. {forst:02d}–{sist + 1:02d}")
        else:
            deler.append(f"Byger med {ord_} innimellom")
    # vind
    ws = [r[2] for r in rows if r[2] is not None]
    if ws:
        tidlig = max([r[2] for r in rows if r[0] <= 13 and r[2] is not None] or [0])
        sent = max([r[2] for r in rows if r[0] >= 15 and r[2] is not None] or [0])
        maks_i = max(range(len(rows)), key=lambda i: rows[i][2] or 0)
        retn = RETNING.get(cmp(rows[maks_i][3]), "")
        if sent >= tidlig + 3:
            deler.append(f"{bf(tidlig).capitalize()} som øker til {bf(sent)} fra {retn} i kveld")
        elif tidlig >= sent + 3:
            deler.append(f"{bf(tidlig).capitalize()} fra {retn}, avtar utover dagen")
        else:
            deler.append(f"{bf(max(ws)).capitalize()} fra {retn}")
    # temperatur
    tt = [r[4] for r in rows if r[4] is not None]
    if tt:
        lo, hi = round(min(tt)), round(max(tt))
        deler.append(f"rundt {hi} °C" if lo == hi else f"{lo} til {hi} °C")
    return ". ".join(deler[:2]) + (", " + deler[2] if len(deler) > 2 else "") + "."


def morgen(w, m, tab, idag):
    d = w["daily"]
    i = 0
    p, cl = d["precipitation_sum"][i] or 0, d["cloud_cover_mean"][i] or 0
    vaer = sky(cl).capitalize() + (", regn" if p >= 3 else ", litt regn" if p >= 0.5 else "")
    linjer = [
        f"{vaer}. " + (f"Rundt {d['temperature_2m_max'][i]:.0f} °C." if round(d['temperature_2m_min'][i]) == round(d['temperature_2m_max'][i])
                        else f"{d['temperature_2m_min'][i]:.0f} til {d['temperature_2m_max'][i]:.0f} °C."),
        f"Vind opptil {d['wind_speed_10m_max'][i]:.0f} m/s fra {cmp(d['wind_direction_10m_dominant'][i])}, kast {d['wind_gusts_10m_max'][i]:.0f} m/s.",
        f"Nedbør {p:.1f} mm.".replace(".", ",", 1) if p >= 0.1 else "Opphold.",
    ]
    if d["sunrise"][i]:
        linjer.append(f"Sol opp {d['sunrise'][i][11:16]}, ned {d['sunset'][i][11:16]}.")
    hoy = [t[11:16] for t, flag, v in tab if flag == "high" and t.startswith(idag.isoformat())]
    if hoy:
        linjer.append("Høyvann " + " og ".join(hoy) + ".")
    if m:
        bh = m["daily"].get("wave_height_max", [None])[0]
        if bh is not None:
            linjer.append(f"Bølger opptil {bh:.1f} m.".replace(".", ",", 1))
    sammen = oppsummering(w, idag)
    return "God morgen fra Sande", ((sammen + "\n\n") if sammen else "") + "\n".join(linjer)


def main():
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        print("NTFY_TOPIC er ikke satt ennå – hopper over."); return
    test = len(sys.argv) > 1 and sys.argv[1] == "test"
    na = datetime.now(TZ)
    idag = na.date()
    st = load_state()
    try:
        w, m = varsel_data()
    except Exception as e:
        print("Fikk ikke hentet værvarselet nå, prøver igjen neste time:", e)
        return
    tab, flo = tidevann(datetime.combine(idag, datetime.min.time()), datetime.combine(idag + timedelta(days=3), datetime.min.time()))

    if test:
        send(topic, "Test fra Været på Sande", "Varslene virker! Du får morgenmelding hver dag og varsel ved fint vær, mye regn, vind, kulde, snø, høy vannstand og badevær.", ["white_check_mark"], 3)

    if test or (MORGEN_TIME <= na.hour < MORGEN_TIME + 3 and st.get("morgen") != idag.isoformat()):
        tittel, tekst = morgen(w, m, tab, idag)
        send(topic, tittel, tekst, ["sunrise"], 2, idag.isoformat())
        print("Morgenmelding sendt")
        if not test:
            st["morgen"] = idag.isoformat()

    for key, tittel, tekst, tags, prio, dato in regler(w, m, flo, idag, na.hour):
        if key in st["sendt"] or (key.startswith("vind-") and f"storm-{key[5:]}" in st["sendt"]):
            continue
        try:
            send(topic, tittel, tekst, tags, prio, dato)
            st["sendt"][key] = idag.isoformat()
        except Exception as e:
            print("Kunne ikke sende", key, e)

    save_state(st, idag)


if __name__ == "__main__":
    main()
