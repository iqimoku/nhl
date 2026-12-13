# -*- coding: utf-8 -*-
"""
Zmęczenie i terminarz drużyny przed meczem: dni odpoczynku, mecz dzień po dniu (B2B), 3 mecze w 4 dni,
4 w 6, podróż od poprzedniego meczu (km i strefy czasowe), który to mecz wyjazdu, godzina lokalna startu.

Źródło: terminarz drużyny z API NHL (club-schedule-season). Nic tu nie zmienia procentów modelu –
backtest (sekcja ZMĘCZENIE) sprawdza, czy i o ile powinno.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from arenas import ARENAS, TZ
from places import km

API = "https://api-web.nhle.com/v1"
LONG_TRAVEL_KM = 1500
# hale wysoko nad poziomem morza (m n.p.m.) – goście grają w rzadszym powietrzu
ALTITUDE = {"COL": 1609, "UTA": 1288}
EARLY_HOUR = 15             # mecz przed 15:00 czasu lokalnego = „poranny/popołudniowy”


def _utc_offset(team, when: dt.datetime):
    z = TZ.get(team)
    if not z:
        return None
    off = when.astimezone(ZoneInfo(z)).utcoffset()
    return off.total_seconds() / 3600 if off is not None else None


def _event(g):
    """Nazwa wydarzenia specjalnego meczu (np. Winter Classic, Stadium Series, Global Series), jeśli API ją podaje."""
    ev = g.get("specialEvent") or {}
    name = ev.get("name") if isinstance(ev, dict) else None
    if isinstance(name, dict):
        name = name.get("default")
    if not name and g.get("neutralSite"):
        name = "mecz na neutralnym terenie"
    return str(name)[:80] if name else None


def team_schedule(http, team: str, season: int, live: bool):
    data = http.get(f"{API}/club-schedule-season/{team}/{season}", ttl_hours=6.0 if live else None) or {}
    out = []
    for g in data.get("games", []) or []:
        if g.get("gameType") not in (2, 3):
            continue
        h, a = (g.get("homeTeam") or {}).get("abbrev"), (g.get("awayTeam") or {}).get("abbrev")
        if not h or not a or len(g.get("gameDate", "")) != 10:
            continue
        out.append({"date": g["gameDate"], "home": h, "away": a, "utc": g.get("startTimeUTC", ""),
                    "type": g.get("gameType"), "state": g.get("gameState", ""),
                    "hs": (g.get("homeTeam") or {}).get("score"), "as": (g.get("awayTeam") or {}).get("score"),
                    "last": (g.get("gameOutcome") or {}).get("lastPeriodType", ""),
                    "event": _event(g)})
    out.sort(key=lambda x: x["date"])
    return out


def context(sched, team: str, day: dt.date):
    """Kontekst drużyny `team` przed meczem w dniu `day` (sched – jej terminarz)."""
    iso = day.isoformat()
    today = next((g for g in sched if g["date"] == iso), None)
    if not today:
        return None
    past = [g for g in sched if g["date"] < iso]
    arena = today["home"]
    home = arena == team
    d = lambda s: dt.date.fromisoformat(s)
    rest = (day - d(past[-1]["date"])).days - 1 if past else None
    n4 = sum(1 for g in past if (day - d(g["date"])).days <= 3) + 1
    n6 = sum(1 for g in past if (day - d(g["date"])).days <= 5) + 1
    km_ = tz_ = None
    if past:
        prev_arena = past[-1]["home"]
        if prev_arena in ARENAS and arena in ARENAS:
            a, b = ARENAS[prev_arena], ARENAS[arena]
            km_ = round(km(a[3], a[4], b[3], b[4]))
        try:
            t = dt.datetime.fromisoformat(today["utc"].replace("Z", "+00:00"))
            o1, o2 = _utc_offset(prev_arena, t), _utc_offset(arena, t)
            tz_ = round(o2 - o1) if o1 is not None and o2 is not None else None
        except (ValueError, AttributeError):
            pass
    # wyjazd: który to z rzędu mecz poza domem; dla meczu u siebie – ile meczów wyjazdu było tuż przed
    streak = 0
    for g in reversed(past):
        if g["home"] == team:
            break
        streak += 1
    local = None
    try:
        t = dt.datetime.fromisoformat(today["utc"].replace("Z", "+00:00"))
        if TZ.get(arena):
            local = t.astimezone(ZoneInfo(TZ[arena])).strftime("%H:%M")
    except (ValueError, AttributeError):
        pass
    return {
        "rest": rest, "b2b": rest == 0, "g3in4": n4 >= 3, "g4in6": n6 >= 4,
        "km": km_, "tz": tz_, "home": home,
        "trip": (streak + 1) if not home else 0,          # n-ty mecz wyjazdu (dziś na wyjeździe)
        "after_trip": streak if home else 0,               # pierwszy mecz u siebie po n meczach wyjazdowych
        "local": local, "early": bool(local and int(local[:2]) < EARLY_HOUR),
        "alt": ALTITUDE.get(arena),                        # wysokość hali (gość: utrudnienie, gospodarz: atut)
    }


def for_games(http, games, day: dt.date, season: int, live: bool):
    """{drużyna: kontekst} dla wszystkich drużyn z meczów dnia."""
    out = {}
    for g in games:
        for side in ("awayTeam", "homeTeam"):
            t = g[side]["abbrev"]
            try:
                out[t] = context(team_schedule(http, t, season, live), t, day)
            except Exception:
                out[t] = None
    return out


def alt_code(c):
    """Do backtestu: 2 = gość na wysokości, 1 = gospodarz na wysokości, 0 = poziom morza."""
    if not c or not c.get("alt"):
        return 0.0
    return 1.0 if c["home"] else 2.0


def code(c):
    """Kod do backtestu: 2 = B2B, 1 = 3 mecze w 4 dni (bez B2B), 0 = wypoczęta."""
    if not c:
        return 0.0
    return 2.0 if c["b2b"] else 1.0 if c["g3in4"] else 0.0
