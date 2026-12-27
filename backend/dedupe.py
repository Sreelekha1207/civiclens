"""Duplicate detection: same category + nearby + (very close OR similar photo)."""
from . import config, images, scoring


def find_duplicate(conn, category, lat, lng, phash):
    """Return the closest matching unresolved report row, or None."""
    # cheap bounding box first (about 0.0005 deg = 55 m), exact distance second
    box = config.DUPLICATE_RADIUS_M / 111_000 * 1.5
    rows = conn.execute(
        """SELECT * FROM reports
           WHERE category = ? AND status != 'resolved'
             AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?""",
        (category, lat - box, lat + box, lng - box, lng + box),
    ).fetchall()
    best, best_d = None, None
    for r in rows:
        d = scoring.haversine_m(lat, lng, r["lat"], r["lng"])
        if d > config.DUPLICATE_RADIUS_M:
            continue
        similar = bool(phash and r["phash"] and
                       images.hamming(phash, r["phash"]) <= config.DUPLICATE_HASH_DISTANCE)
        if d <= config.DUPLICATE_CLOSE_M or similar:
            if best_d is None or d < best_d:
                best, best_d = r, d
    return best
