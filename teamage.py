# -*- coding: utf-8 -*-
"""
Wiek i doświadczenie drużyn (zakładka Tabela).

Teraz: obecne składy (roster/{drużyna}/current – daty urodzenia) ważone minutami gry w tym sezonie
(skater/summary: TOI na mecz × mecze), doświadczenie playoff = mecze playoff w karierze od 2005/06
(skater/summary, gameTypeId=3, zsumowane po sezonach).

Historia (10 zakończonych sezonów): czy młode drużyny finiszują lepiej? Dla każdej drużyny-sezonu:
wiek ważony minutami (roster sezonu + TOI sezonu) i różnica % punktów: 2. połowa sezonu − 1. połowa.
Dodatkowo drużyny „na kresce” w połowie sezonu: czy młodsze częściej awansowały do playoff.
"""
from __future__ import annotations

import datetime as dt
import math
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

API = "https://api-web.nhle.com/v1"
STATS = "https://api.nhle.com/stats/rest/en"
ALL_TEAMS = ("ANA", "ARI", "BOS", "BUF", "CAR", "CBJ", "CGY", "CHI", "COL", "DAL", "DET", "EDM", "FLA", "LAK", "MIN",
             "MTL", "NJD", "NSH", "NYI", "NYR", "OTT", "PHI", "PIT", "SEA", "SJS", "STL", "TBL", "TOR", "UTA", "VAN",
             "VGK", "WPG", "WSH")
HIST_SEASONS = 10
BUBBLE = (0.47, 0.57)      # „na kresce” w połowie sezonu: % punktów w tym przedziale


def _q(s):
    return quote(s, safe="")


def _pages(http, base, ttl, cap=3000):
    out, start = [], 0
    while start < cap:
        data = http.get(f"{base}&start={start}&limit=100", ttl_hours=ttl) or {}
        rows = data.get("data", []) or []
        out += rows
        start += 100
        if len(rows) < 100 or start >= int(data.get("total") or 0):
            break
    return out


def _age(birth, ref):
    try:
        b = dt.date.fromisoformat(str(birth)[:10])
    except ValueError:
        return None
    return (ref - b).days / 365.25


def _roster(http, team, season, ttl):
    """[(id, data urodzenia, pozycja)] – None, gdy drużyna nie istniała."""
    data = http.get(f"{API}/roster/{team}/{season}", ttl_hours=ttl)
    if not data:
        return None
    out = []
    for grp in ("forwards", "defensemen", "goalies"):
        for p in data.get(grp, []) or []:
            if p.get("id") and p.get("birthDate"):
                out.append((int(p["id"]), p["birthDate"], "G" if grp == "goalies" else p.get("positionCode", "")))
    return out


def _toi(http, season, ttl):
    """{id: łączny TOI w sezonie (min)} – zawodnicy z pola."""
    exp = f"seasonId={season} and gameTypeId=2"
    rows = _pages(http, f"{STATS}/skater/summary?isAggregate=false&isGame=false&cayenneExp={_q(exp)}", ttl)
    out = {}
    for r in rows:
        pid, gp, tpg = r.get("playerId"), r.get("gamesPlayed") or 0, r.get("timeOnIcePerGame") or 0
        if pid and gp and tpg:
            out[int(pid)] = out.get(int(pid), 0.0) + float(tpg) * float(gp) / 60.0
    return out


def _goalie_toi(http, season, ttl):
    exp = f"seasonId={season} and gameTypeId=2"
    rows = _pages(http, f"{STATS}/goalie/summary?isAggregate=false&isGame=false&cayenneExp={_q(exp)}", ttl)
    return {int(r["playerId"]): float(r.get("timeOnIce") or 0) / 60.0 for r in rows if r.get("playerId")}


def _po_games(http):
    """{id: mecze playoff w karierze od 2005/06} (zawodnicy z pola)."""
    exp = "gameTypeId=3 and seasonId>=20052006"
    rows = _pages(http, f"{STATS}/skater/summary?isAggregate=true&isGame=false&cayenneExp={_q(exp)}", 24.0, cap=6000)
    return {int(r["playerId"]): int(r.get("gamesPlayed") or 0) for r in rows if r.get("playerId")}


def _wavg(pairs):
    w = sum(x[1] for x in pairs)
    return sum(x[0] * x[1] for x in pairs) / w if w else None


def current(http, season, day, workers=8):
    """Profil wieku i doświadczenia każdej drużyny (obecne składy)."""
    toi = _toi(http, season, 6.0)
    gtoi = _goalie_toi(http, season, 6.0)
    try:
        po = _po_games(http)
    except Exception as e:
        print(f"  ! wiek drużyn: brak danych o playoff ({e})")
        po = {}
    teams = [t for t in ALL_TEAMS if t != "ARI"]
    with ThreadPoolExecutor(max_workers=workers) as ex:
        rosters = dict(zip(teams, ex.map(lambda t: _roster(http, t, "current", 6.0), teams)))
    out = {}
    for t, R in rosters.items():
        if not R:
            continue
        sk = [(pid, _age(b, day), toi.get(pid, 0.0)) for pid, b, pos in R if pos != "G"]
        sk = [x for x in sk if x[1] is not None and x[2] > 0]
        if len(sk) < 8:
            continue
        tot = sum(x[2] for x in sk)
        top6 = sorted(sk, key=lambda x: -x[2])[:6]
        gk = [(pid, _age(b, day), gtoi.get(pid, 0.0)) for pid, b, pos in R if pos == "G"]
        gk = [x for x in gk if x[1] is not None and x[2] > 0]
        g1 = max(gk, key=lambda x: x[2]) if gk else None
        e = {"age": round(_wavg([(a, w) for _, a, w in sk]), 2),
             "top6": round(sum(a for _, a, _ in top6) / len(top6), 2),
             "u25": round(sum(w for _, a, w in sk if a < 25) / tot, 3),
             "o30": round(sum(w for _, a, w in sk if a >= 30) / tot, 3),
             "g_age": round(g1[1], 1) if g1 else None}
        if po:
            e["po"] = round(_wavg([(po.get(pid, 0), w) for pid, _, w in sk]), 1)
            e["po0"] = round(sum(w for pid, _, w in sk if not po.get(pid)) / tot, 3)
        out[t] = e
    for k in ("age", "po"):
        L = sorted((v[k], t) for t, v in out.items() if v.get(k) is not None)
        for i, (_, t) in enumerate(L):
            out[t][k + "_rank"] = i + 1          # 1 = najmłodsza / najmniej doświadczona
    return out


def _season_ref(season):
    return dt.date(season % 10000, 1, 1)        # środek sezonu (1 stycznia)


def _halves(http, team, season):
    """% punktów w 1. i 2. połowie sezonu zasadniczego + czy grała w playoff."""
    data = http.get(f"{API}/club-schedule-season/{team}/{season}", ttl_hours=None) or {}
    G = [g for g in data.get("games", []) or [] if g.get("gameType") == 2 and g.get("gameState") in ("OFF", "FINAL")]
    po = any(g.get("gameType") == 3 for g in data.get("games", []) or [])     # uzupełniane z drabinki playoff
    if len(G) < 40:
        return None
    G.sort(key=lambda g: g.get("gameDate", ""))
    pts = []
    for g in G:
        me_home = (g.get("homeTeam") or {}).get("abbrev") == team
        ms = (g.get("homeTeam" if me_home else "awayTeam") or {}).get("score")
        os_ = (g.get("awayTeam" if me_home else "homeTeam") or {}).get("score")
        if not isinstance(ms, int) or not isinstance(os_, int):
            continue
        ot = ((g.get("gameOutcome") or {}).get("lastPeriodType") or "REG") != "REG"
        pts.append(2 if ms > os_ else (1 if ot else 0))
    h = len(pts) // 2
    if h < 20:
        return None
    return sum(pts[:h]) / (2 * h), sum(pts[h:]) / (2 * (len(pts) - h)), po


def history(http, season, workers=8):
    """Analiza 10 zakończonych sezonów: wiek drużyny a finisz sezonu i awans „z kreski”."""
    seasons = []
    s = season
    for _ in range(HIST_SEASONS):
        s = (s // 10000 - 1) * 10000 + (s % 10000 - 1)
        seasons.append(s)
    rec = []
    for s in seasons:
        toi = _toi(http, s, None)
        if not toi:
            continue
        ref = _season_ref(s)
        with ThreadPoolExecutor(max_workers=workers) as ex:
            R = dict(zip(ALL_TEAMS, ex.map(lambda t: _roster(http, t, s, None), ALL_TEAMS)))
            H = dict(zip(ALL_TEAMS, ex.map(lambda t: _halves(http, t, s) if R.get(t) else None, ALL_TEAMS)))
        # zawodnik w kilku drużynach w sezonie (wymiany) – jego minuty dzielimy równo
        cnt = {}
        for t, L in R.items():
            for pid, b, pos in L or []:
                if pos != "G":
                    cnt[pid] = cnt.get(pid, 0) + 1
        try:
            import history as _h
            br = _h.year_results(http, s % 10000, 9999)
        except Exception:
            br = {}
        for t, L in R.items():
            if not L or not H.get(t):
                continue
            if br:
                H[t] = (H[t][0], H[t][1], H[t][2] or t in br or _h.OLD_ABBR.get(t, t) in br)
            sk = [(_age(b, ref), toi.get(pid, 0.0) / cnt.get(pid, 1)) for pid, b, pos in L if pos != "G"]
            sk = [x for x in sk if x[0] is not None and x[1] > 0]
            if len(sk) < 10:
                continue
            h1, h2, po = H[t]
            rec.append({"s": s, "t": t, "age": _wavg(sk), "h1": h1, "h2": h2, "po": po})
    if len(rec) < 60:
        return None
    # wiek względem średniej sezonu (liga z roku na rok młodnieje)
    by = {}
    for r in rec:
        by.setdefault(r["s"], []).append(r["age"])
    for r in rec:
        r["rel"] = r["age"] - sum(by[r["s"]]) / len(by[r["s"]])
    n = len(rec)
    xs = [r["rel"] for r in rec]
    ys = [r["h2"] - r["h1"] for r in rec]
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    corr = sxy / math.sqrt(sxx * syy) if sxx and syy else 0.0
    slope = sxy / sxx if sxx else 0.0            # zmiana % punktów na rok wieku
    srt = sorted(rec, key=lambda r: r["rel"])
    q = n // 4

    def grp(L):
        d = [r["h2"] - r["h1"] for r in L]
        m = sum(d) / len(d)
        sd = math.sqrt(sum((x - m) ** 2 for x in d) / max(1, len(d) - 1))
        return {"n": len(L), "d": round(m, 4), "se": round(1.96 * sd / math.sqrt(len(L)), 4),
                "age": round(sum(r["age"] for r in L) / len(L), 2)}
    bub = [r for r in rec if BUBBLE[0] <= r["h1"] <= BUBBLE[1]]
    bub.sort(key=lambda r: r["rel"])
    bh = len(bub) // 2

    def po_rate(L):
        return {"n": len(L), "po": round(sum(1 for r in L if r["po"]) / len(L), 3) if L else None,
                "d": round(sum(r["h2"] - r["h1"] for r in L) / len(L), 4) if L else None}
    return {"n": n, "seasons": [seasons[-1], seasons[0]], "corr": round(corr, 3),
            "corr_ci": round(1.96 / math.sqrt(max(1, n - 3)), 3), "slope": round(slope, 4),
            "young": grp(srt[:q]), "old": grp(srt[-q:]), "mid": grp(srt[q:-q]),
            "bubble": {"young": po_rate(bub[:bh]), "old": po_rate(bub[bh:]), "range": list(BUBBLE)}}


def build(http, season, day, workers=8):
    out = {"teams": current(http, season, day, workers)}
    try:
        out["hist"] = history(http, season, workers)
    except Exception as e:
        print(f"  ! wiek drużyn – historia pominięta: {e}")
        out["hist"] = None
    return out if out["teams"] else None
