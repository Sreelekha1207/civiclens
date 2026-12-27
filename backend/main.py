"""CivicLens API.  Run from the project root:  uvicorn backend.main:app --reload"""
import asyncio
import csv
import io
import json
import time
import uuid
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import (Depends, FastAPI, File, Form, Header, HTTPException, Query,
                     Response, UploadFile)
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import classifier, config, db, dedupe, images, notify, scoring, security, sla


# ---------------------------------------------------------------- app setup
async def _escalation_loop():
    while True:
        await asyncio.sleep(config.ESCALATION_CHECK_SECONDS)
        try:
            with db.session() as conn:
                sla.escalate_overdue(conn)
        except Exception as exc:  # never let the background task die
            print("[escalation] error:", exc)


@asynccontextmanager
async def lifespan(_app):
    db.init_db()
    classifier.start_loading()          # loads the AI model in the background
    task = asyncio.create_task(_escalation_loop())
    yield
    task.cancel()


app = FastAPI(title="CivicLens", version="0.1.0", lifespan=lifespan)


def get_db():
    conn = db.connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------- auth
class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=30, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=6, max_length=100)


class RegisterBody(Credentials):
    email: Optional[str] = Field(None, max_length=120, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _user_dict(u):
    return {"id": u["id"], "username": u["username"], "role": u["role"], "ward_id": u["ward_id"],
            "email": u["email"]}


def current_user(authorization: Optional[str] = Header(None), conn=Depends(get_db)):
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    token = authorization.split(" ", 1)[1].strip()
    oldest_ok = time.time() - config.TOKEN_TTL_DAYS * 86400
    return conn.execute(
        "SELECT u.* FROM tokens t JOIN users u ON u.id = t.user_id WHERE t.token = ? AND t.created_at > ?",
        (token, oldest_ok),
    ).fetchone()


def require_user(user=Depends(current_user)):
    if user is None:
        raise HTTPException(401, "Please log in.")
    return user


def require_role(*roles):
    def dep(user=Depends(require_user)):
        if user["role"] not in roles:
            raise HTTPException(403, "You do not have permission to do that.")
        return user
    return dep


@app.post("/api/register", status_code=201)
def register(body: RegisterBody, conn=Depends(get_db)):
    if conn.execute("SELECT 1 FROM users WHERE username = ?", (body.username,)).fetchone():
        raise HTTPException(409, "That username is taken.")
    uid = db.create_user(conn, body.username, body.password, "citizen", email=body.email)
    return _login_response(conn, uid)


@app.post("/api/login")
def login(body: Credentials, conn=Depends(get_db)):
    u = conn.execute("SELECT * FROM users WHERE username = ?", (body.username,)).fetchone()
    if not u or not security.verify_password(body.password, u["salt"], u["password_hash"]):
        raise HTTPException(401, "Wrong username or password.")
    return _login_response(conn, u["id"])


def _login_response(conn, user_id):
    conn.execute("DELETE FROM tokens WHERE created_at < ?", (time.time() - config.TOKEN_TTL_DAYS * 86400,))
    token = security.new_token()
    conn.execute("INSERT INTO tokens (token, user_id, created_at) VALUES (?,?,?)",
                 (token, user_id, time.time()))
    u = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return {"token": token, "user": _user_dict(u)}


@app.get("/api/me")
def me(user=Depends(require_user)):
    return _user_dict(user)


# ---------------------------------------------------------------- meta
@app.get("/api/meta")
def meta(conn=Depends(get_db)):
    wards = [dict(w) for w in conn.execute("SELECT id, name, lat, lng FROM wards")]
    return {
        "categories": {k: v for k, v in config.CATEGORIES.items()},
        "ai_enabled": classifier.is_ai_enabled(),
        "ai": classifier.status(),
        "email_enabled": notify.email_enabled(),
        "wards": wards,
        "city": {"key": config.CITY_KEY, "label": config.CITY_LABEL,
                 "lat": config._CITY["wards"][0][1], "lng": config._CITY["wards"][0][2]},
    }


# ---------------------------------------------------------------- reports
def serialize(r, user=None, voted_ids=None):
    now = time.time()
    score, parts = scoring.priority_breakdown(
        r["severity"], r["upvotes"], r["created_at"], r["category"], bool(r["near_critical"]), now)
    resolved = r["status"] == "resolved"
    return {
        "id": r["id"],
        "category": r["category"],
        "category_label": config.CATEGORIES[r["category"]]["label"],
        "severity": r["severity"],
        "severity_source": r["severity_source"],
        "description": r["description"],
        "lat": r["lat"],
        "lng": r["lng"],
        "ward_id": r["ward_id"],
        "ward_name": r["ward_name"] if "ward_name" in r.keys() else None,
        "photo": f"/uploads/{r['photo']}" if r["photo"] else None,
        "after_photo": f"/uploads/{r['after_photo']}" if r["after_photo"] else None,
        "status": r["status"],
        "upvotes": r["upvotes"],
        "priority": None if resolved else score,
        "priority_breakdown": None if resolved else parts,
        "near_critical": bool(r["near_critical"]),
        "ai_category": r["ai_category"],
        "ai_confidence": r["ai_confidence"],
        "escalation_level": r["escalation_level"],
        "created_at": r["created_at"],
        "due_at": r["due_at"],
        "resolved_at": r["resolved_at"],
        "overdue": (not resolved) and r["due_at"] < now,
        "mine": bool(user and r["user_id"] == user["id"]),
        "voted": bool(voted_ids and r["id"] in voted_ids),
    }


REPORT_SELECT = ("SELECT r.*, w.name AS ward_name FROM reports r "
                 "LEFT JOIN wards w ON w.id = r.ward_id")


def _fetch_report(conn, rid):
    r = conn.execute(REPORT_SELECT + " WHERE r.id = ?", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "Report not found.")
    return r


def _voted_ids(conn, user):
    if not user:
        return set()
    return {v["report_id"] for v in conn.execute(
        "SELECT report_id FROM upvotes WHERE user_id = ?", (user["id"],))}


def _save_jpeg(data):
    name = f"{uuid.uuid4().hex}.jpg"
    (config.UPLOAD_DIR / name).write_bytes(data)
    return name


def _read_photo(upload):
    data = upload.file.read(config.MAX_UPLOAD_BYTES + 1)
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Photo is too large (max 8 MB).")
    try:
        return images.process_upload(data)      # -> Processed(jpeg, phash, blurred)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.post("/api/reports")
def create_report(
    response: Response,
    photo: UploadFile = File(...),
    lat: float = Form(..., ge=-90, le=90),
    lng: float = Form(..., ge=-180, le=180),
    description: str = Form("", max_length=500),
    category: Optional[str] = Form(None),
    severity: Optional[int] = Form(None, ge=1, le=5),
    override_ai: bool = Form(False),
    user=Depends(require_user),
    conn=Depends(get_db),
):
    if category and category not in config.CATEGORIES:
        raise HTTPException(422, "Unknown category.")

    recent = conn.execute(
        "SELECT COUNT(*) FROM reports WHERE user_id = ? AND created_at > ?",
        (user["id"], time.time() - 3600)).fetchone()[0]
    if recent >= config.MAX_REPORTS_PER_HOUR:
        raise HTTPException(429, "Too many reports this hour. Please try again later.")

    proc = _read_photo(photo)
    ai = classifier.predict(proc.jpeg)

    # Photo clearly is not a street problem (selfie, indoor, screenshot)? Ask for a better photo.
    # (A trained model reports this as the class "other"; zero-shot CLIP sets not_civic.)
    ai_cat = ai.get("category") if ai.get("category") in config.CATEGORIES else None
    looks_not_civic = bool(ai.get("not_civic")) or ai.get("category") == "other"
    if looks_not_civic and ai["confidence"] >= config.AI_REJECT_CONFIDENCE and not override_ai:
        return JSONResponse(status_code=422, content={
            "code": "not_civic",
            "detail": "This photo does not look like a civic problem (a road or street issue). "
                      "Please take a clear photo of the problem and try again."})

    ai_trusted = bool(ai_cat and ai["confidence"] >= config.AI_MIN_CONFIDENCE)
    final_cat = category or (ai_cat if ai_trusted else None)   # the citizen's category choice wins
    if not final_cat:
        raise HTTPException(422, "Please choose a category (the AI could not tell what this is).")

    dup = dedupe.find_duplicate(conn, final_cat, lat, lng, proc.phash)
    if dup:
        already = conn.execute("SELECT 1 FROM upvotes WHERE report_id = ? AND user_id = ?",
                               (dup["id"], user["id"])).fetchone()
        if not already:
            conn.execute("INSERT INTO upvotes (report_id, user_id) VALUES (?,?)", (dup["id"], user["id"]))
            conn.execute("UPDATE reports SET upvotes = (SELECT COUNT(*) FROM upvotes WHERE report_id = ?) "
                         "WHERE id = ?", (dup["id"], dup["id"]))
        msg = ("You have already reported or voted for this issue." if already
               else "Someone already reported this. We added your vote instead.")
        return {"duplicate": True, "code": "duplicate_self" if already else "duplicate_added", "message": msg,
                "report": serialize(_fetch_report(conn, dup["id"]), user, _voted_ids(conn, user))}

    # Severity: the AI's estimate wins when it describes the category we are filing under
    # (people tend to over-rate their own report); otherwise the citizen's value, otherwise 3.
    if ai.get("severity") and ai_cat == final_cat:
        sev, sev_src = ai["severity"], "ai"
    elif severity:
        sev, sev_src = severity, "citizen"
    else:
        sev, sev_src = 3, "default"

    rid = db.insert_report(
        conn, user_id=user["id"], category=final_cat, severity=sev, severity_source=sev_src,
        lat=lat, lng=lng, description=description.strip(), photo=_save_jpeg(proc.jpeg), phash=proc.phash,
        ai_category=ai_cat, ai_confidence=ai["confidence"] or None)
    conn.execute("INSERT OR IGNORE INTO upvotes (report_id, user_id) VALUES (?,?)", (rid, user["id"]))
    row = _fetch_report(conn, rid)
    notify.create(conn, notify.staff_ids(conn, row["ward_id"]), "new_in_ward", rid, skip=user["id"])
    response.status_code = 201
    return {"duplicate": False, "code": "created", "message": "Report submitted. Thank you!",
            "ai": None if ai.get("source") == "manual" else
                  {k: ai.get(k) for k in ("category", "confidence", "severity", "source")},
            "privacy": {"blurred": proc.blurred},
            "report": serialize(row, user, _voted_ids(conn, user))}


@app.get("/api/reports")
def list_reports(
    status: Optional[str] = None,
    category: Optional[str] = None,
    ward_id: Optional[int] = None,
    mine: bool = False,
    limit: int = Query(200, ge=1, le=500),
    user=Depends(current_user),
    conn=Depends(get_db),
):
    sql, args = REPORT_SELECT + " WHERE 1=1", []
    if status:
        sql += " AND r.status = ?"; args.append(status)
    if category:
        sql += " AND r.category = ?"; args.append(category)
    if ward_id:
        sql += " AND r.ward_id = ?"; args.append(ward_id)
    if mine:
        if not user:
            raise HTTPException(401, "Please log in.")
        sql += " AND r.user_id = ?"; args.append(user["id"])
    rows = conn.execute(sql, args).fetchall()
    voted = _voted_ids(conn, user)
    items = [serialize(r, user, voted) for r in rows]
    # open work first, by priority; resolved reports last, newest first
    items.sort(key=lambda x: (x["status"] == "resolved",
                              -(x["priority"] or 0),
                              -(x["resolved_at"] or 0)))
    return items[:limit]


@app.get("/api/reports/{rid}")
def get_report(rid: int, user=Depends(current_user), conn=Depends(get_db)):
    r = _fetch_report(conn, rid)
    out = serialize(r, user, _voted_ids(conn, user))
    out["history"] = [dict(h) for h in conn.execute(
        "SELECT status, note, at FROM status_log WHERE report_id = ? ORDER BY at, id", (rid,))]
    return out


@app.post("/api/reports/{rid}/upvote")
def upvote(rid: int, user=Depends(require_user), conn=Depends(get_db)):
    r = _fetch_report(conn, rid)
    if r["status"] == "resolved":
        raise HTTPException(400, "This issue is already resolved.")
    conn.execute("INSERT OR IGNORE INTO upvotes (report_id, user_id) VALUES (?,?)", (rid, user["id"]))
    conn.execute("UPDATE reports SET upvotes = (SELECT COUNT(*) FROM upvotes WHERE report_id = ?) "
                 "WHERE id = ?", (rid, rid))
    return serialize(_fetch_report(conn, rid), user, _voted_ids(conn, user))


@app.patch("/api/reports/{rid}/status")
def update_status(
    rid: int,
    status: str = Form(...),
    note: str = Form("", max_length=300),
    after_photo: Optional[UploadFile] = File(None),
    user=Depends(require_role("officer", "admin")),
    conn=Depends(get_db),
):
    r = _fetch_report(conn, rid)
    if user["role"] == "officer" and user["ward_id"] and r["ward_id"] != user["ward_id"]:
        raise HTTPException(403, "This report belongs to another ward.")
    if status not in ("in_progress", "resolved"):
        raise HTTPException(422, "Status must be 'in_progress' or 'resolved'.")
    if r["status"] == "resolved":
        raise HTTPException(400, "This report is already resolved.")

    now = time.time()
    if status == "resolved":
        if after_photo is None:
            raise HTTPException(422, "Upload an 'after' photo as proof to resolve this report.")
        conn.execute("UPDATE reports SET status='resolved', resolved_at=?, after_photo=? WHERE id=?",
                     (now, _save_jpeg(_read_photo(after_photo).jpeg), rid))
    else:
        conn.execute("UPDATE reports SET status='in_progress' WHERE id=?", (rid,))
    conn.execute("INSERT INTO status_log (report_id, status, by_user, note, at) VALUES (?,?,?,?,?)",
                 (rid, status, user["id"], note.strip(), now))
    notify.create(conn, notify.interested_ids(conn, rid), "status_" + status, rid, skip=user["id"])
    return serialize(_fetch_report(conn, rid), user, _voted_ids(conn, user))


# ---------------------------------------------------------------- analytics
@app.get("/api/stats")
def stats(tz: int = Query(0, ge=-840, le=840, description="minutes east of UTC, e.g. 330 for India"),
          conn=Depends(get_db)):
    now = time.time()
    one = lambda sql, *a: conn.execute(sql, a).fetchone()[0]
    total = one("SELECT COUNT(*) FROM reports")
    resolved = one("SELECT COUNT(*) FROM reports WHERE status='resolved'")
    avg_h = one("SELECT AVG(resolved_at - created_at) FROM reports WHERE resolved_at IS NOT NULL")
    on_time = one("SELECT COUNT(*) FROM reports WHERE status='resolved' AND resolved_at <= original_due_at")
    by_status = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) n FROM reports GROUP BY status")}
    by_cat = {r["category"]: r["n"] for r in conn.execute(
        "SELECT category, COUNT(*) n FROM reports GROUP BY category")}
    wards = []
    for w in conn.execute("SELECT id, name FROM wards"):
        t = one("SELECT COUNT(*) FROM reports WHERE ward_id=?", w["id"])
        res = one("SELECT COUNT(*) FROM reports WHERE ward_id=? AND status='resolved'", w["id"])
        avg = one("SELECT AVG(resolved_at - created_at) FROM reports WHERE ward_id=? "
                  "AND resolved_at IS NOT NULL", w["id"])
        wards.append({"id": w["id"], "name": w["name"], "total": t, "resolved": res,
                      "resolution_rate": round(100 * res / t) if t else None,
                      "avg_resolution_hours": round(avg / 3600, 1) if avg else None})
    wards.sort(key=lambda x: (x["resolution_rate"] is None, -(x["resolution_rate"] or 0)))

    off = tz * 60
    today = int((now + off) // 86400)
    daily = []
    for day in range(today - 13, today + 1):
        start = day * 86400 - off
        daily.append({
            "date": time.strftime("%Y-%m-%d", time.gmtime(day * 86400)),
            "reported": one("SELECT COUNT(*) FROM reports WHERE created_at >= ? AND created_at < ?", start, start + 86400),
            "resolved": one("SELECT COUNT(*) FROM reports WHERE resolved_at >= ? AND resolved_at < ?", start, start + 86400),
        })
    return {
        "daily": daily,
        "total": total,
        "resolved": resolved,
        "resolution_rate": round(100 * resolved / total) if total else 0,
        "avg_resolution_hours": round(avg_h / 3600, 1) if avg_h else None,
        "sla_on_time_percent": round(100 * on_time / resolved) if resolved else None,
        "overdue_open": one("SELECT COUNT(*) FROM reports WHERE status!='resolved' AND due_at < ?", now),
        "by_status": by_status,
        "by_category": by_cat,
        "wards": wards,
    }


@app.get("/api/heatmap")
def heatmap(conn=Depends(get_db)):
    return [{"lat": r["lat"], "lng": r["lng"], "weight": round(0.3 + 0.14 * r["severity"] + 0.03 * min(r["upvotes"], 10), 2)}
            for r in conn.execute("SELECT lat, lng, severity, upvotes FROM reports WHERE status != 'resolved'")]


@app.post("/api/admin/escalate")
def run_escalation(_user=Depends(require_role("admin")), conn=Depends(get_db)):
    return {"escalated": sla.escalate_overdue(conn)}


@app.post("/api/admin/demo-data")
def add_demo_data(_user=Depends(require_role("admin")), conn=Depends(get_db)):
    db.seed_demo_reports(conn, 40)
    return {"added": 40}


def _csv_safe(value):
    """Stop spreadsheet formula injection: a cell that starts with = + - @ would run as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@app.get("/api/admin/export.csv")
def export_csv(_user=Depends(require_role("admin")), conn=Depends(get_db)):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["id", "category", "status", "severity", "severity_source", "ward", "lat", "lng", "upvotes",
                "priority_open_only", "escalation_level", "created_utc", "due_utc", "resolved_utc", "description"])
    stamp = lambda t: time.strftime("%Y-%m-%d %H:%M", time.gmtime(t)) if t else ""
    for r in conn.execute(REPORT_SELECT + " ORDER BY r.id"):
        pr = None if r["status"] == "resolved" else scoring.priority_score(
            r["severity"], r["upvotes"], r["created_at"], r["category"], bool(r["near_critical"]))
        w.writerow([r["id"], r["category"], r["status"], r["severity"], r["severity_source"],
                    _csv_safe(r["ward_name"]), r["lat"], r["lng"], r["upvotes"], pr, r["escalation_level"],
                    stamp(r["created_at"]), stamp(r["due_at"]), stamp(r["resolved_at"]),
                    _csv_safe(r["description"])])
    return Response(out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=civiclens-reports.csv"})


# ---------------------------------------------------------------- notifications
@app.get("/api/notifications")
def my_notifications(user=Depends(require_user), conn=Depends(get_db)):
    rows = conn.execute(
        """SELECT n.id, n.kind, n.report_id, n.data, n.created_at, n.read, r.category
           FROM notifications n LEFT JOIN reports r ON r.id = n.report_id
           WHERE n.user_id = ? ORDER BY n.id DESC LIMIT 30""", (user["id"],)).fetchall()
    unread = conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read = 0",
                          (user["id"],)).fetchone()[0]
    return {"unread": unread, "items": [
        {"id": r["id"], "kind": r["kind"], "report_id": r["report_id"], "category": r["category"],
         "data": json.loads(r["data"] or "{}"), "created_at": r["created_at"], "read": bool(r["read"])}
        for r in rows]}


@app.post("/api/notifications/read")
def mark_notifications_read(user=Depends(require_user), conn=Depends(get_db)):
    conn.execute("UPDATE notifications SET read = 1 WHERE user_id = ? AND read = 0", (user["id"],))
    return {"unread": 0}


# ---------------------------------------------------------------- static files (keep last)
config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(config.UPLOAD_DIR)), name="uploads")
app.mount("/", StaticFiles(directory=str(config.FRONTEND_DIR), html=True), name="frontend")
