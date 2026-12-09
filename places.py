# -*- coding: utf-8 -*-
"""Miejsce urodzenia -> odległość od hali NHL (mecz w rodzinnych stronach)."""
from __future__ import annotations

import json
import math
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from arenas import ARENAS

HOME_KM = 60        # „rodzinne miasto” (dojazd jak na mecz u siebie)
NEAR_KM = 250       # „blisko domu” – rodzina i znajomi bez problemu dojadą


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\bsainte\b|\bste\b\.?", "ste", s)
    s = re.sub(r"\bsaint\b|\bst\b\.?", "st", s)
    s = re.sub(r"\bmount\b|\bmt\b\.?", "mt", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def km(a, b, c, d):
    p = math.pi / 180
    h = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


@lru_cache(maxsize=1)
def _places():
    f = Path(__file__).with_name("places_na.json")
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def locate(city: str, region: str, country: str):
    """(szer., dł.) miejscowości albo None. Szukamy w danym stanie/prowincji; arena city jako dodatkowy skrót."""
    k = norm(city)
    if not k or country not in ("USA", "CAN"):
        return None
    hit = ((_places().get(country) or {}).get(region or "") or {}).get(k)
    if hit:
        return tuple(hit)
    for a in ARENAS.values():                       # np. „Montreal” bez akcentu – i tak znajdzie
        if a[2] == country and a[1] == region and norm(a[0]) == k:
            return a[3], a[4]
    return None


def hometown(land: dict, arena_team: str):
    """Czy hala `arena_team` jest w rodzinnych stronach zawodnika? -> dict albo None."""
    a = ARENAS.get(arena_team)
    if not a:
        return None
    city = (land.get("birthCity") or {}).get("default", "") if isinstance(land.get("birthCity"), dict) else land.get("birthCity") or ""
    reg = land.get("birthStateProvince")
    reg = (reg or {}).get("default", "") if isinstance(reg, dict) else (reg or "")
    country = land.get("birthCountry") or ""
    pos = locate(city, reg, country)          # granica nie przeszkadza: St. Catharines – Buffalo, Windsor – Detroit
    if pos:
        d = km(pos[0], pos[1], a[3], a[4])
        if d > NEAR_KM:
            return None
        return {"city": city, "region": reg, "km": round(d), "level": "home" if d <= HOME_KM else "near", "arena": a[0]}
    if reg and reg == a[1] and country == a[2]:                          # nie znamy miejscowości – ten sam stan/prowincja
        return {"city": city, "region": reg, "km": None, "level": "region", "arena": a[0]}
    return None
