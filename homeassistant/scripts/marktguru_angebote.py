#!/usr/bin/env python3
"""Sucht Prospekt-Angebote für Einkaufslisten-Artikel über die (inoffizielle) Marktguru-API.

Aufruf (durch Home Assistant shell_command):
    python3 marktguru_angebote.py --zip 71032 --items-b64 <base64(JSON-Liste der Artikel)>

Ausgabe: genau ein JSON-Objekt auf stdout. Das Skript endet immer mit Exit-Code 0;
Fehler stehen im Feld "fehler", damit Home Assistant das Ergebnis trotzdem verarbeiten kann.

Nur Python-Standardbibliothek, läuft im Home-Assistant-Container.
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API_BASE = "https://api.marktguru.de/api/v1"
WEB_BASE = "https://www.marktguru.de"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
KEY_CACHE = Path(__file__).with_name(".marktguru_key")
TIMEOUT = 8  # Sekunden pro Request; shell_command bricht nach 60 s ab
MAX_PRO_ARTIKEL = 3
PAUSE = 0.4  # Sekunden zwischen API-Aufrufen

# Bekannte Händler: Kürzel -> (Anzeigename, Prüffunktion auf den kleingeschriebenen Marktguru-Namen).
# Welche davon aktiv sind, bestimmt --haendler (kommt aus der Automation).
# Unbekannte Kürzel werden als Teilstring im Händlernamen gesucht.
BEKANNTE_HAENDLER = {
    "rewe": ("REWE", lambda n: "rewe" in n),
    "lidl": ("Lidl", lambda n: "lidl" in n),
    "aldi": ("Aldi", lambda n: "aldi" in n),
    "marktkauf": ("Marktkauf", lambda n: "marktkauf" in n),
    "dm": ("dm", lambda n: n == "dm" or n.startswith(("dm-", "dm ", "dm drogerie"))),
    "edeka": ("Edeka", lambda n: "edeka" in n or n.startswith("e center")),
    "netto": ("Netto", lambda n: "netto" in n),
    "kaufland": ("Kaufland", lambda n: "kaufland" in n),
    "penny": ("Penny", lambda n: "penny" in n),
}
STANDARD_HAENDLER = "rewe,lidl,aldi,marktkauf,dm"
HAENDLER: dict = {}


def setze_haendler(liste: str) -> None:
    HAENDLER.clear()
    for kuerzel in [k.strip().lower() for k in liste.split(",") if k.strip()]:
        if kuerzel in BEKANNTE_HAENDLER:
            name, pruef = BEKANNTE_HAENDLER[kuerzel]
        else:
            name, pruef = kuerzel.title(), (lambda n, k=kuerzel: k in n)
        HAENDLER[name] = pruef

KEY_PATTERNS = [
    re.compile(r"""x-apikey\s*['"]?\s*[:=]\s*['"]([^'"]{10,})['"]""", re.I),
    re.compile(r"""apiKey\s*['"]?\s*[:=]\s*['"]([^'"]{10,})['"]"""),
]
B64_PATTERN = re.compile(r"""['"]([A-Za-z0-9+/]{38,58}=)['"]""")
SCRIPT_SRC = re.compile(r"""<script[^>]+src=["']([^"']+)["']""", re.I)


class KeyInvalid(Exception):
    pass


def http_get(url: str, headers: dict | None = None) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as err:
        return err.code, ""


def search(key: str, query: str, zip_code: str, limit: int = 50) -> dict:
    params = urllib.parse.urlencode(
        {"as": "web", "q": query, "limit": limit, "offset": 0, "zipCode": zip_code}
    )
    status, body = http_get(
        f"{API_BASE}/offers/search?{params}",
        {"x-apikey": key, "accept": "application/json"},
    )
    if status in (401, 403):
        raise KeyInvalid(f"HTTP {status}")
    if status != 200:
        raise RuntimeError(f"Marktguru antwortet mit HTTP {status}")
    return json.loads(body)


def key_works(key: str, zip_code: str) -> bool:
    try:
        search(key, "milch", zip_code, limit=1)
        return True
    except Exception:
        return False


def find_key(zip_code: str) -> str:
    """Liest den öffentlichen Web-API-Key aus der Marktguru-Webseite bzw. deren Skripten."""
    candidates: list[str] = []
    sources: list[str] = []
    for path in ("/", "/search?q=milch", "/suche?q=milch"):
        status, html = http_get(WEB_BASE + path)
        if status == 200 and html:
            sources.append(html)
            for src in SCRIPT_SRC.findall(html)[:20]:
                url = urllib.parse.urljoin(WEB_BASE + "/", src)
                if "marktguru" not in urllib.parse.urlparse(url).netloc:
                    continue
                s_status, js = http_get(url)
                if s_status == 200 and js:
                    sources.append(js)
            break
    for text in sources:
        for pattern in KEY_PATTERNS:
            candidates += pattern.findall(text)
    for text in sources:
        candidates += B64_PATTERN.findall(text)
    seen = set()
    for cand in candidates:
        if cand in seen:
            continue
        seen.add(cand)
        if key_works(cand, zip_code):
            return cand
    raise RuntimeError("Kein gültiger Marktguru-API-Key auf der Webseite gefunden")


def get_key(zip_code: str, force: bool = False) -> str:
    if not force and KEY_CACHE.exists():
        key = KEY_CACHE.read_text().strip()
        if key:
            return key
    key = find_key(zip_code)
    try:
        KEY_CACHE.write_text(key)
    except OSError:
        pass
    return key


def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def haendler_name(advertisers: list) -> str | None:
    for adv in advertisers or []:
        name = str((adv or {}).get("name", "")).strip().lower()
        for anzeige, passt in HAENDLER.items():
            if passt(name):
                return anzeige
    return None


def _tokens(text: str) -> list[str]:
    """Wörter; bei Bindestrich-Wörtern zählt nur das Grundwort hinten.

    "Butter-Croissant" -> "croissant", "Bio-Dinkel-Spaghetti" -> "spaghetti".
    """
    woerter = re.findall(r"\w+(?:-\w+)*", text.lower())
    return [w.split("-")[-1] for w in woerter]


def _wort_passt(wort: str, tokens: list[str]) -> bool:
    """Deutsches Kompositum: Das Grundwort steht hinten.

    "Markenbutter" ist Butter, "Buttercroissant" ist ein Croissant. Akzeptiert werden
    deshalb nur gleiche Wörter, Wörter die auf das Suchwort enden, oder kleine
    Flexionsunterschiede (Tomaten/Tomate).
    """
    # Suchwort ohne 0-2 Endbuchstaben (Tomaten -> Tomate), mindestens 4 Zeichen
    staemme = {wort} | {wort[:-k] for k in (1, 2) if len(wort) - k >= 4}
    for t in tokens:
        # Token ohne 0-2 Endbuchstaben (Rispentomaten -> Rispentomate)
        for t_kurz in {t} | {t[:-k] for k in (1, 2) if len(t) - k >= 3}:
            if any(t_kurz.endswith(s) for s in staemme):
                return True
    return False


def _suchwoerter(query: str) -> list[str]:
    return [w for w in re.findall(r"\w+", query.lower()) if len(w) >= 3]


def _wort_drin(wort: str, text: str) -> bool:
    """Beiwort irgendwo im Text, auch mitten im Kompositum ("dinkel" in "Dinkelspaghetti")."""
    staemme = {wort} | {wort[:-k] for k in (1, 2) if len(wort) - k >= 4}
    return any(s in text for s in staemme)


def _grundwort(words: list[str], tokens: list[str], text: str) -> str | None:
    """Mehrere Suchwörter, Reihenfolge egal: Eines muss das Grundwort sein
    (Spaghetti in "Dinkelspaghetti"), alle anderen dürfen irgendwo stehen.
    Bei einem einzigen Wort gilt nur die strenge Grundwort-Regel."""
    for i, w in enumerate(words):
        if not _wort_passt(w, tokens):
            continue
        if all(_wort_drin(o, text) for j, o in enumerate(words) if j != i):
            return w
    return None


def relevanz(query: str, offer: dict) -> int:
    """3 = Produktname endet auf den Artikel ("Bio Cherry Tomaten"),
    2 = passt irgendwo in Produktname/Marke ("Kaffee Unser Bester"),
    1 = passt nur in der Beschreibung, 0 = kein Treffer."""
    words = _suchwoerter(query)
    if not words:
        return 0
    produkt_text = str((offer.get("product") or {}).get("name", "")).lower()
    marke_text = str((offer.get("brand") or {}).get("name", "") or "").lower()
    produkt = _tokens(produkt_text)
    name = produkt + _tokens(marke_text)
    kopf = _grundwort(words, name, f"{produkt_text} {marke_text}")
    if kopf:
        if produkt and _wort_passt(kopf, produkt[-1:]):
            return 3
        return 2
    beschreibung_text = str(offer.get("description") or "").lower()
    if _grundwort(
        words,
        name + _tokens(beschreibung_text),
        f"{produkt_text} {marke_text} {beschreibung_text}",
    ):
        return 1
    return 0


def convert(offer: dict, haendler: str, now: datetime) -> dict | None:
    price = offer.get("price")
    if price is None:
        return None
    dates = offer.get("validityDates") or [{}]
    von = parse_date(dates[0].get("from"))
    bis = parse_date(dates[0].get("to"))
    if bis and bis < now:
        return None
    old = offer.get("oldPrice")
    rabatt = None
    if old and old > price:
        rabatt = round((1 - price / old) * 100)
    unit = (offer.get("unit") or {}).get("shortName")
    produkt = str((offer.get("product") or {}).get("name", "")).strip()
    marke = str((offer.get("brand") or {}).get("name", "") or "").strip()
    return {
        "haendler": haendler,
        "produkt": produkt,
        "marke": marke,
        "preis": round(float(price), 2),
        "alt": round(float(old), 2) if rabatt else None,
        "rabatt": rabatt,
        "grundpreis": offer.get("referencePrice"),
        "einheit": unit,
        "von": von.date().isoformat() if von else None,
        "bis": bis.date().isoformat() if bis else None,
    }


def angebote_fuer(key: str, artikel: str, zip_code: str, now: datetime) -> list[dict]:
    # Mehrere Wörter ("Spaghetti Dinkel"): zusätzlich nach jedem Wort einzeln suchen,
    # denn Marktguru findet "Dinkelspaghetti" nicht über die Wortfolge.
    woerter = _suchwoerter(artikel)
    anfragen = [artikel] + (woerter if len(woerter) > 1 else [])
    ergebnisse = []
    ids = set()
    for i, anfrage in enumerate(anfragen):
        if i:
            time.sleep(PAUSE)
        for offer in search(key, anfrage, zip_code).get("results") or []:
            oid = offer.get("id")
            if oid is not None and oid in ids:
                continue
            ids.add(oid)
            ergebnisse.append(offer)
    treffer = []
    gesehen = set()
    for offer in ergebnisse:
        haendler = haendler_name(offer.get("advertisers"))
        if not haendler:
            continue
        score = relevanz(artikel, offer)
        if not score:
            continue
        item = convert(offer, haendler, now)
        if not item:
            continue
        schluessel = (item["haendler"], item["marke"], item["produkt"], item["preis"])
        if schluessel in gesehen:
            continue
        gesehen.add(schluessel)
        treffer.append((score, item))
    # Erst die besten Namens-Treffer, dann mit Rabatt, dann nach Preis
    treffer.sort(key=lambda t: (-t[0], t[1]["rabatt"] is None, t[1]["preis"]))
    return [item for _, item in treffer[:MAX_PRO_ARTIKEL]]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--zip", default="71032")
    parser.add_argument("--items-b64", default="")
    parser.add_argument("--haendler", default=STANDARD_HAENDLER)
    args = parser.parse_args()
    setze_haendler(args.haendler or STANDARD_HAENDLER)

    now = datetime.now(timezone.utc)
    result = {
        "aktualisiert": now.isoformat(timespec="seconds"),
        "plz": args.zip,
        "haendler": list(HAENDLER),
        "fehler": None,
        "treffer": 0,
        "artikel": [],
    }
    try:
        raw = base64.b64decode(args.items_b64).decode("utf-8") if args.items_b64 else "[]"
        artikel_liste = [str(a).strip() for a in json.loads(raw) if str(a).strip()]
    except Exception as err:  # noqa: BLE001
        result["fehler"] = f"Artikelliste unlesbar: {err}"
        print(json.dumps(result, ensure_ascii=False))
        return

    started = time.monotonic()
    try:
        key = get_key(args.zip)
        for artikel in artikel_liste:
            if time.monotonic() - started > 45:
                result["fehler"] = "Zeitlimit erreicht, nicht alle Artikel geprüft"
                break
            try:
                angebote = angebote_fuer(key, artikel, args.zip, now)
            except KeyInvalid:
                key = get_key(args.zip, force=True)
                angebote = angebote_fuer(key, artikel, args.zip, now)
            result["artikel"].append({"name": artikel, "angebote": angebote})
            time.sleep(PAUSE)
    except Exception as err:  # noqa: BLE001
        result["fehler"] = str(err)

    result["treffer"] = sum(1 for a in result["artikel"] if a["angebote"])
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
    sys.exit(0)
