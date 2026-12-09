# -*- coding: utf-8 -*-
"""Hale NHL: (miasto, stan/prowincja, kraj, szer., dł.). Współrzędne z dokładnością do kilkuset metrów – do liczenia
odległości od miejsca urodzenia zawodnika (mecz w rodzinnych stronach)."""
ARENAS = {
    "ANA": ("Anaheim", "CA", "USA", 33.8078, -117.8765),
    "BOS": ("Boston", "MA", "USA", 42.3662, -71.0621),
    "BUF": ("Buffalo", "NY", "USA", 42.8750, -78.8764),
    "CGY": ("Calgary", "AB", "CAN", 51.0374, -114.0519),
    "CAR": ("Raleigh", "NC", "USA", 35.8033, -78.7219),
    "CHI": ("Chicago", "IL", "USA", 41.8807, -87.6742),
    "COL": ("Denver", "CO", "USA", 39.7487, -105.0077),
    "CBJ": ("Columbus", "OH", "USA", 39.9693, -83.0061),
    "DAL": ("Dallas", "TX", "USA", 32.7905, -96.8103),
    "DET": ("Detroit", "MI", "USA", 42.3411, -83.0553),
    "EDM": ("Edmonton", "AB", "CAN", 53.5469, -113.4979),
    "FLA": ("Sunrise", "FL", "USA", 26.1584, -80.3256),
    "LAK": ("Los Angeles", "CA", "USA", 34.0430, -118.2673),
    "MIN": ("St. Paul", "MN", "USA", 44.9448, -93.1010),
    "MTL": ("Montréal", "QC", "CAN", 45.4960, -73.5693),
    "NSH": ("Nashville", "TN", "USA", 36.1592, -86.7785),
    "NJD": ("Newark", "NJ", "USA", 40.7334, -74.1711),
    "NYI": ("Elmont", "NY", "USA", 40.7171, -73.7256),
    "NYR": ("New York", "NY", "USA", 40.7505, -73.9934),
    "OTT": ("Ottawa", "ON", "CAN", 45.2969, -75.9271),
    "PHI": ("Philadelphia", "PA", "USA", 39.9012, -75.1720),
    "PIT": ("Pittsburgh", "PA", "USA", 40.4394, -79.9892),
    "SJS": ("San Jose", "CA", "USA", 37.3328, -121.9012),
    "SEA": ("Seattle", "WA", "USA", 47.6221, -122.3540),
    "STL": ("St. Louis", "MO", "USA", 38.6268, -90.2026),
    "TBL": ("Tampa", "FL", "USA", 27.9428, -82.4519),
    "TOR": ("Toronto", "ON", "CAN", 43.6435, -79.3791),
    "UTA": ("Salt Lake City", "UT", "USA", 40.7683, -111.9011),
    "VAN": ("Vancouver", "BC", "CAN", 49.2778, -123.1088),
    "VGK": ("Las Vegas", "NV", "USA", 36.1028, -115.1784),
    "WSH": ("Washington", "DC", "USA", 38.8981, -77.0209),
    "WPG": ("Winnipeg", "MB", "CAN", 49.8928, -97.1436),
}


# strefa czasowa hali (do zmiany stref w podróży i godziny lokalnej meczu)
TZ = {
    "ANA": "America/Los_Angeles", "LAK": "America/Los_Angeles", "SJS": "America/Los_Angeles",
    "SEA": "America/Los_Angeles", "VAN": "America/Vancouver", "VGK": "America/Los_Angeles",
    "CGY": "America/Edmonton", "EDM": "America/Edmonton", "COL": "America/Denver", "UTA": "America/Denver",
    "CHI": "America/Chicago", "DAL": "America/Chicago", "MIN": "America/Chicago", "NSH": "America/Chicago",
    "STL": "America/Chicago", "WPG": "America/Winnipeg",
    "BOS": "America/New_York", "BUF": "America/New_York", "CAR": "America/New_York", "CBJ": "America/New_York",
    "DET": "America/Detroit", "FLA": "America/New_York", "MTL": "America/Toronto", "NJD": "America/New_York",
    "NYI": "America/New_York", "NYR": "America/New_York", "OTT": "America/Toronto", "PHI": "America/New_York",
    "PIT": "America/New_York", "TBL": "America/New_York", "TOR": "America/Toronto", "WSH": "America/New_York",
}
