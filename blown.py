# -*- coding: utf-8 -*-
"""
Prowadzenie 3:0 – i co dalej? (zakładka Tabela)

Źródło: score/{data} (lista goli każdego meczu: tercja, czas, wynik po golu) – ta sama odpowiedź, którą
już pobiera rink.py, więc dla minionych dni zwykle jest w pamięci podręcznej.

Dla każdego meczu z ostatnich sezonów sprawdzamy, czy któraś drużyna prowadziła 3:0 (rywal bez gola).
Wynik: wygrana w regulaminowym czasie / dogrywka lub karne (wygrana albo porażka) / porażka w regulaminowym.
Plus: w której tercji padło 3:0, gospodarz czy gość, ranking drużyn (kto najczęściej nie dowozi
i kto najczęściej odrabia 0:3) oraz lista wszystkich meczów, w których prowadzący nie wygrał w 60 minut.
"""
from __future__ import annotations

import datetime as dt
from concurrent.futures import ThreadPoolExecutor

API = "https://api-web.nhle.com/v1"
SEASONS = 5              # bieżący + 5 poprzednich pełnych sezonów


def _clock(t):
    try:
        m, s = str(t).split(":")
        return int(m) * 60 + int(s)
    except Exception:
        return 0


def _per(g):
    p = g.get("period")
    if isinstance(p, int):
        return p
    return (g.get("periodDescriptor") or {}).get("number") or 0


def _ptype(g):
    return ((g.get("periodDescriptor") or {}).get("periodType") or "").upper()


def _abbr(x):
    return x.get("default") if isinstance(x, dict) else x


def game_summary(g):
    """{"id","d","t","h","a","hs","as","ot": "REG"/"OT"/"SO", "seq": [[tercja, sekunda, gosp, gość]]} albo None."""
    if g.get("gameState") not in ("OFF", "FINAL") or g.get("gameType") not in (2, 3):
        return None
    H, A = g.get("homeTeam") or {}, g.get("awayTeam") or {}
    if not isinstance(H.get("score"), int) or not isinstance(A.get("score"), int):
        return None
    goals = g.get("goals")
    if not isinstance(goals, list):
        return None
    seq, hs, as_ = [], 0, 0
    for x in sorted(goals, key=lambda x: (_per(x), _clock(x.get("timeInPeriod")))):
        if _ptype(x) == "SO" or _per(x) >= 5 and g.get("gameType") == 2:
            continue                                     # karne nie zmieniają wyniku „z gry”
        if isinstance(x.get("homeScore"), int) and isinstance(x.get("awayScore"), int):
            hs, as_ = x["homeScore"], x["awayScore"]
        else:
            t = _abbr(x.get("teamAbbrev"))
            if t == H.get("abbrev"):
                hs += 1
            elif t == A.get("abbrev"):
                as_ += 1
            else:
                continue
        seq.append([_per(x), _clock(x.get("timeInPeriod")), hs, as_])
    ot = ((g.get("gameOutcome") or {}).get("lastPeriodType") or "REG").upper()
    return {"id": g.get("id"), "d": g.get("gameDate") or "", "t": g.get("gameType"), "h": H.get("abbrev"),
            "a": A.get("abbrev"), "hs": H["score"], "as": A["score"], "ot": ot if ot in ("OT", "SO") else "REG",
            "seq": seq}


def _days(season, until):
    y = season // 10000
    d, end = dt.date(y, 9, 25), min(dt.date(y + 1, 6, 30), until)
    while d <= end:
        yield d
        d += dt.timedelta(days=1)


def collect(http, season, day, workers=8):
    today = dt.date.today()
    seasons = [season - k * 10001 for k in range(SEASONS, -1, -1)]
    days = [d for s in seasons for d in _days(s, day - dt.timedelta(days=1))]

    def one(d):
        ttl = None if d < today - dt.timedelta(days=2) else 6.0
        try:
            data = http.get(f"{API}/score/{d.isoformat()}", ttl_hours=ttl) or {}
        except Exception:
            return []
        return [x for x in (game_summary(g) for g in data.get("games", []) or []) if x]
    games = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for L in ex.map(one, days):
            games += L
    return games, seasons


def analyse(games):
    leads = []
    for g in games:
        for side in ("h", "a"):
            opp = "a" if side == "h" else "h"
            hit = None
            for per, sec, hs, as_ in g["seq"]:
                me, op = (hs, as_) if side == "h" else (as_, hs)
                if op > 0:
                    break
                if me >= 3:
                    hit = (per, sec)
                    break
            if not hit:
                continue
            me_f, op_f = (g["hs"], g["as"]) if side == "h" else (g["as"], g["hs"])
            won = me_f > op_f
            res = ("reg_w" if won else "reg_l") if g["ot"] == "REG" else ("ot_w" if won else "ot_l")
            # największa strata: od 3:0 do remisu/porażki – kiedy rywal wyrównał
            tie_at = None
            for per, sec, hs, as_ in g["seq"]:
                me, op = (hs, as_) if side == "h" else (as_, hs)
                if (per, sec) > hit and op >= me:
                    tie_at = [per, sec]
                    break
            leads.append({"id": g["id"], "d": g["d"], "t": g["t"], "lead": g[side], "opp": g[opp], "home": side == "h",
                          "per": hit[0], "sec": hit[1], "res": res, "fin": [me_f, op_f], "ot": g["ot"], "tie": tie_at})
    return leads


def _rates(L):
    n = len(L)
    if not n:
        return {"n": 0}
    c = {k: sum(1 for x in L if x["res"] == k) for k in ("reg_w", "ot_w", "ot_l", "reg_l")}
    return {"n": n, **c, "fail": n - c["reg_w"], "p_reg_w": round(c["reg_w"] / n, 4)}


def build(http, season, day, workers=8):
    games, seasons = collect(http, season, day, workers)
    if not games:
        return None
    leads = analyse(games)
    reg = [x for x in leads if x["t"] == 2]
    po = [x for x in leads if x["t"] == 3]
    by_per = {str(p): _rates([x for x in reg if x["per"] == p]) for p in (1, 2, 3)}
    teams = {}
    for x in reg:
        a = teams.setdefault(x["lead"], {"led": 0, "fail": 0, "trail": 0, "back": 0, "back_w": 0})
        a["led"] += 1
        a["fail"] += x["res"] != "reg_w"
        b = teams.setdefault(x["opp"], {"led": 0, "fail": 0, "trail": 0, "back": 0, "back_w": 0})
        b["trail"] += 1
        b["back"] += x["res"] != "reg_w"          # odrobił: co najmniej dogrywka
        b["back_w"] += x["res"] in ("ot_l", "reg_l")
    fails = sorted((x for x in leads if x["res"] != "reg_w"), key=lambda x: x["d"], reverse=True)
    n_games = sum(1 for g in games if g["t"] == 2)
    return {"seasons": [seasons[0], seasons[-1]], "games": n_games, "all": _rates(reg), "po": _rates(po),
            "home": _rates([x for x in reg if x["home"]]), "road": _rates([x for x in reg if not x["home"]]),
            "cur": _rates([x for x in reg if x["d"] >= f"{season // 10000}-09-01"]),
            "per": by_per, "teams": teams, "fails": fails}
