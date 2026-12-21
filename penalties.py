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
STORE_V = 2             # wersja streszczenia (2: + hity i składy) – starsze są pobierane ponownie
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
    S = {"H": [0, 0, 0, 0, 0, 0], "A": [0, 0, 0, 0, 0, 0]}   # […, hity]
    R = {"H": [], "A": []}
    for p in pbp.get("rosterSpots") or []:
        s_ = side.get(p.get("teamId"))
        if s_ and p.get("playerId"):
            R[s_].append(int(p["playerId"]))
    at_time = {}          # (tercja, sekunda) -> {"H": liczba kar dających przewagę, "A": …}
    fights = {}           # (tercja, sekunda) -> {"H": [id], "A": [id]}
    for pl in pbp["plays"]:
        if pl.get("typeDescKey") == "hit":
            s_ = side.get((pl.get("details") or {}).get("eventOwnerTeamId"))
            if s_:
                S[s_][5] += 1
            continue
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
            "H": S["H"], "A": S["A"], "F": F, "N": N, "R": R, "v": STORE_V}


def update_store(http, path: Path, seasons, live_season: int, workers: int = 6, legacy: Path | None = None):
    """Dociąga brakujące (i starsze wersją) mecze do pliku streszczeń. Zwraca {gameId: streszczenie}.
    legacy = stary plik w docs/ – jednorazowo przenoszony do pamięci podręcznej i usuwany (żeby repo nie puchło)."""
    store = {}
    for src in (path, legacy):
        if src and src.exists() and not store:
            try:
                store = json.loads(src.read_text(encoding="utf-8"))
            except Exception:
                store = {}
    need = {}
    for s in seasons:
        need.update(game_ids(http, s, s >= live_season))
    todo = [gid for gid in need if gid not in store or (store[gid].get("v") or 1) < STORE_V]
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
    if path and (todo or not path.exists()):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(store, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    if legacy and legacy.exists() and path and path.exists():
        try:
            legacy.unlink()
        except OSError:
            pass
    return store


# ---------------- tabela z dnia meczu ----------------
def update_standings(http, path: Path, dates):
    """{data: {drużyna: [punkty, mecze, dywizja, konferencja]}} – tabela z dnia PRZED datą meczu."""
    import datetime as _dt
    st = {}
    if path and path.exists():
        try:
            st = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            st = {}
    todo = sorted(d for d in set(dates) if d not in st)
    if todo:
        print(f"Kary: pobieram tabelę z {len(todo)} dni…")
    for d in todo:
        prev = (_dt.date.fromisoformat(d) - _dt.timedelta(days=1)).isoformat()
        try:
            data = http.get(f"{API}/standings/{prev}", ttl_hours=None if d < _dt.date.today().isoformat() else 3.0, store=False) or {}
        except Exception:
            continue
        t = {}
        for x in data.get("standings") or []:
            ab = (x.get("teamAbbrev") or {}).get("default")
            if ab:
                t[ab] = [x.get("points") or 0, x.get("gamesPlayed") or 0, x.get("divisionAbbrev") or "", x.get("conferenceAbbrev") or ""]
        if t:
            st[d] = t
    if path and todo:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(st, separators=(",", ":")), encoding="utf-8")
    return st


def stand_info(st_day, h, a):
    """Sytuacja w tabeli dla pary: różnica punktów, odległość od miejsca w playoff (8. w konferencji)."""
    if not st_day or h not in st_day or a not in st_day:
        return None
    line = {}
    for conf in {v[3] for v in st_day.values()}:
        pts = sorted((v[0] for v in st_day.values() if v[3] == conf), reverse=True)
        if len(pts) >= 9:
            line[conf] = (pts[7] + pts[8]) / 2          # granica między 8. a 9. miejscem
    out = {}
    for t, k in ((h, "h"), (a, "a")):
        v = st_day[t]
        out[k] = {"pts": v[0], "gp": v[1], "div": v[2], "dist": round(v[0] - line.get(v[3], v[0]), 1)}
    return out


# ---------------- model ----------------
class Agg:
    """Bieżące sumy (z wagami) dla drużyn i par drużyn – do prognozy „tylko z wcześniejszych meczów”."""

    def __init__(self, cur_season):
        self.cur = cur_season
        self.t = {}       # drużyna -> {"w", "pim_t", "pim_d", "pen_t", "pen_d", "pp_f", "pp_a", "f"}
        self.lg = {"w": 0.0, "pim": 0.0, "pen": 0.0, "pp": 0.0, "f": 0.0}
        self.h2h = {}     # (t1, t2) posortowane -> lista meczów
        self.last = {}    # drużyna -> data ostatniego meczu
        self.fpair = {}   # {id1, id2} -> data ostatniej bójki tych dwóch
        self.fcount = {}  # id -> liczba bójek

    def w(self, g):
        return 1.0 if _season_of(g["d"]) >= self.cur else PREV_W

    def add(self, g):
        w = self.w(g)
        nf = len(g.get("F") or [])
        for me, op, S, O in ((g["h"], g["a"], g["H"], g["A"]), (g["a"], g["h"], g["A"], g["H"])):
            t = self.t.setdefault(me, {k: 0.0 for k in ("w", "pim_t", "pim_d", "pen_t", "pen_d", "pp_f", "pp_a", "f",
                                                        "min_t", "min_d", "maj", "mis", "hit")})
            t["w"] += w
            t["pim_t"] += w * S[0]; t["pim_d"] += w * O[0]
            t["pen_t"] += w * S[1]; t["pen_d"] += w * O[1]
            t["pp_f"] += w * S[2]; t["pp_a"] += w * O[2]
            t["f"] += w * nf
            t["min_t"] += w * (S[1] - S[3]); t["min_d"] += w * (O[1] - O[3])     # kary 2 min = kary − majory
            # 5 i 10 min przychodzą seriami (bójka = 2 majory naraz) – liczymy mecze, w których w ogóle były
            t["maj"] += w * (1.0 if S[3] + O[3] else 0.0); t["mis"] += w * (1.0 if S[4] + O[4] else 0.0)
            t["hw"] = t.get("hw", 0.0) + (w if len(S) > 5 else 0.0)
            t["hit"] += w * (S[5] + O[5] if len(S) > 5 else 0.0)      # hity w meczach drużyny (obie strony)
            self.last[me] = g["d"]
        L = self.lg
        L["w"] += 2 * w
        L["pim"] += w * (g["H"][0] + g["A"][0])
        L["pen"] += w * (g["H"][1] + g["A"][1])
        L["pp"] += w * (g["H"][2] + g["A"][2])
        L["f"] += w * nf * 2      # bójka liczy się obu drużynom → średnia na drużyno-mecz = bójki na mecz
        L["min"] = L.get("min", 0.0) + w * (g["H"][1] - g["H"][3] + g["A"][1] - g["A"][3])
        L["maj"] = L.get("maj", 0.0) + w * (1.0 if g["H"][3] + g["A"][3] else 0.0) * 2
        L["mis"] = L.get("mis", 0.0) + w * (1.0 if g["H"][4] + g["A"][4] else 0.0) * 2
        if len(g["H"]) > 5:
            L["hit"] = L.get("hit", 0.0) + w * (g["H"][5] + g["A"][5]) * 2
            L["hw"] = L.get("hw", 0.0) + 2 * w
        self.h2h.setdefault(tuple(sorted((g["h"], g["a"]))), []).append(g)
        for f in g.get("F") or []:                       # kto się z kim bił (do „na pieńku”)
            if f[0] and f[1]:
                self.fpair[frozenset((f[0], f[1]))] = g["d"]
            for x in f[:2]:
                if x:
                    self.fcount[x] = self.fcount.get(x, 0) + 1

    def hit_rate(self, team):
        t = self.t.get(team) or {}
        lg = self.lg.get("hit", 0.0) / self.lg["hw"] if self.lg.get("hw") else 0.0
        return (t.get("hit", 0.0) + K_TEAM * lg) / (t.get("hw", 0.0) + K_TEAM) if lg else 0.0, lg

    def lavg(self, k):
        return self.lg.get(k, 0.0) / self.lg["w"] if self.lg["w"] else 0.0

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
        # kary 2 min: jak kary (bierze × wymusza rywal); 5 i 10 min: rzadkie – jak bójki (mecze drużyny × mecze rywala)
        mn = self.lavg("min")
        out["gmin"] = sum(mn * (self.rate(me, "min_t", mn, K_TEAM) / mn) * (self.rate(op, "min_d", mn, K_TEAM) / mn)
                          for me, op in ((home, away), (away, home))) * h2 ** 0.6 if mn else 0.0
        for k in ("maj", "mis"):
            lg = self.lavg(k)
            out["g" + k] = lg * (self.rate(home, k, lg, K_FIGHT) / lg) * (self.rate(away, k, lg, K_FIGHT) / lg) if lg else 0.0
        return out


FLAG_LAB = {
    "div": "rywal z dywizji",
    "tight_div": "zacięta walka w dywizji (≤ 3 pkt różnicy, 20+ meczów)",
    "race_both": "obie drużyny w walce o playoff (±5 pkt od 8. miejsca, 40+ meczów)",
    "out_any": "któraś drużyna bez szans (12+ pkt pod kreską, 50+ meczów)",
    "late": "końcówka sezonu (średnio 65+ meczów)",
    "rematch": "rewanż w ciągu 14 dni (ta sama para niedawno)",
    "fpair": "w składach są zawodnicy, którzy już bili się ze sobą",
    "enf": "w składach 4+ zawodników z bójkami w 2 sezonach",
    "hits": "fizyczne drużyny (dużo hitów w ich meczach)",
    "lastfight": "bójka w ostatnim meczu tej pary",
    "lastmaj": "major / kara meczu w ostatnim meczu pary",
    "blowout": "ostatni mecz pary rozstrzygnięty 4+ golami",
    "b2b": "któraś drużyna gra dzień po dniu",
}
HIT_HI = 1.10
CTX_Z = 2.5             # okoliczność wchodzi do prognozy, gdy efekt > 2,5 błędu (13 okoliczności × 3 rynki – ostrożnie z przypadkiem)           # „fizyczne”: hity w meczach obu drużyn ≥ 110% średniej


def flags(agg: Agg, home, away, day: str, div: bool | None = None, st_day=None, rosters=None):
    """Okoliczności meczu. Ich siłę mierzy kalibracja; te wyraźnie działające wchodzą do prognozy."""
    import datetime as _dt
    hist = sorted(agg.h2h.get(tuple(sorted((home, away))), []), key=lambda g: g["d"])
    last = hist[-1] if hist else None
    f = {k: False for k in FLAG_LAB}
    info = {}
    f["div"] = bool(div)
    if last:
        f["lastfight"] = bool(last.get("F"))
        f["blowout"] = isinstance(last.get("hs"), int) and isinstance(last.get("as"), int) and abs(last["hs"] - last["as"]) >= 4
        f["lastmaj"] = (last["H"][3] + last["A"][3] + last["H"][4] + last["A"][4]) > 0
        try:
            dd = (_dt.date.fromisoformat(day) - _dt.date.fromisoformat(last["d"])).days
            info["rematch_days"] = dd
            f["rematch"] = 0 < dd <= 14
        except ValueError:
            pass
    for t, k in ((home, "b2b_h"), (away, "b2b_a")):
        ld = agg.last.get(t)
        b = False
        if ld:
            try:
                b = (_dt.date.fromisoformat(day) - _dt.date.fromisoformat(ld)).days == 1
            except ValueError:
                pass
        f[k] = b
    f["b2b"] = f["b2b_h"] or f["b2b_a"]
    si = stand_info(st_day, home, away)
    if si:
        H, A = si["h"], si["a"]
        info["stand"] = si
        gp = (H["gp"] + A["gp"]) / 2
        f["tight_div"] = bool(div) and abs(H["pts"] - A["pts"]) <= 3 and min(H["gp"], A["gp"]) >= 20
        f["race_both"] = min(H["gp"], A["gp"]) >= 40 and abs(H["dist"]) <= 5 and abs(A["dist"]) <= 5
        f["out_any"] = min(H["gp"], A["gp"]) >= 50 and min(H["dist"], A["dist"]) <= -12
        f["late"] = gp >= 65
    hr, hl = agg.hit_rate(home)
    ar, _ = agg.hit_rate(away)
    if hl:
        info["hits"] = round((hr + ar) / (2 * hl), 3)
        f["hits"] = info["hits"] >= HIT_HI
    if rosters:
        rh, ra = rosters.get(home) or [], rosters.get(away) or []
        pairs = []
        for x in rh:
            for y in ra:
                d = agg.fpair.get(frozenset((x, y)))
                if d:
                    pairs.append([x, y, d])
        f["fpair"] = bool(pairs)
        info["fpairs"] = pairs[:4]
        nf = sum(1 for x in list(rh) + list(ra) if agg.fcount.get(x, 0) >= 1)
        info["enf_n"] = nf
        f["enf"] = nf >= 4
    return f, hist, info


DIVS = {"ATL": ("BOS", "BUF", "DET", "FLA", "MTL", "OTT", "TBL", "TOR"),
        "MET": ("CAR", "CBJ", "NJD", "NYI", "NYR", "PHI", "PIT", "WSH"),
        "CEN": ("CHI", "COL", "DAL", "MIN", "NSH", "STL", "UTA", "WPG"),
        "PAC": ("ANA", "CGY", "EDM", "LAK", "SEA", "SJS", "VAN", "VGK")}


def same_div(a, b):
    return any(a in v and b in v for v in DIVS.values())


def walk_forward(store, cur_season, standings=None):
    """Prognoza każdego meczu tylko z wcześniejszych → rekordy do kalibracji i analizy okoliczności."""
    games = sorted((g for g in store.values() if g.get("t") == 2), key=lambda g: g["d"])
    agg, rec = Agg(cur_season), []
    for g in games:
        if agg.gp(g["h"]) >= MIN_GP and agg.gp(g["a"]) >= MIN_GP:
            p = agg.predict(g["h"], g["a"])
            if p:
                R = g.get("R") or {}
                fl, _, inf = flags(agg, g["h"], g["a"], g["d"], same_div(g["h"], g["a"]), (standings or {}).get(g["d"]),
                                 {g["h"]: R.get("H") or [], g["a"]: R.get("A") or []} if R else None)
                fl["_enf"], fl["_hits"] = inf.get("enf_n"), inf.get("hits")
                rec.append((p, g, fl))
        agg.add(g)
    # progi „dużo zawodników z bójkami” i „fizyczne drużyny” = górna ćwiartka meczów (nie sztywna liczba)
    thr = {}
    for k, key in (("enf", "_enf"), ("hits", "_hits")):
        v = sorted(f[key] for _, _, f in rec if f.get(key) is not None)
        if len(v) >= 100:
            thr[k] = v[int(len(v) * 0.75)]
            for _, _, f in rec:
                f[k] = f.get(key) is not None and f[key] >= thr[k] and thr[k] > 0
    return agg, rec, thr


def _nb_r(mu, y):
    """Rozrzut (r) rozkładu ujemnego dwumianowego metodą momentów; duże r = prawie Poisson."""
    import numpy as np
    mu, y = np.asarray(mu, float), np.asarray(y, float)
    ex = float(np.mean((y - mu) ** 2 - mu))
    m2 = float(np.mean(mu ** 2))
    if ex <= 0:
        return 500.0
    return max(0.8, min(500.0, m2 / ex))


def _pow_fit(mu, n):
    """Poisson z μ_kal = a·μ^b – największa wiarygodność po siatce b (a liczone dokładnie)."""
    import numpy as np
    best = None
    for b in np.arange(0.2, 1.31, 0.05):
        mb = np.maximum(mu, 1e-4) ** b
        a = float(n.sum() / mb.sum()) if mb.sum() else 1.0
        ll = float(np.sum(n * np.log(max(a, 1e-9) * mb) - a * mb))
        if best is None or ll > best[0]:
            best = (ll, a, float(b))
    return best[1], best[2]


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
    # kary 2 min w meczu: skala + rozrzut; 5 i 10 min: μ = a·μ^b (rzadkie, jak bójki)
    mu = np.array([p["gmin"] for p, g, f in rec]); y = np.array([g["H"][1] - g["H"][3] + g["A"][1] - g["A"][3] for p, g, f in rec], float)
    a = float(y.sum() / mu.sum()) if mu.sum() else 1.0
    cal["gmin"] = {"a": round(a, 4), "r": round(_nb_r(a * mu, y), 2), "n": len(rec)}
    for k, i in (("gmaj", 3), ("gmis", 4)):
        # szansa, że w meczu w ogóle będzie kara 5 / 10 min: P = 1 − e^(−a·μ^b); 2+ i 3+ z historii
        # („jeśli już jest, to ile”) – kary te przychodzą seriami (bójka = 2 majory naraz)
        mu = np.array([p[k] for p, g, f in rec]); y = np.array([g["H"][i] + g["A"][i] for p, g, f in rec], float)
        a, b = _pow_fit(mu, (y > 0).astype(float))
        mb, target = np.maximum(mu, 1e-4) ** b, float((y > 0).mean())
        lo, hi = a * 0.5, a * 3.0                     # dociągnięcie skali tak, by średnia szansa = częstość w danych
        for _ in range(40):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if (1 - np.exp(-mid * mb)).mean() < target else (lo, mid)
        a = (lo + hi) / 2
        p1 = 1 - np.exp(-a * mb)
        any_ = max(1.0, float((y >= 1).sum()))
        c2, c3 = float((y >= 2).sum()) / any_, float((y >= 3).sum()) / any_
        bins = []
        for lo, hi in ((0, 0.15), (0.15, 0.2), (0.2, 0.25), (0.25, 0.3), (0.3, 1.01)):
            m = (p1 >= lo) & (p1 < hi)
            if m.sum() >= 40:
                bins.append([lo, hi, int(m.sum()), round(float(p1[m].mean()), 4), round(float((y[m] >= 1).mean()), 4)])
        cal[k] = {"a": round(a, 4), "b": round(b, 2), "c2": round(c2, 4), "c3": round(c3, 4), "n": len(rec),
                  "pred1": round(float(p1.mean()), 4), "act1": round(float((y >= 1).mean()), 4), "bins": bins}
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
    # okoliczności: najpierw surowy wskaźnik wynik / prognoza, potem „dopasowanie po kolei” (2 przejścia):
    # mnożnik wchodzi do prognozy tylko, gdy efekt jest wyraźny (poza ±1,96 błędu) – nakładające się okoliczności
    # (np. dywizja i zacięta walka w dywizji) nie liczą się podwójnie
    fams = {
        "pim": (np.array([fam["gpim"](g) for p, g, f in rec], float) / 2, cal["gpim"]["a"] * np.array([p["gpim"] for p, g, f in rec]) / 2),
        "pen": (np.array([g["H"][1] - g["H"][3] + g["A"][1] - g["A"][3] for p, g, f in rec], float), cal["gmin"]["a"] * np.array([p["gmin"] for p, g, f in rec])),
    }
    lam_f = a * np.maximum(mu, 1e-4) ** b
    F = {k: np.array([bool(f.get(k)) for p, g, f in rec]) for k in FLAG_LAB}
    adj = {k: np.ones(len(rec)) for k in ("pim", "pen", "fight")}
    mult = {k: {"pim": 1.0, "pen": 1.0, "fight": 1.0} for k in FLAG_LAB}
    raw = {}
    for it in range(2):
        for k in FLAG_LAB:
            m = F[k]
            n = int(m.sum())
            if n < 40:
                continue
            for fk in ("pim", "pen", "fight"):
                if fk == "fight":
                    yy = y[m]; pp = (1 - np.exp(-lam_f * adj["fight"]))[m]
                else:
                    yy = fams[fk][0][m]; pp = (fams[fk][1] * adj[fk])[m]
                sy, sp = float(yy.sum()), float(pp.sum())
                if sp <= 0 or sy <= 0:
                    continue
                ratio, se = sy / sp, 1 / math.sqrt(sy)
                if it == 0:
                    raw.setdefault(k, {})[fk] = (round(ratio, 3), round(se, 3), round(float(pp.mean()), 4), round(float(yy.mean()), 4))
                if n >= 80 and abs(ratio - 1) > CTX_Z * se:
                    # ściągnięcie do 1 proporcjonalne do niepewności (przy granicy przypadku mnożnik jest skromniejszy)
                    shr = 1 - (se / abs(ratio - 1)) ** 2
                    new = min(1.3, max(0.8, mult[k][fk] * (1 + (ratio - 1) * shr)))
                    adj[fk][m] *= new / mult[k][fk]
                    mult[k][fk] = new
    ctx = []
    for k, lab in FLAG_LAB.items():
        n = int(F[k].sum())
        r_ = raw.get(k)
        if n < 40 or not r_:
            ctx.append({"k": k, "lab": lab, "n": n})
            continue
        e = {"k": k, "lab": lab, "n": n, "m": {fk: round(v, 3) for fk, v in mult[k].items()}}
        for fk, (rt, se, pm, am) in r_.items():
            e[fk] = rt; e["se_" + fk] = round(CTX_Z * se, 2)
            if fk == "fight":
                e["fight_pred"], e["fight_act"] = pm, am
        e["se"] = e.get("se_fight", 0)
        ctx.append(e)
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
def build(http, rows, games, day, season, live_season, store_path: Path, workers=6, mot=None,
          legacy: Path | None = None, stand_path: Path | None = None):
    """Dane zakładki „Kary” – None, gdy brak danych."""
    store = update_store(http, store_path, [season - 10001, season], live_season, workers, legacy)
    if not store:
        return None
    standings = {}
    try:
        standings = update_standings(http, stand_path or store_path.with_name("pen_standings.json"),
                                     [g["d"] for g in store.values() if g.get("t") == 2] + [day.isoformat()])
    except Exception as e:
        print(f"  ! kary: tabela historyczna niedostępna: {e}")
    agg, rec, THR = walk_forward(store, season, standings)
    cal = calibrate(rec)
    if cal:
        cal["thr"] = THR
        for x in cal.get("ctx", []):
            if x["k"] == "enf" and "enf" in THR:
                x["lab"] = f"w składach {THR['enf']}+ zawodników z bójkami w 2 sezonach (górna ćwiartka meczów)"
            if x["k"] == "hits" and "hits" in THR:
                x["lab"] = f"fizyczne drużyny – hity ≥ ×{THR['hits']:.2f} średniej (górna ćwiartka meczów)".replace(".", ",")
    MULT = {x["k"]: x["m"] for x in (cal or {}).get("ctx", []) if x.get("m")}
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
    active, roster = {}, {}
    for r in rows:
        if not r.get("inactive"):
            active.setdefault(r["team"], []).append(r)
            roster.setdefault(r["team"], []).append(r["id"])
    out_games = []
    lg_pim = agg2.lavg("pim") * 2
    for g in games:
        h, a = g["homeTeam"]["abbrev"], g["awayTeam"]["abbrev"]
        p = agg2.predict(h, a)
        if not p:
            continue
        mg = (mot or {}).get("games", {}).get(str(g["id"]), {}) if mot else {}
        fl, hist, info = flags(agg2, h, a, day.isoformat(), mg.get("div") if mg else same_div(h, a),
                               standings.get(day.isoformat()), roster)
        if "enf" in THR:
            fl["enf"] = (info.get("enf_n") or 0) >= THR["enf"] and THR["enf"] > 0
        if "hits" in THR:
            fl["hits"] = (info.get("hits") or 0) >= THR["hits"] and THR["hits"] > 0
        # mnożniki z okoliczności, które kalibracja uznała za wyraźne
        mp = {"pim": 1.0, "pen": 1.0, "fight": 1.0}
        applied = []
        for k, on in fl.items():
            if on and k in MULT:
                used = {fk: v for fk, v in MULT[k].items() if abs(v - 1) >= 0.005}
                if used:
                    applied.append([k, used])
                    for fk, v in used.items():
                        mp[fk] *= v
        mp = {k: min(1.4, max(0.75, v)) for k, v in mp.items()}
        for k in ("gpim", "pim_h", "pim_a"):
            p[k] *= mp["pim"]
        for k in ("gpen", "gmin", "pen_h", "pen_a", "pp_h", "pp_a"):
            p[k] *= mp["pen"]
        p["fight"] *= mp["fight"] ** (1 / max(0.2, (cal or {}).get("fight", {}).get("b", 1.0)))   # po potędze b = ×mnożnik
        p["gmaj"] *= mp["fight"] ** (1 / max(0.2, (cal or {}).get("gmaj", {}).get("b", 1.0)))
        mu = {"gpim": p["gpim"] * ca("gpim"), "gpen": p["gpen"] * ca("gpen"), "gmin": p["gmin"] * ca("gmin")}
        P1 = {}
        for k in ("gmaj", "gmis"):
            c = (cal or {}).get(k, {})
            P1[k] = 1 - math.exp(-c.get("a", 1.0) * max(p[k], 1e-4) ** c.get("b", 1.0))
            cc = lambda n: (cal or {}).get(k, {}).get(n, 0.0)
            mu[k] = P1[k] * (1 + cc("c2") + cc("c3"))         # przybliżona średnia liczba kar (do tabeli)
        for k in ("pim", "pen", "pp"):
            for s in ("h", "a"):
                mu[f"{k}_{s}"] = p[f"{k}_{s}"] * ca(k)
        fc = (cal or {}).get("fight", {})
        mf = fc.get("a", 1.0) * max(p["fight"], 1e-4) ** fc.get("b", 1.0)
        pf = 1 - math.exp(-mf)
        L = {"gpim": [[x, round(pim_over(mu["gpim"], cr("gpim"), x), 4)] for x in _lines(mu["gpim"], 2, 2)],
             "gpen": [[x, round(nb_over(mu["gpen"], cr("gpen"), x), 4)] for x in _lines(mu["gpen"], 1, 1)],
             "gmin": [[x, round(nb_over(mu["gmin"], cr("gmin"), x), 4)] for x in _lines(mu["gmin"], 1, 1)],
             "gmaj": [[0.5, round(P1["gmaj"], 4)], [1.5, round(P1["gmaj"] * (cal or {}).get("gmaj", {}).get("c2", 0.9), 4)],
                      [2.5, round(P1["gmaj"] * (cal or {}).get("gmaj", {}).get("c3", 0.1), 4)]],
             "gmis": [[0.5, round(P1["gmis"], 4)], [1.5, round(P1["gmis"] * (cal or {}).get("gmis", {}).get("c2", 0.4), 4)]]}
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
        nm = {}
        for x in store.values():
            nm.update(x.get("N") or {})
        fpairs = [[nm.get(str(x), str(x)), nm.get(str(y), str(y)), d] for x, y, d in info.get("fpairs", [])]
        info2 = {k: v for k, v in info.items() if k != "fpairs"}
        info2["fpairs"] = fpairs
        out_games.append({"id": g["id"], "h": h, "a": a, "mu": {k: round(v, 2) for k, v in mu.items()},
                          "fight": round(pf, 4), "h2h_f": round(p["h2h"], 3), "lines": L, "flags": fl,
                          "info": info2, "adj": applied, "mp": {k: round(v, 3) for k, v in mp.items()},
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
                   "fight": round(agg2.lavg("f"), 4), "min": round(agg2.lavg("min") * 2, 2),
                   "maj": round(agg2.lavg("maj"), 3), "mis": round(agg2.lavg("mis"), 3)}}
