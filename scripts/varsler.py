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
            "click": APP + (f"#{dato}" if dato else ""),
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


def varsel_data():
    q = urllib.parse.urlencode({
        "latitude": LAT, "longitude": LON, "timezone": "Europe/Oslo", "wind_speed_unit": "ms",
        "forecast_days": 8,
        "hourly": "precipitation,wind_speed_10m,wind_gusts_10m,wind_direction_10m",
        "daily": "temperature_2m_min,temperature_2m_max,precipitation_sum,snowfall_sum,"
                 "wind_speed_10m_max,wind_gusts_10m_max,wind_direction_10m_dominant,"
                 "cloud_cover_mean,sunshine_duration,sunrise,sunset",
    })
    w = get("https://api.open-meteo.com/v1/forecast?" + q)
    try:
        m = get("https://marine-api.open-meteo.com/v1/marine?" + urllib.parse.urlencode({
            "latitude": SLAT, "longitude": SLON, "timezone": "Europe/Oslo", "forecast_days": 8,
            "daily": "wave_height_max", "hourly": "sea_surface_temperature", "cell_selection": "sea"}))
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


def morgen(w, m, tab, idag):
    d = w["daily"]
    i = 0
    p, cl = d["precipitation_sum"][i] or 0, d["cloud_cover_mean"][i] or 0
    vaer = sky(cl).capitalize() + (", regn" if p >= 3 else ", litt regn" if p >= 0.5 else "")
    linjer = [
        f"{vaer}. {d['temperature_2m_min'][i]:.0f} til {d['temperature_2m_max'][i]:.0f} °C.",
        f"Vind opptil {d['wind_speed_10m_max'][i]:.0f} m/s fra {cmp(d['wind_direction_10m_dominant'][i])}, kast {d['wind_gusts_10m_max'][i]:.0f} m/s.",
        f"Nedbør {p:.1f} mm.".replace(".", ",", 1) if p >= 0.1 else "Opphold.",
        f"Sol opp {d['sunrise'][i][11:16]}, ned {d['sunset'][i][11:16]}.",
    ]
    hoy = [t[11:16] for t, flag, v in tab if flag == "high" and t.startswith(idag.isoformat())]
    if hoy:
        linjer.append("Høyvann " + " og ".join(hoy) + ".")
    if m:
        bh = m["daily"].get("wave_height_max", [None])[0]
        if bh is not None:
            linjer.append(f"Bølger opptil {bh:.1f} m.".replace(".", ",", 1))
    return "God morgen fra Sande", "\n".join(linjer)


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
