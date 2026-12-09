#!/usr/bin/env python3
"""Buduje places_na.json – miejscowości USA i Kanady (≥500 mieszkańców, GeoNames przez pakiet geonamescache, MIT/CC-BY)
leżące do MAX_KM od którejkolwiek hali NHL. Uruchamiane raz, ręcznie:
    pip install geonamescache && python tools/build_places.py
"""
import json, math, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arenas import ARENAS
from places import norm

MAX_KM = 260
CA_PROV = {"01": "AB", "02": "BC", "03": "MB", "04": "NB", "05": "NL", "07": "NS", "08": "ON", "09": "PE",
           "10": "QC", "11": "SK", "12": "YT", "13": "NT", "14": "NU"}


def km(a, b, c, d):
    p = math.pi / 180
    h = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def main():
    import geonamescache
    cities = geonamescache.GeonamesCache(min_city_population=500).get_cities()
    out = {"USA": {}, "CAN": {}}
    for c in cities.values():
        cc = {"US": "USA", "CA": "CAN"}.get(c["countrycode"])
        if not cc:
            continue
        reg = c["admin1code"] if cc == "USA" else CA_PROV.get(c["admin1code"])
        if not reg:
            continue
        lat, lon = round(c["latitude"], 3), round(c["longitude"], 3)
        if min(km(lat, lon, a[3], a[4]) for a in ARENAS.values()) > MAX_KM:
            continue
        out[cc].setdefault(reg, {})
        for nmx in {c["name"]}:
            k = norm(nmx)
            if k and k not in out[cc][reg]:
                out[cc][reg][k] = [lat, lon]
    path = Path(__file__).resolve().parents[1] / "places_na.json"
    path.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(path, sum(len(v) for r in out.values() for v in r.values()), "nazw")


if __name__ == "__main__":
    main()
