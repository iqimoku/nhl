# -*- coding: utf-8 -*-
"""
Gwiazdy: wyścigi o trofea (liderzy sezonu wg kategorii i pozycji), pościg za rekordami sezonu,
„dziś może wyprzedzić X na liście wszech czasów” i bramkarze na kontraktach debiutanckich (bonusy „A”).

Źródła: API statystyk NHL (skater/summary, goalie/summary – sezon i suma kariery), terminarz/tabela, składy.
Prognoza na koniec sezonu: obecny dorobek + tempo na mecz × pozostałe mecze drużyny × odsetek meczów, które gra.
"""
from __future__ import annotations

import datetime as dt
import math
from urllib.parse import quote

STATS = "https://api.nhle.com/stats/rest/en"
API = "https://api-web.nhle.com/v1"
TOP = 5

# rekordy sezonu zasadniczego NHL (stan wiedzy: koniec sezonu 2025/26)
RECORDS = [
    {"key": "p", "title": "Punkty w sezonie", "holder": "Wayne Gretzky", "val": 215, "season": "1985/86", "pool": "all"},
    {"key": "g", "title": "Gole w sezonie", "holder": "Wayne Gretzky", "val": 92, "season": "1981/82", "pool": "all"},
    {"key": "a", "title": "Asysty w sezonie", "holder": "Wayne Gretzky", "val": 163, "season": "1985/86", "pool": "all"},
    {"key": "p", "title": "Punkty obrońcy", "holder": "Bobby Orr", "val": 139, "season": "1970/71", "pool": "D"},
    {"key": "g", "title": "Gole obrońcy", "holder": "Paul Coffey", "val": 48, "season": "1985/86", "pool": "D"},
    {"key": "p", "title": "Punkty debiutanta", "holder": "Teemu Selänne", "val": 132, "season": "1992/93", "pool": "rookie"},
    {"key": "g", "title": "Gole debiutanta", "holder": "Teemu Selänne", "val": 76, "season": "1992/93", "pool": "rookie"},
    {"key": "w", "title": "Zwycięstwa bramkarza", "holder": "M. Brodeur / B. Holtby", "val": 48, "season": "2006/07, 2015/16", "pool": "G"},
    {"key": "so", "title": "Shutouty (era nowożytna)", "holder": "Tony Esposito", "val": 15, "season": "1969/70", "pool": "G",
     "note": "rekord wszech czasów: 22 – George Hainsworth (1928/29)"},
]
STREAK_RECORD = 51          # Gretzky 1983/84 – mecze z punktem z rzędu (od startu sezonu)
GRETZKY_ID = 8447400
NEED_ALLTIME = {"points": 3, "goals": 2, "assists": 3}
ELC_GOALIE_AGE = 25


def _q(s):
    return quote(s, safe="")


def _pages(http, base, ttl, cap=2000):
    out, start = [], 0
    while start < cap:
        data = http.get(f"{base}&start={start}&limit=100", ttl_hours=ttl) or {}
        rows = data.get("data", []) or []
        out += rows
        start += 100
        if len(rows) < 100 or start >= int(data.get("total") or 0):
            break
    return out


def _team(v):
    s = str(v or "")
    return s.split(",")[-1].strip() if s else ""


def skaters(http, season: int, rookie=False):
    exp = f"seasonId={season} and gameTypeId=2" + (' and isRookie="1"' if rookie else "")
    sort = _q('[{"property":"points","direction":"DESC"},{"property":"goals","direction":"DESC"}]')
    rows = _pages(http, f"{STATS}/skater/summary?isAggregate=false&isGame=false&sort={sort}&cayenneExp={_q(exp)}", 6.0)
    return [{"id": r.get("playerId"), "name": r.get("skaterFullName") or "", "team": _team(r.get("teamAbbrevs")),
             "pos": r.get("positionCode") or "", "gp": int(r.get("gamesPlayed") or 0), "g": int(r.get("goals") or 0),
             "a": int(r.get("assists") or 0), "p": int(r.get("points") or 0)} for r in rows if r.get("playerId")]


def goalies(http, season: int):
    exp = f"seasonId={season} and gameTypeId=2"
    sort = _q('[{"property":"wins","direction":"DESC"}]')
    rows = _pages(http, f"{STATS}/goalie/summary?isAggregate=false&isGame=false&sort={sort}&cayenneExp={_q(exp)}", 6.0)
    out = []
    for r in rows:
        if not r.get("playerId"):
            continue
        toi = r.get("timeOnIce")
        out.append({"id": r["playerId"], "name": r.get("goalieFullName") or "", "team": _team(r.get("teamAbbrevs")),
                    "gp": int(r.get("gamesPlayed") or 0), "gs": int(r.get("gamesStarted") or 0),
                    "w": int(r.get("wins") or 0), "so": int(r.get("shutouts") or 0),
                    "sv": float(r.get("savePct") or 0), "gaa": float(r.get("goalsAgainstAverage") or 0),
                    "min": round(float(toi) / 60) if isinstance(toi, (int, float)) else None})
    return out


def alltime(http, season: int, prop: str, top=250):
    exp = f"gameTypeId=2 and seasonId>=19171918 and seasonId<={season}"
    sort = _q(f'[{{"property":"{prop}","direction":"DESC"}}]')
    rows = _pages(http, f"{STATS}/skater/summary?isAggregate=true&isGame=false&sort={sort}&cayenneExp={_q(exp)}", 20.0, cap=top)
    return [{"id": r.get("playerId"), "name": r.get("skaterFullName") or "", "val": int(r.get(prop) or 0)} for r in rows]


def _proj(val, gp, team_gp, total):
    if not gp or not team_gp:
        return val
    share = min(1.0, gp / team_gp)
    return round(val + val / gp * max(0, total - team_gp) * share, 1)


def cum_log(http, pid, season):
    data = http.get(f"{API}/player/{pid}/game-log/{season}/2", ttl_hours=6.0 if season >= 20262027 else None) or {}
    games = sorted(data.get("gameLog", []) or [], key=lambda g: g.get("gameDate", ""))
    tot, out = 0, []
    for g in games:
        tot += int(g.get("points") or (int(g.get("goals") or 0) + int(g.get("assists") or 0)))
        out.append(tot)
    return out


def milestones(sk, lists):
    """Kamienie milowe listy wszech czasów: wejście do top 10 i awans na miejsca 5…1 (w tym lub przyszłym sezonie)."""
    passing = []
    active = {x["id"]: x for x in sk}
    for prop, k in (("points", "p"), ("goals", "g"), ("assists", "a")):
        lst = lists.get(prop) or []
        for i, x in enumerate(lst):
            me = active.get(x["id"])
            if not me or i == 0:
                continue
            rank = i + 1
            if rank > 10:
                tgt_i, kind = 9, "top10"                          # cel: 10. miejsce
            elif rank <= 6:
                tgt_i, kind = i - 1, "top5"                       # cel: miejsce wyżej (5., 4., 3., 2., 1.)
            else:
                continue                                          # 7.–10.: przesuwanie się w dziesiątce pomijamy
            above = lst[tgt_i]
            need = above["val"] - x["val"] + 1                    # tyle, by wyprzedzić (remis = need-1)
            if need <= 0:
                continue
            rate = me[k] / me["gp"] if me.get("gp") else 0.0
            rem = max(0.0, me["proj"][k] - me[k])                 # prognoza: ile jeszcze w tym sezonie
            eta = math.ceil(need / rate) if rate > 0 else None
            when = "season" if need <= rem else ("next" if need <= rem + 84 * rate else None)
            if not when:
                continue
            passing.append({"id": x["id"], "name": x["name"], "team": me["team"], "k": k, "kind": kind,
                            "rank": rank, "target": tgt_i + 1, "val": x["val"], "next": above["name"],
                            "next_val": above["val"], "need": need, "rem": round(rem, 1), "eta": eta, "when": when})
    return passing


def build(http, day: dt.date, season: int, team_gp: dict, total_games: int, quiet=False):
    sk = skaters(http, season)
    if not sk:
        return None
    try:
        rk = skaters(http, season, rookie=True)
    except Exception:
        rk = []
    try:
        gl = goalies(http, season)
    except Exception:
        gl = []
    tg = lambda t: team_gp.get(t) or max([x["gp"] for x in sk if x["team"] == t] or [0])
    for x in sk + rk:
        x["proj"] = {k: _proj(x[k], x["gp"], tg(x["team"]), total_games) for k in ("g", "a", "p")}
    for x in gl:
        x["proj"] = {k: _proj(x[k], x["gp"], tg(x["team"]), total_games) for k in ("w", "so")}

    def top(pool, k, n=TOP):
        return [dict(x, val=x[k], pj=x["proj"][k]) for x in sorted(pool, key=lambda x: (-x[k], x["gp"]))[:n]]

    fw_c = [x for x in sk if x["pos"] == "C"]
    fw_w = [x for x in sk if x["pos"] in ("L", "R")]
    dd = [x for x in sk if x["pos"] == "D"]
    avg_tgp = sum(team_gp.values()) / len(team_gp) if team_gp else max([x["gp"] for x in sk] or [1])
    qual = [x for x in gl if x["gp"] >= max(5, 0.35 * avg_tgp)]          # bramkarze z „pełną” próbą do median/rankingów
    races = [
        {"key": "p", "title": "Punkty (Art Ross)", "unit": "pkt", "rows": top(sk, "p")},
        {"key": "g", "title": "Gole (Rocket Richard)", "unit": "G", "rows": top(sk, "g")},
        {"key": "a", "title": "Asysty", "unit": "A", "rows": top(sk, "a")},
        {"key": "p", "title": "Obrońcy – punkty (Norris)", "unit": "pkt", "rows": top(dd, "p")},
        {"key": "p", "title": "Centrzy – punkty", "unit": "pkt", "rows": top(fw_c, "p")},
        {"key": "p", "title": "Skrzydłowi – punkty", "unit": "pkt", "rows": top(fw_w, "p")},
    ]
    if rk:
        races.append({"key": "p", "title": "Debiutanci – punkty (Calder)", "unit": "pkt", "rows": top(rk, "p")})
    if gl:
        races.append({"key": "w", "title": "Bramkarze – zwycięstwa", "unit": "W", "goalie": True,
                      "rows": [dict(x, val=x["w"], pj=x["proj"]["w"]) for x in sorted(gl, key=lambda x: -x["w"])[:TOP]]})
        races.append({"key": "so", "title": "Bramkarze – shutouty", "unit": "SO", "goalie": True,
                      "rows": [dict(x, val=x["so"], pj=x["proj"]["so"]) for x in sorted(gl, key=lambda x: (-x["so"], -x["sv"]))[:TOP]]})
        races.append({"key": "sv", "title": f"Bramkarze – skuteczność obron (min. {int(max(5, 0.35 * avg_tgp))} m.)", "unit": "%",
                      "goalie": True, "rows": [dict(x, val=x["sv"], pj=None) for x in sorted(qual, key=lambda x: -x["sv"])[:TOP]]})

    pools = {"all": sk, "D": dd, "rookie": rk, "G": gl}
    records = []
    for rec in RECORDS:
        pool = pools.get(rec["pool"]) or []
        if not pool:
            continue
        lead = max(pool, key=lambda x: (x[rec["key"]], x["proj"][rec["key"]]))   # lider = najwięcej teraz
        records.append(dict(rec, leader=lead["name"], leader_id=lead["id"], leader_team=lead["team"],
                            now=lead[rec["key"]], gp=lead["gp"], pace=lead["proj"][rec["key"]],
                            pct=round(lead["proj"][rec["key"]] / rec["val"], 3)))

    # wykres: lider punktów vs Gretzky 1985/86 (po tej samej liczbie meczów)
    chart = None
    try:
        lead = max(sk, key=lambda x: x["p"])
        cur = cum_log(http, lead["id"], season)
        gr = cum_log(http, GRETZKY_ID, 19851986)
        if cur:
            chart = {"name": lead["name"], "team": lead["team"], "cur": cur, "ref": gr[:max(len(cur) + 10, 20)] if gr else None,
                     "ref_name": "Wayne Gretzky 1985/86", "ref_rate": round(215 / 80, 3)}
    except Exception:
        chart = None

    # lista wszech czasów: liczą się tylko kamienie milowe – wejście do top 10 i awans na miejsca 5…1
    lists = {}
    for prop in ("points", "goals", "assists"):
        try:
            lists[prop] = alltime(http, season, prop, top=100)
        except Exception:
            pass
    passing = milestones(sk, lists)

    # bramkarze na kontraktach debiutanckich – kandydaci po wieku (API nie podaje kontraktów)
    elc = []
    if gl:
        ages = goalie_ages(http, sorted({x["team"] for x in gl}), day)
        med = lambda xs: sorted(xs)[len(xs) // 2] if xs else None
        m_sv, m_gaa = med([x["sv"] for x in qual]), med([x["gaa"] for x in qual])
        m_so = med([x["proj"]["so"] for x in qual])
        for x in gl:
            age = ages.get(x["id"])
            if age is None or age > ELC_GOALIE_AGE or x["gp"] < 3:
                continue
            elc.append({"id": x["id"], "name": x["name"], "team": x["team"], "age": age, "gp": x["gp"], "w": x["w"],
                        "so": x["so"], "sv": x["sv"], "gaa": x["gaa"], "min": x["min"],
                        "pw": x["proj"]["w"], "pso": x["proj"]["so"],
                        "pmin": round((x["min"] or 0) / x["gp"] * (x["gp"] + max(0, total_games - tg(x["team"])) * min(1, x["gp"] / max(1, tg(x["team"]))))) if x["min"] else None})
        elc.sort(key=lambda x: -x["gp"])
        elc_med = {"sv": m_sv, "gaa": m_gaa, "so": m_so, "n": len(qual)}
    else:
        elc_med = None
    if not quiet:
        print(f"Gwiazdy: {len(sk)} zawodników, {len(gl)} bramkarzy, rekordów {len(records)}, lista wszech czasów: {len(passing)}")
    return {"races": races, "records": records, "chart": chart, "passing": passing,
            "elc_goalies": elc[:20], "elc_med": elc_med, "total": total_games, "streak_record": STREAK_RECORD}


def goalie_ages(http, teams, day: dt.date):
    ref = dt.date(day.year if day.month >= 7 else day.year - 1, 9, 15)
    out = {}
    for t in teams:
        data = http.get(f"{API}/roster/{t}/current", ttl_hours=6.0) or {}
        for p in data.get("goalies", []) or []:
            try:
                b = dt.date.fromisoformat(p.get("birthDate", ""))
            except ValueError:
                continue
            out[p.get("id")] = ref.year - b.year - ((ref.month, ref.day) < (b.month, b.day))
    return out
