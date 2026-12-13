#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Okazje dnia: urodziny zawodników i jubileusze (okrągłe liczby meczów, goli, asyst, punktów).

- urodziny: zawodnik gra dziś w dniu urodzin -> historia WSZYSTKICH jego meczów NHL w dniu urodzin
  (sezon zasadniczy + play-off, cała kariera),
- jubileusze: dorobek kariery w sezonie zasadniczym (tak liczy NHL) i odległość do najbliższej okrągłej liczby.

Nic tutaj nie zmienia procentów modelu – to informacja. Szansę na jubileusz liczymy z TEGO SAMEGO
skalibrowanego modelu (np. „brakuje 2 goli” = szansa na 2+ gole dziś).
"""
from __future__ import annotations

import datetime as dt
import math
from concurrent.futures import ThreadPoolExecutor

API = "https://api-web.nhle.com/v1"

# okrągłe liczby (dorobek w sezonie zasadniczym)
MARKS = {
    "g": [1] + list(range(100, 1001, 100)),
    "a": [1] + list(range(100, 1501, 100)),
    "p": [1] + list(range(100, 2001, 100)),
}
MAX_NEED = {"g": 2, "a": 1, "p": 2}          # pokazujemy, gdy do jubileuszu brakuje najwyżej tylu
NAME = {"g": "gol", "a": "asysta", "p": "punkt"}


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def pois_ge(lam: float, k: int) -> float:
    if k <= 0:
        return 1.0
    return max(0.0, 1.0 - sum(math.exp(-lam) * lam ** i / math.factorial(i) for i in range(k)))


def birthday_md(birth: str, day: dt.date):
    """Dzień urodzin w danym roku jako MM-DD; 29.02 w roku nieprzestępnym = 28.02."""
    if len(birth or "") != 10:
        return None
    md = birth[5:]
    if md == "02-29" and not (day.year % 4 == 0 and (day.year % 100 != 0 or day.year % 400 == 0)):
        md = "02-28"
    return md


def is_birthday(birth: str, day: dt.date) -> bool:
    return birthday_md(birth, day) == day.isoformat()[5:]


def age_on(birth: str, day: dt.date):
    try:
        b = dt.date.fromisoformat(birth)
    except (TypeError, ValueError):
        return None
    return day.year - b.year - ((day.month, day.day) < (b.month, b.day))


def landing(http, pid):
    return http.get(f"{API}/player/{pid}/landing", ttl_hours=10.0) or {}


def career_seasons(land):
    """[(sezon, typ meczu)] – tylko NHL, sezon zasadniczy (2) i play-off (3)."""
    out = set()
    for s in land.get("seasonTotals", []) or []:
        if s.get("leagueAbbrev") == "NHL" and s.get("gameTypeId") in (2, 3) and _int(s.get("season")):
            out.add((_int(s["season"]), s["gameTypeId"]))
    return sorted(out)


def career_log(http, pid, land, live_season, day: dt.date):
    """Wszystkie mecze NHL zawodnika przed `day`: [data, dom 1/0, drużyna, rywal, G, A, SOG, typ 2/3]."""
    log = []
    for season, gt in career_seasons(land):
        ttl = 6.0 if season >= live_season else None
        data = http.get(f"{API}/player/{pid}/game-log/{season}/{gt}", ttl_hours=ttl) or {}
        for g in data.get("gameLog", []) or []:
            d = g.get("gameDate", "")
            if len(d) != 10 or d >= day.isoformat():
                continue
            log.append([d, int(g.get("homeRoadFlag") == "H"), g.get("teamAbbrev") or "",
                        g.get("opponentAbbrev") or "", _int(g.get("goals")), _int(g.get("assists")),
                        _int(g.get("shots")), gt])
    log.sort(key=lambda x: x[0], reverse=True)
    return log


def summarize(log):
    gp = len(log)
    G = sum(x[4] for x in log)
    A = sum(x[5] for x in log)
    return {
        "gp": gp, "g": G, "a": A, "p": G + A, "s": sum(x[6] for x in log),
        "hg": sum(1 for x in log if x[4] > 0), "hp": sum(1 for x in log if x[4] + x[5] > 0),
        "ht": sum(1 for x in log if x[4] >= 3),
        "log": log,
    }


BDAY_WINDOW = 1          # dni przed i po urodzinach, które też pokazujemy („okolice urodzin”)


def _bday_in_year(birth: str, year: int):
    md = birth[5:]
    if md == "02-29" and not (year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)):
        md = "02-28"
    try:
        return dt.date.fromisoformat(f"{year}-{md}")
    except ValueError:
        return None


def birthday_offset(birth: str, d: str):
    """Ile dni mecz `d` jest od urodzin (−1 = dzień przed, 0 = w urodziny, +1 = dzień po); None gdy dalej."""
    gd = dt.date.fromisoformat(d)
    for y in (gd.year - 1, gd.year, gd.year + 1):                  # urodziny 1.01 vs mecz 31.12 itd.
        b = _bday_in_year(birth, y)
        if b and abs((gd - b).days) <= BDAY_WINDOW:
            return (gd - b).days
    return None


def birthday_history(http, pid, birth, land, live_season, day: dt.date, log=None):
    """Mecze NHL w dniu urodzin (główne statystyki) + w okolicach urodzin (±BDAY_WINDOW dni) – osobne podsumowanie.
    W logu okolic każdy mecz ma na końcu przesunięcie względem urodzin (−1 / 0 / +1)."""
    exact, near = [], []
    for x in (log if log is not None else career_log(http, pid, land, live_season, day)):
        off = birthday_offset(birth, x[0])
        if off is None:
            continue
        near.append(list(x[:8]) + [off])
        if off == 0:
            exact.append(x)
    out = summarize(exact)
    near.sort(key=lambda x: x[0], reverse=True)
    out["near"] = summarize(near)
    out["near"]["log"] = near
    out["near"]["n0"] = len(exact)
    return out


def arena_history(log, arena_team):
    """Mecze jako GOŚĆ w hali drużyny `arena_team` (cała kariera)."""
    return summarize([x for x in log if not x[1] and x[3] == arena_team])


def career_bests(land, live_season: int):
    """Najlepsze sezony kariery w NHL (sezon zasadniczy; wymiany w trakcie sezonu sumujemy) + bieżący sezon."""
    by = {}
    for s in land.get("seasonTotals", []) or []:
        if s.get("leagueAbbrev") != "NHL" or s.get("gameTypeId") != 2:
            continue
        season = _int(s.get("season"))
        x = by.setdefault(season, {"gp": 0, "g": 0, "a": 0, "p": 0})
        for k, src in (("gp", "gamesPlayed"), ("g", "goals"), ("a", "assists"), ("p", "points")):
            x[k] += _int(s.get(src))
    cur = by.pop(live_season, {"gp": 0, "g": 0, "a": 0, "p": 0})
    past = {k: v for k, v in by.items() if v["gp"] > 0}
    if not past:
        return None
    best = {}
    for k in ("p", "g", "a"):
        season, v = max(past.items(), key=lambda kv: (kv[1][k], -kv[1]["gp"]))
        best[k] = [v[k], f"{season // 10000}/{str(season % 10000)[2:]}", v["gp"]]
    return {"best": best, "cur": cur, "n": len(past)}


def career_totals(land):
    rs = ((land.get("careerTotals") or {}).get("regularSeason")) or {}
    return {"gp": _int(rs.get("gamesPlayed")), "g": _int(rs.get("goals")),
            "a": _int(rs.get("assists")), "p": _int(rs.get("points"))}


def next_mark(kind, val):
    return next((m for m in MARKS[kind] if m > val), None)


def milestones(tot, row):
    """Jubileusze, które zawodnik może osiągnąć dziś. Szansa z modelu (skalibrowana lambda)."""
    out = []
    nxt = tot["gp"] + 1
    if tot["gp"] and nxt % 100 == 0:
        out.append({"k": "gp", "mark": nxt, "need": 0, "label": f"{nxt}. mecz w NHL"})
    for k in ("g", "a", "p"):
        val = tot[k]
        mark = next_mark(k, val)
        if not mark:
            continue
        need = mark - val
        if tot["gp"] == 0:
            continue                       # brak danych o karierze albo debiutant – nie zgadujemy
        if need > MAX_NEED[k]:
            continue
        lam = row["m"][k]["lam"]
        if mark == 1:
            label = {"g": "pierwszy gol w NHL", "a": "pierwsza asysta w NHL", "p": "pierwszy punkt w NHL"}[k]
        else:
            label = f"{mark}. {NAME[k]} w NHL"
        out.append({"k": k, "mark": mark, "need": need, "have": val, "label": label,
                    "p": round(pois_ge(lam, need), 4)})
    return out


def milestone_history(log, ms):
    """Jak zawodnikowi szło przy POPRZEDNICH jubileuszach tego samego rodzaju (sezon zasadniczy, cała kariera).
    gp: jego 100., 200.… mecz – wynik w tym meczu.
    g/a/p: mecz, w którym padł 1., 100., 200.… gol/asysta/punkt, oraz ile meczów „czekał” od chwili,
           gdy brakowało mu tyle, ile brakuje dziś (presja jubileuszu)."""
    rs = sorted((x for x in log if x[7] == 2), key=lambda x: x[0])   # chronologicznie, tylko sezon zasadniczy
    out = {}
    for m in ms:
        k = m["k"]
        if k == "gp":
            items = []
            for mark in range(100, m["mark"], 100):
                if mark <= len(rs):
                    x = rs[mark - 1]
                    items.append({"mark": mark, "d": x[0], "home": x[1], "team": x[2], "opp": x[3],
                                  "g": x[4], "a": x[5], "s": x[6]})
            if items:
                out["gp"] = {"items": items, "n": len(items), "g": sum(i["g"] for i in items),
                             "a": sum(i["a"] for i in items), "hp": sum(1 for i in items if i["g"] + i["a"] > 0),
                             "logged": len(rs)}
            continue
        val = (lambda x: x[4]) if k == "g" else (lambda x: x[5]) if k == "a" else (lambda x: x[4] + x[5])
        need = max(1, m.get("need") or 1)
        items, cum, start_idx = [], 0, {}
        marks = [mk for mk in MARKS[k] if mk < m["mark"]]
        for i, x in enumerate(rs):
            before = cum
            cum += val(x)
            for mk in marks:
                if mk not in start_idx and cum >= mk - need and mk - need > 0:
                    start_idx[mk] = i + 1          # liczymy od następnego meczu po osiągnięciu stanu „brakuje need”
                if before < mk <= cum:
                    # dla mk - need <= 0 (np. 1. gol) „czekanie” = mecze od debiutu
                    s0 = start_idx.get(mk, 0)
                    items.append({"mark": mk, "d": x[0], "home": x[1], "team": x[2], "opp": x[3],
                                  "g": x[4], "a": x[5], "s": x[6], "wait": i - s0 + 1})
        if items:
            rate = (cum / len(rs)) if rs else 0
            out[k] = {"items": items, "need": need, "logged_total": cum,
                      "exp_wait": round(need / rate, 1) if rate > 0 else None}   # ile meczów „powinno” to trwać przy jego średniej
    return out


def enrich(http, rows, day: dt.date, live_season: int, workers: int = 8, quiet=False):
    """Dopisuje do wierszy: row['bday'] (urodziny) i row['ms'] (jubileusze + dorobek kariery)."""
    want = [r for r in rows if not r.get("inactive") or r.get("ret")]
    want_ids = {r["id"] for r in want}
    want += [r for r in rows if is_birthday(r.get("birth", ""), day) and r["id"] not in want_ids]

    def one(r):
        land = landing(http, r["id"])
        tot = career_totals(land)
        try:
            cb = career_bests(land, live_season)
            if cb:
                r["cb"] = cb
        except Exception:
            pass
        if tot["gp"]:
            r["car"] = tot
            ms = milestones(tot, r)
            if ms:
                r["ms"] = ms
        bday = is_birthday(r.get("birth", ""), day)
        log = career_log(http, r["id"], land, live_season, day) if (bday or r.get("htown") or r.get("ms")) else None
        if r.get("ms"):
            msh = milestone_history(log, r["ms"])
            if msh:
                r["msh"] = msh
        if bday:
            h = birthday_history(http, r["id"], r["birth"], land, live_season, day, log)
            h["age"] = age_on(r["birth"], day)
            r["bday"] = h
        if r.get("htown"):
            arena = r["opp"] if not r.get("home") else r["team"]
            r["htown"]["hist"] = arena_history(log, arena)

    n_err = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for f in [ex.submit(one, r) for r in want]:
            try:
                f.result()
            except Exception:
                n_err += 1
    if not quiet:
        nb = sum(1 for r in rows if r.get("bday"))
        nm = sum(1 for r in rows if r.get("ms"))
        print(f"Okazje: urodziny {nb}, jubileusze {nm}" + (f" (błędy pobierania: {n_err})" if n_err else ""))


UPCOMING_DAYS = 7


def upcoming(http, day: dt.date, get_schedule, get_roster, live_season: int, workers: int = 8, days: int = UPCOMING_DAYS):
    """Urodziny w kolejnych dniach – WSZYSTKIE drużyny (nie tylko dzisiejsze), z informacją, czy w dniu urodzin
    drużyna gra (data meczu wg czasu lokalnego w USA/Kanadzie, jak liczy NHL) i z historią meczów w urodziny."""
    sched = {}                                   # data -> {drużyna: (rywal, u_siebie, startUTC)}
    for i in range(1, days + 1):
        d = day + dt.timedelta(days=i)
        games = get_schedule(http, d)
        sched[d] = {}
        for g in games:
            a, h = g["awayTeam"]["abbrev"], g["homeTeam"]["abbrev"]
            st = g.get("startTimeUTC", "")
            sched[d][a] = (h, False, st)
            sched[d][h] = (a, True, st)
    teams = sorted({t for v in sched.values() for t in v})
    with ThreadPoolExecutor(max_workers=workers) as ex:
        rosters = list(ex.map(lambda t: get_roster(http, t, None), teams))
    found, seen = [], set()
    for roster in rosters:
        for p in roster:
            if p["id"] in seen or not p.get("birth"):
                continue
            seen.add(p["id"])
            for i in range(1, days + 1):
                d = day + dt.timedelta(days=i)
                if is_birthday(p["birth"], d):
                    g = sched[d].get(p["team"])
                    found.append({"id": p["id"], "name": p["name"], "team": p["team"], "pos": p["pos"],
                                  "img": p.get("img", ""), "birth": p["birth"], "date": d.isoformat(), "age": age_on(p["birth"], d),
                                  "opp": g[0] if g else None, "home": g[1] if g else None, "utc": g[2] if g else None})
                    break

    def hist(e):
        if not e["opp"]:
            return
        land = landing(http, e["id"])
        tot = career_totals(land)
        h = birthday_history(http, e["id"], e["birth"], land, live_season, dt.date.fromisoformat(e["date"]))
        e["bd"] = {k: h[k] for k in ("gp", "g", "a", "p", "hg", "hp", "ht", "log", "near")}
        e["car"] = tot
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for f in [ex.submit(hist, e) for e in found]:
            try:
                f.result()
            except Exception:
                pass
    found.sort(key=lambda e: (e["date"], e["opp"] is None, e["team"], e["name"]))
    print(f"Okazje: nadchodzące urodziny {len(found)} (z meczem w dniu urodzin: {sum(1 for e in found if e['opp'])})")
    return found

