#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NHL – model szans zawodników na: gol, asysta, punkt (G+A), strzały.

Dane: oficjalne API NHL (api-web.nhle.com + api.nhle.com/stats).
Model: rozkład Poissona. Oczekiwana liczba zdarzeń (lambda) =
    tempo zawodnika na 60 min (3 poprzednie sezony + bieżący, ważone)
  x oczekiwany czas na lodzie
  x siła defensywna rywala (gole / strzały tracone vs średnia ligi)
  x mecz u siebie / na wyjeździe
  x korekta H2H (historia zawodnika przeciwko temu rywalowi, mocno "ściągnięta" do 1.0)

Użycie:
  python nhl_model.py                         # mecze z dzisiejszej daty (czas polski)
  python nhl_model.py --date 2026-10-24       # konkretny dzień
  python nhl_model.py --backtest 2025-11-01 2026-03-31   # sprawdzenie trafności na historii
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import re
import sys
import threading
import time
import unicodedata
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import calib
import goalies as goalie_mod
import special
import places
import pp as pp_mod
import fatigue
import rink as rink_mod
import motivation
import playoff_sim
import history as history_mod
import stars as stars_mod
import totals as totals_mod
import lineup as lineup_mod
import penalties as pen_mod
import teamage as age_mod
import blown as blown_mod
import streaks as streaks_mod

try:
    import requests
except ImportError:  # pragma: no cover
    sys.exit("Brak biblioteki 'requests'. Zainstaluj: pip install -r requirements.txt")

try:
    from zoneinfo import ZoneInfo
    TZ_PL = ZoneInfo("Europe/Warsaw")
except Exception:  # brak tzdata na Windows
    TZ_PL = dt.timezone(dt.timedelta(hours=1), "CET")

API = "https://api-web.nhle.com/v1"
STATS = "https://api.nhle.com/stats/rest/en"

# ---------------------------------------------------------------- parametry modelu
SEASON_WEIGHTS = [1.00, 0.70, 0.45, 0.30]   # tempo zawodnika: bieżący sezon, -1, -2, -3
TEAM_H2H_SEASONS = 20                        # H2H drużyn: bieżący + 19 poprzednich sezonów
H2H_SEASONS = 6                              # historia przeciw rywalowi: bieżący + 5 poprzednich sezonów
RATE_SEASONS = len(SEASON_WEIGHTS)
FORM_GAMES = 10                              # ostatnie N meczów dostaje dodatkową wagę
FORM_BOOST = 1.5
PRIOR_MINUTES = 250.0                        # "wirtualne" minuty średniego gracza (stabilizacja małych prób)
PRIOR_RATE_60 = {                            # średnie tempo na 60 min wg pozycji
    "F": {"g": 0.80, "a": 1.10, "p": 1.90, "s": 7.2},
    "D": {"g": 0.25, "a": 0.85, "p": 1.10, "s": 4.6},
}
PRIOR_TOI = {"F": 14.5, "D": 19.0}
HOME_FACTOR = {True: 1.03, False: 0.97}
OPP_SHRINK_GP = 15                           # ile meczów rywala potrzeba, by jego bieżąca forma "ważyła" 50%
H2H_PSEUDO = {"g": 1.5, "a": 1.5, "p": 2.5, "s": 8.0}
H2H_CLAMP = (0.80, 1.25)
MARKETS = ("g", "a", "p", "s")
SHOT_MODEL_WEIGHT = 0.70                     # gole: 70% ze strzałów × skuteczność, 30% z samych goli
SH_PRIOR = {"F": 0.105, "D": 0.050}          # typowa skuteczność strzałów wg pozycji
SH_PRIOR_SHOTS = 120                         # "wirtualne" strzały do wygładzenia skuteczności
LUCK_GAMES = 15                              # okno wskaźnika pech / fart
CALIB = None                                 # kalibracja z backtestu (calibration.json), ładowana w main()
KEEP_DAYS = 3                                # archiwum raportów: dziś + 2 dni wstecz
LAST_GOALIES = {}
LAST_RCHG = None                             # zmiany w składach od poprzedniej aktualizacji
LAST_TEAM_H2H = {}                           # H2H drużyn dla meczów dnia (do raportu)                            # bramkarze z ostatniego analyse_day (do raportu)


# ---------------------------------------------------------------- HTTP + cache
_NOFETCH = object()


class Http:
    def __init__(self, cache_dir: Path):
        self.cache = Path(cache_dir)
        self.cache.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()

    def _session(self):
        s = getattr(self._local, "s", None)
        if s is None:
            s = requests.Session()
            s.headers["User-Agent"] = "nhl-player-model/1.0"
            self._local.s = s
        return s

    def get(self, url: str, ttl_hours: float | None = 3.0, store: bool = True):
        """ttl_hours=None -> cache na zawsze (zakończone sezony); store=False -> bez zapisu (duże odpowiedzi,
        które i tak streszczamy we własnym pliku)."""
        p = self.cache / (hashlib.sha1(url.encode()).hexdigest() + ".json")
        if p.exists():
            age_h = (time.time() - p.stat().st_mtime) / 3600
            if ttl_hours is None or age_h < ttl_hours:
                try:
                    return json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    pass
        last_err, data = None, _NOFETCH
        for attempt in range(5):
            try:
                r = self._session().get(url, timeout=25)
            except requests.RequestException as e:
                last_err = e
                time.sleep(1.5 * (attempt + 1))
                continue
            if r.status_code == 404:
                data = None
                break
            if r.status_code in (429, 500, 502, 503, 504):
                last_err = f"HTTP {r.status_code}"
                time.sleep(2.0 * (attempt + 1))
                continue
            if r.status_code >= 400:
                last_err = f"HTTP {r.status_code}"
                break
            try:
                data = r.json()
            except ValueError:
                last_err = "odpowiedź nie jest JSON-em"
                time.sleep(1.5 * (attempt + 1))
                continue
            break
        if data is _NOFETCH:
            # serwer nie odpowiada albo odmawia: starsza kopia z cache jest lepsza niż pusta sekcja
            if p.exists():
                try:
                    old = json.loads(p.read_text(encoding="utf-8"))
                    print(f"  ! {url[:100]} – {last_err}; używam kopii z cache sprzed "
                          f"{(time.time() - p.stat().st_mtime) / 3600:.0f} h", file=sys.stderr)
                    return old
                except Exception:
                    pass
            raise RuntimeError(f"Nie udało się pobrać {url}: {last_err}")
        if store:
            p.write_text(json.dumps(data), encoding="utf-8")
        return data


# ---------------------------------------------------------------- pomocnicze
def season_of(d: dt.date) -> int:
    y = d.year if d.month >= 8 else d.year - 1
    return y * 10000 + (y + 1)


def season_minus(season: int, k: int) -> int:
    y = season // 10000 - k
    return y * 10000 + (y + 1)


def season_label(season: int) -> str:
    return f"{season // 10000}/{str(season % 10000)[2:]}"


def parse_toi(s) -> float:
    if not s or not isinstance(s, str) or ":" not in s:
        return 0.0
    m, sec = s.split(":")[:2]
    try:
        return int(m) + int(sec) / 60.0
    except ValueError:
        return 0.0


def norm_name(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return " ".join(s.lower().replace(".", "").split())


def nm(obj, key="default"):
    if isinstance(obj, dict):
        return obj.get(key) or next(iter(obj.values()), "")
    return obj or ""


def pois_ge(lam: float, k: int) -> float:
    """P(X >= k) dla Poissona."""
    if lam <= 0:
        return 0.0
    term, cdf = math.exp(-lam), 0.0
    for i in range(k):
        if i > 0:
            term *= lam / i
        cdf += term
    return max(0.0, min(1.0, 1.0 - cdf))


# ---------------------------------------------------------------- pobieranie danych
TEAM_RE = re.compile(r"^[A-Z]{2,3}$")
IMG_PREFIX = "https://assets.nhle.com/"


def safe_team(t) -> bool:
    return isinstance(t, str) and bool(TEAM_RE.match(t))


def safe_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def next_game_day(http: Http, day: dt.date):
    """Najbliższy dzień z meczami NHL po `day` (z tygodniowego terminarza API), albo None."""
    for k in range(2):  # ten tydzień i następny
        probe = day + dt.timedelta(days=7 * k)
        data = http.get(f"{API}/schedule/{probe.isoformat()}", ttl_hours=1.0) or {}
        for wk in data.get("gameWeek", []) or []:
            d = wk.get("date", "")
            if d > day.isoformat() and any(g.get("gameType") in (2, 3) for g in wk.get("games", []) or []):
                return d
    return None


RESULT_DAYS_BACK = 2        # rozliczamy mecze z 1–2 dni wstecz (późne mecze kończą się nad ranem czasu PL)
RESULT_KEEP_DAYS = 10       # ile dni wyników trzymać w repozytorium


def game_results(http: Http, day: dt.date):
    """Wyniki zawodników z meczów danego dnia: {playerId: [G, A, PKT, SOG]} + które mecze są zakończone.
    Dane z boxscore oficjalnego API NHL; nieznany format -> mecz pomijany (zostaje „czeka”)."""
    games = get_schedule(http, day)
    out = {"date": day.isoformat(), "games": {}, "players": {}}
    for g in games:
        gid = g["id"]
        try:
            box = http.get(f"{API}/gamecenter/{gid}/boxscore", ttl_hours=0.5) or {}
        except Exception:
            continue
        final = box.get("gameState") in ("OFF", "FINAL")
        out["games"][str(gid)] = {"final": final, "teams": [g["awayTeam"]["abbrev"], g["homeTeam"]["abbrev"]]}
        if not final:
            continue
        pbg = box.get("playerByGameStats") or {}
        for side in ("awayTeam", "homeTeam"):
            for grp in ("forwards", "defense", "defensemen"):
                for p in (pbg.get(side) or {}).get(grp, []) or []:
                    pid = safe_int(p.get("playerId"))
                    if pid is None:
                        continue
                    goals, assists = safe_int(p.get("goals")) or 0, safe_int(p.get("assists")) or 0
                    sog = safe_int(p.get("sog") if p.get("sog") is not None else p.get("shots")) or 0
                    out["players"][str(pid)] = [goals, assists, goals + assists, sog]
    # totale meczów (gole, strzały, 1. tercja) – do rozliczania typów z zakładki Totale
    try:
        out["tot"] = {gid: v for gid, v in totals_mod.actuals(http, day, ttl=0.5).items() if v["final"]}
    except Exception:
        pass
    return out


def write_results(http: Http, site: Path, day: dt.date):
    """docs/results/RRRR-MM-DD.json – do automatycznego rozliczania typów z kuponu."""
    rdir = site / "results"
    rdir.mkdir(parents=True, exist_ok=True)
    for k in range(1, RESULT_DAYS_BACK + 1):
        d = day - dt.timedelta(days=k)
        try:
            res = game_results(http, d)
        except Exception as e:
            print(f"  ! wyniki {d}: {e}", file=sys.stderr)
            continue
        if res["games"]:
            (rdir / f"{d.isoformat()}.json").write_text(json.dumps(res, separators=(",", ":")), encoding="utf-8")
    cutoff = (day - dt.timedelta(days=RESULT_KEEP_DAYS)).isoformat()
    for f in rdir.glob("*.json"):
        if f.stem < cutoff:
            f.unlink()


def write_status(site: Path, day: dt.date, n_games: int, next_day=None):
    """docs/status.json – czy automat działał i co znalazł (strona pokazuje to przy braku meczów)."""
    (site / "status.json").write_text(json.dumps({
        "generated": dt.datetime.now(TZ_PL).strftime("%Y-%m-%d %H:%M"),
        "date": day.isoformat(), "games": n_games, "next": next_day}, ensure_ascii=False), encoding="utf-8")


def get_schedule(http: Http, day: dt.date):
    data = http.get(f"{API}/schedule/{day.isoformat()}", ttl_hours=1.0) or {}
    for wk in data.get("gameWeek", []) or []:
        if wk.get("date") == day.isoformat():
            out = []
            for g in wk.get("games", []) or []:
                if g.get("gameType") not in (2, 3) or safe_int(g.get("id")) is None:
                    continue
                if not (safe_team(g.get("homeTeam", {}).get("abbrev")) and safe_team(g.get("awayTeam", {}).get("abbrev"))):
                    continue  # nieoczekiwany format danych – pomijamy mecz zamiast wstawiać go do strony
                g["id"] = safe_int(g["id"])
                out.append(g)
            return out
    return []


# przeprowadzki klubów: (do sezonu – wyłącznie, dawny skrót), od najstarszego
FRANCHISE_ALIASES = {
    "UTA": [(20142015, "PHX"), (20242025, "ARI")],   # Phoenix Coyotes -> Arizona Coyotes -> Utah
    "WPG": [(20112012, "ATL")],                      # Atlanta Thrashers -> Winnipeg Jets
}


def team_abbr_in(team: str, season: int) -> str:
    for until, old in FRANCHISE_ALIASES.get(team, []):
        if season < until:
            return old
    return team


def get_team_h2h(http: Http, home: str, away: str, seasons: list[int], live_season: int, day: dt.date):
    """Wyniki meczów home–away (sezon zasadniczy) z kilku sezonów: [data, gospodarz, gość, gole gosp., gole gościa, REG/OT/SO]."""
    out, cutoff = [], day.isoformat()
    for s in seasons:
        ttl = 6.0 if s >= live_season else None
        h_ab, a_ab = team_abbr_in(home, s), team_abbr_in(away, s)   # np. Utah grało wcześniej jako Arizona
        try:
            data = http.get(f"{API}/club-schedule-season/{h_ab}/{s}", ttl_hours=ttl) or {}
        except Exception:
            continue
        for g in data.get("games", []) or []:
            if g.get("gameType") != 2 or g.get("gameState") not in ("OFF", "FINAL"):
                continue
            h, a = g.get("homeTeam", {}), g.get("awayTeam", {})
            if {h.get("abbrev"), a.get("abbrev")} != {h_ab, a_ab} or g.get("gameDate", "") >= cutoff:
                continue
            if h.get("score") is None or a.get("score") is None:
                continue
            per = ((g.get("gameOutcome") or {}).get("lastPeriodType") or "REG").upper()
            back = {h_ab: home, a_ab: away}          # zapisujemy pod dzisiejszymi skrótami
            out.append([g["gameDate"], back[h["abbrev"]], back[a["abbrev"]], int(h["score"]), int(a["score"]), per])
    out.sort(key=lambda x: x[0], reverse=True)
    return out


def get_roster(http: Http, team: str, season: int | None):
    path = "current" if season is None else str(season)
    data = http.get(f"{API}/roster/{team}/{path}", ttl_hours=6.0) or {}
    out = []
    for grp, posg in (("forwards", "F"), ("defensemen", "D")):
        for p in data.get(grp, []) or []:
            if safe_int(p.get("id")) is None:
                continue
            out.append({
                "id": safe_int(p.get("id")),
                "name": f"{nm(p.get('firstName'))} {nm(p.get('lastName'))}".strip(),
                "num": safe_int(p.get("sweaterNumber")),
                "pos": p.get("positionCode", posg),
                "posg": posg,
                "team": team,
                "birth": p.get("birthDate", ""),
                "bplace": [nm(p.get("birthCity")), nm(p.get("birthStateProvince")), str(p.get("birthCountry") or "")[:3]],
                "img": p["headshot"] if str(p.get("headshot", "")).startswith(IMG_PREFIX) else "",
            })
    return out


def get_player_games(http: Http, pid: int, seasons: list[int], live_season: int):
    games = []
    for sidx, s in enumerate(seasons):
        ttl = 6.0 if s >= live_season else None
        data = http.get(f"{API}/player/{pid}/game-log/{s}/2", ttl_hours=ttl) or {}
        for g in data.get("gameLog", []) or []:
            toi = parse_toi(g.get("toi"))
            if toi <= 0:
                continue
            goals, assists = int(g.get("goals") or 0), int(g.get("assists") or 0)
            games.append({
                "date": g.get("gameDate", ""),
                "sidx": sidx,
                "team": g.get("teamAbbrev"),
                "opp": g.get("opponentAbbrev"),
                "home": g.get("homeRoadFlag") == "H",
                "g": goals, "a": assists, "p": goals + assists,
                "s": int(g.get("shots") or 0),
                "toi": toi,
                "ppg": int(g.get("powerPlayGoals") or 0), "ppp": int(g.get("powerPlayPoints") or 0),
            })
    games.sort(key=lambda x: x["date"])
    return games


def get_team_factors(http: Http, as_of: dt.date, season: int):
    """Współczynniki defensywne rywali: ga = gole tracone, sa = strzały tracone (1.0 = średnia ligi)."""
    live = season >= season_of(dt.date.today())

    def standings_ratio(day: dt.date, ttl):
        data = http.get(f"{API}/standings/{day.isoformat()}", ttl_hours=ttl) or {}
        rows = data.get("standings", []) or []
        tot_ga = sum(r.get("goalAgainst", 0) or 0 for r in rows)
        tot_gp = sum(r.get("gamesPlayed", 0) or 0 for r in rows)
        res, names = {}, {}
        for r in rows:
            ab = nm(r.get("teamAbbrev"))
            gp = r.get("gamesPlayed", 0) or 0
            names[norm_name(nm(r.get("teamName")))] = ab
            if gp and tot_gp and tot_ga:
                res[ab] = ((r.get("goalAgainst", 0) / gp) / (tot_ga / tot_gp), gp)
        return res, names

    def shots_ratio(s: int, names: dict, ttl):
        url = f"{STATS}/team/summary?cayenneExp=seasonId={s}%20and%20gameTypeId=2"
        try:
            data = http.get(url, ttl_hours=ttl) or {}
        except Exception:
            return {}
        rows = data.get("data", []) or []
        vals = [r.get("shotsAgainstPerGame") for r in rows if r.get("shotsAgainstPerGame")]
        if not vals:
            return {}
        avg = sum(vals) / len(vals)
        res = {}
        for r in rows:
            ab = names.get(norm_name(r.get("teamFullName", "")))
            if ab and r.get("shotsAgainstPerGame"):
                res[ab] = (r["shotsAgainstPerGame"] / avg, r.get("gamesPlayed", 0) or 0)
        return res

    prev = season_minus(season, 1)
    prev_end = dt.date(prev % 10000, 5, 1)
    cur_ga, names = standings_ratio(as_of - dt.timedelta(days=1), 3.0 if live else None)
    prev_ga, prev_names = standings_ratio(prev_end, None)
    names = {**prev_names, **names}
    cur_sa = shots_ratio(season, names, 6.0 if live else None)
    prev_sa = shots_ratio(prev, names, None)

    teams = set(cur_ga) | set(prev_ga) | set(names.values())
    out = {}
    for t in teams:
        f = {}
        for key, cur, prv in (("ga", cur_ga, prev_ga), ("sa", cur_sa, prev_sa)):
            prior = 0.5 + 0.5 * prv.get(t, (1.0, 0))[0]          # zeszły sezon, ściągnięty do średniej
            ratio, gp = cur.get(t, (prior, 0))
            f[key] = (gp * ratio + OPP_SHRINK_GP * prior) / (gp + OPP_SHRINK_GP)
        out[t] = f
    return out


# ---------------------------------------------------------------- model
def project(games, as_of: dt.date, posg: str, opp: str, is_home: bool, opp_f: dict, goalie_rel: float = 1.0):
    cutoff = as_of.isoformat()
    hist_all = [g for g in games if g["date"] < cutoff]            # do H2H (do 6 sezonów)
    hist = [g for g in hist_all if g["sidx"] < RATE_SEASONS]       # do tempa i czasu gry
    prior = PRIOR_RATE_60[posg]
    recent = hist[-FORM_GAMES:]
    recent_ids = {id(g) for g in recent}

    sums = {k: 0.0 for k in MARKETS}
    mins = wsum = 0.0
    for g in hist:
        w = SEASON_WEIGHTS[g["sidx"]] * (FORM_BOOST if id(g) in recent_ids else 1.0)
        for k in MARKETS:
            sums[k] += w * g[k]
        mins += w * g["toi"]
        wsum += w
    r60 = {k: (sums[k] + prior[k] * PRIOR_MINUTES / 60) / ((mins + PRIOR_MINUTES) / 60) for k in MARKETS}

    # Gole ze strzałów: tempo strzałów × skuteczność z całej dostępnej kariery (wygładzona do średniej pozycji).
    # Zawodnik, który strzela dużo, a ostatnio "nie wpada", dostaje uczciwie wyższą szansę – i odwrotnie.
    sh = shooting_pct(hist_all, posg)
    r60_g_raw = r60["g"]
    r60["g"] = SHOT_MODEL_WEIGHT * r60["s"] * sh + (1 - SHOT_MODEL_WEIGHT) * r60_g_raw
    r60["p"] = r60["g"] + r60["a"]

    if hist:
        toi_recent = sum(g["toi"] for g in recent) / len(recent)
        toi_weighted = mins / wsum
        n = len(hist)
        exp_toi = 0.6 * toi_recent + 0.4 * toi_weighted
        if n < 5:  # bardzo mała próba – miksuj z typowym czasem
            exp_toi = (n * exp_toi + (5 - n) * PRIOR_TOI[posg]) / 5
    else:
        exp_toi = PRIOR_TOI[posg]

    vs = [g for g in hist_all if g["opp"] == opp]
    h2h = {}
    for k in MARKETS:
        act = sum(g[k] for g in vs)
        exp = sum(r60[k] / 60 * g["toi"] for g in vs)
        c = H2H_PSEUDO[k]
        h2h[k] = min(H2H_CLAMP[1], max(H2H_CLAMP[0], (act + c) / (exp + c)))

    ha = HOME_FACTOR[is_home]
    res = {}
    for k in MARKETS:
        of_ng = opp_f.get("sa" if k == "s" else "ga", 1.0)      # obrona rywala ze „średnim” bramkarzem
        gr = 1.0 if k == "s" else goalie_rel                    # bramkarz nie zmienia liczby strzałów
        lam_ng = r60[k] / 60 * exp_toi * of_ng * ha * h2h[k]
        res[k] = {"lam": lam_ng * gr, "lam_ng": lam_ng, "r60": r60[k], "h2h_f": h2h[k],
                  "opp_f": of_ng * gr, "opp_ng": of_ng}
    res["g"]["sh"] = sh
    res["g"]["r60_raw"] = r60_g_raw
    return res, hist, vs, exp_toi


def shooting_pct(games, posg):
    g = sum(x["g"] for x in games)
    s = sum(x["s"] for x in games)
    return (g + SH_PRIOR[posg] * SH_PRIOR_SHOTS) / (s + SH_PRIOR_SHOTS)


def streaks(games):
    """Serie bez zdarzenia: bieżąca (od ostatniego meczu wstecz) i najdłuższa w dostępnej historii."""
    out = {}
    for k in ("g", "a", "p"):
        cur = 0
        for x in reversed(games):
            if x[k] > 0:
                break
            cur += 1
        best = run = 0
        for x in games:
            run = run + 1 if x[k] == 0 else 0
            best = max(best, run)
        out[k] = cur
        out[k + "_max"] = best
    s3 = 0
    for x in reversed(games):
        if x["s"] >= 3:
            break
        s3 += 1
    out["s"] = s3
    # serie Z zdarzeniem („gorąca ręka”): ile meczów z rzędu z golem / asystą / punktem / 3+ strzałami, i rekord
    for k, test in (("g", lambda x: x["g"] > 0), ("a", lambda x: x["a"] > 0),
                    ("p", lambda x: x["p"] > 0), ("s", lambda x: x["s"] >= 3)):
        cur = 0
        for x in reversed(games):
            if not test(x):
                break
            cur += 1
        best = run = 0
        for x in games:
            run = run + 1 if test(x) else 0
            best = max(best, run)
        out["hot_" + k] = cur
        out["hot_" + k + "_max"] = best
    return out


def luck(games, sh, n=LUCK_GAMES):
    """Gole w ostatnich n meczach vs oczekiwane z liczby strzałów (strzały × skuteczność z kariery)."""
    last = games[-n:]
    shots = sum(x["s"] for x in last)
    goals = sum(x["g"] for x in last)
    xg = shots * sh
    return {"n": len(last), "g": goals, "s": shots, "xg": round(xg, 2), "diff": round(goals - xg, 2)}


def monthly(games):
    """[sezon, miesiąc, mecze, G, A] dla każdego miesiąca w dostępnej historii."""
    agg = {}
    for x in games:
        y, mth = int(x["date"][:4]), int(x["date"][5:7])
        s = season_label(season_of(dt.date(y, mth, 1)))
        a = agg.setdefault((s, mth), [0, 0, 0])
        a[0] += 1
        a[1] += x["g"]
        a[2] += x["a"]
    return [[s, mth, *v] for (s, mth), v in sorted(agg.items())]


def form_stats(games):
    """Sumy + w ilu meczach było zdarzenie (hg/ha/hp = min. 1, hs = min. 3 strzały)."""
    out = {"gp": len(games)}
    for k in MARKETS:
        out[k] = sum(g[k] for g in games)
        out["h" + k] = sum(1 for g in games if g[k] >= (3 if k == "s" else 1))
    return out


HT_SEASONS = 5     # „polowanie na hat-tricka”: bieżący + 4 poprzednie sezony


def hattricks(all_hist, season, p3, as_of=None):
    """Hat-tricki w ostatnich 5 sezonach (do zakładki Okazje): w których sezonach, ile sezonów z rzędu,
    czy już w tym sezonie, ile meczów/dni od ostatniego, odstępy między nimi + świeże mecze z 2+ golami."""
    H = [g for g in all_hist if g["sidx"] < HT_SEASONS]
    ht_idx = [i for i, g in enumerate(all_hist) if g["g"] >= 3 and g["sidx"] < HT_SEASONS]
    ht = [all_hist[i] for i in ht_idx]
    last10 = all_hist[-10:]
    r5 = sum(1 for g in last10[-5:] if g["g"] >= 2)
    r10 = sum(1 for g in last10 if g["g"] >= 2)
    if not ht and not r10 and p3 < 0.03:
        return None
    by, gps = {}, {}
    for g in H:
        gps[g["sidx"]] = gps.get(g["sidx"], 0) + 1
    for g in ht:
        by[g["sidx"]] = by.get(g["sidx"], 0) + 1
    run = 0                          # zakończone sezony z rzędu z hat-trickiem (od poprzedniego wstecz)
    for k in range(1, HT_SEASONS):
        if by.get(k):
            run += 1
        elif gps.get(k):
            break
        else:
            continue                 # sezon bez gry (kontuzja / jeszcze nie w NHL) nie przerywa serii
    since_g = (len(all_hist) - 1 - ht_idx[-1]) if ht_idx else None
    since_d = None
    if ht and as_of:
        try:
            since_d = (as_of - dt.date.fromisoformat(ht[-1]["date"])).days
        except (ValueError, TypeError):
            pass
    gaps = [ht_idx[i] - ht_idx[i - 1] for i in range(1, len(ht_idx))]
    return {"p3": p3, "ht": len(ht), "g2": sum(1 for g in H if g["g"] == 2), "gp": len(H),
            "last": ht[-1]["date"] if ht else "", "lastopp": ht[-1]["opp"] if ht else "",
            "by": [[season_label(season_minus(season, k)), by.get(k, 0), gps.get(k, 0)] for k in range(HT_SEASONS)],
            "seas": sum(1 for k in range(HT_SEASONS) if by.get(k)), "run": run, "cur": by.get(0, 0),
            "since_g": since_g, "since_d": since_d, "gaps": gaps[-6:],
            "r5": r5, "r10": r10, "l5": [g["g"] for g in reversed(last10[-5:])]}


def build_row(pl, game, games, as_of, team_dates, factors, season, gk=None):
    team, home_team, away_team = pl["team"], game["homeTeam"]["abbrev"], game["awayTeam"]["abbrev"]
    is_home = team == home_team
    opp = away_team if is_home else home_team
    g_rel, g_opp = goalie_mod.rel_of((gk or {}).get(opp))
    proj, hist, vs, exp_toi = project(games, as_of, pl["posg"], opp, is_home, factors.get(opp, {}), g_rel)

    cur = [g for g in hist if g["sidx"] == 0]
    last = cur[-1]["date"] if cur else ""
    missed = sum(1 for d in team_dates.get(team, ()) if d > last)
    if not cur and team_dates.get(team):
        status = "brak meczów w sezonie"
    elif missed >= 2:
        status = f"nie grał w {missed} ost. meczach"
    else:
        status = "OK"
    ret = None
    if status != "OK":
        last_any = max((g["date"] for g in games if g["date"] < as_of.isoformat()), default="")
        ret = {"missed": missed if cur else len(team_dates.get(team, ())), "last": last_any,
               "season": bool(cur)}

    # efekt hali na liczenie strzałów (tylko rynek strzałów; na gole nie – to sposób liczenia, nie gra)
    rink_adj = rink_mod.adjust(RINK, home_team, team)
    proj["s"]["lam"] *= rink_adj
    proj["s"]["lam_ng"] *= rink_adj

    m = {}
    for k in MARKETS:
        lam_raw = proj[k]["lam"]
        lam = calib.apply(CALIB, k, lam_raw)
        e = {"lam": round(lam, 3), "lam_raw": round(lam_raw, 4), "lam_ng": round(proj[k]["lam_ng"], 4),
             "r60": round(proj[k]["r60"], 2), "h2h_f": round(proj[k]["h2h_f"], 3),
             "opp_f": round(proj[k]["opp_f"], 3), "opp_ng": round(proj[k]["opp_ng"], 4)}
        if k == "s":
            e["rink"] = round(rink_adj, 3)
            r_nb = CALIB["s"].get("r") if CALIB and "s" in CALIB else None
            for t in (1, 2, 3, 4, 5):
                e[f"p{t}"] = round(calib.nb_ge(lam, r_nb, t) if r_nb else pois_ge(lam, t), 4)
        else:
            e["p1"] = round(pois_ge(lam, 1), 4)
            e["p2"] = round(pois_ge(lam, 2), 4)
            if k == "g":
                e["p3"] = round(pois_ge(lam, 3), 4)
        m[k] = e

    all_hist = [g for g in games if g["date"] < as_of.isoformat()]
    sh = proj["g"]["sh"]

    start = game.get("startTimeUTC", "")
    try:
        t_pl = dt.datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone(TZ_PL).strftime("%H:%M")
    except ValueError:
        t_pl = ""
    return {
        "id": pl["id"], "name": pl["name"], "num": pl["num"], "pos": pl["pos"], "posg": pl["posg"],
        "img": pl.get("img") or f"https://assets.nhle.com/mugs/nhl/{season}/{team}/{pl['id']}.png",
        "team": team, "opp": opp, "home": is_home, "birth": pl.get("birth", ""),
        "gameId": game["id"], "game": f"{away_team} @ {home_team}", "time": t_pl,
        "status": status, "inactive": status != "OK", "ret": ret,
        "gp": len(hist), "gp_cur": len(cur), "toi": round(exp_toi, 1),
        "f10": form_stats(hist[-FORM_GAMES:]), "h2h": form_stats(vs),
        # szczegóły do rozwijanej linii: [data, dom 1/0, drużyna, rywal, G, A, SOG, TOI], od najnowszych
        "h2h_log": [[g["date"], int(g["home"]), g["team"], g["opp"], g["g"], g["a"], g["s"], round(g["toi"], 1)]
                    for g in reversed(vs)],
        "f10_log": [[g["date"], int(g["home"]), g["team"], g["opp"], g["g"], g["a"], g["s"], round(g["toi"], 1)]
                    for g in reversed(hist[-FORM_GAMES:])],
        "sh": round(sh, 4), "streak": streaks(all_hist), "luck": luck(all_hist, sh),
        "months": monthly(all_hist),
        "og": ({"id": g_opp["id"], "name": g_opp["name"], "sv": g_opp["sv"], "rel": g_rel,
                "how": (gk or {}).get(opp, {}).get("how", "")} if g_opp else None),
        "m": m, "season": season,
        "rv": revenge(all_hist, team, opp, is_home, as_of),
        "htown": hometown_of(pl, team, home_team),
        "pps": pp_stats(cur, hist),
        "htk": hattricks(all_hist, season, m["g"]["p3"], as_of),
        # przewagi w ostatnich meczach: [data, gole PP, punkty PP]
        "ppl": [[g["date"], g.get("ppg", 0), g.get("ppp", 0)] for g in reversed(hist[-10:])],
    }


def hometown_of(pl, team, arena_team):
    """Mecz w rodzinnych stronach – tylko gdy zawodnik jest GOŚCIEM w hali blisko miejsca urodzenia
    (dla gracza z rodzinnego klubu każdy mecz u siebie to „dom”, więc nie oznaczamy)."""
    if team == arena_team or not pl.get("bplace"):
        return None
    city, reg, country = pl["bplace"]
    try:
        h = places.hometown({"birthCity": city, "birthStateProvince": reg, "birthCountry": country}, arena_team)
    except Exception:
        return None
    if h and h["level"] == "region":
        return None          # sam stan/prowincja bez znanej odległości to za mało (np. cała Alberta)
    return h


def pp_stats(cur, hist):
    """Dorobek w przewagach: bieżący sezon + ostatnie 10 meczów."""
    l10 = hist[-10:]
    return {"gp": len(cur), "ppg": sum(g.get("ppg", 0) for g in cur), "ppp": sum(g.get("ppp", 0) for g in cur),
            "p": sum(g["p"] for g in cur),
            "ppp10": sum(g.get("ppp", 0) for g in l10), "gp10": len(l10),
            "hpp10": sum(1 for g in l10 if g.get("ppp", 0) > 0)}


REVENGE_FRESH_DAYS = 365     # „pierwszy rok po transferze”
REVENGE_MIN_GP = 10          # była drużyna = co najmniej tyle meczów w niej (nie kilka spotkań po przejęciu z waivers)


def revenge(all_hist, team, opp, is_home, as_of: dt.date):
    """Mecz przeciw byłej drużynie (z logów ostatnich sezonów). None, gdy zawodnik nie grał w drużynie rywala."""
    if not team or team == opp:
        return None
    former = [g for g in all_hist if g["team"] == opp]
    if len(former) < REVENGE_MIN_GP:
        return None
    left = former[-1]["date"]
    after = [g for g in all_hist if g["date"] > left and g["opp"] == opp and g["team"] != opp]
    try:
        days = (as_of - dt.date.fromisoformat(left)).days
    except ValueError:
        days = None
    return {
        "gp_for": len(former), "first_for": former[0]["date"], "left": left, "days": days,
        "fresh": days is not None and days <= REVENGE_FRESH_DAYS,
        "first": not after,                                            # pierwszy mecz przeciw byłej drużynie
        "arena": (not is_home) and not any(not g["home"] for g in after),   # pierwszy powrót do ich hali
        "for": {"g": sum(g["g"] for g in former), "a": sum(g["a"] for g in former), "p": sum(g["p"] for g in former)},
        "after": {"gp": len(after), "g": sum(g["g"] for g in after), "a": sum(g["a"] for g in after),
                  "p": sum(g["p"] for g in after), "hp": sum(1 for g in after if g["p"] > 0)},
    }


# ---------------------------------------------------------------- przebieg dzienny
def analyse_day(http: Http, day: dt.date, workers: int, historical_rosters=False, quiet=False):
    season = season_of(day)
    seasons = [season_minus(season, k) for k in range(max(H2H_SEASONS, RATE_SEASONS))]
    games = get_schedule(http, day)
    if not games:
        return [], [], {}
    factors = get_team_factors(http, day, season)

    players = []
    for g in games:
        for side in ("awayTeam", "homeTeam"):
            team = g[side]["abbrev"]
            for p in get_roster(http, team, season if historical_rosters else None):
                players.append((p, g))

    live = season_of(dt.date.today())
    logs, done = {}, 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(get_player_games, http, p["id"], seasons, live): p["id"] for p, _ in players}
        for f in as_completed(futs):
            pid = futs[f]
            try:
                logs[pid] = f.result()
            except Exception as e:
                logs[pid] = []
                if not quiet:
                    print(f"  ! zawodnik {pid}: {e}", file=sys.stderr)
            done += 1
            if not quiet and (done % 25 == 0 or done == len(futs)):
                print(f"  pobrano dane zawodników: {done}/{len(futs)}", end="\r")
    if not quiet:
        print()

    cutoff = day.isoformat()
    team_dates: dict[str, set] = {}
    for p, _ in players:
        for gm in logs.get(p["id"], []):
            if gm["sidx"] == 0 and gm["team"] == p["team"] and gm["date"] < cutoff:
                team_dates.setdefault(p["team"], set()).add(gm["date"])

    gk = {}
    for g in games:
        for side in ("awayTeam", "homeTeam"):
            team = g[side]["abbrev"]
            try:
                gk[team] = goalie_mod.team_info(http, API, team, day, seasons, live, historical_rosters)
            except Exception as e:
                gk[team] = None
                if not quiet:
                    print(f"  ! bramkarze {team}: {e}", file=sys.stderr)
    global LAST_GOALIES, LAST_TEAM_H2H
    LAST_GOALIES = gk
    LAST_TEAM_H2H = {}
    if not historical_rosters:  # do backtestu niepotrzebne
        for g in games:
            try:
                LAST_TEAM_H2H[g["id"]] = get_team_h2h(http, g["homeTeam"]["abbrev"], g["awayTeam"]["abbrev"],
                                                      [season_minus(season, k) for k in range(TEAM_H2H_SEASONS)],
                                                      live, day)
            except Exception as e:
                if not quiet:
                    print(f"  ! H2H drużyn {g['id']}: {e}", file=sys.stderr)

    global LAST_FAT, RINK, LAST_MOT
    try:
        # bieżący sezon doliczamy tylko w raporcie dnia; w backteście wyłącznie sezony wcześniejsze
        RINK = rink_mod.factors(http, season, day, include_current=season >= live)
    except Exception as e:
        RINK = {}
        if not quiet:
            print(f"  ! efekt hali: {e}", file=sys.stderr)
    try:
        LAST_FAT = fatigue.for_games(http, games, day, season, season >= live)
    except Exception as e:
        LAST_FAT = {}
        if not quiet:
            print(f"  ! zmęczenie/terminarz: {e}", file=sys.stderr)

    try:
        LAST_MOT = motivation.for_games(http, games, day, season, season >= live)
    except Exception as e:
        LAST_MOT = None
        if not quiet:
            print(f"  ! tabela/motywacja: {e}", file=sys.stderr)

    rows = [build_row(p, g, logs.get(p["id"], []), day, team_dates, factors, season, gk) for p, g in players]
    for r in rows:
        r["mot"] = motivation.code(LAST_MOT, r["team"])         # do backtestu: sytuacja w tabeli
        r["mot_o"] = motivation.code(LAST_MOT, r["opp"])
        r["fat"] = fatigue.code(LAST_FAT.get(r["team"]))        # do backtestu: zmęczenie drużyny zawodnika
        r["fat_o"] = fatigue.code(LAST_FAT.get(r["opp"]))      # … i rywala
        r["alt"] = fatigue.alt_code(LAST_FAT.get(r["team"]))   # wysokość hali (gość / gospodarz)
    return rows, games, logs


# ---------------------------------------------------------------- wyjście
CSV_COLS = [
    ("Mecz", lambda r: r["game"]), ("Godzina PL", lambda r: r["time"]), ("Zawodnik", lambda r: r["name"]),
    ("Drużyna", lambda r: r["team"]), ("Rywal", lambda r: r["opp"]), ("Dom", lambda r: "tak" if r["home"] else "nie"),
    ("Poz", lambda r: r["pos"]), ("Status", lambda r: r["status"]), ("Mecze w próbie", lambda r: r["gp"]),
    ("Oczek. TOI", lambda r: r["toi"]),
    ("Bramkarz rywala", lambda r: (r["og"] or {}).get("name", "")),
    ("Bramkarz – skąd", lambda r: (r["og"] or {}).get("how", "")),
    ("Bramkarz ×", lambda r: (r["og"] or {}).get("rel", "")),
    ("Gol %", lambda r: pct(r["m"]["g"]["p1"])), ("Gol kurs fair", lambda r: fair(r["m"]["g"]["p1"])),
    ("Gol oczek.", lambda r: r["m"]["g"]["lam"]),
    ("Asysta %", lambda r: pct(r["m"]["a"]["p1"])), ("Asysta kurs fair", lambda r: fair(r["m"]["a"]["p1"])),
    ("Asysta oczek.", lambda r: r["m"]["a"]["lam"]),
    ("Punkt %", lambda r: pct(r["m"]["p"]["p1"])), ("Punkt kurs fair", lambda r: fair(r["m"]["p"]["p1"])),
    ("2+ pkt %", lambda r: pct(r["m"]["p"]["p2"])),
    ("Strzały oczek.", lambda r: r["m"]["s"]["lam"]),
    ("Strzały 2+ %", lambda r: pct(r["m"]["s"]["p2"])), ("Strzały 3+ %", lambda r: pct(r["m"]["s"]["p3"])),
    ("Strzały 4+ %", lambda r: pct(r["m"]["s"]["p4"])),
    ("Forma10 G", lambda r: r["f10"]["g"]), ("Forma10 A", lambda r: r["f10"]["a"]),
    ("Forma10 SOG", lambda r: r["f10"]["s"]), ("Forma10 mecze", lambda r: r["f10"]["gp"]),
    ("Skuteczność kariera %", lambda r: pct(r["sh"])),
    ("Seria bez G", lambda r: r["streak"]["g"]), ("Seria bez A", lambda r: r["streak"]["a"]),
    ("Seria bez PKT", lambda r: r["streak"]["p"]), ("Najdłuższa seria bez G", lambda r: r["streak"]["g_max"]),
    ("Najdłuższa seria bez PKT", lambda r: r["streak"]["p_max"]),
    ("Seria z G", lambda r: r["streak"]["hot_g"]), ("Seria z A", lambda r: r["streak"]["hot_a"]),
    ("Seria z PKT", lambda r: r["streak"]["hot_p"]), ("Rekord serii z PKT", lambda r: r["streak"]["hot_p_max"]),
    ("Seria 3+ SOG", lambda r: r["streak"]["hot_s"]),
    (f"Gole ost. {LUCK_GAMES}m", lambda r: r["luck"]["g"]), (f"Oczek. gole ost. {LUCK_GAMES}m", lambda r: r["luck"]["xg"]),
    ("Pech/fart G", lambda r: r["luck"]["diff"]),
    ("Forma10 mecze z golem",lambda r: r["f10"]["hg"]), ("Forma10 mecze z punktem", lambda r: r["f10"]["hp"]),
    ("H2H mecze", lambda r: r["h2h"]["gp"]), ("H2H G", lambda r: r["h2h"]["g"]),
    ("H2H mecze z golem", lambda r: r["h2h"]["hg"]),
    ("H2H A", lambda r: r["h2h"]["a"]), ("H2H mecze z asystą", lambda r: r["h2h"]["ha"]),
    ("H2H PKT", lambda r: r["h2h"]["p"]), ("H2H mecze z punktem", lambda r: r["h2h"]["hp"]),
    ("H2H SOG", lambda r: r["h2h"]["s"]), ("H2H mecze z 3+ SOG", lambda r: r["h2h"]["hs"]),
    ("Wsp. obrony rywala (gole)", lambda r: r["m"]["g"]["opp_f"]),
    ("Wsp. obrony rywala (strzały)", lambda r: r["m"]["s"]["opp_f"]),
]


def pct(p):
    return round(100 * p, 1)


def fair(p):
    return round(1 / p, 2) if p > 0.001 else ""


def csv_safe(v):
    """Excel/Calc traktują komórki zaczynające się od = + - @ (i tab/CR) jako formuły – neutralizujemy tekst."""
    if isinstance(v, float):
        return str(v).replace(".", ",")
    if isinstance(v, str) and v and v[0] in "=+-@\t\r" and not re.match(r"^-?\d", v):
        return "'" + v
    return v


def write_csv(rows, path: Path):
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow([c for c, _ in CSV_COLS])
        for r in sorted(rows, key=lambda r: (r["game"], -r["m"]["p"]["p1"])):
            w.writerow([csv_safe(fn(r)) for _, fn in CSV_COLS])


LAST_BNEXT = None   # nadchodzące urodziny (special.upcoming) – do strony
LAST_LU = {}        # potwierdzone składy meczowe (lineup.fetch) – do strony
LAST_PEN = None     # kary (penalties.build) – do strony
LAST_TOT = None     # totale (totals.build) – do strony
LAST_STARS = None   # gwiazdy, rekordy, wyścigi o trofea (stars.build) – do strony
LAST_AGE = None     # wiek i doświadczenie drużyn (teamage.build) – do strony
LAST_BLOWN = None   # prowadzenie 3:0 i co dalej (blown.build) – do strony
LAST_STREAKS = None # serie zwycięstw / porażek drużyn (streaks.build) – do strony
LAST_HIST = None    # historia klubów i jubileusze (history.for_teams) – do strony
LAST_PO = None      # szanse na playoff (playoff_sim.run) – do strony
LAST_MOT = None     # tabela i motywacja (motivation.for_games) – do strony
RINK = {}           # efekt hali na SOG (rink.factors) – liczony w analyse_day
LAST_FAT = {}       # zmęczenie i terminarz drużyn dnia (fatigue.for_games) – do strony
LAST_PPT = None     # skuteczność przewag / osłabień drużyn (pp.enrich) – do strony


def write_html(rows, games, day: dt.date, path: Path, root: str | None = None, csv_url: str | None = None,
               elc_url: str | None = None):
    """root – ścieżka do katalogu głównego strony (tryb GitHub Pages), None w trybie lokalnym."""
    tpl = (Path(__file__).with_name("report_template.html")).read_text(encoding="utf-8")
    season = season_of(day)
    meta = {
        "root": root,
        "csv": csv_url,
        "elc": elc_url,
        "date": day.isoformat(),
        "generated": dt.datetime.now(TZ_PL).strftime("%Y-%m-%d %H:%M"),
        "seasons": [season_label(season_minus(season, k)) for k in range(len(SEASON_WEIGHTS))],
        "weights": SEASON_WEIGHTS,
        "calib": (CALIB or {}).get("_info"),
        "calp": {k: v for k, v in (CALIB or {}).items() if k != "_info"} or None,
        "rchg": LAST_RCHG,
        "bnext": LAST_BNEXT,
        "ppt": LAST_PPT,
        "fat": LAST_FAT or None,
        "rink": RINK or None,
        "mot": LAST_MOT,
        "po": LAST_PO,
        "hist": LAST_HIST,
        "age": LAST_AGE,
        "blown": LAST_BLOWN,
        "streaks": LAST_STREAKS,
        "stars": LAST_STARS,
        "tot": LAST_TOT,
        "pen": LAST_PEN,
        "lineups": {gid: True for gid in (LAST_LU or {})},
        "goalies": {t: v for t, v in LAST_GOALIES.items() if v},
        "th2h": {str(k): v for k, v in LAST_TEAM_H2H.items()},
        "th2h_from": season_label(season_minus(season, TEAM_H2H_SEASONS - 1)),
        "th2h_n": TEAM_H2H_SEASONS,
        "h2h_from": season_label(season_minus(season, H2H_SEASONS - 1)),
        "games": [{
            "id": g["id"], "label": f'{g["awayTeam"]["abbrev"]} @ {g["homeTeam"]["abbrev"]}',
            "away": f'{nm(g["awayTeam"].get("placeName"))} {nm(g["awayTeam"].get("commonName"))}'.strip(),
            "home": f'{nm(g["homeTeam"].get("placeName"))} {nm(g["homeTeam"].get("commonName"))}'.strip(),
            "time": next((r["time"] for r in rows if r["gameId"] == g["id"]), ""),
            "utc": str(g.get("startTimeUTC", ""))[:20],
        } for g in games],
    }
    payload = json.dumps({"meta": meta, "rows": rows}, ensure_ascii=False).replace("</", "<\\/")
    path.write_text(finalize_html(tpl.replace("__DATA__", payload), path, root), encoding="utf-8")


FONTS_SRC = Path(__file__).with_name("fonts")


def finalize_html(html: str, path: Path, root):
    """Czcionki z własnego serwera + polityka bezpieczeństwa treści (CSP) z odciskiem skryptu strony.
    root=None -> tryb lokalny (plik na dysku), root='' / '../' -> strona GitHub Pages."""
    import base64
    import hashlib
    import shutil
    fonts_rel = (root or "") + "fonts"
    dest = (path.parent / fonts_rel).resolve()
    if FONTS_SRC.is_dir():
        dest.mkdir(parents=True, exist_ok=True)
        for f in FONTS_SRC.iterdir():
            t = dest / f.name
            if f.is_file() and (not t.exists() or t.stat().st_size != f.stat().st_size):
                shutil.copyfile(f, t)
    html = html.replace("__FONTS__", fonts_rel)
    meta = ""
    if root is not None:
        m = re.search(r"<script>(.*?)</script>", html, re.S)
        h = base64.b64encode(hashlib.sha256(m.group(1).encode("utf-8")).digest()).decode()
        csp = ("default-src 'none'; "
               f"script-src 'sha256-{h}'; "
               "style-src 'unsafe-inline'; "
               "font-src 'self'; "
               "img-src 'self' data: https://assets.nhle.com; "
               "connect-src 'self'; "
               "base-uri 'none'; form-action 'none'; object-src 'none'")
        meta = f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
    return html.replace("__CSP__", meta)


def roster_changes(rows, games, day: dt.date, site: Path):
    """Porównuje składy drużyn z dzisiejszych meczów z poprzednią aktualizacją (docs/rosters.json).
    Zwraca, kto doszedł do składu, a kto z niego wypadł, i zapisuje nowy stan."""
    snap_path = site / "rosters.json"
    try:
        prev = json.loads(snap_path.read_text(encoding="utf-8"))
    except Exception:
        prev = {}
    now = {}
    for r in rows:
        now.setdefault(r["team"], {})[str(r["id"])] = r["name"]
    out = {"since": prev.get("generated"), "added": [], "removed": []}
    pteams = prev.get("teams", {})
    for team, ids in now.items():
        old = pteams.get(team)
        if old is None:
            continue  # drużyny nie było w poprzednim zapisie – nie ma z czym porównać
        for pid, name in ids.items():
            if pid not in old:
                r = next((x for x in rows if str(x["id"]) == pid), None)
                out["added"].append({"id": int(pid), "name": name, "team": team,
                                     "status": r["status"] if r else ""})
        for pid, name in old.items():
            if pid not in ids:
                out["removed"].append({"id": int(pid), "name": name, "team": team})
    merged = dict(pteams)
    merged.update(now)
    snap_path.write_text(json.dumps({"generated": dt.datetime.now(TZ_PL).strftime("%Y-%m-%d %H:%M"),
                                     "date": day.isoformat(), "teams": merged}, ensure_ascii=False),
                         encoding="utf-8")
    return out


def write_site(rows, games, day: dt.date, site: Path, elc: bool = False):
    """Strona pod GitHub Pages: index.html = najnowszy dzień, d/RRRR-MM-DD.html = archiwum."""
    (site / "d").mkdir(parents=True, exist_ok=True)
    (site / ".nojekyll").touch()
    d = day.isoformat()
    elc = elc or (site / "elc.html").exists()
    global LAST_RCHG
    LAST_RCHG = roster_changes(rows, games, day, site)
    write_csv(rows, site / "d" / f"{d}.csv")
    write_html(rows, games, day, site / "d" / f"{d}.html", root="../", csv_url=f"{d}.csv",
               elc_url="../elc.html" if elc else None)

    days_path = site / "days.json"
    try:
        days = json.loads(days_path.read_text(encoding="utf-8"))
    except Exception:
        days = []
    days = [x for x in days if x.get("date") != d] + [{"date": d, "games": len(games)}]
    days.sort(key=lambda x: x["date"], reverse=True)
    # archiwum: zostaw najnowszy dzień + KEEP_DAYS-1 poprzednich, starsze pliki usuń (repozytorium nie puchnie)
    for old in days[KEEP_DAYS:]:
        for ext in ("html", "csv"):
            f = site / "d" / f"{old['date']}.{ext}"
            if f.exists():
                f.unlink()
    days = days[:KEEP_DAYS]
    days_path.write_text(json.dumps(days, indent=0), encoding="utf-8")

    if days[0]["date"] == d:
        write_html(rows, games, day, site / "index.html", root="", csv_url=f"d/{d}.csv",
                   elc_url="elc.html" if elc else None)
    return site / "d" / f"{d}.html"


# ---------------------------------------------------------------- backtest
def backtest(http: Http, start: dt.date, end: dt.date, workers: int, out_dir: Path, base: Path, save_calib=True):
    """Zbiera SUROWE prognozy (bez kalibracji), uczy kalibrację na starszych danych,
    sprawdza ją na najnowszych (których nie widziała), a na koniec zapisuje kalibrację z całości."""
    import numpy as np
    global CALIB
    saved, CALIB = CALIB, None
    cols = {k: [] for k in ("date", "lam_g", "lam_a", "lam_p", "lam_s", "g", "a", "p", "s", "sg", "sp", "luck", "hg", "hp", "ha", "ret", "ht5", "g2r", "htcur", "htrun", "htdue", "h2g", "h2a", "h2p", "bd", "rv", "hto", "fat", "fat_o", "alt", "rink", "mot", "mot_o")}
    names = []
    TT = []                                       # totale: (data, rodzina, prognoza surowa, wynik)
    day = start
    try:
        while day <= end:
            rows, games, logs = analyse_day(http, day, workers, historical_rosters=True, quiet=True)
            try:
                act = totals_mod.actuals(http, day)
                for g in games:
                    a_ = act.get(str(g["id"]))
                    f_ = totals_mod.features(rows, g["homeTeam"]["abbrev"], g["awayTeam"]["abbrev"])
                    if a_ and a_["final"] and f_:
                        TT += [(day.isoformat(), fam, x, y) for fam, x, y in totals_mod.observed(f_, a_)]
            except Exception as e:
                print(f"  ! totale {day}: {e}", file=sys.stderr)
            n_day = 0
            for r in rows:
                actual = next((g for g in logs.get(r["id"], []) if g["date"] == day.isoformat()
                               and g["team"] == r["team"]), None)
                if not actual:
                    continue  # nie zagrał
                n_day += 1
                cols["date"].append(day.isoformat())
                for k in MARKETS:
                    cols["lam_" + k].append(r["m"][k]["lam_raw"])
                    cols[k].append(actual[k])
                cols["sg"].append(r["streak"]["g"])
                cols["sp"].append(r["streak"]["p"])
                cols["hg"].append(r["streak"]["hot_g"])
                cols["hp"].append(r["streak"]["hot_p"])
                cols["ha"].append(r["streak"].get("hot_a", 0))
                cols["ret"].append(float((r.get("ret") or {}).get("missed") or 0) if r.get("ret") else 0.0)
                hk = r.get("htk") or {}
                for col, fn in (("h2g", lambda x: x[4] > 0), ("h2a", lambda x: x[5] > 0), ("h2p", lambda x: x[4] + x[5] > 0)):
                    n_run = 0
                    for x in r.get("h2h_log") or []:
                        if not fn(x):
                            break
                        n_run += 1
                    cols[col].append(float(n_run))
                cols["ht5"].append(float(hk.get("ht", 0)))
                cols["g2r"].append(float(hk.get("r5", 0)))
                cols["htcur"].append(float(hk.get("cur", 0)))
                cols["htrun"].append(float(hk.get("run", 0)))
                # „zaległość”: mecze od ostatniego hat-tricka / średni odstęp (gp/ht); -1 = brak hat-tricka
                cols["htdue"].append(float(hk["since_g"]) / (hk["gp"] / hk["ht"]) if hk.get("ht") and hk.get("since_g") is not None else -1.0)
                cols["luck"].append(r["luck"]["diff"])
                cols["bd"].append(1.0 if special.is_birthday(r.get("birth", ""), day) else 0.0)
                rv = r.get("rv")
                cols["rv"].append(0.0 if not rv else 3.0 if rv["first"] else 2.0 if rv["fresh"] else 1.0)
                ht = r.get("htown")
                cols["hto"].append(0.0 if not ht else 2.0 if ht["level"] == "home" else 1.0)
                cols["fat"].append(r.get("fat", 0.0))
                cols["fat_o"].append(r.get("fat_o", 0.0))
                cols["alt"].append(r.get("alt", 0.0))
                cols["rink"].append(r["m"]["s"].get("rink", 1.0))
                cols["mot"].append(r.get("mot", 0.0))
                cols["mot_o"].append(r.get("mot_o", 0.0))
                names.append((r["name"], r["team"], r["opp"]))
            print(f"  {day}: {len(games)} meczów, {n_day} zawodników ocenionych", flush=True)
            day += dt.timedelta(days=1)
    finally:
        CALIB = saved

    n = len(cols["date"])
    if not n:
        print("Brak danych do backtestu w tym zakresie.")
        return
    D = {k: (np.array(v) if k == "date" else np.array(v, dtype=float)) for k, v in cols.items()}

    # podział w czasie: kalibracja uczy się na 75% najstarszych dni, test na 25% najnowszych
    dates = sorted(set(cols["date"]))
    cut = dates[int(len(dates) * 0.75)] if len(dates) >= 8 else None
    if cut:
        tr = D["date"] < cut
        Dtr = {k: v[tr] for k, v in D.items()}
        Dte = {k: v[~tr] for k, v in D.items()}
        print(f"\nUczę kalibrację na {int(tr.sum())} występach (do {cut}), test na {int((~tr).sum())} (od {cut})...")
        cal_tr = calib.fit_all(Dtr)
        print("\n=== TEST NA DANYCH, KTÓRYCH KALIBRACJA NIE WIDZIAŁA ===")
        print("(najnowsze 25% okresu – uczciwe porównanie: przed vs po kalibracji)")
        evaluate(Dte, None, "PRZED kalibracją (surowy model)")
        evaluate(Dte, cal_tr, "PO kalibracji")

    print(f"\nUczę ostateczną kalibrację na wszystkich {n} występach...")
    cal = calib.fit_all(D)
    if TT:
        cal["totals"] = totals_mod.fit_all(TT)
        print("Totale: " + ", ".join(f"{k}: a={v['a']}, b={v['b']}, r={v['r']} (n={v['n']})" for k, v in cal["totals"].items()))
    cal["_info"] = {"od": str(start), "do": str(end), "n": n,
                    "utworzono": dt.datetime.now(TZ_PL).strftime("%Y-%m-%d %H:%M")}
    print("Parametry: " + ", ".join(
        f"{k}: a={v['a']}, b={v['b']}" + (f", r={v['r']}" if "r" in v else "") for k, v in cal.items() if k not in ("_info", "totals")))
    if save_calib:
        calib.save(cal, base)
        print(f"Zapisano {base / calib.FILE_NAME} – raport dzienny będzie z niej korzystał.")

    evaluate(D, cal, "CAŁY OKRES – PO KALIBRACJI", detail_buckets=True)

    P = calib.probs(D, cal)
    report_streaks(list(zip(D["sg"], D["sp"], D["luck"], P["Gol 1+"][0], P["Punkt 1+"][0],
                            P["Gol 1+"][1], P["Punkt 1+"][1], D["hg"], D["hp"])))
    report_mega_streaks(D, P)
    report_returns(D, P)
    report_hattricks(D, cal)
    report_h2h_streaks(D, P)
    report_birthday(D, P)
    report_revenge(D, P)
    report_hometown(D, P)
    report_fatigue(D, P)
    report_altitude_rink(D, P)
    report_motivation(D, P)
    if TT:
        totals_mod.report(TT, cut)

    path = out_dir / f"backtest_{start}_{end}.csv"
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Data", "Zawodnik", "Drużyna", "Rywal", "P(gol)", "Gole", "P(asysta)", "Asysty",
                    "P(punkt)", "Punkty", "Oczek. strzały (surowe)", "P(3+ SOG)", "Strzały"])
        for i in range(n):
            w.writerow([D["date"][i], *names[i],
                        round(P["Gol 1+"][0][i], 4), int(D["g"][i]), round(P["Asysta 1+"][0][i], 4), int(D["a"][i]),
                        round(P["Punkt 1+"][0][i], 4), int(D["p"][i]), round(D["lam_s"][i], 3),
                        round(P["Strzały 3+"][0][i], 4), int(D["s"][i])])
    print(f"\nSzczegóły zapisane: {path}")
    print("Poprawa = o ile model jest lepszy od zgadywania średniej ligowej (Brier skill). >0% = model wnosi wartość.")


def evaluate(D, cal, title, detail_buckets=True):
    import numpy as np
    P = calib.probs(D, cal)
    print(f"\n=== {title} ===")
    print(f"{'Rynek':<12}{'N':>8}{'Śr. prognoza':>14}{'Wynik real.':>13}{'Brier':>9}{'Brier bazowy':>14}{'Poprawa':>9}")
    for label, (p, y) in P.items():
        n = len(p)
        rate = y.mean()
        brier = float(np.mean((p - y) ** 2))
        basev = float(np.mean((rate - y) ** 2))
        skill = 1 - brier / basev if basev else 0
        print(f"{label:<12}{n:>8}{p.mean()*100:>13.1f}%{rate*100:>12.1f}%{brier:>9.4f}{basev:>14.4f}{skill*100:>8.1f}%")
    if not detail_buckets:
        return
    print("\nKalibracja (prognoza → faktycznie):")
    edges = [0, .1, .2, .3, .4, .5, .6, .7, .8, 1.01]
    for label, (p, y) in P.items():
        parts = []
        for lo, hi in zip(edges[:-1], edges[1:]):
            m = (p >= lo) & (p < hi)
            if m.sum() < 30:
                continue
            parts.append(f"{p[m].mean()*100:4.0f}→{y[m].mean()*100:4.0f}%")
        print(f"  {label:<11} " + "  ".join(parts))


def _flag_table(P, groups):
    print(f"  {'Rynek':<12}{'Grupa':<30}{'N':>7}{'Prognoza':>11}{'Faktycznie':>12}{'Wskaźnik':>10}{'±':>8}")
    for label in ("Gol 1+", "Asysta 1+", "Punkt 1+", "Strzały 3+"):
        p, y = P[label]
        for grp, mm in groups:
            n = int(mm.sum())
            if n < 30:
                print(f"  {label:<12}{grp:<30}{n:>7}   (za mało danych)")
                continue
            pm, ym = float(p[mm].mean()), float(y[mm].mean())
            se = (pm * (1 - pm) / n) ** 0.5 / pm if pm > 0 else 0
            print(f"  {label:<12}{grp:<30}{n:>7}{pm*100:>10.1f}%{ym*100:>11.1f}%{ym/pm if pm else 0:>10.2f}{1.96*se:>8.2f}")


def report_revenge(D, P):
    """Mecze przeciw byłej drużynie: czy zawodnik trafia częściej, niż przewidział model?"""
    rv = D["rv"]
    print("\n=== REWANŻ – MECZE PRZECIWKO BYŁEJ DRUŻYNIE ===")
    print("Wskaźnik = faktycznie / prognoza modelu. Jeśli 1,00 mieści się w przedziale ±, „rewanż” nic nie dodaje.")
    _flag_table(P, [("pierwszy raz vs była drużyna", rv == 3), ("kolejny, < 1 roku po odejściu", rv == 2),
                    ("kolejny, > 1 roku po odejściu", rv == 1), ("wszystkie rewanże", rv > 0),
                    ("pozostałe mecze", rv == 0)])


def report_fatigue(D, P):
    """Zmęczenie: czy zawodnik drużyny grającej dzień po dniu (albo przeciw takiej) trafia inaczej, niż przewidział model?"""
    f, o = D["fat"], D["fat_o"]
    print("\n=== ZMĘCZENIE – MECZ DZIEŃ PO DNIU (B2B) I 3 MECZE W 4 DNI ===")
    print("Wskaźnik = faktycznie / prognoza modelu. < 1 = zmęczenie obniża wynik bardziej, niż model zakłada; > 1 = odwrotnie.")
    _flag_table(P, [("jego drużyna B2B", f == 2), ("jego drużyna 3 w 4 dni", f == 1), ("jego drużyna wypoczęta", f == 0),
                    ("rywal B2B", o == 2), ("rywal B2B, jego drużyna nie", (o == 2) & (f == 0)),
                    ("jego B2B, rywal wypoczęty", (f == 2) & (o == 0))])


def report_motivation(D, P):
    m, o = D["mot"], D["mot_o"]
    print("\n=== MOTYWACJA – SYTUACJA W TABELI (końcówka sezonu) ===")
    print("Wskaźnik = faktycznie / prognoza modelu. Np. < 1 dla 'pewny playoff' = gwiazdy oszczędzane bardziej, niż model zakłada.")
    _flag_table(P, [("jego drużyna: pewny playoff, ost. 10 m.", m == 3), ("jego drużyna: bez szans (tank)", m == 2),
                    ("jego drużyna: wyścig o playoff", m == 1), ("rywal: bez szans (tank)", o == 2),
                    ("rywal: pewny playoff, ost. 10 m.", o == 3), ("pozostałe", (m == 0) & (o == 0))])


def report_altitude_rink(D, P):
    a, rk = D["alt"], D["rink"]
    print("\n=== WYSOKOŚĆ – MECZE W DENVER (COL) I SALT LAKE CITY (UTA) ===")
    print("Wskaźnik = faktycznie / prognoza modelu. < 1 dla gości = wysokość im szkodzi bardziej, niż model zakłada.")
    _flag_table(P, [("gość na wysokości", a == 2), ("gospodarz na wysokości", a == 1), ("pozostałe mecze", a == 0)])
    print("\n=== EFEKT HALI NA STRZAŁY (już w modelu) – czy poprawka trafia? ===")
    print("Jeśli poprawka działa, wskaźnik dla rynku strzałów jest ~1,00 we wszystkich grupach (bez niej hale 'zawyżające' miałyby > 1).")
    _flag_table(P, [("hala zawyża SOG (≥ +4%)", rk >= 1.04), ("hala neutralna", (rk > 0.96) & (rk < 1.04)),
                    ("hala zaniża SOG (≤ −4%)", rk <= 0.96)])


def report_hometown(D, P):
    """Mecz w rodzinnych stronach (zawodnik jako gość): czy trafia częściej, niż przewidział model?"""
    h = D["hto"]
    print("\n=== RODZINNE STRONY – MECZE W HALI BLISKO MIEJSCA URODZENIA (jako gość) ===")
    print("Wskaźnik = faktycznie / prognoza modelu. Jeśli 1,00 mieści się w przedziale ±, „dom” nic nie dodaje.")
    _flag_table(P, [(f"rodzinne miasto (≤ {places.HOME_KM} km)", h == 2), (f"blisko domu (≤ {places.NEAR_KM} km)", h == 1),
                    ("wszystkie mecze „w domu”", h > 0), ("pozostałe mecze", h == 0)])


def report_h2h_streaks(D, P):
    """Serie z dzisiejszym rywalem (kolejne mecze H2H z golem / asystą / punktem): czy dają coś ponad model (×H2H)?"""
    print("\n=== SERIE H2H – KOLEJNE MECZE Z TYM RYWALEM ===")
    print("Wskaźnik = faktycznie / prognoza. > 1 = seria z rywalem daje więcej, niż model już zakłada.")
    print(f"  {'Grupa':<40}{'N':>7}{'Prognoza':>11}{'Faktycznie':>12}{'Wskaźnik':>10}{'±':>8}")
    for lab, key, col in (("Gol 1+", "Gol 1+", "h2g"), ("Asysta 1+", "Asysta 1+", "h2a"), ("Punkt 1+", "Punkt 1+", "h2p")):
        p, y = P[key]
        h = D[col]
        for name, m in ((f"{lab}: bez serii H2H", h == 0), (f"{lab}: seria H2H 1–2", (h >= 1) & (h <= 2)),
                        (f"{lab}: seria H2H 3–4", (h >= 3) & (h <= 4)), (f"{lab}: seria H2H 5+", h >= 5)):
            n = int(m.sum())
            if n < 30:
                print(f"  {name:<40}{n:>7}   (za mało danych)")
                continue
            pm, ym = float(p[m].mean()), float(y[m].mean())
            se = (pm * (1 - pm) / n) ** 0.5 / pm if pm > 0 else 0
            print(f"  {name:<40}{n:>7}{pm * 100:>10.1f}%{ym * 100:>11.1f}%{ym / pm if pm else 0:>10.2f}{1.96 * se:>8.2f}")


def report_hattricks(D, cal):
    """Hat-tricki: czy Poisson dobrze wycenia 3+ gole i czy „specjaliści” (dużo hat-tricków w 5 sezonach)
    albo zawodnicy po świeżych meczach z 2 golami trafiają 3+ częściej, niż przewiduje model."""
    import numpy as np
    lam = np.array([calib.apply(cal, "g", x) for x in D["lam_g"]])
    p3 = 1 - np.exp(-lam) * (1 + lam + lam ** 2 / 2)
    y = (D["g"] >= 3).astype(float)
    print("\n=== HAT-TRICKI – 3+ GOLE VS MODEL ===")
    print("Wskaźnik = faktycznie / prognoza. > 1 = model zaniża szansę na hat-tricka w tej grupie (wartość na kursach 3+ gole).")
    print(f"  {'Grupa':<44}{'N':>7}{'Hat-tricki':>11}{'Prognoza':>10}{'Faktycznie':>12}{'Wskaźnik':>10}{'±':>8}")
    h, r = D["ht5"], D["g2r"]
    groups = [("wszyscy", p3 >= 0),
              ("szansa z modelu < 2%", p3 < 0.02), ("szansa 2–4%", (p3 >= 0.02) & (p3 < 0.04)),
              ("szansa 4–6%", (p3 >= 0.04) & (p3 < 0.06)), ("szansa 6%+", p3 >= 0.06),
              ("0 hat-tricków w 5 sezonach", h == 0), ("1–2 hat-tricki w 5 sezonach", (h >= 1) & (h <= 2)),
              ("3–5 hat-tricków w 5 sezonach", (h >= 3) & (h <= 5)), ("6+ hat-tricków w 5 sezonach", h >= 6),
              ("6+ hat-tricków i szansa 4%+", (h >= 6) & (p3 >= 0.04)),
              ("hat-trick już w tym sezonie", D["htcur"] >= 1), ("w tym sezonie jeszcze bez (ma w 5 sez.)", (D["htcur"] == 0) & (h >= 1)),
              ("hat-trick w 3+ sezonach z rzędu", D["htrun"] >= 3), ("hat-trick w 1–2 sezonach z rzędu", (D["htrun"] >= 1) & (D["htrun"] <= 2)),
              ("niedawno (< 0,5 średniego odstępu)", (D["htdue"] >= 0) & (D["htdue"] < 0.5)),
              ("w normie (0,5–1,5 odstępu)", (D["htdue"] >= 0.5) & (D["htdue"] <= 1.5)),
              ("„zaległy” (> 1,5 średniego odstępu)", D["htdue"] > 1.5),
              ("bez meczu z 2+ golami w ost. 5", r == 0), ("1 mecz z 2+ golami w ost. 5", r == 1),
              ("2+ mecze z 2+ golami w ost. 5", r >= 2)]
    for name, m in groups:
        n, k = int(m.sum()), int(y[m].sum())
        if n < 200 or k < 3:
            print(f"  {name:<44}{n:>7}{k:>11}   (za mało danych)")
            continue
        pm, ym = float(p3[m].mean()), float(y[m].mean())
        se = (pm * (1 - pm) / n) ** 0.5 / pm if pm > 0 else 0
        print(f"  {name:<44}{n:>7}{k:>11}{pm * 100:>9.2f}%{ym * 100:>11.2f}%{ym / pm if pm else 0:>10.2f}{1.96 * se:>8.2f}")


def report_returns(D, P):
    """Pierwszy mecz po przerwie: czy zawodnik gra słabiej, niż przewiduje model (rdza, limit minut)?"""
    m = D["ret"]
    print("\n=== POWROTY – PIERWSZY MECZ PO PRZERWIE ===")
    print("Wskaźnik = faktycznie / prognoza modelu. < 1 = po przerwie gra słabiej, niż model zakłada (warto obciąć szansę).")
    _flag_table(P, [("przerwa 2–4 mecze", (m >= 2) & (m <= 4)), ("przerwa 5–9 meczów", (m >= 5) & (m <= 9)),
                    ("przerwa 10+ meczów", m >= 10), ("bez przerwy", m == 0)])


def report_mega_streaks(D, P):
    """Długie serie: czy po serii 5+ meczów zawodnik trafia częściej, niż przewidział model – osobno dla serii
    „z pokryciem” (wysoka szansa z modelu = rola, przewagi, minuty) i „na fali” (niska szansa)."""
    print("\n=== MEGA SERIE – KONTYNUACJA VS MODEL ===")
    print("Wskaźnik = faktycznie / prognoza. > 1 = seria daje więcej, niż model zakłada; ~1 = model już wszystko wie.")
    for lab, key, col, hi in (("Punkt 1+", "Punkt 1+", "hp", 0.55), ("Asysta 1+", "Asysta 1+", "ha", 0.40), ("Gol 1+", "Gol 1+", "hg", 0.35)):
        p, _ = P[key]
        h = D[col]
        bands = [("3–4", (h >= 3) & (h <= 4))] if col == "hg" else []
        bands += [("5–7", (h >= 5) & (h <= 7)), ("8–11", (h >= 8) & (h <= 11)), ("12+", h >= 12)]
        groups = []
        for bl, bm in bands:
            groups.append((f"{lab}: seria {bl}, z pokryciem", bm & (p >= hi)))
            groups.append((f"{lab}: seria {bl}, na fali", bm & (p < hi)))
        groups.append((f"{lab}: bez serii", h == 0))
        print(f"  {'Grupa':<40}{'N':>7}{'Prognoza':>11}{'Faktycznie':>12}{'Wskaźnik':>10}{'±':>8}")
        y = P[key][1]
        for name, m in groups:
            n = int(m.sum())
            if n < 30:
                print(f"  {name:<40}{n:>7}   (za mało danych)")
                continue
            pm, ym = float(p[m].mean()), float(y[m].mean())
            se = (pm * (1 - pm) / n) ** 0.5 / pm if pm > 0 else 0
            print(f"  {name:<40}{n:>7}{pm * 100:>10.1f}%{ym * 100:>11.1f}%{ym / pm if pm else 0:>10.2f}{1.96 * se:>8.2f}")


def report_birthday(D, P):
    """Czy w dniu urodzin zawodnik trafia częściej, niż przewidział model?"""
    m = D["bd"] > 0.5
    print("\n=== URODZINY – CZY 'URODZINOWY GOL' TO COŚ WIĘCEJ NIŻ CIEKAWOSTKA? ===")
    print("Wskaźnik = faktycznie / prognoza modelu. Jeśli 1,00 mieści się w przedziale ±, urodziny nic nie dodają.")
    print(f"  {'Rynek':<12}{'Grupa':<16}{'N':>7}{'Prognoza':>11}{'Faktycznie':>12}{'Wskaźnik':>10}{'±':>8}")
    for label in ("Gol 1+", "Asysta 1+", "Punkt 1+", "Strzały 3+"):
        p, y = P[label]
        for grp, mm in (("w urodziny", m), ("pozostałe dni", ~m)):
            n = int(mm.sum())
            if n < 30:
                print(f"  {label:<12}{grp:<16}{n:>7}   (za mało danych)")
                continue
            pm, ym = float(p[mm].mean()), float(y[mm].mean())
            se = (pm * (1 - pm) / n) ** 0.5 / pm if pm > 0 else 0
            print(f"  {label:<12}{grp:<16}{n:>7}{pm*100:>10.1f}%{ym*100:>11.1f}%{ym/pm if pm else 0:>10.2f}{1.96*se:>8.2f}")


def report_streaks(recs):
    """Czy po serii zer / 'pechu' zawodnik trafia częściej, niż przewidział model?
    Wskaźnik = faktycznie / prognoza. ~1,00 = model już to uwzględnia, seria nic nie dodaje.
    Wyraźnie > 1 przy dużym N = warto dodać korektę za serię."""
    if not recs:
        return

    def table(title, idx_key, buckets, idx_p, idx_y):
        print(f"\n{title}")
        print(f"  {'Grupa':<22}{'N':>7}{'Prognoza':>11}{'Faktycznie':>12}{'Wskaźnik':>10}{'±':>8}")
        for lab, lo, hi in buckets:
            b = [x for x in recs if lo <= x[idx_key] < hi]
            if len(b) < 30:
                print(f"  {lab:<22}{len(b):>7}   (za mało danych)")
                continue
            n = len(b)
            p = sum(x[idx_p] for x in b) / n
            y = sum(x[idx_y] for x in b) / n
            se = (p * (1 - p) / n) ** 0.5 / p if p > 0 else 0   # błąd standardowy wskaźnika
            print(f"  {lab:<22}{n:>7}{p*100:>10.1f}%{y*100:>11.1f}%{y/p if p else 0:>10.2f}{1.96*se:>8.2f}")

    print("\n=== SERIE I PECH – CZY WARTO GRAĆ NA 'PRZEŁAMANIE'? ===")
    print("Wskaźnik = faktycznie / prognoza modelu. Jeśli 1,00 mieści się w przedziale ±, seria nic nie dodaje.")
    streak_b = [("0 (strzelił ost.)", 0, 1), ("1–2 mecze", 1, 3), ("3–4 mecze", 3, 5),
                ("5–7 meczów", 5, 8), ("8–12 meczów", 8, 13), ("13+ meczów", 13, 10**6)]
    table("Gol w meczu – wg bieżącej serii bez gola", 0, streak_b, 3, 5)
    table("Punkt w meczu – wg bieżącej serii bez punktu", 1, streak_b, 4, 6)
    hot_b = [("0 (ost. mecz bez)", 0, 1), ("1 mecz", 1, 2), ("2–3 mecze", 2, 4), ("4–5 meczów", 4, 6),
             ("6–8 meczów", 6, 9), ("9+ meczów", 9, 10**6)]
    table("Punkt w meczu – wg bieżącej serii Z punktem (gorąca ręka)", 8, hot_b, 4, 6)
    table("Gol w meczu – wg bieżącej serii Z golem", 7, hot_b, 3, 5)
    luck_b = [("pech ≤ −3 G", -99, -3), ("pech −3…−1,5", -3, -1.5), ("−1,5…−0,5", -1.5, -0.5),
              ("w normie ±0,5", -0.5, 0.5), ("+0,5…+1,5", 0.5, 1.5), ("fart +1,5…+3", 1.5, 3), ("fart ≥ +3", 3, 99)]
    table(f"Gol w meczu – wg pecha/fartu (gole − oczekiwane ze strzałów, ost. {LUCK_GAMES} m)", 2, luck_b, 3, 5)


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description="NHL – szanse zawodników na gol / asystę / punkt / strzały")
    ap.add_argument("--date", help="dzień meczów RRRR-MM-DD (domyślnie dziś, czas polski)")
    ap.add_argument("--backtest", nargs=2, metavar=("OD", "DO"), help="test trafności na zakresie dat")
    ap.add_argument("--out", default="raporty", help="folder na raporty")
    ap.add_argument("--cache", default="cache", help="folder na pobrane dane")
    ap.add_argument("--workers", type=int, default=6, help="równoległe pobieranie (domyślnie 6)")
    ap.add_argument("--no-open", action="store_true", help="nie otwieraj raportu w przeglądarce")
    ap.add_argument("--no-calib", action="store_true", help="nie używaj calibration.json (surowy model)")
    ap.add_argument("--no-elc",action="store_true", help="pomiń stronę bonusów ELC")
    ap.add_argument("--site",help="zapisz jako stronę GitHub Pages do podanego folderu (np. docs)")
    a = ap.parse_args(argv)

    base = Path(__file__).resolve().parent
    out_dir = (base / a.out) if not Path(a.out).is_absolute() else Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    http = Http((base / a.cache) if not Path(a.cache).is_absolute() else Path(a.cache))
    global CALIB
    CALIB = None if a.no_calib else calib.load(base)
    if CALIB:
        info = CALIB.get("_info", {})
        print(f"Kalibracja z backtestu {info.get('od','?')} → {info.get('do','?')} (n={info.get('n','?')})")

    if a.backtest:
        s, e = (dt.date.fromisoformat(x) for x in a.backtest)
        print(f"Backtest {s} → {e} (pierwsze uruchomienie pobiera dużo danych, potem działa z cache)")
        backtest(http, s, e, a.workers, out_dir, base)
        return

    if a.date:
        day = dt.date.fromisoformat(a.date)
    else:
        now = dt.datetime.now(TZ_PL)
        # w nocy (przed 6:00 w Polsce) trwają jeszcze mecze z poprzedniej daty – przebiegi „składy” (00:30, 02:30)
        # dotyczą właśnie ich; od 6:00 wszystkie mecze z poprzedniej nocy są już zakończone → raport na nowy dzień
        day = (now - dt.timedelta(days=1)).date() if now.hour < 6 else now.date()
    site = None
    if a.site:
        site = (base / a.site) if not Path(a.site).is_absolute() else Path(a.site)
        site.mkdir(parents=True, exist_ok=True)

    if site:
        try:
            write_results(http, site, day)   # wyniki z poprzednich dni – do rozliczania kuponów
        except Exception as e:
            print(f"  ! wyniki: {e}", file=sys.stderr)

    elc_ok, elc_rows = False, []
    if not a.no_elc:
        print("Bonusy ELC – szukam młodych zawodników i symuluję resztę sezonu...")
        try:
            import elc_model
            elc_rows = elc_model.run(http, day, a.workers, base / "elc.csv")
            elc_path = (site / "elc.html") if site else (out_dir / f"elc_{day}.html")
            elc_model.write_page(elc_rows, day, elc_path, "index.html" if site else f"nhl_{day}.html")
            print(f"Bonusy ELC: {len(elc_rows)} zawodników → {elc_path}")
            elc_ok = True
        except Exception as e:  # ELC nie może zablokować raportu dziennego
            print(f"  ! Bonusy ELC pominięte: {e}", file=sys.stderr)

    print(f"NHL {day} – pobieram terminarz i dane...")
    rows, games, _ = analyse_day(http, day, a.workers)
    if not games:
        nxt = None
        try:
            nxt = next_game_day(http, day)
        except Exception:
            pass
        print(f"Brak meczów NHL w dniu {day}." + (f" Najbliższe mecze: {nxt}." if nxt else ""))
        if site:
            write_status(site, day, 0, nxt)
        return
    print(f"Meczów: {len(games)}, zawodników: {len(rows)}")
    global LAST_LU
    try:
        LAST_LU = lineup_mod.fetch(http, games)
        if LAST_LU:
            n_in, n_out = lineup_mod.apply(rows, LAST_LU)
            print(f"Składy potwierdzone: {len(LAST_LU)} z {len(games)} meczów (powroty do gry: {n_in}, poza składem: {n_out})")
    except Exception as e:
        print(f"  ! składy meczowe: {e}", file=sys.stderr)
    global LAST_BNEXT, LAST_PPT
    try:
        LAST_PPT = pp_mod.enrich(http, rows, day, season_of(day))
    except Exception as e:
        print(f"  ! Przewagi pominięte: {e}", file=sys.stderr)
    try:
        special.enrich(http, rows, day, season_of(dt.date.today()), a.workers)
        LAST_BNEXT = special.upcoming(http, day, get_schedule, get_roster, season_of(dt.date.today()), a.workers)
    except Exception as e:  # urodziny i jubileusze nie mogą zablokować raportu
        print(f"  ! Okazje (urodziny/jubileusze) pominięte: {e}", file=sys.stderr)
    global LAST_PO, LAST_HIST, LAST_STARS, LAST_TOT
    try:
        LAST_TOT = totals_mod.build(rows, games, (CALIB or {}).get("totals"))
        LAST_TOT = {"games": LAST_TOT, "calibrated": bool((CALIB or {}).get("totals"))}
    except Exception as e:
        print(f"  ! totale pominięte: {e}", file=sys.stderr)
    global LAST_PEN
    try:
        # streszczenia meczów i tabele historyczne trzymamy w pamięci podręcznej (nie w repo – nie puchnie);
        # stary plik docs/pen_games.json jest jednorazowo przenoszony
        LAST_PEN = pen_mod.build(http, rows, games, day, season_of(day), season_of(dt.date.today()),
                                 http.cache / "pen_games.json", a.workers, LAST_MOT,
                                 legacy=(site / "pen_games.json") if site else None,
                                 stand_path=http.cache / "pen_standings.json")
        if LAST_PEN and LAST_PEN.get("cal"):
            c = LAST_PEN["cal"]
            print(f"Kary: {LAST_PEN['n_store']} meczów w danych, kalibracja na {c['gpim']['n']} – skala minut kar {c['gpim']['a']}, "
                  f"bójki a={c['fight']['a']} b={c['fight']['b']}")
            for x in c.get("ctx", []):
                if "pim" in x:
                    print(f"  {x['lab']}: n={x['n']}, minuty kar ×{x['pim']}, bójki ×{x['fight']} (±{x['se']})")
    except Exception as e:
        print(f"  ! kary pominięte: {e}", file=sys.stderr)
    try:
        if season_of(day) >= season_of(dt.date.today()):
            LAST_PO = playoff_sim.run(http, day, season_of(day), (site / "playoff_odds.json") if site else None)
    except Exception as e:  # symulacja nie może zablokować raportu
        print(f"  ! szanse na playoff pominięte: {e}", file=sys.stderr)
    try:
        teams = sorted((LAST_MOT or {}).get("teams", {}) or {t for g in games for t in (g["awayTeam"]["abbrev"], g["homeTeam"]["abbrev"])})
        LAST_HIST = history_mod.for_teams(http, teams, dt.date.today(), season_of(day))
        if LAST_HIST:
            print(f"Historia klubów: {len(teams)} drużyn, playoff {LAST_HIST['from']}–{LAST_HIST['last']}")
    except Exception as e:
        print(f"  ! historia klubów pominięta: {e}", file=sys.stderr)
    global LAST_AGE
    try:
        if season_of(day) >= season_of(dt.date.today()):
            LAST_AGE = age_mod.build(http, season_of(day), day, a.workers)
            if LAST_AGE:
                h = LAST_AGE.get("hist") or {}
                print(f"Wiek drużyn: {len(LAST_AGE['teams'])} drużyn" + (
                    f"; historia {h['n']} drużyno-sezonów: korelacja wiek–finisz {h['corr']} (±{h['corr_ci']}), "
                    f"młodsze {h['young']['d']:+.3f}, starsze {h['old']['d']:+.3f}" if h else ""))
    except Exception as e:
        print(f"  ! wiek drużyn pominięty: {e}", file=sys.stderr)
    global LAST_BLOWN
    try:
        if season_of(day) >= season_of(dt.date.today()):
            LAST_BLOWN = blown_mod.build(http, season_of(day), day, a.workers)
            if LAST_BLOWN:
                b = LAST_BLOWN["all"]
                print(f"Prowadzenie 3:0: {b['n']} razy w {LAST_BLOWN['games']} meczach, bez wygranej w 60 min: {b.get('fail', 0)}")
    except Exception as e:
        print(f"  ! prowadzenie 3:0 pominięte: {e}", file=sys.stderr)
    global LAST_STREAKS
    try:
        if season_of(day) >= season_of(dt.date.today()):
            LAST_STREAKS = streaks_mod.build(http, season_of(day), http.cache / "streaks.json", a.workers)
            if LAST_STREAKS:
                print(f"Serie drużyn: {len(LAST_STREAKS['teams'])} drużyn")
    except Exception as e:
        print(f"  ! serie drużyn pominięte: {e}", file=sys.stderr)
    try:
        if season_of(day) >= season_of(dt.date.today()):
            tgp = {t: v.get("gp") for t, v in ((LAST_MOT or {}).get("teams") or {}).items()}
            LAST_STARS = stars_mod.build(http, day, season_of(day), tgp, motivation.games_in_season(season_of(day)))
    except Exception as e:
        print(f"  ! gwiazdy pominięte: {e}", file=sys.stderr)
    if site:
        # ostatnia udana wersja „Gwiazd” – gdy API statystyk zawiedzie, zakładka nie znika
        keep = Path(site) / "stars_last.json"
        if LAST_STARS:
            keep.write_text(json.dumps({"date": day.isoformat(), "stars": LAST_STARS}, ensure_ascii=False), encoding="utf-8")
        elif keep.exists():
            try:
                old = json.loads(keep.read_text(encoding="utf-8"))
                LAST_STARS = dict(old["stars"], stale=old["date"])
                print(f"  ! gwiazdy: pokazuję ostatnią udaną wersję z {old['date']}", file=sys.stderr)
            except Exception:
                pass
    if site:
        write_status(site, day, len(games))
    if elc_rows:
        import elc_model
        elc_model.attach_to_daily(rows, elc_rows)
        n_chase = sum(1 for r in rows if r.get("elc", {}).get("chase"))
        print(f"Goniący bonus ELC w dzisiejszych meczach: {n_chase}")

    if site:
        page = write_site(rows, games, day, site, elc=elc_ok)
        print(f"Strona zaktualizowana: {page}")
        return

    html_path = out_dir / f"nhl_{day}.html"
    csv_path = out_dir / f"nhl_{day}.csv"
    write_html(rows, games, day, html_path, csv_url=csv_path.name, elc_url=f"elc_{day}.html" if elc_ok else None)
    write_csv(rows, csv_path)
    print(f"Raport: {html_path}\nCSV:    {csv_path}")
    if not a.no_open:
        webbrowser.open(html_path.resolve().as_uri())


if __name__ == "__main__":
    main()
