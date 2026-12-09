# -*- coding: utf-8 -*-
"""
Przewagi (power play): minuty w przewadze z ostatnich meczów, PP1/PP2 i zmiana roli,
plus skuteczność przewag / osłabień drużyn.

Źródło: oficjalne API statystyk NHL (api.nhle.com/stats/rest), raport „powerplay” per mecz (isGame=true).
Jeśli API zwróci coś nieoczekiwanego – sekcja po prostu się nie pojawia (raport działa dalej).

PP1 wyznaczamy z danych: w danym meczu zawodnik ma >= 60% czasu w przewadze najbardziej
„przewagowego” kolegi z drużyny (ten ≈ cały czas przewag drużyny). Bez oficjalnych składów formacji.
"""
from __future__ import annotations

import datetime as dt
import re
from urllib.parse import quote

STATS = "https://api.nhle.com/stats/rest/en"
API = "https://api-web.nhle.com/v1"
LOOKBACK_DAYS = 30          # z ilu dni pobieramy minuty w przewadze
PP1_SHARE = 0.60            # udział w czasie przewag drużyny, od którego uznajemy PP1
MIN_TEAM_PP = 60            # mecz bez przewag (< 1 min) nie mówi nic o formacji
RECENT = 5                  # „ostatnie mecze” do statusu
SORT = quote('[{"property":"ppTimeOnIce","direction":"DESC"},{"property":"playerId","direction":"ASC"}]')


def _sec(v):
    """Czas: liczba sekund albo 'mm:ss'."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.match(r"^(\d+):(\d{2})$", str(v).strip())
    return float(int(m.group(1)) * 60 + int(m.group(2))) if m else None


def _pp_field(r):
    for k in ("ppTimeOnIce", "powerPlayTimeOnIce", "ppToi", "powerPlayToi"):
        if k in r:
            return _sec(r[k])
    return None


def _pct(r):
    v = r.get("ppTimeOnIcePctPerGame")
    if not isinstance(v, (int, float)) or v <= 0:
        return None
    return v / 100 if v > 1.0 else v


def fetch_toi(http, day: dt.date, season: int):
    """Wiersze per zawodnik i mecz: (playerId, gameId, data, drużyna, sekundy w przewadze, udział albo None)."""
    since = (day - dt.timedelta(days=LOOKBACK_DAYS)).isoformat()
    exp = f'seasonId={season} and gameTypeId=2 and gameDate>="{since}" and gameDate<"{day.isoformat()}"'
    base = (f"{STATS}/skater/powerplay?isAggregate=false&isGame=true"
            f"&sort={SORT}&cayenneExp={quote(exp)}")
    out, start, total = [], 0, None
    while True:
        data = http.get(f"{base}&start={start}&limit=100", ttl_hours=4.0) or {}
        rows = data.get("data", []) or []
        total = data.get("total", total)
        for r in rows:
            pid, gid, sec = r.get("playerId"), r.get("gameId"), _pp_field(r)
            if pid is None or gid is None or sec is None:
                continue
            out.append((int(pid), int(gid), str(r.get("gameDate", ""))[:10], str(r.get("teamAbbrev") or ""), sec, _pct(r)))
        start += 100
        if not rows or (total is not None and start >= total) or start >= 20000:
            break
    return out


def team_special(http, day: dt.date, season: int):
    """{skrót: {pk, pk_rank, pp, pp_rank}} – ranking 1 = najlepszy w lidze."""
    st = http.get(f"{API}/standings/{(day - dt.timedelta(days=1)).isoformat()}", ttl_hours=6.0) or {}
    names = {}
    for r in st.get("standings", []) or []:
        nm = (r.get("teamName") or {}).get("default", "") if isinstance(r.get("teamName"), dict) else r.get("teamName", "")
        ab = (r.get("teamAbbrev") or {}).get("default", "") if isinstance(r.get("teamAbbrev"), dict) else r.get("teamAbbrev", "")
        if nm and ab:
            names[nm.lower()] = ab
    data = http.get(f"{STATS}/team/summary?cayenneExp={quote(f'seasonId={season} and gameTypeId=2')}", ttl_hours=6.0) or {}
    res = {}
    for r in data.get("data", []) or []:
        ab = names.get(str(r.get("teamFullName", "")).lower())
        pk, ppv = r.get("penaltyKillPct"), r.get("powerPlayPct")
        if ab and isinstance(pk, (int, float)) and isinstance(ppv, (int, float)):
            res[ab] = {"pk": round(pk, 4), "pp": round(ppv, 4)}
    for key in ("pk", "pp"):
        for i, ab in enumerate(sorted(res, key=lambda t: -res[t][key]), 1):
            res[ab][key + "_rank"] = i
    return res


def status_of(log):
    """log: od najnowszych [(data, sek, udział, pp1)] – tylko mecze z przewagami drużyny."""
    rec = log[:RECENT]
    if not rec:
        return None
    n1 = sum(1 for x in rec if x[3])
    last2 = [x[3] for x in log[:2]]
    before = [x[3] for x in log[2:5]]
    if len(last2) == 2 and all(last2) and before and sum(before) <= len(before) / 3:
        return "up"            # awans do PP1
    if len(last2) == 2 and not any(last2) and len(before) >= 2 and sum(before) >= len(before) * 2 / 3:
        return "down"          # spadek z PP1
    if n1 * 2 > len(rec):
        return "pp1"
    avg = sum(x[1] for x in rec) / len(rec)
    return "pp2" if avg >= 30 else "none"


def enrich(http, rows, day: dt.date, season: int, quiet=False):
    """Dopisuje row['pp'] i zwraca słownik skuteczności drużyn (do meta)."""
    try:
        toi = fetch_toi(http, day, season)
    except Exception as e:
        if not quiet:
            print(f"  ! Przewagi: minuty niedostępne ({e})")
        toi = []
    team_max = {}                                   # (data, drużyna) -> najdłuższy czas w przewadze w drużynie
    mine = {}                                       # (zawodnik, data) -> sekundy
    for pid, gid, d, team, sec, pct in toi:
        team_max[(d, team)] = max(team_max.get((d, team), 0.0), sec)
        mine[(pid, d)] = sec
    n = 0
    for r in rows:
        # mecze, które zawodnik rozegrał (z jego logu) – brak w raporcie przewag = 0 s w przewadze
        log = []
        for x in r.get("f10_log") or []:
            d, team = x[0], x[2]
            tm = team_max.get((d, team), 0.0)
            if tm < MIN_TEAM_PP:
                continue                            # drużyna nie miała przewag albo brak danych o meczu
            sec = mine.get((r["id"], d), 0.0)
            share = sec / tm
            log.append((d, round(sec), round(share, 2), share >= PP1_SHARE))
        if not log or not any(x[1] for x in log):
            continue
        rec = log[:RECENT]
        prev = log[RECENT:]
        r["pp"] = {
            "st": status_of(log),
            "n1": sum(1 for x in rec if x[3]), "n": len(rec),
            "avg": round(sum(x[1] for x in rec) / len(rec)),
            "avg_prev": round(sum(x[1] for x in prev) / len(prev)) if prev else None,
            "log": [[x[0], x[1], x[2], int(x[3])] for x in log],
        }
        n += 1
    try:
        teams = team_special(http, day, season)
    except Exception:
        teams = {}
    if not quiet:
        print(f"Przewagi: minuty PP dla {n} zawodników, skuteczność {len(teams)} drużyn")
    return teams
