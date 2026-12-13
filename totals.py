# -*- coding: utf-8 -*-
"""
Totale: gole w meczu, gole w 1. tercji, gole drużyny, strzały celne drużyny, obrony bramkarza drużyny.

Prognoza = suma SUROWYCH prognoz zawodników z modelu (18 zawodników drużyny z najdłuższym przewidywanym czasem gry),
już z bramkarzem rywala, obroną rywala, poprawką hali na strzały itd. Potem kalibracja z backtestu:
  średnia = a·(s·x)^b, rozkład ujemny dwumianowy z parametrem r (dla goli r bywa duży = prawie Poisson).
s = skala (średni wynik / średnia prognoza), a, b, r – dopasowane na 4 sezonach (calibration.json → "totals").
Obrony bramkarza drużyny = strzały rywala − gole rywala (bramkarz, który zaczyna; zmiany bramkarza rzadkie).
"""
from __future__ import annotations

import math

import numpy as np

import calib

API = "https://api-web.nhle.com/v1"
LINEUP = 18
FAMILIES = ("gt", "p1", "tg", "ts", "sv")
TITLES = {"gt": "Gole w meczu", "p1": "Gole w 1. tercji", "tg": "Gole drużyny", "ts": "Strzały celne drużyny",
          "sv": "Obrony bramkarza"}
TEST_LINES = {"gt": [5.5, 6.5], "p1": [1.5], "tg": [2.5, 3.5], "ts": [27.5, 30.5], "sv": [24.5, 27.5]}


def lineup(rows, team):
    act = [r for r in rows if r["team"] == team and not r.get("inactive")]
    return sorted(act, key=lambda r: -(r.get("toi") or 0))[:LINEUP]


def features(rows, home, away):
    """Surowe prognozy (sumy) dla meczu."""
    H, A = lineup(rows, home), lineup(rows, away)
    if len(H) < 10 or len(A) < 10:
        return None
    s = lambda L, k: float(sum(r["m"][k]["lam_raw"] for r in L))
    xg_h, xg_a, xs_h, xs_a = s(H, "g"), s(A, "g"), s(H, "s"), s(A, "s")
    return {"gt": xg_h + xg_a, "p1": xg_h + xg_a, "tg_h": xg_h, "tg_a": xg_a, "ts_h": xs_h, "ts_a": xs_a,
            "sv_h": max(1.0, xs_a - xg_a), "sv_a": max(1.0, xs_h - xg_h)}


def _period(g):
    p = g.get("period")
    if isinstance(p, int):
        return p
    pd = g.get("periodDescriptor") or {}
    return pd.get("number")


def actuals(http, day, ttl=None):
    """{gameId: {"h": [gole, sog], "a": [gole, sog], "p1": gole w 1. tercji lub None, "final": bool}}."""
    data = http.get(f"{API}/score/{day.isoformat()}", ttl_hours=ttl) or {}
    out = {}
    for g in data.get("games", []) or []:
        h, a = g.get("homeTeam") or {}, g.get("awayTeam") or {}
        if not isinstance(h.get("score"), int) or not isinstance(a.get("score"), int):
            continue
        goals = g.get("goals")
        p1 = sum(1 for x in goals if _period(x) == 1) if isinstance(goals, list) else None
        out[str(g.get("id"))] = {"h": [h["score"], h.get("sog")], "a": [a["score"], a.get("sog")], "p1": p1,
                                 "final": g.get("gameState") in ("OFF", "FINAL"), "home": h.get("abbrev"), "away": a.get("abbrev")}
    return out


def observed(feat, act):
    """Pary (rodzina, x, y) z jednego meczu."""
    out = []
    (gh, sh), (ga, sa) = act["h"], act["a"]
    out.append(("gt", feat["gt"], gh + ga))
    if act.get("p1") is not None:
        out.append(("p1", feat["p1"], act["p1"]))
    out += [("tg", feat["tg_h"], gh), ("tg", feat["tg_a"], ga)]
    if isinstance(sh, int) and isinstance(sa, int):
        out += [("ts", feat["ts_h"], sh), ("ts", feat["ts_a"], sa),
                ("sv", feat["sv_h"], sa - ga), ("sv", feat["sv_a"], sh - gh)]
    return out


# ---------------------------------------------------------------- kalibracja
def _nb_ll(mu, y, r, tab):
    return float(np.sum(tab[y] + r * np.log(r / (r + mu)) + y * np.log(mu / (r + mu))))


def fit_family(x, y):
    """średnia = a · m · (x / x̄)^b ; m = średni wynik, x̄ = średnia prognoza surowa; rozkład NB(r)."""
    x, y = np.asarray(x, float), np.asarray(y, float).astype(int)
    xm, m = float(x.mean()), float(y.mean())
    lx = np.log(np.clip(x / xm, 1e-3, None))
    best, ll_best = (1.0, 1.0, 100.0), -np.inf
    rs = [3, 5, 8, 12, 18, 25, 35, 50, 80, 150, 400, 2000]
    tabs = {}

    def ll(a, b, r):
        if r not in tabs:
            tabs[r] = np.concatenate([[0.0], np.cumsum(np.log(r + np.arange(int(y.max()) + 1)))])
        return _nb_ll(a * m * np.exp(b * lx), y, r, tabs[r])

    for a in np.linspace(0.85, 1.15, 13):
        for b in np.linspace(0.0, 1.6, 17):
            for r in rs:
                v = ll(a, b, r)
                if v > ll_best:
                    ll_best, best = v, (float(a), float(b), float(r))
    a0, b0, r0 = best
    for a in np.linspace(a0 - 0.03, a0 + 0.03, 7):
        for b in np.linspace(max(0.0, b0 - 0.1), b0 + 0.1, 11):
            for r in np.geomspace(max(1.0, r0 / 1.5), r0 * 1.5, 7):
                v = ll(a, b, float(r))
                if v > ll_best:
                    ll_best, best = v, (float(a), float(b), float(r))
    return {"xm": round(xm, 4), "m": round(m, 4), "a": round(best[0], 4), "b": round(best[1], 4),
            "r": round(best[2], 2), "n": int(len(x))}


def mean_of(c, x):
    if not c:
        return x
    if "xm" in c:
        return c["a"] * c["m"] * (max(1e-3, x) / c["xm"]) ** c["b"]
    return c["a"] * (c["s"] * x) ** c["b"]


def p_over(mu, r, line):
    """P(X > line) dla linii połówkowej."""
    k = int(math.floor(line)) + 1
    return calib.nb_ge(mu, r, k) if r and r < 1500 else _pois_ge(mu, k)


def _pois_ge(lam, k):
    if k <= 0:
        return 1.0
    p = math.exp(-lam)
    c = p
    for i in range(1, k):
        p *= lam / i
        c += p
    return max(0.0, 1.0 - c)


def fit_all(T):
    """T: lista (data, rodzina, x, y)."""
    cal = {}
    for fam in FAMILIES:
        xs = [t[2] for t in T if t[1] == fam]
        ys = [t[3] for t in T if t[1] == fam]
        if len(xs) >= 200:
            cal[fam] = fit_family(xs, ys)
    return cal


def report(T, cut):
    """Test na najnowszych 25% okresu: kalibracja uczona na starszych danych vs stała średnia ligi."""
    print("\n=== TOTALE – TEST NA DANYCH, KTÓRYCH KALIBRACJA NIE WIDZIAŁA ===")
    if not cut:
        print("  (za krótki okres do testu)")
        return
    tr = [t for t in T if t[0] < cut]
    te = [t for t in T if t[0] >= cut]
    cal = fit_all(tr)
    print(f"  {'Rynek':<24}{'Linia':>7}{'N':>7}{'Śr. prog.':>11}{'Faktycz.':>10}{'Brier':>9}{'Brier śr.':>11}{'Poprawa':>9}")
    for fam in FAMILIES:
        c = cal.get(fam)
        rows = [t for t in te if t[1] == fam]
        trrows = [t for t in tr if t[1] == fam]
        if not c or len(rows) < 50:
            continue
        for line in TEST_LINES[fam]:
            y = np.array([1.0 if t[3] > line else 0.0 for t in rows])
            p = np.array([p_over(mean_of(c, t[2]), c["r"], line) for t in rows])
            base = float(np.mean([1.0 if t[3] > line else 0.0 for t in trrows]))
            b_m = float(np.mean((p - y) ** 2))
            b_0 = float(np.mean((base - y) ** 2))
            skill = (1 - b_m / b_0) * 100 if b_0 > 0 else 0.0
            print(f"  {TITLES[fam] + ' (ponad)':<24}{line:>7}{len(rows):>7}{p.mean() * 100:>10.1f}%{y.mean() * 100:>9.1f}%"
                  f"{b_m:>9.4f}{b_0:>11.4f}{skill:>8.1f}%")
    print("  Poprawa = o ile prognoza jest lepsza od stałej średniej ligi (Brier skill). Rynek totali jest ostry –")
    print("  nawet 1–3% poprawy to dużo; wynik ≤ 0% = na tym rynku model nie wnosi wartości i nie warto go grać.")
    # kalibracja w koszykach dla najpopularniejszej linii
    c = cal.get("gt")
    rows = [t for t in te if t[1] == "gt"]
    if c and rows:
        print("\n  Gole w meczu ponad 5,5 – kalibracja w koszykach (prognoza vs faktycznie):")
        pr = np.array([p_over(mean_of(c, t[2]), c["r"], 5.5) for t in rows])
        y = np.array([1.0 if t[3] > 5.5 else 0.0 for t in rows])
        for lo, hi in ((0, .45), (.45, .5), (.5, .55), (.55, .6), (.6, 1.01)):
            m = (pr >= lo) & (pr < hi)
            if m.sum() >= 30:
                print(f"    {lo * 100:>3.0f}–{min(hi, 1) * 100:>3.0f}%: n={int(m.sum()):>5}  prognoza {pr[m].mean() * 100:5.1f}%  faktycznie {y[m].mean() * 100:5.1f}%")


# ---------------------------------------------------------------- raport dnia
def _nearest_half(mu):
    return math.floor(mu) + 0.5


# średnie ligi (orientacyjne) – tylko gdy nie ma jeszcze kalibracji z backtestu
FALLBACK_MEAN = {"gt": 6.1, "p1": 1.9, "tg": 3.05, "ts": 28.5, "sv": 25.5}
FALLBACK_R = {"gt": 2000.0, "p1": 2000.0, "tg": 2000.0, "ts": 40.0, "sv": 40.0}


def fallback_cal(rows, games):
    """Wstępna kalibracja: skala tak, by średnia dnia = średnia ligi (bez backtestu – tylko względny ranking)."""
    acc = {}
    for g in games:
        f = features(rows, g["homeTeam"]["abbrev"], g["awayTeam"]["abbrev"])
        if not f:
            continue
        for k, x in f.items():
            acc.setdefault(k.split("_")[0], []).append(x)
    return {fam: {"xm": sum(v) / len(v), "m": FALLBACK_MEAN[fam], "a": 1.0, "b": 1.0, "r": FALLBACK_R[fam], "n": 0, "fallback": True}
            for fam, v in acc.items() if v}


def build(rows, games, cal_totals):
    """Do strony: {gameId: {...}} z parametrami rozkładów i szansami dla domyślnych linii."""
    out = {}
    if not cal_totals:
        cal_totals = fallback_cal(rows, games)
    for g in games:
        home, away = g["homeTeam"]["abbrev"], g["awayTeam"]["abbrev"]
        f = features(rows, home, away)
        if not f:
            continue
        # bramkarze (kto broni) – z wierszy rywala: og = bramkarz przeciwnika zawodnika
        gk = {}
        for side, team, opp in (("h", home, away), ("a", away, home)):
            rr = next((r for r in rows if r["team"] == opp and r.get("og")), None)
            gk[side] = (rr or {}).get("og") or None
        mk = {}
        for key, x in f.items():
            fam = key.split("_")[0]
            c = (cal_totals or {}).get(fam)
            mu = mean_of(c, x) if c else None
            if mu is None:
                continue
            r = c["r"]
            if fam == "gt":
                lines = [5.5, 6.5]
            elif fam == "p1":
                lines = [1.5]
            elif fam == "tg":
                lines = [2.5, 3.5]
            else:
                l0 = _nearest_half(mu)
                lines = [l0 - 2, l0, l0 + 2]
            mk[key] = {"mu": round(mu, 2), "r": r, "lines": [[l, round(p_over(mu, r, l), 4)] for l in lines]}
        if mk:
            out[str(g["id"])] = {"home": home, "away": away, "m": mk,
                                 "gk": {s: ({"name": v.get("name"), "how": v.get("how")} if v else None) for s, v in gk.items()}}
    return out
