import io
import time

import pytest
from PIL import Image

from backend import config, db, images, scoring, sla
from helpers import login, make_photo, submit


# ---------------------------------------------------------------- pure logic
def test_haversine_known_distance():
    # ~111.2 km per degree of latitude
    d = scoring.haversine_m(22.0, 88.0, 23.0, 88.0)
    assert 110_000 < d < 112_500


def test_priority_rises_with_severity_votes_age_and_critical_places():
    now = time.time()
    base = scoring.priority_score(2, 1, now, "pothole", False, now)
    assert scoring.priority_score(5, 1, now, "pothole", False, now) > base
    assert scoring.priority_score(2, 9, now, "pothole", False, now) > base
    assert scoring.priority_score(2, 1, now - 80 * 3600, "pothole", False, now) > base
    assert scoring.priority_score(2, 1, now, "pothole", True, now) > base


def test_priority_is_bounded_0_to_100():
    now = time.time()
    top = scoring.priority_score(5, 99, now - 9999 * 3600, "pothole", True, now)
    low = scoring.priority_score(1, 0, now, "pothole", False, now)
    assert top == pytest.approx(100.0)
    assert low == 0.0


def test_weights_sum_to_one():
    total = config.W_SEVERITY + config.W_UPVOTES + config.W_AGE + config.W_CRITICAL
    assert total == pytest.approx(1.0)


def test_image_hash_similar_vs_different():
    a = images.process_upload(make_photo(1)).jpeg
    same = images.dhash(Image.open(io.BytesIO(a)))
    # slightly re-compressed copy should stay close
    buf = io.BytesIO(); Image.open(io.BytesIO(a)).save(buf, "JPEG", quality=40)
    near = images.dhash(Image.open(io.BytesIO(buf.getvalue())))
    far = images.dhash(Image.open(io.BytesIO(images.process_upload(make_photo(5)).jpeg)))
    assert images.hamming(same, near) < images.hamming(same, far)


def test_exif_gps_is_stripped():
    img = Image.new("RGB", (50, 50), "red")
    exif = Image.Exif()
    exif[0x8825] = {1: "N", 2: (22.0, 30.0, 0.0)}  # GPS IFD
    buf = io.BytesIO(); img.save(buf, "JPEG", exif=exif)
    clean = images.process_upload(buf.getvalue()).jpeg
    assert not Image.open(io.BytesIO(clean)).getexif()


def test_invalid_upload_rejected():
    with pytest.raises(ValueError):
        images.process_upload(b"definitely not an image")


# ---------------------------------------------------------------- API flow
def test_register_login_and_roles(client):
    r = client.post("/api/register", json={"username": "asha", "password": "secret123"})
    assert r.status_code == 201 and r.json()["user"]["role"] == "citizen"
    assert client.post("/api/register", json={"username": "asha", "password": "secret123"}).status_code == 409
    assert client.post("/api/login", json={"username": "asha", "password": "wrong-pass"}).status_code == 401
    assert client.get("/api/me").status_code == 401


def test_report_requires_login_and_valid_photo(client):
    assert submit(client, {}, 22.58, 88.41, make_photo(1)).status_code == 401
    h = login(client, "citizen", "citizen123")
    bad = client.post("/api/reports", headers=h, data={"lat": "22.5", "lng": "88.4", "category": "pothole"},
                      files={"photo": ("x.jpg", b"nope", "image/jpeg")})
    assert bad.status_code == 422


def test_full_report_lifecycle_duplicate_upvote_and_resolution(client):
    citizen = login(client, "citizen", "citizen123")
    other = login(client, "asha", "secret123")
    officer = login(client, "officer_saltlake", "officer123")
    rival = login(client, "officer_howrah", "officer123")
    admin = login(client, "admin", "admin123")

    # 1. new report near the demo school in Salt Lake -> critical-place boost
    r = submit(client, citizen, 22.5811, 88.4161, make_photo(2))
    assert r.status_code == 201, r.text
    rep = r.json()["report"]
    rid = rep["id"]
    assert rep["near_critical"] is True and rep["ward_name"] == "Salt Lake"
    assert rep["priority"] > 0 and set(rep["priority_breakdown"]) == {"severity", "upvotes", "age", "critical_place"}
    assert rep["photo"].startswith("/uploads/")

    # 2. same spot, different citizen -> duplicate, becomes an upvote
    d = submit(client, other, 22.58112, 88.41612, make_photo(2))
    assert d.status_code == 200 and d.json()["duplicate"] is True
    assert d.json()["report"]["id"] == rid and d.json()["report"]["upvotes"] == 2

    # 3. a different category at the same spot is NOT a duplicate
    g = submit(client, other, 22.5811, 88.4161, make_photo(2), category="garbage")
    assert g.status_code == 201 and g.json()["report"]["id"] != rid

    # 4. upvoting twice does not double count
    again = client.post(f"/api/reports/{rid}/upvote", headers=other)
    assert again.json()["upvotes"] == 2

    # 5. list is ordered by priority
    items = client.get("/api/reports", headers=citizen).json()
    pr = [i["priority"] for i in items if i["status"] != "resolved"]
    assert pr == sorted(pr, reverse=True)

    # 6. permissions: citizens and other-ward officers cannot update
    assert client.patch(f"/api/reports/{rid}/status", headers=citizen, data={"status": "in_progress"}).status_code == 403
    assert client.patch(f"/api/reports/{rid}/status", headers=rival, data={"status": "in_progress"}).status_code == 403

    # 7. officer starts work, but cannot resolve without proof
    ok = client.patch(f"/api/reports/{rid}/status", headers=officer, data={"status": "in_progress", "note": "crew sent"})
    assert ok.status_code == 200 and ok.json()["status"] == "in_progress"
    no_proof = client.patch(f"/api/reports/{rid}/status", headers=officer, data={"status": "resolved"})
    assert no_proof.status_code == 422

    # 8. with an after photo it resolves
    done = client.patch(f"/api/reports/{rid}/status", headers=officer, data={"status": "resolved"},
                        files={"after_photo": ("a.jpg", make_photo(9), "image/jpeg")})
    assert done.status_code == 200
    body = done.json()
    assert body["status"] == "resolved" and body["after_photo"] and body["priority"] is None
    hist = client.get(f"/api/reports/{rid}").json()["history"]
    assert [h["status"] for h in hist] == ["open", "in_progress", "resolved"]

    # 9. resolved reports cannot be upvoted or changed again
    assert client.post(f"/api/reports/{rid}/upvote", headers=other).status_code == 400
    assert client.patch(f"/api/reports/{rid}/status", headers=officer, data={"status": "in_progress"}).status_code == 400

    # 10. public stats reflect it
    s = client.get("/api/stats").json()
    assert s["total"] >= 2 and s["resolved"] >= 1 and s["avg_resolution_hours"] is not None

    # 11. admin-only endpoints
    assert client.post("/api/admin/escalate", headers=citizen).status_code == 403
    assert client.post("/api/admin/escalate", headers=admin).status_code == 200


def test_sla_escalation(client):
    with db.session() as conn:
        uid = conn.execute("SELECT id FROM users WHERE username='citizen'").fetchone()["id"]
        old = time.time() - 100 * 3600   # 100 h old, pothole SLA is 72 h
        rid = db.insert_report(conn, user_id=uid, category="pothole", severity=3,
                               lat=22.4995, lng=88.3711, created_at=old)
        assert sla.escalate_overdue(conn) >= 1
        row = conn.execute("SELECT status, escalation_level, due_at FROM reports WHERE id=?", (rid,)).fetchone()
        assert row["status"] == "escalated" and row["escalation_level"] == 1 and row["due_at"] > time.time()
        # a fresh run immediately after must not escalate it again
        before = conn.execute("SELECT escalation_level FROM reports WHERE id=?", (rid,)).fetchone()[0]
        sla.escalate_overdue(conn)
        assert conn.execute("SELECT escalation_level FROM reports WHERE id=?", (rid,)).fetchone()[0] == before


def test_manual_category_required_when_ai_disabled(client):
    h = login(client, "citizen", "citizen123")
    r = client.post("/api/reports", headers=h, data={"lat": "22.60", "lng": "88.30"},
                    files={"photo": ("p.jpg", make_photo(3), "image/jpeg")})
    assert r.status_code == 422


def test_heatmap_and_meta(client):
    assert isinstance(client.get("/api/heatmap").json(), list)
    m = client.get("/api/meta").json()
    assert set(m["categories"]) == set(config.CATEGORIES) and len(m["wards"]) == 5 and m["ai_enabled"] is False


def test_rate_limit(client):
    h = login(client, "asha", "secret123")
    codes = []
    for i in range(config.MAX_REPORTS_PER_HOUR + 2):
        # spread reports out so they are not merged as duplicates
        codes.append(submit(client, h, 22.50 + i * 0.01, 88.30, make_photo(i + 20), category="streetlight").status_code)
    assert 429 in codes


# ---------------------------------------------------------------- AI integration (classifier faked)
def test_ai_category_is_used_when_confident(client, monkeypatch):
    from backend import classifier
    monkeypatch.setattr(classifier, "predict",
                        lambda b: {"category": "waterlogging", "confidence": 0.93, "severity": 4, "source": "ai"})
    h = login(client, "citizen", "citizen123")
    # no category sent: AI decides; the AI's severity wins over the citizen's
    r = client.post("/api/reports", headers=h, data={"lat": "22.5105", "lng": "88.3601", "severity": "1"},
                    files={"photo": ("p.jpg", make_photo(41), "image/jpeg")})
    assert r.status_code == 201, r.text
    rep = r.json()["report"]
    assert rep["category"] == "waterlogging" and rep["severity"] == 4 and rep["severity_source"] == "ai"
    assert rep["ai_confidence"] == 0.93


def test_low_confidence_falls_back_to_citizen_choice(client, monkeypatch):
    from backend import classifier
    monkeypatch.setattr(classifier, "predict",
                        lambda b: {"category": "garbage", "confidence": 0.30, "severity": None, "source": "ai"})
    h = login(client, "citizen", "citizen123")
    no_choice = client.post("/api/reports", headers=h, data={"lat": "22.5205", "lng": "88.3701"},
                            files={"photo": ("p.jpg", make_photo(42), "image/jpeg")})
    assert no_choice.status_code == 422          # AI unsure and the citizen chose nothing
    chosen = client.post("/api/reports", headers=h, data={"lat": "22.5205", "lng": "88.3701", "category": "pothole"},
                         files={"photo": ("p.jpg", make_photo(42), "image/jpeg")})
    assert chosen.status_code == 201 and chosen.json()["report"]["category"] == "pothole"


def test_confident_other_class_is_rejected(client, monkeypatch):
    from backend import classifier
    monkeypatch.setattr(classifier, "predict",
                        lambda b: {"category": "other", "confidence": 0.95, "severity": None, "source": "ai"})
    h = login(client, "citizen", "citizen123")
    r = client.post("/api/reports", headers=h, data={"lat": "22.5305", "lng": "88.3801", "category": "pothole"},
                    files={"photo": ("p.jpg", make_photo(43), "image/jpeg")})
    assert r.status_code == 422 and "civic problem" in r.json()["detail"]
