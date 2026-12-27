"""Geometry helpers and the priority score.

priority = 100 * (0.40 * severity + 0.25 * upvotes + 0.20 * age + 0.15 * critical place)
Each part is scaled to 0..1 first. The breakdown is returned so the dashboard can EXPLAIN a score.
"""
import functools
import json
import math
import time

from . import config


def haversine_m(lat1, lng1, lat2, lng2):
    """Distance in metres between two GPS points."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# ---------------------------------------------------------------- wards
@functools.lru_cache(maxsize=1024)
def _parse_geometry(text):
    return json.loads(text)


def _ring_contains(ring, lat, lng):
    """Ray casting. `ring` is a GeoJSON ring: a list of [lng, lat] points."""
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > lat) != (yj > lat) and lng < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def polygon_contains(geometry, lat, lng):
    """True if the point is inside a GeoJSON Polygon / MultiPolygon (holes respected)."""
    if geometry["type"] == "Polygon":
        polygons = [geometry["coordinates"]]
    elif geometry["type"] == "MultiPolygon":
        polygons = geometry["coordinates"]
    else:
        return False
    for poly in polygons:
        if _ring_contains(poly[0], lat, lng) and not any(_ring_contains(h, lat, lng) for h in poly[1:]):
            return True
    return False


def assign_ward(conn, lat, lng):
    """Ward id for a point.

    Wards with real boundaries (imported GeoJSON) are matched by point-in-polygon; a point outside
    every boundary gets no ward. If no ward has a boundary yet (demo data) the nearest centre is used.
    """
    wards = conn.execute("SELECT id, lat, lng, polygon FROM wards").fetchall()
    with_poly = [w for w in wards if w["polygon"]]
    if with_poly:
        for w in with_poly:
            if polygon_contains(_parse_geometry(w["polygon"]), lat, lng):
                return w["id"]
        return None
    best, best_d = None, None
    for w in wards:
        d = haversine_m(lat, lng, w["lat"], w["lng"])
        if best_d is None or d < best_d:
            best, best_d = w["id"], d
    return best


nearest_ward = assign_ward  # old name, kept so nothing else breaks


def near_critical(conn, lat, lng):
    for p in conn.execute("SELECT lat, lng FROM critical_places"):
        if haversine_m(lat, lng, p["lat"], p["lng"]) <= config.CRITICAL_PLACE_RADIUS_M:
            return True
    return False


# ---------------------------------------------------------------- priority
def priority_breakdown(severity, upvotes, created_at, category, near_crit, now=None):
    now = now or time.time()
    sla_h = config.CATEGORIES[category]["sla_hours"]
    age_h = max(0.0, (now - created_at) / 3600)
    parts = {
        "severity": (severity - 1) / 4,
        "upvotes": min(upvotes / config.UPVOTES_FOR_MAX, 1.0),
        "age": min(age_h / sla_h, 1.0),
        "critical_place": 1.0 if near_crit else 0.0,
    }
    weights = {
        "severity": config.W_SEVERITY,
        "upvotes": config.W_UPVOTES,
        "age": config.W_AGE,
        "critical_place": config.W_CRITICAL,
    }
    points = {k: round(100 * weights[k] * v, 1) for k, v in parts.items()}
    return round(sum(points.values()), 1), points


def priority_score(severity, upvotes, created_at, category, near_crit, now=None):
    return priority_breakdown(severity, upvotes, created_at, category, near_crit, now)[0]
