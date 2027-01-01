# -*- coding: utf-8 -*-
"""
Serie zwycięstw i porażek drużyn (panel na stronie głównej).

Źródło: club-schedule-season/{drużyna}/{sezon} (sezon zasadniczy). Każdy zakończony sezon streszczamy raz
do pliku w pamięci podręcznej (ciąg wyników + daty) – pełnych terminarzy nie trzymamy.

Zwycięstwo = każda wygrana (także po dogrywce / karnych). Porażka = każda przegrana (także po dogrywce /
karnych). Remis (do 2004/05) przerywa obie serie. Serie liczone w obrębie sezonu.
Rekord klubu = najdłuższa seria w sezonach, które API ma pod obecnym skrótem drużyny (klub przeniesiony
do innego miasta – liczone od przenosin; „od” podajemy przy rekordzie).
"""
from __future__ import annotations

import datetime as dt
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API = "https://api-web.nhle.com/v1"
TEAMS = ("ANA", "BOS", "BUF", "CAR", "CBJ", "CGY", "CHI", "COL", "DAL", "DET", "EDM", "FLA", "LAK", "MIN", "MTL",
         "NJD", "NSH", "NYI", "NYR", "OTT", "PHI", "PIT", "SEA", "SJS", "STL", "TBL", "TOR", "UTA", "VAN", "VGK",
         "WPG", "WSH")
FIRST = 19171918
# rekordy NHL (sezon zasadniczy, NHL Records): 17 wygranych z rzędu – Pittsburgh 1992/93;
# 17 porażek z rzędu – Washington 1974/75 i San Jose 1992/93
NHL_REC = {"win": [17, "PIT 1992/93"], "loss": [17, "WSH 1974/75, SJS 1992/93"]}


def _prev(s):
    return (s // 10000 - 1) * 10000 + (s % 10000 - 1)


def season_results(http, team, season, live):
    """(wyniki, daty): wyniki = ciąg W/L/O/T (O = porażka po dogrywce/karnych), daty = lista RRRR-MM-DD."""
    try:
        data = http.get(f"{API}/club-schedule-season/{team}/{season}", ttl_hours=3.0 if live else None,
                        store=live) or {}
    except Exception:
        return None
    res, dates = [], []
    for g in sorted(data.get("games", []) or [], key=lambda g: g.get("gameDate", "")):
        if g.get("gameType") != 2 or g.get("gameState") not in ("OFF", "FINAL"):
            continue
        H, A = g.get("homeTeam") or {}, g.get("awayTeam") or {}
        me_home = H.get("abbrev") == team
        ms, os_ = (H if me_home else A).get("score"), (A if me_home else H).get("score")
        if not isinstance(ms, int) or not isinstance(os_, int):
            continue
        last = ((g.get("gameOutcome") or {}).get("lastPeriodType") or "REG").upper()
        res.append("W" if ms > os_ else ("T" if ms == os_ else ("O" if last in ("OT", "SO") else "L")))
        dates.append(g.get("gameDate", "")[:10])
    return "".join(res), dates


def _best(res, dates, kind):
    want = "W" if kind == "win" else "LO"
    best, cur, start = [0, "", ""], 0, 0
    for i, r in enumerate(res):
        if r in want:
            if cur == 0:
                start = i
            cur += 1
            if cur > best[0]:
                best = [cur, dates[start], dates[i]]
        else:
            cur = 0
    return best


def _current(res, dates):
    if not res:
        return None
    last = res[-1]
    kind = "W" if last == "W" else ("L" if last in "LO" else "T")
    n = 0
    for r in reversed(res):
        if (kind == "W" and r == "W") or (kind == "L" and r in "LO") or (kind == "T" and r == "T"):
            n += 1
        else:
            break
    return {"t": kind, "n": n, "since": dates[-n] if n else "", "last5": res[-5:]}


def update_store(http, path: Path, season, workers=8):
    store = {}
    if path and path.exists():
        try:
            store = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            store = {}
    changed = False

    def team_hist(t):
        T = store.get(t) or {"seasons": {}, "done": False}
        cur = season_results(http, t, season, True)
        if cur:
            T["seasons"][str(season)] = list(cur)
        if not T.get("done"):
            s, empty = _prev(season), 0
            while s >= FIRST and empty < 2:
                if str(s) in T["seasons"] or str(s) in T.get("empty", []):
                    empty = 0 if str(s) in T["seasons"] else empty + 1
                    s = _prev(s)
                    continue
                r = season_results(http, t, s, False)
                if r is None:                      # błąd sieci – dokończymy przy kolejnym przebiegu
                    return t, T
                if r[0]:
                    T["seasons"][str(s)] = list(r)
                    empty = 0
                else:
                    T.setdefault("empty", []).append(str(s))
                    empty += 1
                s = _prev(s)
            T["done"] = True
        return t, T
    todo = list(TEAMS)
    n_new = sum(1 for t in todo if not (store.get(t) or {}).get("done"))
    if n_new:
        print(f"Serie drużyn: pobieram historię {n_new} drużyn (jednorazowo)…")
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for t, T in ex.map(team_hist, todo):
            store[t] = T
            changed = True
    if path and changed:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(store, separators=(",", ":")), encoding="utf-8")
    return store


def build(http, season, path: Path, workers=8):
    store = update_store(http, path, season, workers)
    out = {"nhl": NHL_REC, "teams": {}}
    for t, T in store.items():
        S = T.get("seasons") or {}
        if not S:
            continue
        cur = S.get(str(season))
        e = {"cur": _current(*cur) if cur else None, "seasons": []}
        s = season
        for _ in range(4):                                  # bieżący + 3 poprzednie
            r = S.get(str(s))
            if r:
                e["seasons"].append({"s": s, "gp": len(r[0]), "win": _best(r[0], r[1], "win"), "loss": _best(r[0], r[1], "loss")})
            s = _prev(s)
        rec = {"win": [0, "", "", 0], "loss": [0, "", "", 0]}
        for sk, r in S.items():
            for k in ("win", "loss"):
                b = _best(r[0], r[1], k)
                if b[0] > rec[k][0]:
                    rec[k] = b + [int(sk)]
        e["rec"] = rec
        e["since"] = int(min(S))
        out["teams"][t] = e
    return out if out["teams"] else None
