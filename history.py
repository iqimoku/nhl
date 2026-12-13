# -*- coding: utf-8 -*-
"""
Historia klubów do zakładki Tabela: występy w playoff, serie (nieprzerwanie w playoff od…, bez playoff od…),
mistrzostwa i finały z rzędu, „nigdy nie wygrali serii”, jubileusze klubu i wydarzenia specjalne meczu.

Źródło: drabinki playoff z API NHL (playoff-bracket/{rok}) od 1980 r. – zakończone lata zapisują się na stałe.
Rok = rok rozgrywania playoff (np. 2026 = sezon 2025/26).
"""
from __future__ import annotations

import datetime as dt

API = "https://api-web.nhle.com/v1"
FIRST_YEAR = 1980
# dawne skróty -> obecna franczyza (Utah to nowy klub – historia Coyotes zostaje przy ARI)
OLD_ABBR = {"QUE": "COL", "HFD": "CAR", "MNS": "DAL", "AFM": "CGY", "CLR": "NJD", "KCS": "NJD", "ATL": "WPG"}
# pierwszy sezon w NHL (rok startu sezonu) – do jubileuszy; Canadiens założeni w 1909 r.
FOUNDED = {
    "MTL": 1917, "TOR": 1917, "BOS": 1924, "NYR": 1926, "CHI": 1926, "DET": 1926,
    "PHI": 1967, "PIT": 1967, "LAK": 1967, "STL": 1967, "DAL": 1967, "BUF": 1970, "VAN": 1970,
    "NYI": 1972, "CGY": 1972, "WSH": 1974, "NJD": 1974, "COL": 1979, "EDM": 1979, "CAR": 1979,
    "SJS": 1991, "OTT": 1992, "TBL": 1992, "ANA": 1993, "FLA": 1993, "NSH": 1998, "WPG": 1999,
    "CBJ": 2000, "MIN": 2000, "VGK": 2017, "SEA": 2021, "UTA": 2024,
}
CLUB_FOUNDED = {"MTL": 1909}
ROUND_OF_LETTER = {**{c: 1 for c in "abcdefgh"}, **{c: 2 for c in "ijkl"}, **{c: 3 for c in "mn"}, "o": 4}
ROUND_LAB = {1: "1. runda", 2: "2. runda", 3: "finał konferencji", 4: "finał"}


def sez(n):
    if n == 1:
        return "sezon"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "sezony"
    return "sezonów"


def _abbr(t):
    a = (t or {}).get("abbrev") or ""
    if isinstance(a, dict):
        a = a.get("default", "")
    return OLD_ABBR.get(a, a)


def _round(s):
    r = s.get("playoffRound") or s.get("round")
    if isinstance(r, int) and 1 <= r <= 4:
        return r
    return ROUND_OF_LETTER.get(str(s.get("seriesLetter") or "").lower())


def year_results(http, year: int, final_year: int):
    """{drużyna: {"r": najdalsza runda 1–4, "cup": bool}} dla zakończonego playoff `year`."""
    data = http.get(f"{API}/playoff-bracket/{year}", ttl_hours=None if year < final_year else 12.0) or {}
    out = {}
    for s in data.get("series", []) or []:
        r = _round(s)
        top, bot = _abbr(s.get("topSeedTeam")), _abbr(s.get("bottomSeedTeam"))
        if not r or not top or not bot:
            continue
        tw, bw = int(s.get("topSeedWins") or 0), int(s.get("bottomSeedWins") or 0)
        need = int(s.get("neededToWin") or 4)
        for t in (top, bot):
            o = out.setdefault(t, {"r": 0, "cup": False})
            o["r"] = max(o["r"], r)
        if r == 4 and max(tw, bw) >= need:
            out[top if tw > bw else bot]["cup"] = True
        # zwycięzca serii awansuje – zaznaczamy wygraną serię (przydatne przy „nigdy nie wygrali serii”)
        if max(tw, bw) >= need:
            w = top if tw > bw else bot
            out[w]["won"] = out[w].get("won", 0) + 1
    return out


def last_completed_year(today: dt.date):
    return today.year if today.month >= 7 else today.year - 1


def build(http, today: dt.date):
    """{rok: {drużyna: wynik}} od FIRST_YEAR do ostatniego zakończonego playoff (rok 2005 – lockout, brak)."""
    last = last_completed_year(today)
    hist = {}
    for y in range(FIRST_YEAR, last + 1):
        if y == 2005:
            continue
        try:
            res = year_results(http, y, last)
        except Exception:
            continue
        if res:
            hist[y] = res
    return hist, last


def team_facts(team: str, hist: dict, last: int, season_start: int):
    years = sorted(hist)
    if not years:
        return None
    founded = FOUNDED.get(team)
    first_po_year = max(years[0], (founded + 1) if founded else years[0])   # pierwszy możliwy playoff klubu
    span = [y for y in years if y >= first_po_year]
    res = {y: hist[y].get(team) for y in span}
    facts = []

    # serie od ostatniego zakończonego roku wstecz
    def streak(pred):
        n, start = 0, None
        for y in reversed(span):
            if pred(res[y]):
                n += 1
                start = y
            else:
                break
        return n, start

    n_in, s_in = streak(lambda x: x is not None)
    n_out, s_out = streak(lambda x: x is None)
    n_cup, s_cup = streak(lambda x: bool(x and x.get("cup")))
    n_fin, s_fin = streak(lambda x: bool(x and x["r"] >= 4))
    if n_cup >= 2:
        facts.append(("🏆", f"mistrzowie {n_cup} razy z rzędu ({s_cup}–{last})"))
    elif n_cup == 1:
        facts.append(("🏆", f"obrońcy Pucharu Stanleya (mistrz {last})"))
    if n_fin >= 2:
        facts.append(("🥇", f"{n_fin} razy z rzędu w finale (od {s_fin})"))
    if n_in >= 3:
        facts.append(("✅", f"w playoff nieprzerwanie od {s_in} ({n_in} {sez(n_in)} z rzędu)"))
    elif n_out >= 2:
        facts.append(("⛔", f"bez playoff od {s_out} ({n_out} {sez(n_out)} z rzędu)"))
    lr = res.get(last)
    if lr and not lr.get("cup"):
        facts.insert(0, ("📅", f"ostatni playoff ({last}): " + ("przegrany finał" if lr["r"] == 4 else {1: "odpadli w 1. rundzie", 2: "odpadli w 2. rundzie", 3: "odpadli w finale konferencji"}[lr["r"]])))
    elif lr is None and n_out == 1:
        facts.insert(0, ("📅", f"w {last} poza playoff"))
    cups = [y for y in span if res[y] and res[y].get("cup")]
    series_won = [y for y in span if res[y] and res[y].get("won")]
    full_history = founded is not None and founded + 1 >= years[0]
    since = "w historii klubu" if full_history else f"od {years[0]}"
    if not series_won:
        facts.append(("❗", f"nigdy nie wygrali serii playoff ({since})"))
    elif last - series_won[-1] >= 8:
        facts.append(("⌛", f"ostatnia wygrana seria playoff: {series_won[-1]}"))
    if cups and n_cup == 0:
        facts.append(("🏆", f"ostatni Puchar Stanleya: {cups[-1]}" + (f" ({len(cups)}× {since})" if len(cups) > 1 else "")))
    elif not cups and full_history:
        facts.append(("·", "jeszcze bez Pucharu Stanleya"))
    # jubileusz
    anniv = None
    base = CLUB_FOUNDED.get(team, founded)
    for b, what in ((founded, "w NHL"), (CLUB_FOUNDED.get(team), "klubu")):
        if b and (season_start - b) > 0 and (season_start - b) % 25 == 0:
            anniv = f"{season_start - b}-lecie {what} (od {b})"
    last10 = [[y, (res[y] or {}).get("r", 0), bool((res[y] or {}).get("cup"))] for y in span[-10:]]
    return {"facts": facts[:4], "last10": last10, "anniv": anniv, "founded": base,
            "n_in": n_in, "n_out": n_out, "cups": len(cups), "data_from": years[0]}


def for_teams(http, teams, today: dt.date, season: int):
    hist, last = build(http, today)
    if not hist:
        return None
    start = season // 10000
    return {"teams": {t: team_facts(t, hist, last, start) for t in teams}, "last": last, "from": min(hist)}
