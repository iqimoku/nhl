# -*- coding: utf-8 -*-
"""
Szanse na playoff – symulacja Monte Carlo reszty sezonu zasadniczego, liczona przy każdym raporcie.

Jak liczymy:
1. Siła drużyny = „oczekiwany % wygranych” z bilansu bramek (wzór pitagorejski, wykładnik 2,05),
   pół na pół z procentem punktów, ściągnięty do 50% (tym mocniej, im mniej meczów rozegrano).
   W każdej symulacji siła dostaje losowy szum – nie znamy prawdziwej siły drużyny dokładnie.
2. Każdy pozostały mecz: szansa gospodarza z metody log5 + przewaga własnego lodowiska.
   23% meczów rozstrzyga się po dogrywce/karnych (przegrany dostaje 1 pkt, rozstrzygnięcie bliższe 50/50).
3. Po sezonie: 3 najlepsze drużyny w każdej dywizji + 2 dzikie karty w konferencji
   (remis punktowy: więcej zwycięstw w regulaminowym czasie, potem losowo).
Wynik: % symulacji, w których drużyna awansuje, wygrywa dywizję; średnia prognoza punktów i przedział 10–90%.
"""
from __future__ import annotations

import datetime as dt

import numpy as np

import fatigue

N_SIMS = 10000
HOME_EDGE = 0.035           # przewaga własnego lodowiska (≈ 54% wygranych gospodarzy)
P_EXTRA = 0.23              # odsetek meczów z dogrywką / karnymi
EXTRA_SHRINK = 0.5          # w dogrywce/karnych różnica sił liczy się o połowę mniej
PRIOR_GP = 30               # ściąganie siły do średniej: tyle „wirtualnych” meczów z 50%
RATING_SD = 0.035           # niepewność siły drużyny w symulacji
PYTH_EXP = 2.05


def _strength(t):
    gp = max(1, t["gp"])
    gf, ga = max(1, t.get("gf", 0)), max(1, t.get("ga", 0))
    pyth = gf ** PYTH_EXP / (gf ** PYTH_EXP + ga ** PYTH_EXP)
    win = 0.5 * pyth + 0.5 * t["pp"]
    return (win * gp + 0.5 * PRIOR_GP) / (gp + PRIOR_GP)


def remaining_games(http, teams, day: dt.date, season: int):
    """Pozostałe mecze sezonu zasadniczego (od `day`, łącznie z dzisiejszymi): [(gospodarz, gość)]."""
    seen, out = set(), []
    for t in teams:
        try:
            sched = fatigue.team_schedule(http, t, season, True)
        except Exception:
            continue
        for g in sched:
            if g.get("type") != 2 or g["date"] < day.isoformat() or g.get("state") in ("OFF", "FINAL"):
                continue
            k = (g["date"], g["home"], g["away"])
            if k in seen:
                continue
            seen.add(k)
            out.append((g["home"], g["away"]))
    return out


def simulate(table, games, n=N_SIMS, seed=None):
    """table: lista drużyn (t, conf, div, gp, pts, pp, rw, gf, ga). Zwraca {drużyna: {...}}."""
    rng = np.random.default_rng(seed)
    T = [t["t"] for t in table]
    idx = {t: i for i, t in enumerate(T)}
    k = len(T)
    games = [(idx[h], idx[a]) for h, a in games if h in idx and a in idx]
    base = np.array([_strength(t) for t in table])
    pts0 = np.array([t["pts"] for t in table], dtype=float)
    rw0 = np.array([t.get("rw", 0) for t in table], dtype=float)
    pts = np.repeat(pts0[None, :], n, axis=0)
    rw = np.repeat(rw0[None, :], n, axis=0)
    s = np.clip(base[None, :] + rng.normal(0, RATING_SD, (n, k)), 0.2, 0.8)
    if games:
        H = np.array([g[0] for g in games])
        A = np.array([g[1] for g in games])
        sh, sa = s[:, H], s[:, A]
        p = sh * (1 - sa) / (sh * (1 - sa) + sa * (1 - sh))           # log5
        p = np.clip(p + HOME_EDGE, 0.05, 0.95)
        extra = rng.random(p.shape) < P_EXTRA
        p_eff = np.where(extra, 0.5 + (p - 0.5) * EXTRA_SHRINK, p)
        home_win = rng.random(p.shape) < p_eff
        hp = np.where(home_win, 2, np.where(extra, 1, 0))          # punkty gospodarza w każdym meczu
        ap = np.where(~home_win, 2, np.where(extra, 1, 0))
        hr = (home_win & ~extra).astype(float)                        # zwycięstwo w regulaminowym czasie
        ar = (~home_win & ~extra).astype(float)
        for j in range(len(games)):                                   # drużyna może grać wiele razy – sumujemy po meczu
            pts[:, H[j]] += hp[:, j]
            pts[:, A[j]] += ap[:, j]
            rw[:, H[j]] += hr[:, j]
            rw[:, A[j]] += ar[:, j]
    score = pts + rw * 1e-3 + rng.random((n, k)) * 1e-6
    made = np.zeros((n, k), dtype=bool)
    div_win = np.zeros((n, k), dtype=bool)
    confs = sorted({t["conf"] for t in table})
    for c in confs:
        cidx = np.array([i for i, t in enumerate(table) if t["conf"] == c])
        top3 = np.zeros((n, k), dtype=bool)
        for d in sorted({table[i]["div"] for i in cidx}):
            didx = np.array([i for i in cidx if table[i]["div"] == d])
            order = np.argsort(-score[:, didx], axis=1)
            for r in range(min(3, len(didx))):
                top3[np.arange(n), didx[order[:, r]]] = True
            div_win[np.arange(n), didx[order[:, 0]]] = True
        rest = np.where(top3[:, cidx], -np.inf, score[:, cidx])
        order = np.argsort(-rest, axis=1)
        wc = np.zeros((n, k), dtype=bool)
        for r in range(2):
            wc[np.arange(n), cidx[order[:, r]]] = True
        made |= top3 | wc
    out = {}
    for i, t in enumerate(T):
        out[t] = {"p": round(float(made[:, i].mean()), 4), "div": round(float(div_win[:, i].mean()), 4),
                  "pts": round(float(pts[:, i].mean()), 1),
                  "lo": int(np.percentile(pts[:, i], 10)), "hi": int(np.percentile(pts[:, i], 90)),
                  "str": round(float(base[i]), 3)}
    return out


def run(http, day: dt.date, season: int, history_path=None):
    """Szanse na dziś + zmiana względem poprzedniego zapisu (historia w pliku JSON, 30 dni)."""
    import json
    import motivation
    rows = motivation.standings(http, day, True)
    if not rows:
        return None
    raw = (http.get(f"{motivation.API}/standings/{day.isoformat()}", ttl_hours=3.0) or {}).get("standings", [])
    gfga = {motivation._nm(r.get("teamAbbrev")): (int(r.get("goalFor") or 0), int(r.get("goalAgainst") or 0)) for r in raw}
    for r in rows:
        r["gf"], r["ga"] = gfga.get(r["t"], (0, 0))
    games = remaining_games(http, [r["t"] for r in rows], day, season)
    res = simulate(rows, games, seed=int(day.strftime("%Y%m%d")))
    hist = {}
    if history_path:
        try:
            hist = json.loads(history_path.read_text(encoding="utf-8"))
        except Exception:
            hist = {}
        prev_days = sorted(d for d in hist if d < day.isoformat())
        prev = hist.get(prev_days[-1]) if prev_days else None
        week = next((hist[d] for d in reversed(prev_days) if d <= (day - dt.timedelta(days=7)).isoformat()), None)
        for t, v in res.items():
            if prev and t in prev:
                v["d1"] = round(v["p"] - prev[t], 4)
            if week and t in week:
                v["d7"] = round(v["p"] - week[t], 4)
        hist[day.isoformat()] = {t: v["p"] for t, v in res.items()}
        keep = sorted(hist)[-30:]
        history_path.write_text(json.dumps({d: hist[d] for d in keep}, separators=(",", ":")), encoding="utf-8")
        res_hist = {t: [hist[d].get(t) for d in keep] for t in res}
        for t in res:
            res[t]["trend"] = [round(x, 3) if x is not None else None for x in res_hist[t]]
    print(f"Szanse na playoff: {len(res)} drużyn, {len(games)} meczów do końca, {N_SIMS} symulacji")
    return {"teams": res, "games_left": len(games), "sims": N_SIMS}
