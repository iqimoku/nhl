# -*- coding: utf-8 -*-
"""
Tabela i motywacja: sytuacja drużyn w wyścigu o playoff, loteria draftu, mecze „za 4 punkty”,
ryzyko tankowania i odpoczynku gwiazd, bilans sezonu między drużynami.

Źródło: tabela NHL na dany dzień (standings/{data}) i terminarz drużyn (fatigue.team_schedule).
Nic tu nie zmienia procentów modelu – backtest (sekcja MOTYWACJA) sprawdza, czy powinno.
"""
from __future__ import annotations

import datetime as dt

import fatigue

API = "https://api-web.nhle.com/v1"
def games_in_season(season: int) -> int:
    """Liczba meczów sezonu zasadniczego: od 2026/27 liga gra 84 mecze, wcześniej 82."""
    return 84 if season >= 20262027 else 82
RACE_PTS = 4                 # „w wyścigu”: do tylu punktów od kreski playoff
SAFE_PTS = 10                # „spokojnie w playoff”
OUT_PTS = 8                  # „poza” (ryzyko tankowania – gdy zostało niewiele meczów)
LATE_GAMES = 30              # od tylu meczów do końca liczymy „końcówkę” (≈ okno transferowe)
REST_GAMES = 10              # ostatnie mecze – ryzyko oszczędzania gwiazd
# szanse w 1. losowaniu loterii (miejsce od końca tabeli: 1 = najgorsza drużyna)
LOTTERY = [18.5, 13.5, 11.5, 9.5, 8.5, 7.5, 6.5, 6.0, 5.0, 3.5, 3.0, 2.5, 2.0, 1.5, 0.5, 0.5]


def _nm(v):
    return (v or {}).get("default", "") if isinstance(v, dict) else (v or "")


def standings(http, day: dt.date, live: bool):
    """Tabela przed meczami dnia `day`."""
    ttl = 3.0 if live else None
    data = http.get(f"{API}/standings/{day.isoformat()}", ttl_hours=ttl) or {}
    out = []
    for r in data.get("standings", []) or []:
        ab = _nm(r.get("teamAbbrev"))
        if not ab:
            continue
        gp = int(r.get("gamesPlayed") or 0)
        pts = int(r.get("points") or 0)
        out.append({
            "t": ab, "conf": r.get("conferenceAbbrev") or _nm(r.get("conferenceName"))[:1],
            "div": r.get("divisionAbbrev") or _nm(r.get("divisionName"))[:1],
            "gp": gp, "pts": pts, "pp": round(pts / (2 * gp), 3) if gp else 0.0,
            "rw": int(r.get("regulationWins") or 0),
            "w": int(r.get("wins") or 0), "l": int(r.get("losses") or 0), "otl": int(r.get("otLosses") or 0),
            "l10": f'{r.get("l10Wins", 0)}-{r.get("l10Losses", 0)}-{r.get("l10OtLosses", 0)}',
            "streak": f'{r.get("streakCode") or ""}{r.get("streakCount") or ""}',
            "gd": int(r.get("goalDifferential") or 0),
            "clinch": str(r.get("clinchIndicator") or ""),
        })
    return out


def _key(t):
    return (-t["pts"], t["gp"], -t["rw"])


def table_context(rows, total_games: int = 84):
    """{drużyna: kontekst} + linie playoff konferencji."""
    ctx = {}
    lines = {}
    for conf in sorted({r["conf"] for r in rows}):
        teams = [r for r in rows if r["conf"] == conf]
        div_in = []
        for div in sorted({r["div"] for r in teams}):
            d = sorted([r for r in teams if r["div"] == div], key=_key)
            for i, r in enumerate(d, 1):
                r["div_pos"] = i
            div_in += d[:3]
        rest = sorted([r for r in teams if r not in div_in], key=_key)
        wc = rest[:2]
        outside = rest[2:]
        for i, r in enumerate(rest, 1):
            r["wc_pos"] = i
        inside = div_in + wc
        last_in = min(inside, key=lambda r: (r["pts"], -r["gp"])) if inside else None
        first_out = outside[0] if outside else None
        lines[conf] = {"last_in": last_in["t"] if last_in else None, "last_in_pts": last_in["pts"] if last_in else None,
                       "first_out": first_out["t"] if first_out else None, "first_out_pts": first_out["pts"] if first_out else None}
        for i, r in enumerate(sorted(teams, key=_key), 1):
            r["conf_pos"] = i
        for r in teams:
            r["in"] = r in inside
            ref = first_out if r["in"] else last_in
            r["gap"] = (r["pts"] - ref["pts"]) if ref else 0
            r["gih"] = (ref["gp"] - r["gp"]) if ref else 0          # mecze zaległe względem drużyny odniesienia
            r["rem"] = max(0, total_games - r["gp"])
            ctx[r["t"]] = r
    # loteria: drużyny spoza playoff od najgorszej (procent punktów)
    non = sorted([r for r in rows if not r.get("in")], key=lambda r: (r["pp"], r["pts"]))
    for i, r in enumerate(non, 1):
        r["lot"] = i
        r["lot_odds"] = LOTTERY[i - 1] if i <= len(LOTTERY) else 0.0
    for r in rows:
        r["tag"] = tag(r)
    return ctx, lines


def tag(r):
    """Etykieta sytuacji drużyny."""
    c, rem, gap = r["clinch"], r["rem"], r["gap"]
    if c == "e" or (not r["in"] and r["pts"] + 2 * rem < r["pts"] - gap):
        return "elim"                                   # wyeliminowani
    clinched = c in ("x", "y", "z", "p") or (r["in"] and gap > 2 * rem)
    if clinched and rem <= REST_GAMES:
        return "rest"                                   # pewny playoff, końcówka – ryzyko oszczędzania gwiazd
    if clinched:
        return "clinched"
    if not r["in"] and gap <= -OUT_PTS and rem <= LATE_GAMES:
        return "tank"                                   # daleko za kreską w końcówce – ryzyko „wyprzedaży”/tankowania
    if abs(gap) <= RACE_PTS:
        return "race"
    if r["in"] and gap >= SAFE_PTS:
        return "safe"
    return "in" if r["in"] else "out"


def season_series(sched, team, opp, day: dt.date):
    """Bilans sezonu `team` przeciw `opp` (przed dniem `day`) i liczba spotkań do końca (z dzisiejszym)."""
    iso = day.isoformat()
    w = l = otl = 0
    games = []
    left = 0
    for g in sched:
        if g.get("type") != 2 or opp not in (g["home"], g["away"]) or team not in (g["home"], g["away"]):
            continue
        if g["date"] >= iso:
            left += 1
            continue
        if g.get("hs") is None or g.get("as") is None:
            continue
        home = g["home"] == team
        my, th = (g["hs"], g["as"]) if home else (g["as"], g["hs"])
        extra = g.get("last") in ("OT", "SO")
        if my > th:
            w += 1
        elif extra:
            otl += 1
        else:
            l += 1
        games.append([g["date"], int(home), my, th, g.get("last") or "REG"])
    return {"w": w, "l": l, "otl": otl, "games": games, "left": left}


def for_games(http, games, day: dt.date, season: int, live: bool):
    """Kontekst dnia: {"teams": {drużyna: …}, "lines": {...}, "games": {id: {...}}}."""
    rows = standings(http, day, live)
    if not rows:
        return None
    ctx, lines = table_context(rows, games_in_season(season))
    out_games = {}
    for g in games:
        a, h = g["awayTeam"]["abbrev"], g["homeTeam"]["abbrev"]
        A, H = ctx.get(a), ctx.get(h)
        event = None
        try:
            sched = fatigue.team_schedule(http, h, season, live)
            ser = season_series(sched, h, a, day)
            event = next((x.get("event") for x in sched if x["date"] == day.isoformat() and x["away"] == a), None)
        except Exception:
            ser = None
        four = bool(A and H and A["conf"] == H["conf"] and abs(A["gap"]) <= RACE_PTS + 2 and abs(H["gap"]) <= RACE_PTS + 2
                    and abs(A["pts"] - H["pts"]) <= 4)
        out_games[str(g["id"])] = {
            "away": a, "home": h,
            "div": bool(A and H and A["div"] == H["div"]), "conf": bool(A and H and A["conf"] == H["conf"]),
            "four": four, "series": ser,            # bilans z perspektywy gospodarza
            "event": event,
        }
    keep = ("t", "conf", "div", "gp", "pts", "pp", "rw", "w", "l", "otl", "l10", "streak", "gd", "clinch", "div_pos",
            "wc_pos", "conf_pos", "in", "gap", "gih", "rem", "lot", "lot_odds", "tag")
    teams = {t: {k: r.get(k) for k in keep if k in r} for t, r in ctx.items()}
    return {"teams": teams, "lines": lines, "games": out_games}


def code(mot, team):
    """Do backtestu: 3 = pewny playoff w końcówce (odpoczynek), 2 = tank, 1 = wyścig w końcówce, 0 = reszta."""
    t = ((mot or {}).get("teams") or {}).get(team)
    if not t:
        return 0.0
    if t["tag"] == "rest":
        return 3.0
    if t["tag"] in ("tank", "elim"):
        return 2.0
    if t["tag"] == "race" and t["rem"] <= LATE_GAMES:
        return 1.0
    return 0.0
