"""Data-management helpers used by manage.py (and tested directly).

    python manage.py import-wards data/sample_wards.geojson --create-officers
    python manage.py import-places data/sample_places.csv
    python manage.py create-user admin --role admin
    python manage.py wipe-demo --yes
"""
import csv
import json
import re
import secrets

from . import db, scoring

NAME_KEYS = ("name", "NAME", "Name", "ward_name", "WARD_NAME", "ward", "Ward", "WARD", "ward_no", "WARD_NO", "id")


def slug(text):
    return re.sub(r"[^a-z0-9]+", "", text.lower()) or "ward"


def _outer_ring(geometry):
    if geometry["type"] == "Polygon":
        return geometry["coordinates"][0]
    # MultiPolygon: use the ring with the most points as the "main" one
    return max((p[0] for p in geometry["coordinates"]), key=len)


def _centroid(geometry):
    ring = _outer_ring(geometry)
    pts = ring[:-1] if len(ring) > 1 and ring[0] == ring[-1] else ring
    return (sum(p[1] for p in pts) / len(pts), sum(p[0] for p in pts) / len(pts))  # lat, lng


def reassign_wards(conn):
    """Recompute the ward of every report (after wards changed). Returns how many reports moved."""
    moved = 0
    for r in conn.execute("SELECT id, lat, lng, ward_id FROM reports").fetchall():
        w = scoring.assign_ward(conn, r["lat"], r["lng"])
        if w != r["ward_id"]:
            conn.execute("UPDATE reports SET ward_id = ? WHERE id = ?", (w, r["id"]))
            moved += 1
    return moved


def recompute_critical(conn):
    for r in conn.execute("SELECT id, lat, lng FROM reports").fetchall():
        conn.execute("UPDATE reports SET near_critical = ? WHERE id = ?",
                     (int(scoring.near_critical(conn, r["lat"], r["lng"])), r["id"]))


def import_wards(conn, path, name_field=None, create_officers=False):
    """Load ward boundaries from a GeoJSON FeatureCollection. Existing wards with the same name are updated.

    Returns (wards_imported, [(officer_username, password), ...]).
    """
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    features = data["features"] if data.get("type") == "FeatureCollection" else [data]
    imported, new_accounts = 0, []
    for i, feat in enumerate(features, start=1):
        geom = feat.get("geometry") or {}
        if geom.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        props = feat.get("properties") or {}
        raw = props.get(name_field) if name_field else next((props[k] for k in NAME_KEYS if props.get(k) not in (None, "")), None)
        name = str(raw).strip() if raw not in (None, "") else f"Ward {i}"
        if name.isdigit():
            name = f"Ward {name}"
        lat, lng = _centroid(geom)
        row = conn.execute("SELECT id FROM wards WHERE name = ?", (name,)).fetchone()
        if row:
            conn.execute("UPDATE wards SET lat=?, lng=?, polygon=? WHERE id=?", (lat, lng, json.dumps(geom), row["id"]))
            ward_id = row["id"]
        else:
            ward_id = conn.execute("INSERT INTO wards (name, lat, lng, polygon) VALUES (?,?,?,?)",
                                   (name, lat, lng, json.dumps(geom))).lastrowid
        imported += 1
        if create_officers:
            username = "officer_" + slug(name)
            if not conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
                password = secrets.token_urlsafe(9)
                db.create_user(conn, username, password, "officer", ward_id)
                new_accounts.append((username, password))
    reassign_wards(conn)
    return imported, new_accounts


def import_places(conn, path):
    """Load schools / hospitals from a CSV with columns: name,kind,lat,lng. Returns the number added."""
    added = 0
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            try:
                lat, lng = float(row["lat"]), float(row["lng"])
            except (KeyError, TypeError, ValueError):
                continue
            conn.execute("INSERT INTO critical_places (name, kind, lat, lng) VALUES (?,?,?,?)",
                         ((row.get("name") or "Place").strip(), (row.get("kind") or "place").strip(), lat, lng))
            added += 1
    recompute_critical(conn)
    return added


def create_user(conn, username, role="citizen", ward_name=None, password=None, email=None):
    """Create an account. Returns the password (random if you did not give one)."""
    if conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
        raise ValueError(f"User '{username}' already exists.")
    ward_id = None
    if ward_name:
        w = conn.execute("SELECT id FROM wards WHERE name = ?", (ward_name,)).fetchone()
        if not w:
            raise ValueError(f"No ward called '{ward_name}'.")
        ward_id = w["id"]
    password = password or secrets.token_urlsafe(9)
    db.create_user(conn, username, password, role, ward_id, email)
    return password


def wipe_demo(conn):
    """Remove the built-in demo wards, places, accounts and fake reports so real data can be loaded."""
    demo_wards = [w[0] for w in db.DEMO_WARDS]
    demo_users = ["admin", "citizen"] + ["officer_" + slug(n) for n in demo_wards]
    conn.execute("DELETE FROM notifications WHERE report_id IN (SELECT id FROM reports WHERE severity_source='demo')")
    conn.execute("DELETE FROM upvotes WHERE report_id IN (SELECT id FROM reports WHERE severity_source='demo')")
    conn.execute("DELETE FROM status_log WHERE report_id IN (SELECT id FROM reports WHERE severity_source='demo')")
    conn.execute("DELETE FROM reports WHERE severity_source='demo'")
    marks = ",".join("?" * len(demo_users))
    ids = [r["id"] for r in conn.execute(f"SELECT id FROM users WHERE username IN ({marks})", demo_users)]
    if ids:
        m2 = ",".join("?" * len(ids))
        conn.execute(f"DELETE FROM notifications WHERE user_id IN ({m2})", ids)
        conn.execute(f"DELETE FROM tokens WHERE user_id IN ({m2})", ids)
        conn.execute(f"DELETE FROM upvotes WHERE user_id IN ({m2})", ids)
        conn.execute(f"UPDATE reports SET user_id = NULL WHERE user_id IN ({m2})", ids)
        conn.execute(f"DELETE FROM users WHERE id IN ({m2})", ids)
    wm = ",".join("?" * len(demo_wards))
    conn.execute(f"UPDATE reports SET ward_id = NULL WHERE ward_id IN (SELECT id FROM wards WHERE name IN ({wm}))", demo_wards)
    conn.execute(f"UPDATE users SET ward_id = NULL WHERE ward_id IN (SELECT id FROM wards WHERE name IN ({wm}))", demo_wards)
    conn.execute(f"DELETE FROM wards WHERE name IN ({wm})", demo_wards)
    conn.execute("DELETE FROM critical_places WHERE name LIKE 'Demo %'")
