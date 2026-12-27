"""Ward boundaries, places import, accounts, demo wipe and the manage.py command line."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from backend import admin_tools, config, db, scoring, security

ROOT = Path(__file__).resolve().parent.parent
WARDS = ROOT / "data" / "sample_wards.geojson"
PLACES = ROOT / "data" / "sample_places.csv"


@pytest.fixture()
def fresh(tmp_path, monkeypatch):
    """An empty database (no demo data) just for this test."""
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "fresh.db"))
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "up")
    monkeypatch.setattr(config, "DEMO_DATA", False)
    db.init_db()
    with db.session() as conn:
        yield conn


def test_polygon_with_a_hole():
    donut = {"type": "Polygon", "coordinates": [
        [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]],
        [[4, 4], [6, 4], [6, 6], [4, 6], [4, 4]]]}
    assert scoring.polygon_contains(donut, lat=1, lng=1) is True
    assert scoring.polygon_contains(donut, lat=5, lng=5) is False      # inside the hole
    assert scoring.polygon_contains(donut, lat=20, lng=20) is False
    multi = {"type": "MultiPolygon", "coordinates": [donut["coordinates"][:1],
             [[[20, 20], [30, 20], [30, 30], [20, 30], [20, 20]]]]}
    assert scoring.polygon_contains(multi, lat=25, lng=25) is True


def test_import_wards_assigns_by_boundary_and_creates_officers(fresh):
    uid = db.create_user(fresh, "someone", "pw123456")
    inside = db.insert_report(fresh, user_id=uid, category="pothole", severity=3, lat=22.5801, lng=88.4151)
    outside = db.insert_report(fresh, user_id=uid, category="pothole", severity=3, lat=23.5, lng=89.5)
    assert fresh.execute("SELECT ward_id FROM reports WHERE id=?", (inside,)).fetchone()[0] is None  # no wards yet

    n, accounts = admin_tools.import_wards(fresh, WARDS, create_officers=True)
    assert n == 3 and len(accounts) == 3
    salt_lake = fresh.execute("SELECT id FROM wards WHERE name='Salt Lake'").fetchone()["id"]
    assert fresh.execute("SELECT ward_id FROM reports WHERE id=?", (inside,)).fetchone()[0] == salt_lake
    assert fresh.execute("SELECT ward_id FROM reports WHERE id=?", (outside,)).fetchone()[0] is None
    assert scoring.assign_ward(fresh, 22.5801, 88.4151) == salt_lake

    user, password = accounts[0]
    row = fresh.execute("SELECT * FROM users WHERE username=?", (user,)).fetchone()
    assert row["role"] == "officer" and row["ward_id"] is not None
    assert security.verify_password(password, row["salt"], row["password_hash"])

    # importing again updates, never duplicates
    n2, accounts2 = admin_tools.import_wards(fresh, WARDS, create_officers=True)
    assert n2 == 3 and accounts2 == [] and fresh.execute("SELECT COUNT(*) FROM wards").fetchone()[0] == 3


def test_import_places_updates_existing_reports(fresh):
    uid = db.create_user(fresh, "someone", "pw123456")
    rid = db.insert_report(fresh, user_id=uid, category="pothole", severity=3, lat=22.5791, lng=88.4141)
    assert fresh.execute("SELECT near_critical FROM reports WHERE id=?", (rid,)).fetchone()[0] == 0
    assert admin_tools.import_places(fresh, PLACES) == 2
    assert fresh.execute("SELECT near_critical FROM reports WHERE id=?", (rid,)).fetchone()[0] == 1


def test_create_user_rules(fresh):
    admin_tools.import_wards(fresh, WARDS)
    pw = admin_tools.create_user(fresh, "meera", "officer", ward_name="Jadavpur")
    assert len(pw) >= 8
    assert fresh.execute("SELECT ward_id FROM users WHERE username='meera'").fetchone()[0] is not None
    with pytest.raises(ValueError):
        admin_tools.create_user(fresh, "meera")
    with pytest.raises(ValueError):
        admin_tools.create_user(fresh, "x1", "officer", ward_name="Atlantis")


def test_wipe_demo_removes_everything_demo(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "demo.db"))
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "up")
    monkeypatch.setattr(config, "DEMO_DATA", True)
    db.init_db()
    with db.session() as conn:
        db.seed_demo_reports(conn, 10)
        assert conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0] == 10
        admin_tools.wipe_demo(conn)
        for table in ("reports", "wards", "users", "critical_places", "upvotes", "status_log"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table


def test_old_database_is_upgraded(tmp_path, monkeypatch):
    """A database made by the first starter version (no email / polygon columns) keeps working."""
    import sqlite3
    path = str(tmp_path / "old.db")
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL, salt TEXT NOT NULL, role TEXT NOT NULL, ward_id INTEGER, created_at REAL NOT NULL);
        CREATE TABLE wards (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, lat REAL NOT NULL, lng REAL NOT NULL);
    """)
    con.commit(); con.close()
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "up")
    monkeypatch.setattr(config, "DEMO_DATA", False)
    db.init_db()
    with db.session() as conn:
        assert "email" in [r["name"] for r in conn.execute("PRAGMA table_info(users)")]
        assert "polygon" in [r["name"] for r in conn.execute("PRAGMA table_info(wards)")]


def test_manage_command_line(tmp_path):
    env = dict(os.environ, CIVICLENS_DB=str(tmp_path / "cli.db"), CIVICLENS_UPLOADS=str(tmp_path / "up"),
               CIVICLENS_DEMO="0", CIVICLENS_AI="off")
    run = lambda *a: subprocess.run([sys.executable, "manage.py", *a], cwd=ROOT, env=env,
                                    capture_output=True, text=True)
    r = run("import-wards", str(WARDS), "--create-officers")
    assert r.returncode == 0 and "Imported 3 ward" in r.stdout and "officer_saltlake" in r.stdout
    r = run("create-user", "boss", "--role", "admin")
    assert r.returncode == 0 and "Password:" in r.stdout
    assert run("create-user", "boss").returncode == 1
    assert run("wipe-demo").returncode == 1                       # needs --yes
    assert run("import-places", str(PLACES)).stdout.strip() == "Imported 2 place(s)."
    assert run("import-wards", "missing.geojson").returncode == 1


def test_staff_password_env_overrides_demo_passwords(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "s.db"))
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "up")
    monkeypatch.setattr(config, "DEMO_DATA", True)
    monkeypatch.setattr(config, "STAFF_PASSWORD", "MyOwn#Pass9")
    db.init_db()
    with db.session() as conn:
        for username in ("admin", db.DEMO_WARDS and "officer_" + admin_tools.slug(db.DEMO_WARDS[0][0])):
            row = conn.execute("SELECT salt, password_hash FROM users WHERE username=?", (username,)).fetchone()
            assert security.verify_password("MyOwn#Pass9", row["salt"], row["password_hash"])
            assert not security.verify_password("admin123", row["salt"], row["password_hash"])
