# -*- coding: utf-8 -*-
"""
Kary: minuty kar w meczu, liczba kar i przewag drużyny, bójki.

Źródło: zapis przebiegu każdego meczu (gamecenter/{id}/play-by-play → zdarzenia „penalty”).
Z każdego zakończonego meczu bieżącego i poprzedniego sezonu robimy krótkie streszczenie i trzymamy je
w pliku (docs/pen_games.json) – pełnych zapisów nie przechowujemy, a raz streszczony mecz nie jest pobierany ponownie.

Model drużyny T przeciw O (średnia z ważeniem: bieżący sezon 1, poprzedni 0,5, plus K meczów „średniej ligi”):
  kary T  = średnia ligi × (ile kar bierze T / liga) × (ile kar wymusza O / liga) × czynnik H2H
  minuty kar i przewagi analogicznie.
Bójki w meczu ~ Poisson(μ), μ = średnia ligi × (bójki w meczach H / liga) × (bójki w meczach A / liga) × H2H.
Kalibracja „krok po kroku”: każdy mecz z historii prognozujemy tylko z wcześniejszych meczów, potem
liczymy skalę (wynik / prognoza) i rozrzut (rozkład ujemny dwumianowy). Te same dane pokazują, które
okoliczności (rywal z dywizji, bójka w ostatnim meczu, wysoka porażka…) naprawdę podnoszą kary.
"""
from __future__ import annotations

import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API = "https://api-web.nhle.com/v1"
TEAMS = ("ANA", "BOS", "BUF", "CAR", "CBJ", "CGY", "CHI", "COL", "DAL", "DET", "EDM", "FLA", "LAK", "MIN", "MTL",
         "NJD", "NSH", "NYI", "NYR", "OTT", "PHI", "PIT", "SEA", "SJS", "STL", "TBL", "TOR", "UTA", "VAN", "VGK",
         "WPG", "WSH")
PREV_W = 0.5            # waga poprzedniego sezonu
K_TEAM = 10.0           # ile „meczów średniej ligi” dokładamy do drużyny (ściąga skrajności do średniej)
K_FIGHT = 25.0          # bójki są rzadkie – mocniejsze ściąganie
K_H2H = 3.0             # H2H: ile „zwykłych” meczów dokładamy do historii pary
H2H_CLAMP = (0.80, 1.30)
K_H2H_F = 4.0           # H2H bójek: ile „zwykłych” meczów dokładamy
MIN_GP = 8              # mecze drużyny w danych, żeby liczyć prognozę w kalibracji
FAMS = ("pim", "pen", "pp")
GAME_KEYS = ("gpim", "gpen")


def _season_of(d: str) -> int:
    y, m = int(d[:4]), int(d[5:7])
    return (y * 10000 + y + 1) if m >= 8 else ((y - 1) * 10000 + y)


# ---------------- pobieranie i streszczanie meczów ----------------
def game_ids(http, season: int, live: bool):
    """{gameId: data} zakończonych meczów sezonu zasadniczego (i play-off) z terminarzy wszystkich drużyn."""
    out = {}
    for t in TEAMS:
        try:
            data = http.get(f"{API}/club-schedule-season/{t}/{season}", ttl_hours=6.0 if live else None) or {}
        except Exception:
            continue
        for g in data.get("games", []) or []:
            if g.get("gameType") in (2, 3) and g.get("gameState") in ("OFF", "FINAL") and g.get("id"):
                out[str(g["id"])] = g.get("gameDate", "")
    return out


def _clock(t):
    try:
        m, s = str(t).split(":")
        return int(m) * 60 + int(s)
    except Exception:
        return 0


def summarize(pbp):
    """Streszczenie meczu: {"d", "h", "a", "hs", "as", "t": typ, "H"/"A": [PIM, kary, przewagi, majory, dyscyplinarne],
    "F": [[id gracza H, id gracza A, tercja]], "N": {id: nazwisko}} – albo None, gdy brak danych."""
    if not pbp or not pbp.get("plays"):
        return None
    ht, at = pbp.get("homeTeam") or {}, pbp.get("awayTeam") or {}
    side = {ht.get("id"): "H", at.get("id"): "A"}
    names = {}
    for p in pbp.get("rosterSpots") or []:
        fn = ((p.get("firstName") or {}).get("default") or "")
        ln = ((p.get("lastName") or {}).get("default") or "")
        if p.get("playerId"):
            names[p["playerId"]] = f"{fn} {ln}".strip()
    S = {"H": [0, 0, 0, 0, 0], "A": [0, 0, 0, 0, 0]}
    at_time = {}          # (tercja, sekunda) -> {"H": liczba kar dających przewagę, "A": …}
    fights = {}           # (tercja, sekunda) -> {"H": [id], "A": [id]}
    for pl in pbp["plays"]:
        if pl.get("typeDescKey") != "penalty":
            continue
        d = pl.get("details") or {}
        s = side.get(d.get("eventOwnerTeamId"))
        if not s:
            continue
        dur = int(d.get("duration") or 0)
        code = (d.get("typeCode") or "").upper()
        per = (pl.get("periodDescriptor") or {}).get("number") or pl.get("period") or 0
        key = (per, _clock(pl.get("timeInPeriod")))
        S[s][0] += dur
        if code in ("MIN", "MAJ", "MAT", "BEN") and dur > 0:
            S[s][1] += 1
            if (d.get("descKey") or "") != "fighting":
                at_time.setdefault(key, {"H": 0, "A": 0})[s] += 1
        if code in ("MAJ", "MAT"):
            S[s][3] += 1
        if code in ("MIS", "GMIS", "MAT"):
            S[s][4] += 1
        if (d.get("descKey") or "") == "fighting":
            fights.setdefault(key, {"H": [], "A": []})[s].append(d.get("committedByPlayerId"))
    for v in at_time.values():                       # kary równoczesne się znoszą – przewaga tylko z nadwyżki
        S["A"][2] += max(0, v["H"] - v["A"])
        S["H"][2] += max(0, v["A"] - v["H"])
    F, N = [], {}
    for (per, _), v in sorted(fights.items()):
        for i in range(max(len(v["H"]), len(v["A"]))):
            h = v["H"][i] if i < len(v["H"]) else None
            a = v["A"][i] if i < len(v["A"]) else None
            F.append([h, a, per])
            for x in (h, a):
                if x and x in names:
                    N[str(x)] = names[x]
    return {"d": (pbp.get("gameDate") or "")[:10], "h": ht.get("abbrev"), "a": at.get("abbrev"),
            "hs": ht.get("score"), "as": at.get("score"), "t": pbp.get("gameType"),
            "H": S["H"], "A": S["A"], "F": F, "N": N}


def update_store(http, path: Path, seasons, live_season: int, workers: int = 6):
    """Dociąga brakujące mecze do pliku streszczeń. Zwraca {gameId: streszczenie}."""
    store = {}
    if path and path.exists():
        try:
            store = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            store = {}
    need = {}
    for s in seasons:
        need.update(game_ids(http, s, s >= live_season))
    todo = [gid for gid in need if gid not in store]
    if todo:
        print(f"Kary: streszczam {len(todo)} nowych meczów (w pliku {len(store)})…")

        def one(gid):
            try:
                return gid, summarize(http.get(f"{API}/gamecenter/{gid}/play-by-play", ttl_hours=None, store=False))
            except Exception:
                return gid, None
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for gid, sm in ex.map(one, todo):
                if sm and sm.get("h") and sm.get("a") and sm.get("d"):
                    store[gid] = sm
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(store, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    return store


# ---------------- model ----------------
class Agg:
    """Bieżące sumy (z wagami) dla drużyn i par drużyn – do prognozy „tylko z wcześniejszych meczów”."""

    def __init__(self, cur_season):
        self.cur = cur_season
        self.t = {}       # drużyna -> {"w", "pim_t", "pim_d", "pen_t", "pen_d", "pp_f", "pp_a", "f"}
        self.lg = {"w": 0.0, "pim": 0.0, "pen": 0.0, "pp": 0.0, "f": 0.0}
        self.h2h = {}     # (t1, t2) posortowane -> lista meczów
        self.last = {}    # drużyna -> data ostatniego meczu

    def w(self, g):
        return 1.0 if _season_of(g["d"]) >= self.cur else PREV_W

    def add(self, g):
        w = self.w(g)
        nf = len(g.get("F") or [])
        for me, op, S, O in ((g["h"], g["a"], g["H"], g["A"]), (g["a"], g["h"], g["A"], g["H"])):
            t = self.t.setdefault(me, {k: 0.0 for k in ("w", "pim_t", "pim_d", "pen_t", "pen_d", "pp_f", "pp_a", "f")})
            t["w"] += w
            t["pim_t"] += w * S[0]; t["pim_d"] += w * O[0]
            t["pen_t"] += w * S[1]; t["pen_d"] += w * O[1]
            t["pp_f"] += w * S[2]; t["pp_a"] += w * O[2]
            t["f"] += w * nf
            self.last[me] = g["d"]
        L = self.lg
        L["w"] += 2 * w
        L["pim"] += w * (g["H"][0] + g["A"][0])
        L["pen"] += w * (g["H"][1] + g["A"][1])
        L["pp"] += w * (g["H"][2] + g["A"][2])
        L["f"] += w * nf * 2      # bójka liczy się obu drużynom → średnia na drużyno-mecz = bójki na mecz
        self.h2h.setdefault(tuple(sorted((g["h"], g["a"]))), []).append(g)

    def lavg(self, k):
        return self.lg[k] / self.lg["w"] if self.lg["w"] else 0.0

    def rate(self, team, k, avg, K):
        t = self.t.get(team)
        if not t:
            return avg
        return (t[k] + K * avg) / (t["w"] + K)

    def gp(self, team):
        t = self.t.get(team)
        return t["w"] if t else 0.0

    def predict(self, home, away):
        """Surowe prognozy meczu (przed kalibracją)."""
        pim, pen, pp, fl = self.lavg("pim"), self.lavg("pen"), self.lavg("pp"), self.lavg("f")
        if not pim or not pen:
            return None
        out = {}
        for me, op, s in ((home, away, "h"), (away, home, "a")):
            out[f"pim_{s}"] = pim * (self.rate(me, "pim_t", pim, K_TEAM) / pim) * (self.rate(op, "pim_d", pim, K_TEAM) / pim)
            out[f"pen_{s}"] = pen * (self.rate(me, "pen_t", pen, K_TEAM) / pen) * (self.rate(op, "pen_d", pen, K_TEAM) / pen)
            out[f"pp_{s}"] = pp * (self.rate(me, "pp_f", pp, K_TEAM) / pp) * (self.rate(op, "pp_a", pp, K_TEAM) / pp) if pp else 0.0
        # bójki: fl = bójki na mecz w lidze; czynnik drużyny = bójki w jej meczach / liga
        fh = self.rate(home, "f", fl, K_FIGHT) / fl if fl else 1.0
        fa = self.rate(away, "f", fl, K_FIGHT) / fl if fl else 1.0
        base_f = fl * fh * fa
        out["fight"] = base_f
        # H2H: czy ta para gra „ostrzej” niż wynika z drużyn
        hist = self.h2h.get(tuple(sorted((home, away))), [])
        h2 = 1.0
        if hist:
            act = sum(g["H"][0] + g["A"][0] for g in hist)
            exp = sum(
                self.rate(g["h"], "pim_t", pim, K_TEAM) + self.rate(g["a"], "pim_t", pim, K_TEAM) for g in hist)
            h2 = (act + K_H2H * 2 * pim) / (exp + K_H2H * 2 * pim)
            h2 = min(H2H_CLAMP[1], max(H2H_CLAMP[0], h2))
        out["h2h"] = h2
        for k in ("pim_h", "pim_a", "pen_h", "pen_a"):
            out[k] *= h2 ** (1.0 if k.startswith("pim") else 0.6)
        nf = sum(len(g.get("F") or []) for g in hist)
        if hist and base_f > 0:
            out["fight"] *= min(1.6, max(0.7, (nf + K_H2H_F * base_f) / ((len(hist) + K_H2H_F) * base_f)))
        out["gpim"] = out["pim_h"] + out["pim_a"]
        out["gpen"] = out["pen_h"] + out["pen_a"]
        return out


def flags(agg: Agg, home, away, day: str, div: bool | None = None):
    """Okoliczności meczu (bez wpływu na prognozę – ich siłę mierzy kalibracja)."""
    hist = sorted(agg.h2h.get(tuple(sorted((home, away))), []), key=lambda g: g["d"])
    last = hist[-1] if hist else None
    f = {"div": bool(div), "lastfight": bool(last and last.get("F")), "blowout": False, "lastmaj": False,
         "b2b_h": False, "b2b_a": False}
    if last:
        f["blowout"] = isinstance(last.get("hs"), int) and isinstance(last.get("as"), int) and abs(last["hs"] - last["as"]) >= 4
        f["lastmaj"] = (last["H"][3] + last["A"][3] + last["H"][4] + last["A"][4]) > 0
    import datetime as _dt
    for t, k in ((home, "b2b_h"), (away, "b2b_a")):
        ld = agg.last.get(t)
        if ld:
            try:
                f[k] = (_dt.date.fromisoformat(day) - _dt.date.fromisoformat(ld)).days == 1
            except ValueError:
                pass
    return f, hist


DIVS = {"ATL": ("BOS", "BUF", "DET", "FLA", "MTL", "OTT", "TBL", "TOR"),
        "MET": ("CAR", "CBJ", "NJD", "NYI", "NYR", "PHI", "PIT", "WSH"),
        "CEN": ("CHI", "COL", "DAL", "MIN", "NSH", "STL", "UTA", "WPG"),
        "PAC": ("ANA", "CGY", "EDM", "LAK", "SEA", "SJS", "VAN", "VGK")}


def same_div(a, b):
    return any(a in v and b in v for v in DIVS.values())


def walk_forward(store, cur_season):
    """Prognoza każdego meczu tylko z wcześniejszych → rekordy do kalibracji i analizy okoliczności."""
    games = sorted((g for g in store.values() if g.get("t") == 2), key=lambda g: g["d"])
    agg, rec = Agg(cur_season), []
    for g in games:
        if agg.gp(g["h"]) >= MIN_GP and agg.gp(g["a"]) >= MIN_GP:
            p = agg.predict(g["h"], g["a"])
            if p:
                fl, _ = flags(agg, g["h"], g["a"], g["d"], same_div(g["h"], g["a"]))
                rec.append((p, g, fl))
        agg.add(g)
    return agg, rec


def _nb_r(mu, y):
    """Rozrzut (r) rozkładu ujemnego dwumianowego metodą momentów; duże r = prawie Poisson."""
    import numpy as np
    mu, y = np.asarray(mu, float), np.asarray(y, float)
    ex = float(np.mean((y - mu) ** 2 - mu))
    m2 = float(np.mean(mu ** 2))
    if ex <= 0:
        return 500.0
    return max(0.8, min(500.0, m2 / ex))


def calibrate(rec):
    """Skala i rozrzut dla każdej rodziny + tabela „co podnosi kary”."""
    import numpy as np
    if len(rec) < 150:
        return None
    fam = {"gpim": lambda g: g["H"][0] + g["A"][0], "gpen": lambda g: g["H"][1] + g["A"][1]}
    cal = {}
    for k in ("gpim", "gpen"):
        mu = np.array([p[k] for p, g, f in rec]); y = np.array([fam[k](g) for p, g, f in rec], float)
        a = float(y.sum() / mu.sum())
        u = 2.0 if k == "gpim" else 1.0          # minuty kar liczymy w jednostkach po 2 min
        cal[k] = {"a": round(a, 4), "r": round(_nb_r(a * mu / u, y / u), 2), "n": len(rec)}
    idx = {"pim": 0, "pen": 1, "pp": 2}
    for k in ("pim", "pen", "pp"):
        mu = np.array([p[f"{k}_{s}"] for p, g, f in rec for s in ("h", "a")])
        y = np.array([g["H" if s == "h" else "A"][idx[k]] for p, g, f in rec for s in ("h", "a")], float)
        a = float(y.sum() / mu.sum()) if mu.sum() else 1.0
        u = 2.0 if k == "pim" else 1.0
        cal[k] = {"a": round(a, 4), "r": round(_nb_r(a * mu / u, y / u), 2), "n": len(mu)}
    mu = np.array([p["fight"] for p, g, f in rec]); y = np.array([1.0 if g.get("F") else 0.0 for p, g, f in rec])
    nf = np.array([len(g.get("F") or []) for p, g, f in rec], float)
    # μ_kal = a·μ^b: b < 1 ściąga skrajne prognozy do średniej (szacunki drużyn z rzadkich bójek są „szumne”)
    best = None
    for b in np.arange(0.2, 1.31, 0.05):
        mb = np.maximum(mu, 1e-4) ** b
        a = float(nf.sum() / mb.sum()) if mb.sum() else 1.0
        ll = float(np.sum(nf * np.log(a * mb) - a * mb))
        if best is None or ll > best[0]:
            best = (ll, a, float(b))
    _, a, b = best
    cal["fight"] = {"a": round(a, 4), "b": round(b, 2), "n": len(rec)}
    # trafność prognozy bójki w przedziałach
    pf = 1 - np.exp(-a * np.maximum(mu, 1e-4) ** b)
    bins = []
    for lo, hi in ((0, 0.10), (0.10, 0.15), (0.15, 0.20), (0.20, 0.30), (0.30, 1.01)):
        m = (pf >= lo) & (pf < hi)
        if m.sum() >= 40:
            bins.append([lo, hi, int(m.sum()), round(float(pf[m].mean()), 4), round(float(y[m].mean()), 4)])
    cal["fight_bins"] = bins
    # okoliczności: wynik / prognoza (po kalibracji) dla minut kar w meczu i bójek
    gp_mu = cal["gpim"]["a"] * np.array([p["gpim"] for p, g, f in rec])
    gp_y = np.array([fam["gpim"](g) for p, g, f in rec], float)
    F = {k: np.array([bool(f[k]) for p, g, f in rec]) for k in ("div", "lastfight", "blowout", "lastmaj")}
    F["b2b"] = np.array([bool(f["b2b_h"] or f["b2b_a"]) for p, g, f in rec])
    F["hot"] = pf >= 0.25
    LAB = {"div": "rywal z dywizji", "lastfight": "bójka w ostatnim meczu tej pary", "lastmaj": "major / kara meczu w ostatnim meczu pary",
           "blowout": "ostatni mecz pary rozstrzygnięty 4+ golami", "b2b": "któraś drużyna gra dzień po dniu",
           "hot": "prognoza bójki ≥ 25%"}
    ctx = []
    for k, lab in LAB.items():
        m = F[k]
        n = int(m.sum())
        if n < 40:
            ctx.append({"k": k, "lab": lab, "n": n})
            continue
        r_pim = float(gp_y[m].sum() / gp_mu[m].sum())
        r_f = float(y[m].mean() / pf[m].mean()) if pf[m].mean() else 0
        se = 1.96 / math.sqrt(max(1.0, float(y[m].sum())))
        ctx.append({"k": k, "lab": lab, "n": n, "pim": round(r_pim, 3), "fight": round(r_f, 3),
                    "fight_act": round(float(y[m].mean()), 4), "fight_pred": round(float(pf[m].mean()), 4), "se": round(se, 2)})
    cal["ctx"] = ctx
    return cal


# ---------------- rozkłady ----------------
def nb_over(mu, r, line):
    k = int(math.floor(line)) + 1
    if mu <= 0:
        return 0.0
    if not r or r >= 400:
        p, cdf = math.exp(-mu), 0.0
        for i in range(k):
            if i > 0:
                p *= mu / i
            cdf += p
        return max(0.0, min(1.0, 1 - cdf))
    q = mu / (r + mu)
    p, cdf = (r / (r + mu)) ** r, 0.0
    for i in range(k):
        if i > 0:
            p *= (r + i - 1) / i * q
        cdf += p
    return max(0.0, min(1.0, 1 - cdf))


def pim_over(mu, r, line):
    """Minuty kar idą głównie po 2 – liczymy w „jednostkach po 2 min”, żeby rozkład miał sens."""
    return nb_over(mu / 2.0, r or 400, line / 2.0)


def _lines(mu, step, n=2):
    """Linie wokół prognozy: x,5 (minuty kar – co 2 min, bo kary idą po 2)."""
    c = math.floor(mu / step) * step + 0.5
    return [round(c + i * step, 1) for i in range(-n, n + 1) if c + i * step > 0]


# ---------------- strona ----------------
def build(http, rows, games, day, season, live_season, store_path: Path, workers=6, mot=None):
    """Dane zakładki „Kary” – None, gdy brak danych."""
    store = update_store(http, store_path, [season - 10001, season], live_season, workers)
    if not store:
        return None
    agg, rec = walk_forward(store, season)
    cal = calibrate(rec)
    # agregaty bez meczów z dzisiaj i późniejszych (przy przebiegu wstecz)
    agg2 = Agg(season)
    for g in sorted((g for g in store.values() if g.get("t") == 2 and g["d"] < day.isoformat()), key=lambda g: g["d"]):
        agg2.add(g)
    ca = lambda k: (cal or {}).get(k, {}).get("a", 1.0)
    cr = lambda k: (cal or {}).get(k, {}).get("r", 400.0)
    # zawodnicy z bójkami (2 sezony) – nazwiska z zapisów meczów
    fights_by = {}
    for g in store.values():
        if g["d"] >= day.isoformat():
            continue
        for h, a, per in g.get("F") or []:
            for me, op, my_t, op_t in ((h, a, g["h"], g["a"]), (a, h, g["a"], g["h"])):
                if not me:
                    continue
                L = fights_by.setdefault(me, [])
                L.append([g["d"], my_t, op_t, op, g["N"].get(str(op), "") if op else ""])
    for L in fights_by.values():
        L.sort(reverse=True)
    active = {}
    for r in rows:
        if not r.get("inactive"):
            active.setdefault(r["team"], []).append(r)
    out_games = []
    lg_pim = agg2.lavg("pim") * 2
    for g in games:
        h, a = g["homeTeam"]["abbrev"], g["awayTeam"]["abbrev"]
        p = agg2.predict(h, a)
        if not p:
            continue
        mg = (mot or {}).get("games", {}).get(str(g["id"]), {}) if mot else {}
        fl, hist = flags(agg2, h, a, day.isoformat(), mg.get("div") if mg else same_div(h, a))
        mu = {"gpim": p["gpim"] * ca("gpim"), "gpen": p["gpen"] * ca("gpen")}
        for k in ("pim", "pen", "pp"):
            for s in ("h", "a"):
                mu[f"{k}_{s}"] = p[f"{k}_{s}"] * ca(k)
        fc = (cal or {}).get("fight", {})
        mf = fc.get("a", 1.0) * max(p["fight"], 1e-4) ** fc.get("b", 1.0)
        pf = 1 - math.exp(-mf)
        L = {"gpim": [[x, round(pim_over(mu["gpim"], cr("gpim"), x), 4)] for x in _lines(mu["gpim"], 2, 2)],
             "gpen": [[x, round(nb_over(mu["gpen"], cr("gpen"), x), 4)] for x in _lines(mu["gpen"], 1, 1)]}
        for k, step in (("pen", 1), ("pp", 1), ("pim", 2)):
            for s in ("h", "a"):
                fn = pim_over if k == "pim" else nb_over
                L[f"{k}_{s}"] = [[x, round(fn(mu[f"{k}_{s}"], cr(k), x), 4)] for x in _lines(mu[f"{k}_{s}"], step, 1)]
        fighters = []
        for t in (a, h):
            for r in active.get(t, []):
                fx = fights_by.get(r["id"])
                if fx:
                    fighters.append({"id": r["id"], "name": r["name"], "team": t, "n": len(fx),
                                     "cur": sum(1 for x in fx if _season_of(x[0]) >= season),
                                     "last": fx[0][0], "vs": fx[0][4], "vs_t": fx[0][2],
                                     "vs_opp": [x for x in fx if x[2] == (h if t == a else a)][:3]})
        fighters.sort(key=lambda x: (-x["n"], x["name"]))
        H2 = [{"d": x["d"], "h": x["h"], "a": x["a"], "hs": x.get("hs"), "as": x.get("as"),
               "pim": x["H"][0] + x["A"][0], "pen": x["H"][1] + x["A"][1], "maj": x["H"][3] + x["A"][3],
               "mis": x["H"][4] + x["A"][4],
               "F": [[x["N"].get(str(f[0]), "?"), x["N"].get(str(f[1]), "?"), f[2]] for f in x.get("F") or []]}
              for x in reversed(hist[-6:])]
        out_games.append({"id": g["id"], "h": h, "a": a, "mu": {k: round(v, 2) for k, v in mu.items()},
                          "fight": round(pf, 4), "h2h_f": round(p["h2h"], 3), "lines": L, "flags": fl,
                          "fighters": fighters[:10], "h2h": H2})
    out_games.sort(key=lambda x: -(x["fight"] * 3 + x["mu"]["gpim"] / max(1.0, lg_pim)))
    teams = []
    for t, v in agg2.t.items():
        if v["w"] <= 0:
            continue
        teams.append({"t": t, "pim": round(v["pim_t"] / v["w"], 2), "pen": round(v["pen_t"] / v["w"], 2),
                      "pp": round(v["pp_f"] / v["w"], 2), "f": round(v["f"] / v["w"], 3)})
    cur_n = sum(1 for g in store.values() if g.get("t") == 2 and _season_of(g["d"]) >= season and g["d"] < day.isoformat())
    return {"games": out_games, "teams": teams, "cal": cal, "n_store": len(store), "n_cur": cur_n,
            "lg": {"pim": round(lg_pim, 2), "pen": round(agg2.lavg("pen") * 2, 2), "pp": round(agg2.lavg("pp"), 2),
                   "fight": round(agg2.lavg("f"), 4)}}
