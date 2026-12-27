"""SQLite storage. Plain sqlite3 keeps setup to zero; swap for PostgreSQL + PostGIS later."""
import random
import sqlite3
import time
from contextlib import contextmanager

from . import config, scoring, security

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('citizen','officer','admin')),
    ward_id INTEGER,
    email TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS wards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    polygon TEXT
);
CREATE TABLE IF NOT EXISTS critical_places (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    lat REAL NOT NULL,
    lng REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id),
    category TEXT NOT NULL,
    severity INTEGER NOT NULL CHECK (severity BETWEEN 1 AND 5),
    severity_source TEXT NOT NULL DEFAULT 'citizen',
    description TEXT NOT NULL DEFAULT '',
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    ward_id INTEGER REFERENCES wards(id),
    photo TEXT,
    after_photo TEXT,
    phash TEXT,
    ai_category TEXT,
    ai_confidence REAL,
    near_critical INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open','in_progress','resolved','escalated')),
    upvotes INTEGER NOT NULL DEFAULT 1,
    escalation_level INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    original_due_at REAL NOT NULL,
    due_at REAL NOT NULL,
    resolved_at REAL
);
CREATE INDEX IF NOT EXISTS idx_reports_status ON reports(status);
CREATE INDEX IF NOT EXISTS idx_reports_geo ON reports(lat, lng);
CREATE TABLE IF NOT EXISTS upvotes (
    report_id INTEGER NOT NULL REFERENCES reports(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    PRIMARY KEY (report_id, user_id)
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL,
    report_id INTEGER REFERENCES reports(id),
    data TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    read INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications(user_id, read);
CREATE TABLE IF NOT EXISTS status_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL REFERENCES reports(id),
    status TEXT NOT NULL,
    by_user INTEGER,
    note TEXT NOT NULL DEFAULT '',
    at REAL NOT NULL
);
"""

# Demo data: rough zone centres of the chosen city (see backend/cities.py; CIVICLENS_CITY picks it).
DEMO_WARDS = config._CITY["wards"]
DEMO_CRITICAL = config._CITY["critical"]


def connect():
    # check_same_thread=False: FastAPI may run one request's dependencies and handler on different
    # worker threads. Each request still gets its own connection and uses it one step at a time.
    conn = sqlite3.connect(config.DB_PATH, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def session():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _add_column_if_missing(conn, table, column, decl):
    cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def init_db():
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    with session() as conn:
        conn.executescript(SCHEMA)
        # upgrade databases created by the first starter version
        _add_column_if_missing(conn, "users", "email", "TEXT")
        _add_column_if_missing(conn, "wards", "polygon", "TEXT")
        if config.DEMO_DATA:
            seed_base(conn)


def create_user(conn, username, password, role="citizen", ward_id=None, email=None):
    salt, pw_hash = security.hash_password(password)
    cur = conn.execute(
        "INSERT INTO users (username, password_hash, salt, role, ward_id, email, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (username, pw_hash, salt, role, ward_id, email, time.time()),
    )
    return cur.lastrowid


def seed_base(conn):
    """Wards, critical places and demo accounts. Runs once on an empty database."""
    if conn.execute("SELECT COUNT(*) FROM wards").fetchone()[0]:
        return
    conn.executemany("INSERT INTO wards (name, lat, lng) VALUES (?,?,?)", DEMO_WARDS)
    conn.executemany("INSERT INTO critical_places (name, kind, lat, lng) VALUES (?,?,?,?)", DEMO_CRITICAL)
    create_user(conn, "admin", config.STAFF_PASSWORD or "admin123", "admin")
    for ward_id, (name, _, _) in enumerate(DEMO_WARDS, start=1):
        create_user(conn, "officer_" + name.lower().replace(" ", ""), config.STAFF_PASSWORD or "officer123",
                    "officer", ward_id)
    create_user(conn, "citizen", "citizen123", "citizen")


def insert_report(conn, *, user_id, category, severity, lat, lng, description="", photo=None,
                  phash=None, severity_source="citizen", ai_category=None, ai_confidence=None,
                  created_at=None, status="open", resolved_at=None, upvotes=1):
    created_at = created_at or time.time()
    due = created_at + config.CATEGORIES[category]["sla_hours"] * 3600
    cur = conn.execute(
        """INSERT INTO reports (user_id, category, severity, severity_source, description, lat, lng,
               ward_id, photo, phash, ai_category, ai_confidence, near_critical, status, upvotes,
               created_at, original_due_at, due_at, resolved_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (user_id, category, severity, severity_source, description, lat, lng,
         scoring.assign_ward(conn, lat, lng), photo, phash, ai_category, ai_confidence,
         int(scoring.near_critical(conn, lat, lng)), status, upvotes, created_at, due, due, resolved_at),
    )
    rid = cur.lastrowid
    conn.execute("INSERT INTO status_log (report_id, status, by_user, note, at) VALUES (?,?,?,?,?)",
                 (rid, status, user_id, "Report created", created_at))
    return rid


def seed_demo_reports(conn, n=40):
    """Fake-but-realistic reports so dashboards and the heatmap have something to show."""
    rng = random.Random(42)
    wards = conn.execute("SELECT * FROM wards").fetchall()
    citizen = conn.execute("SELECT id FROM users WHERE username='citizen'").fetchone()
    cats = list(config.CATEGORIES)
    now = time.time()
    for _ in range(n):
        w = rng.choice(wards)
        cat = rng.choice(cats)
        age_h = rng.uniform(1, 150)
        created = now - age_h * 3600
        resolved = rng.random() < 0.35
        sla = config.CATEGORIES[cat]["sla_hours"]
        resolved_at = created + rng.uniform(0.3, 1.4) * sla * 3600 if resolved else None
        if resolved_at and resolved_at > now:
            resolved_at = now
        insert_report(
            conn, user_id=citizen["id"], category=cat, severity=rng.randint(1, 5),
            lat=w["lat"] + rng.uniform(-0.012, 0.012), lng=w["lng"] + rng.uniform(-0.012, 0.012),
            description="Demo report", created_at=created,
            status="resolved" if resolved else "open", resolved_at=resolved_at,
            upvotes=rng.randint(1, 9), severity_source="demo",
        )
