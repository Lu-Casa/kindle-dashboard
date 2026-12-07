#!/usr/bin/env python3
"""Zeichnet ein Familien-Dashboard (Datum, Wetter, Termine) als Graustufen-PNG
fuer einen Kindle Paperwhite 3 (1072 x 1448 Pixel).

Einstellungen stehen im Abschnitt EINSTELLUNGEN. Die geheime Kalenderadresse
kommt NICHT in diese Datei, sondern als GitHub-Secret ICAL_URL.
"""
import datetime as dt
import json
import os
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

# ---------------------------------------------------------------- EINSTELLUNGEN
ORT = "Assling"
LAT, LON = 46.81, 12.62          # ungefaehre Koordinaten von Assling
TZ = ZoneInfo("Europe/Vienna")
TAGE_VORAUS = 7                  # so viele Tage Termine anzeigen (inkl. heute)
MAX_TERMINE_PRO_TAG = 6
W, H = 1072, 1448                # Aufloesung Kindle Paperwhite 3
OUT_PATH = os.environ.get("OUT_PATH", "site/dashboard.png")
# ---------------------------------------------------------------------------

WOCHENTAGE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
WT_KURZ = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
          "September", "Oktober", "November", "Dezember"]

WMO = {
    0: "Klar", 1: "Überwiegend klar", 2: "Wolkig", 3: "Bedeckt",
    45: "Nebel", 48: "Reifnebel",
    51: "Leichter Nieselregen", 53: "Nieselregen", 55: "Starker Nieselregen",
    56: "Gefrierender Niesel", 57: "Gefrierender Niesel",
    61: "Leichter Regen", 63: "Regen", 65: "Starker Regen",
    66: "Gefrierender Regen", 67: "Gefrierender Regen",
    71: "Leichter Schnee", 73: "Schnee", 75: "Starker Schnee", 77: "Schneegriesel",
    80: "Leichte Schauer", 81: "Schauer", 82: "Starke Schauer",
    85: "Schneeschauer", 86: "Starke Schneeschauer",
    95: "Gewitter", 96: "Gewitter mit Hagel", 99: "Gewitter mit Hagel",
}


def font(size, bold=False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for base in ("/usr/share/fonts/truetype/dejavu/", "/usr/share/fonts/dejavu/", ""):
        try:
            return ImageFont.truetype(base + name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def http_get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "kindle-dashboard/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# ---------------------------------------------------------------------- Wetter
def lade_wetter():
    params = urllib.parse.urlencode({
        "latitude": LAT, "longitude": LON, "timezone": "Europe/Vienna",
        "current": "temperature_2m,weather_code,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "forecast_days": 5,
    })
    return json.loads(http_get("https://api.open-meteo.com/v1/forecast?" + params))


def demo_wetter():
    heute = dt.date.today()
    return {
        "current": {"temperature_2m": -2.4, "weather_code": 71, "wind_speed_10m": 8.0},
        "daily": {
            "time": [(heute + dt.timedelta(days=i)).isoformat() for i in range(5)],
            "weather_code": [71, 3, 2, 61, 0],
            "temperature_2m_max": [0.5, 1.0, 3.2, 4.0, 2.0],
            "temperature_2m_min": [-5.0, -4.2, -3.0, -1.0, -6.5],
            "precipitation_probability_max": [80, 20, 10, 65, 0],
        },
    }


def lade_messwert(lat, lon):
    """Aktuelle gemessene Temperatur der naechsten GeoSphere-Wetterstation.
    Gibt (temperatur, stationsname, hoehe_m) zurueck oder None."""
    import math

    basis = "https://dataset.api.hub.geosphere.at/v1/station/current/tawes-v1-10min"
    meta = json.loads(http_get(basis + "/metadata"))

    def abstand(st):
        p1, p2 = math.radians(lat), math.radians(st["lat"])
        dl = math.radians(st["lon"] - lon)
        a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        return 6371 * 2 * math.asin(math.sqrt(a))

    aktive = [st for st in meta["stations"] if st.get("is_active", True)]
    aktive.sort(key=abstand)
    kandidaten = aktive[:4]
    ids = ",".join(str(st["id"]) for st in kandidaten)
    daten = json.loads(http_get(f"{basis}?parameters=TL&station_ids={ids}"))
    temp_je_station = {}
    for feat in daten.get("features", []):
        props = feat.get("properties", {})
        werte = props.get("parameters", {}).get("TL", {}).get("data", [])
        if werte and werte[-1] is not None:
            temp_je_station[str(props.get("station"))] = float(werte[-1])
    for st in kandidaten:  # naechste Station mit gueltigem Wert
        if str(st["id"]) in temp_je_station:
            return temp_je_station[str(st["id"])], st["name"], round(st.get("altitude", 0))
    return None


# --------------------------------------------------------------------- Termine
def to_local(value):
    """Wandelt date/datetime in lokale Zeit (Datetime) um. Gibt (datetime, ganztaegig)."""
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=TZ)
        return value.astimezone(TZ), False
    return dt.datetime(value.year, value.month, value.day, tzinfo=TZ), True


def lade_termine(url, start_tag, ende_tag):
    import icalendar
    import recurring_ical_events

    cal = icalendar.Calendar.from_ical(http_get(url))
    events = recurring_ical_events.of(cal).between(start_tag, ende_tag)
    tage = {}
    for ev in events:
        titel = str(ev.get("SUMMARY", "(ohne Titel)")).strip()
        s, ganztags = to_local(ev["DTSTART"].dt)
        if "DTEND" in ev:
            e, _ = to_local(ev["DTEND"].dt)
        else:
            e = s + (dt.timedelta(days=1) if ganztags else dt.timedelta())
        if ganztags:
            tag = s.date()
            while tag < e.date():
                tage.setdefault(tag, []).append((dt.time(0, 0), True, titel))
                tag += dt.timedelta(days=1)
        else:
            tage.setdefault(s.date(), []).append((s.time(), False, titel))
    for tag in tage:
        # Ganztaegige zuerst, dann nach Uhrzeit
        tage[tag].sort(key=lambda x: (not x[1], x[0], x[2]))
    return tage


def demo_termine():
    h = dt.date.today()
    return {
        h: [(dt.time(0, 0), True, "Mülltonne raus"), (dt.time(15, 30), False, "Zahnarzt Anna"),
            (dt.time(18, 0), False, "Elternabend Volksschule")],
        h + dt.timedelta(days=1): [(dt.time(8, 0), False, "Schwimmkurs Leon")],
        h + dt.timedelta(days=3): [(dt.time(0, 0), True, "Geburtstag Oma"),
                                   (dt.time(19, 30), False, "Training Fußballverein mit sehr langem Titel")],
    }


# --------------------------------------------------------------------- Zeichnen
def kuerzen(draw, text, fnt, max_breite):
    if draw.textlength(text, font=fnt) <= max_breite:
        return text
    while text and draw.textlength(text + "…", font=fnt) > max_breite:
        text = text[:-1]
    return text.rstrip() + "…"


def zentriert(draw, mitte_x, y, text, fnt, fill=0):
    breite = draw.textlength(text, font=fnt)
    draw.text((mitte_x - breite / 2, y), text, font=fnt, fill=fill)


def zeichne(wetter, termine, jetzt, hinweis=None):
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    rand = 48

    # --- Kopf: Datum
    d.text((rand, 36), WOCHENTAGE[jetzt.weekday()], font=font(84, True), fill=0)
    d.text((rand, 134), f"{jetzt.day}. {MONATE[jetzt.month - 1]} {jetzt.year}", font=font(46), fill=0)
    d.line((rand, 214, W - rand, 214), fill=0, width=4)

    # --- Wetter
    y0 = 240
    cur = wetter["current"]
    temp_text = f"{round(cur['temperature_2m'])}°"
    temp_font = font(150, True)
    d.text((rand, y0), temp_text, font=temp_font, fill=0)
    # Textspalte rechts neben der grossen Temperatur (rutscht bei -10° weiter nach rechts)
    sx = max(rand + 330, rand + int(d.textlength(temp_text, font=temp_font)) + 40)
    d.text((sx, y0 + 30), WMO.get(cur["weather_code"], "–"), font=font(48, True), fill=0)
    d.text((sx, y0 + 100), f"Wind {round(cur['wind_speed_10m'])} km/h", font=font(36), fill=60)
    d.text((sx, y0 + 150), ORT, font=font(36), fill=60)
    if wetter.get("messort"):
        d.text((sx, y0 + 194), kuerzen(d, wetter["messort"], font(26), W - rand - sx),
               font=font(26), fill=90)

    daily = wetter["daily"]
    aktuell = round(cur["temperature_2m"])
    heute_max = max(round(daily["temperature_2m_max"][0]), aktuell)
    heute_min = min(round(daily["temperature_2m_min"][0]), aktuell)
    mm_text = f"↑ {heute_max}°  ↓ {heute_min}°"
    mm_font = font(40, True)
    d.text((W - rand - int(d.textlength(mm_text, font=mm_font)), y0 + 100), mm_text, font=mm_font, fill=0)

    # Vorschau naechste 4 Tage
    spalten = 4
    spaltenbreite = (W - 2 * rand) / spalten
    y1 = y0 + 230
    for i in range(1, 5):
        datum = dt.date.fromisoformat(daily["time"][i])
        mx = rand + spaltenbreite * (i - 1) + spaltenbreite / 2
        zentriert(d, mx, y1, WT_KURZ[datum.weekday()], font(40, True))
        beschr = WMO.get(daily["weather_code"][i], "–")
        beschr = kuerzen(d, beschr, font(26), spaltenbreite - 20)
        zentriert(d, mx, y1 + 56, beschr, font(26), fill=40)
        zentriert(d, mx, y1 + 100,
                  f"{round(daily['temperature_2m_max'][i])}° / {round(daily['temperature_2m_min'][i])}°",
                  font(36, True))
        regen = daily["precipitation_probability_max"][i]
        zentriert(d, mx, y1 + 150, f"Niederschlag {regen} %" if regen is not None else "", font(22), fill=60)
    d.line((rand, y1 + 205, W - rand, y1 + 205), fill=0, width=4)

    # --- Termine
    y = y1 + 235
    d.text((rand, y), "Termine", font=font(50, True), fill=0)
    y += 78
    unten = H - 112
    heute = jetzt.date()
    gesamt = 0
    abgeschnitten = False
    for offset in range(TAGE_VORAUS):
        tag = heute + dt.timedelta(days=offset)
        liste = termine.get(tag, [])
        kopf = {0: "Heute", 1: "Morgen"}.get(offset, f"{WT_KURZ[tag.weekday()]}, {tag.day}.{tag.month}.")
        if y + 56 > unten:
            abgeschnitten = True
            break
        if offset > 0 and not liste:
            # Leerer Tag: nur eine Zeile
            d.text((rand, y), kopf, font=font(34, True), fill=0)
            d.text((rand + 300, y + 2), "–", font=font(32), fill=120)
            y += 52
            continue
        d.text((rand, y), kopf, font=font(36, True), fill=0)
        y += 54
        if not liste:
            d.text((rand + 24, y), "keine Termine", font=font(32), fill=110)
            y += 52
        for n, (zeit, ganztags, titel) in enumerate(liste):
            if n >= MAX_TERMINE_PRO_TAG:
                d.text((rand + 24, y), f"+ {len(liste) - n} weitere", font=font(30), fill=90)
                y += 46
                break
            if y + 46 > unten:
                abgeschnitten = True
                break
            zeit_text = "ganztägig" if ganztags else zeit.strftime("%H:%M")
            d.text((rand + 24, y), zeit_text, font=font(32, True), fill=0)
            titel_x = rand + 24 + 190
            d.text((titel_x, y), kuerzen(d, titel, font(32), W - rand - titel_x), font=font(32), fill=0)
            y += 48
            gesamt += 1
        y += 22
        d.line((rand, y - 10, W - rand, y - 10), fill=170, width=2)

    if abgeschnitten:
        d.text((rand, unten + 6), "… weitere Termine im Kalender", font=font(26), fill=90)

    # --- Fuss
    fuss = f"Aktualisiert {jetzt.day}.{jetzt.month}. {jetzt.strftime('%H:%M')}"
    if hinweis:
        fuss += "  –  " + hinweis
    d.text((rand, H - 64), kuerzen(d, fuss, font(26), W - 2 * rand - 230), font=font(26), fill=100)
    return img


def mit_akku(basis_bild, level):
    """Kopie des Bildes mit Akku-Anzeige unten rechts."""
    img = basis_bild.copy()
    d = ImageDraw.Draw(img)
    rand = 48
    f = font(26)
    text = f"{level} %"
    icon_w, icon_h = 46, 22
    x0 = W - rand - icon_w - 6
    y0 = H - 62
    d.rectangle((x0, y0, x0 + icon_w, y0 + icon_h), outline=0, width=3)
    d.rectangle((x0 + icon_w, y0 + 6, x0 + icon_w + 5, y0 + icon_h - 6), fill=0)
    fuell = int((icon_w - 8) * level / 100)
    if fuell > 0:
        d.rectangle((x0 + 4, y0 + 4, x0 + 4 + fuell, y0 + icon_h - 4), fill=0)
    d.text((x0 - 14 - d.textlength(text, font=f), y0 - 1), text, font=f, fill=60)
    return img


def main():
    jetzt = dt.datetime.now(TZ)
    demo = os.environ.get("DEMO") == "1"
    hinweis = None

    if demo:
        wetter, termine = demo_wetter(), demo_termine()
    else:
        wetter = lade_wetter()
        url = os.environ.get("ICAL_URL", "").strip()
        if not url:
            termine, hinweis = {}, "Kalender nicht verbunden"
        else:
            try:
                termine = lade_termine(url, jetzt.date(), jetzt.date() + dt.timedelta(days=TAGE_VORAUS))
            except Exception as exc:  # Bild trotzdem erzeugen
                print("Kalenderfehler:", type(exc).__name__)
                termine, hinweis = {}, "Kalender nicht erreichbar"

    # Gemessene Temperatur der naechsten Station statt Modellwert
    if demo:
        wetter["messort"] = "Messung: Lienz (673 m)"
    else:
        try:
            mw = lade_messwert(LAT, LON)
            if mw:
                wetter["current"]["temperature_2m"] = mw[0]
                wetter["messort"] = f"Messung: {mw[1]} ({mw[2]} m)"
            else:
                print("Kein Messwert verfuegbar, Modellwert wird genutzt")
        except Exception as exc:
            print("Messwert-Fehler:", type(exc).__name__, exc)

    img = zeichne(wetter, termine, jetzt, hinweis)
    ordner = os.path.dirname(OUT_PATH) or "."
    os.makedirs(ordner, exist_ok=True)
    img.save(OUT_PATH, "PNG", optimize=True)
    print("Bild gespeichert:", OUT_PATH, img.size)

    # Varianten mit Akku-Anzeige in 5-%-Schritten (der Kindle waehlt die passende)
    for level in range(0, 101, 5):
        mit_akku(img, level).save(os.path.join(ordner, f"dashboard_b{level:03d}.png"), "PNG", optimize=True)
    print("Akku-Varianten gespeichert")


if __name__ == "__main__":
    main()
