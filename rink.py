# -*- coding: utf-8 -*-
"""
Efekt hali na liczbę strzałów celnych (SOG).

Strzały liczą ręcznie statystycy w każdej hali i od lat wiadomo, że w jednych halach wpisuje się ich
więcej, w innych mniej. Liczymy to tak (metoda „u siebie vs na wyjeździe” tej samej drużyny):
  dla drużyny T: średnia łączna SOG (obie drużyny) w meczach w hali T  /  to samo w meczach T na wyjeździe,
  normalizacja do średniej ligi = 1,00, ściągnięcie do 1,00 przy małej próbie.
Te same drużyny i bramkarze grają u siebie i na wyjeździe, więc różnica to głównie sposób liczenia w hali.

Dane: wyniki dnia z API NHL (score/{data}) – strzały obu drużyn w każdym meczu.
Do backtestu bierzemy wyłącznie sezony SPRZED sezonu dnia (bez podglądania przyszłości).
"""
from __future__ import annotations

import datetime as dt

API = "https://api-web.nhle.com/v1"
SEASONS_BACK = 3           # ile poprzednich sezonów
PRIOR_GAMES = 60           # „ściąganie” do 1,00: tyle meczów wirtualnych z czynnikiem 1,00
CLAMP = (0.85, 1.15)
_MEMO = {}


def _season_days(season: int, until: dt.date | None):
    y = season // 10000
    d, end = dt.date(y, 10, 1), dt.date(y + 1, 4, 30)
    if until:
        end = min(end, until - dt.timedelta(days=1))
    while d <= end:
        yield d
        d += dt.timedelta(days=1)


def season_games(http, season: int, until: dt.date | None = None):
    """[(gospodarz, gość, sog_gosp, sog_gość)] – zakończone mecze sezonu zasadniczego."""
    out = []
    today = dt.date.today()
    for d in _season_days(season, until):
        ttl = None if d < today - dt.timedelta(days=2) else 6.0
        data = http.get(f"{API}/score/{d.isoformat()}", ttl_hours=ttl) or {}
        for g in data.get("games", []) or []:
            if g.get("gameType") != 2 or g.get("gameState") not in ("OFF", "FINAL"):
                continue
            h, a = g.get("homeTeam") or {}, g.get("awayTeam") or {}
            if isinstance(h.get("sog"), int) and isinstance(a.get("sog"), int) and h.get("abbrev") and a.get("abbrev"):
                out.append((h["abbrev"], a["abbrev"], h["sog"], a["sog"]))
    return out


def factors(http, season: int, day: dt.date | None, include_current: bool):
    """{hala (skrót gospodarza): czynnik SOG}. include_current – dolicz bieżący sezon do dnia `day`."""
    key = (season, day.isoformat() if (include_current and day) else None)
    if key in _MEMO:
        return _MEMO[key]
    games = []
    for s in range(season - SEASONS_BACK * 10001, season, 10001):
        games += season_games(http, s)
    if include_current:
        games += season_games(http, season, day)
    home, road = {}, {}
    for h, a, sh, sa in games:
        tot = sh + sa
        home.setdefault(h, []).append(tot)
        road.setdefault(a, []).append(tot)
    raw = {}
    for t in home:
        if len(home[t]) >= 20 and len(road.get(t, [])) >= 20:
            raw[t] = (sum(home[t]) / len(home[t])) / (sum(road[t]) / len(road[t]))
    if not raw:
        _MEMO[key] = {}
        return {}
    mean = sum(raw.values()) / len(raw)
    out = {}
    for t, v in raw.items():
        n = len(home[t])
        f = (v / mean * n + 1.0 * PRIOR_GAMES) / (n + PRIOR_GAMES)
        out[t] = round(min(CLAMP[1], max(CLAMP[0], f)), 4)
    _MEMO[key] = out
    return out


def adjust(rink: dict, arena: str, own_team: str) -> float:
    """Mnożnik SOG na dziś: hala dzisiejszego meczu względem „średniej hali” z historii zawodnika
    (połowa meczów u siebie, połowa w różnych halach na wyjeździe ≈ 1,00)."""
    if not rink:
        return 1.0
    f_today = rink.get(arena, 1.0)
    f_hist = 0.5 * rink.get(own_team, 1.0) + 0.5
    return f_today / f_hist
