"""Demo cities. Ward centres are ROUGH neighbourhood centres, only there so the demo has something to show.
Real boundaries: see README "Real data" (python manage.py import-wards ...).

Pick one with the CIVICLENS_CITY environment variable or `python run.py --city vijayawada`.
"""

CITIES = {
    "visakhapatnam": {
        "label": "Visakhapatnam, Andhra Pradesh",
        "wards": [
            ("Dwaraka Nagar", 17.7265, 83.3030),
            ("MVP Colony", 17.7425, 83.3320),
            ("Gajuwaka", 17.6850, 83.2090),
            ("Madhurawada", 17.8000, 83.3600),
            ("Simhachalam", 17.7665, 83.2506),
        ],
        "critical": [
            ("Demo School A", "school", 17.7270, 83.3040),
            ("Demo Hospital B", "hospital", 17.7430, 83.3330),
            ("Demo School C", "school", 17.6855, 83.2095),
        ],
    },
    "vijayawada": {
        "label": "Vijayawada, Andhra Pradesh",
        "wards": [
            ("Governorpet", 16.5120, 80.6280),
            ("Benz Circle", 16.4985, 80.6560),
            ("Patamata", 16.4967, 80.6660),
            ("Gunadala", 16.5250, 80.6620),
            ("Kanuru", 16.4850, 80.7050),
        ],
        "critical": [
            ("Demo School A", "school", 16.5125, 80.6285),
            ("Demo Hospital B", "hospital", 16.4990, 80.6565),
            ("Demo School C", "school", 16.4855, 80.7055),
        ],
    },
    "guntur": {
        "label": "Guntur, Andhra Pradesh",
        "wards": [
            ("Brodipet", 16.3140, 80.4330),
            ("Arundelpet", 16.3010, 80.4350),
            ("Lakshmipuram", 16.3070, 80.4450),
            ("Pattabhipuram", 16.2940, 80.4300),
            ("Kothapet", 16.3040, 80.4560),
        ],
        "critical": [
            ("Demo School A", "school", 16.3145, 80.4335),
            ("Demo Hospital B", "hospital", 16.3075, 80.4455),
            ("Demo School C", "school", 16.2945, 80.4305),
        ],
    },
    "tirupati": {
        "label": "Tirupati, Andhra Pradesh",
        "wards": [
            ("Tirupati Centre", 13.6288, 79.4192),
            ("Alipiri", 13.6450, 79.4140),
            ("Tiruchanur", 13.6100, 79.4500),
            ("Korlagunta", 13.6350, 79.4400),
            ("Renigunta", 13.6460, 79.5080),
        ],
        "critical": [
            ("Demo School A", "school", 13.6293, 79.4197),
            ("Demo Hospital B", "hospital", 13.6355, 79.4405),
            ("Demo School C", "school", 13.6105, 79.4505),
        ],
    },
    # Used by the automated tests (their fixtures use these coordinates). Handy for the sample GeoJSON too.
    "kolkata": {
        "label": "Kolkata, West Bengal",
        "wards": [
            ("Salt Lake", 22.5800, 88.4150),
            ("Park Street", 22.5530, 88.3520),
            ("Howrah", 22.5958, 88.2636),
            ("Jadavpur", 22.4990, 88.3710),
            ("Dum Dum", 22.6230, 88.4170),
        ],
        "critical": [
            ("Demo School A", "school", 22.5810, 88.4160),
            ("Demo Hospital B", "hospital", 22.5540, 88.3530),
            ("Demo School C", "school", 22.4995, 88.3715),
        ],
    },
}

DEFAULT_CITY = "visakhapatnam"


def get_city(key):
    key = (key or DEFAULT_CITY).strip().lower()
    if key not in CITIES:
        raise SystemExit("Unknown CIVICLENS_CITY '%s'. Choose one of: %s" % (key, ", ".join(sorted(CITIES))))
    return key, CITIES[key]
