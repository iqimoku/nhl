# -*- coding: utf-8 -*-
"""
Potwierdzone składy meczowe – z danych meczu w API NHL (gamecenter/{id}/play-by-play → rosterSpots).
NHL wpisuje skład meczowy (18 zawodników z pola + 2 bramkarzy) mniej więcej godzinę przed meczem.

Bezpiecznik: skład uznajemy za potwierdzony tylko, gdy drużyna ma 16–20 zawodników z pola i 1–3 bramkarzy
(pełna kadra = to jeszcze nie skład meczowy) – inaczej nic nie zmieniamy.
"""
from __future__ import annotations

API = "https://api-web.nhle.com/v1"


def fetch(http, games):
    """{gameId: {"teams": {skrót: [id zawodników z pola]}, "goalies": {skrót: [id]}}} – tylko potwierdzone składy."""
    out = {}
    for g in games:
        gid = g["id"]
        try:
            data = http.get(f"{API}/gamecenter/{gid}/play-by-play", ttl_hours=0.15) or {}
        except Exception:
            continue
        spots = data.get("rosterSpots") or []
        if not spots:
            continue
        tid = {}
        for side in ("homeTeam", "awayTeam"):
            t = data.get(side) or {}
            ab = t.get("abbrev") or g[side]["abbrev"]
            if t.get("id") is not None:
                tid[t["id"]] = ab
        sk, gk = {}, {}
        for p in spots:
            ab = tid.get(p.get("teamId"))
            pid = p.get("playerId")
            if not ab or pid is None:
                continue
            (gk if p.get("positionCode") == "G" else sk).setdefault(ab, []).append(int(pid))
        teams = {g["awayTeam"]["abbrev"], g["homeTeam"]["abbrev"]}
        if all(16 <= len(sk.get(t, [])) <= 20 and 1 <= len(gk.get(t, [])) <= 3 for t in teams):
            out[str(gid)] = {"teams": sk, "goalies": gk, "state": data.get("gameState", "")}
    return out


def apply(rows, lineups):
    """Zawodnik w potwierdzonym składzie = gra (także po przerwie); poza składem = nie gra."""
    n_in = n_out = 0
    for r in rows:
        lu = lineups.get(str(r["gameId"]))
        if not lu:
            continue
        ids = set(lu["teams"].get(r["team"], []))
        if r["id"] in ids:
            r["lu"] = "in"
            if r.get("inactive"):
                r["inactive"] = False
                r["status"] = "w składzie (potwierdzony) – powrót po przerwie"
                n_in += 1
        else:
            r["lu"] = "out"
            if not r.get("inactive"):
                r["inactive"] = True
                r["status"] = "poza składem meczowym (potwierdzony)"
                n_out += 1
    return n_in, n_out
