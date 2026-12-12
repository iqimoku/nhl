#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Agent „sharp bettor” – krótka ocena kandydatów z Typów dnia przez model językowy Claude (Anthropic API).

Uruchamiany przez automat po wygenerowaniu raportu:  python agent.py docs
- czyta dane dzisiejszego raportu (docs/index.html),
- wybiera kandydatów (najlepszy rynek zawodnika powyżej progu szansy, maks. MAX_CANDIDATES),
- wysyła modelowi WYŁĄCZNIE fakty z naszego modelu (bez wyszukiwania w sieci),
- zapisuje oceny do docs/agent/RRRR-MM-DD.json (strona je wyświetla).

Klucz API: zmienna środowiskowa ANTHROPIC_API_KEY (w GitHubie: Settings → Secrets → Actions).
Bez klucza agent nic nie robi. Gdy kandydaci się nie zmienili od ostatniego przebiegu – nie wywołuje API (oszczędność).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sys
from pathlib import Path

try:
    import requests
except ImportError:  # pragma: no cover
    sys.exit("Brak biblioteki 'requests'.")

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"
MODEL = os.environ.get("AGENT_MODEL", "claude-sonnet-5-5")
MAX_CANDIDATES = 80               # pary (zawodnik, rynek) z Typów dnia
BATCH = 25                        # tylu kandydatów w jednym zapytaniu do API
MAX_OCCASIONS = 25                # dodatkowo zawodnicy z zakładki Okazje (urodziny, rewanż, rodzinne strony, jubileusz)
MAX_TOKENS = 8000
KEEP_DAYS = 10
EDGE = 1.05                       # minimalny kurs = 1,05 / szansa (5% przewagi na margines błędu modelu)

# próg „interesującej” szansy – jak w Typach dnia
THRESH = {"g": 0.25, "a": 0.30, "p": 0.50, "s": 0.50}
MK_NAME = {"g": "gol (1+)", "a": "asysta (1+)", "p": "punkt (1+)", "s": "3+ strzały celne"}

SYSTEM = """Jesteś doświadczonym, zdyscyplinowanym „sharp bettorem” NHL, który ocenia zakłady na zawodników
(gol, asysta, punkt, 3+ strzały celne). Piszesz po polsku, rzeczowo, bez emocji i bez obiecywania wygranej.

Zasady:
- Opierasz się WYŁĄCZNIE na faktach podanych w danych. Nie dopisujesz kontuzji, składów ani newsów, których nie ma w danych.
- Każda ocena ma najwyżej 5 zdań. Zacznij od sedna (czy typ ma sens i dlaczego), potem najważniejsze ryzyko.
- Szansa modelu jest skalibrowana na historii; nie poprawiaj jej „na oko”. Value istnieje tylko, gdy kurs bukmachera
  jest wyższy od podanego „kurs_min” (to kurs fair z 5% zapasem na błąd modelu).
- Wiedza z backtestu na 4 sezonach (traktuj jako pewnik): seria meczów BEZ gola/punktu sama nie zwiększa szans
  („należy mu się” nie działa); 13+ meczów bez punktu = zawodnik punktuje RZADZIEJ niż model zakłada (utrata roli);
  „pech na strzałach” jest już uwzględniony w modelu; H2H z kilku meczów to głównie szum; gorąca ręka daje najwyżej
  niewielki efekt.
- Hala: poprawka liczenia strzałów jest już w szansie (nie dodawaj jej drugi raz). Wysokość (alt, Denver/Salt Lake City) – dla gości minus.
- Zmęczenie: mecz dzień po dniu (b2b), 3 mecze w 4 dni (g3in4), długa podróż (km, tz) – u rywala to plus, u własnej drużyny minus; przy B2B rywala sprawdź, czy nie gra rezerwowy bramkarz.
- Rola w przewagach (PP1, awans/spadek, minuty w przewadze) i słabe osłabienia rywala to realny czynnik – bierz je pod uwagę.
- Urodziny, mecz przeciw byłej drużynie („rewanż”), mecz w rodzinnych stronach i jubileusze to ciekawostka: nie zmieniają szansy (rynek raczej obniża przez nie kurs); możesz o nich wspomnieć jednym zdaniem.
- Zwracaj uwagę na: spadek minut (TOI) = ryzyko roli; bramkarz rywala „przewidywany” = trzeba potwierdzić;
  powrót po przerwie = możliwy limit minut; mała próba danych.
- Werdykt: „GRAJ od kursu X” (X = kurs_min, z przecinkiem) albo „PAS” (gdy ryzyka przeważają mimo wysokiej szansy).

Odpowiedz WYŁĄCZNIE poprawnym JSON-em, bez komentarzy i bez bloków kodu:
{"oceny": [{"klucz": "<klucz z danych>", "ocena": "<maks. 5 zdań>", "werdykt": "GRAJ od kursu 2,15" lub "PAS"}]}"""


def now_pl():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("Europe/Warsaw")).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")


def read_report(site: Path):
    html = (site / "index.html").read_text(encoding="utf-8")
    m = re.search(r"const DATA = (.*?);\nconst M", html, re.S)
    if not m:
        raise RuntimeError("Nie znalazłem danych w docs/index.html")
    return json.loads(m.group(1).replace("<\\/", "</"))


def prob(r, k):
    return r["m"]["s"]["p3"] if k == "s" else r["m"][k]["p1"]


def toi_trend(r):
    t = [x[7] for x in (r.get("f10_log") or [])]
    if len(t) < 6:
        return None
    return round(sum(t[:5]) / 5 - sum(t[5:]) / len(t[5:]), 1)


def venue_split(r):
    log = [x for x in (r.get("h2h_log") or []) if bool(x[1]) == bool(r.get("home"))]
    if not log:
        return None
    return {"mecze": len(log), "gole": sum(x[4] for x in log), "asysty": sum(x[5] for x in log),
            "punkt_w": sum(1 for x in log if x[4] + x[5] > 0)}


def candidates(data):
    """Pary (zawodnik, rynek) powyżej progu – jak karty w Typach dnia (jeden zawodnik może mieć kilka rynków)."""
    out = []
    for r in data["rows"]:
        if r.get("inactive"):
            continue
        for k in ("g", "a", "p", "s"):
            p = prob(r, k)
            if p >= THRESH[k]:
                out.append((p / THRESH[k], r, k, p))
    out.sort(key=lambda x: -x[0])
    top = out[:MAX_CANDIDATES]
    # zawodnicy z Okazji – oceniamy ich nawet poniżej progu (rynek: jubileuszu, inaczej punkt/gol – lepszy względem progu)
    have = {r["id"] for _, r, _, _ in top}          # zawodnik już oceniany w jakimś rynku – nie dublujemy
    occ = []
    for r in data["rows"]:
        if r["id"] in have or (r.get("inactive") and not r.get("ret")):
            continue
        if not (r.get("bday") or (r.get("rv") or {}).get("fresh") or r.get("htown") or r.get("ms")):
            continue
        ms_k = next((m["k"] for m in r.get("ms") or [] if m["k"] in ("g", "a", "p")), None)
        if ms_k:
            k = ms_k
        else:
            k = max(("p", "g"), key=lambda kk: prob(r, kk) / THRESH[kk])
        occ.append((prob(r, k) / THRESH[k], r, k, prob(r, k)))
    occ.sort(key=lambda x: -x[0])
    return top + occ[:MAX_OCCASIONS]


def facts(r, k, p, meta):
    f, h, sk = r.get("f10") or {}, r.get("h2h") or {}, r.get("streak") or {}
    hit = {"g": "hg", "a": "ha", "p": "hp", "s": "hs"}[k]
    og = r.get("og") or {}
    return {
        "klucz": f"{r['id']}|{k}",
        "zawodnik": r["name"], "pozycja": r.get("pos"), "druzyna": r["team"], "rywal": r["opp"],
        "u_siebie": bool(r.get("home")), "rynek": MK_NAME[k],
        "szansa_modelu": round(p, 3), "kurs_fair": round(1 / p, 2), "kurs_min": round(EDGE / p, 2),
        "oczekiwane_zdarzenia": r["m"][k]["lam"],
        "czas_gry_oczek_min": r.get("toi"), "zmiana_minut_5m": toi_trend(r),
        "forma_10m": {"mecze": f.get("gp"), "trafione": f.get(hit), "gole": f.get("g"), "asysty": f.get("a"),
                      "sog_na_mecz": round(f["s"] / f["gp"], 1) if f.get("gp") else None},
        "h2h_z_rywalem": {"mecze": h.get("gp"), "trafione": h.get(hit), "dzis_w_tej_hali": venue_split(r)},
        "obrona_rywala_mnoznik": r["m"][k].get("opp_f"),
        "bramkarz_rywala": ({"nazwisko": og.get("name"), "skutecznosc": og.get("sv"),
                             "mnoznik_goli": og.get("rel"), "zrodlo": og.get("how")} if og else None),
        "seria_z_zdarzeniem": sk.get("hot_" + k), "seria_bez_zdarzenia": sk.get(k),
        "pech_fart_gole_15m": (r.get("luck") or {}).get("diff") if k == "g" else None,
        "powrot_po_przerwie": (r.get("ret") or {}).get("missed") if r.get("ret") else None,
        "urodziny_dzis": ({"konczy_lat": r["bday"].get("age"), "mecze_w_urodziny": r["bday"].get("gp"),
                           "gole_w_urodziny": r["bday"].get("g"), "punkty_w_urodziny": r["bday"].get("p")}
                          if r.get("bday") else None),
        "przeciw_bylej_druzynie": ({"meczow_w_tej_druzynie": r["rv"]["gp_for"], "dni_od_odejscia": r["rv"]["days"],
                                    "pierwszy_raz": r["rv"]["first"], "pierwszy_powrot_do_hali": r["rv"]["arena"],
                                    "po_odejsciu": r["rv"]["after"]} if (r.get("rv") or {}).get("fresh") else None),
        "przewagi": ({"status": {"pp1": "PP1", "pp2": "PP2", "up": "awans do PP1", "down": "spadek z PP1", "none": "bez przewag"}.get(r["pp"]["st"]),
                      "pp1_w_ost_meczach": f'{r["pp"]["n1"]}/{r["pp"]["n"]}', "sek_w_przewadze_ost": r["pp"]["avg"],
                      "sek_wczesniej": r["pp"]["avg_prev"]} if r.get("pp") else None),
        "punkty_w_przewadze_sezon": (r.get("pps") or {}).get("ppp"),
        "oslabienia_rywala": (meta.get("ppt") or {}).get(r["opp"]),
        "rodzinne_strony": ({"miasto": r["htown"]["city"], "km": r["htown"]["km"],
                             "w_tej_hali_jako_gosc": {k: (r["htown"].get("hist") or {}).get(k) for k in ("gp", "g", "a", "hp")}}
                            if r.get("htown") else None),
        "poprawka_hali_na_strzaly": r["m"]["s"].get("rink") if k == "s" else None,
        "zmeczenie_druzyny": (meta.get("fat") or {}).get(r["team"]),
        "zmeczenie_rywala": (meta.get("fat") or {}).get(r["opp"]),
        "jubileusz_w_zasiegu": [m["label"] + (f" (brakuje {m['need']})" if m.get("need") else "") for m in r.get("ms") or []] or None,
        "model_skalibrowany": bool(meta.get("calib")),
    }


def call_claude(key: str, items: list):
    user = ("Oceń poniższe typy (każdy osobno). Dane z modelu:\n" +
            json.dumps(items, ensure_ascii=False))
    r = requests.post(API_URL, timeout=300, headers={
        "x-api-key": key, "anthropic-version": API_VERSION, "content-type": "application/json"},
        json={"model": MODEL, "max_tokens": MAX_TOKENS, "system": SYSTEM,
              "messages": [{"role": "user", "content": user}]})
    if r.status_code != 200:
        raise RuntimeError(f"API {r.status_code}: {r.text[:300]}")
    body = r.json()
    text = "".join(c.get("text", "") for c in body.get("content", []) if c.get("type") == "text")
    m = re.search(r"\{.*\}", text, re.S)           # na wypadek tekstu wokół JSON-a
    parsed = json.loads(m.group(0) if m else text)
    return parsed.get("oceny", []), body.get("usage", {})


def clean(text: str, limit=900):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:limit]


def main(argv=None):
    argv = argv or sys.argv[1:]
    site = Path(argv[0] if argv else "docs")
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        print("Agent AI: brak klucza ANTHROPIC_API_KEY – pomijam.")
        return 0
    data = read_report(site)
    meta = data["meta"]
    day = meta["date"]
    cands = candidates(data)
    if not cands:
        print("Agent AI: brak kandydatów.")
        return 0
    items = [facts(r, k, p, meta) for _, r, k, p in cands]
    digest = hashlib.sha256(json.dumps(items, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]

    adir = site / "agent"
    adir.mkdir(parents=True, exist_ok=True)
    out_path = adir / f"{day}.json"
    if out_path.exists():
        try:
            if json.loads(out_path.read_text(encoding="utf-8")).get("hash") == digest:
                print("Agent AI: kandydaci bez zmian od ostatniego przebiegu – nie wywołuję API.")
                return 0
        except Exception:
            pass

    print(f"Agent AI: oceniam {len(items)} kandydatów modelem {MODEL}...")
    oceny, usage = [], {}
    for i in range(0, len(items), BATCH):
        try:
            part, u = call_claude(key, items[i:i + BATCH])
        except Exception as e:                       # jedna paczka się nie udała – reszta ocen zostaje
            print(f"Agent AI: paczka {i // BATCH + 1} – błąd: {e}", file=sys.stderr)
            continue
        oceny += part
        for kk, v in (u or {}).items():
            if isinstance(v, int):
                usage[kk] = usage.get(kk, 0) + v
    if not oceny:
        raise RuntimeError("żadna paczka ocen się nie udała")
    known = {it["klucz"]: it for it in items}
    result = {}
    for o in oceny:
        k = str(o.get("klucz", ""))
        if k not in known:
            continue                                  # odrzucamy klucze, których nie wysłaliśmy
        verdict = clean(o.get("werdykt"), 60)
        if not re.match(r"^(GRAJ od kursu \d+[,.]\d{1,2}|PAS)$", verdict):
            verdict = f"GRAJ od kursu {str(known[k]['kurs_min']).replace('.', ',')}" if "GRAJ" in verdict.upper() else "PAS"
        result[k] = {"text": clean(o.get("ocena")), "verdict": verdict, "kurs_min": known[k]["kurs_min"]}
    out_path.write_text(json.dumps({
        "date": day, "generated": now_pl(),
        "model": MODEL, "hash": digest, "items": result}, ensure_ascii=False), encoding="utf-8")
    print(f"Agent AI: zapisano {len(result)} ocen → {out_path} (tokeny: {usage})")

    cutoff = (dt.date.fromisoformat(day) - dt.timedelta(days=KEEP_DAYS)).isoformat()
    for f in adir.glob("*.json"):
        if f.stem < cutoff:
            f.unlink()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # agent nie może zablokować raportu
        print(f"Agent AI: błąd – {e}", file=sys.stderr)
        sys.exit(0)
