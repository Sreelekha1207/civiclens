"""New in this version: zero-shot AI maths, face blur, notifications + e-mail, token expiry, CSV, trends."""
import csv
import io
import time

import numpy as np
import pytest
from PIL import Image

from backend import classifier, config, db, images, notify, privacy, sla
from helpers import login, make_photo, register, submit

P = classifier.PROMPTS


def sims_for(category, level=None):
    """Fake CLIP similarities: strongly match one class prompt (and one severity prompt)."""
    s = np.full(len(P), 0.10)
    s[classifier.CLASS_IDX[category][0]] = 0.32
    if level is not None and category in classifier.SEV_IDX:
        s[classifier.SEV_IDX[category][level]] = 0.30
    return s


# ---------------------------------------------------------------- zero-shot decision maths
@pytest.mark.parametrize("cat", ["pothole", "garbage", "waterlogging", "streetlight"])
def test_interpret_picks_the_matching_class(cat):
    out = classifier.interpret(sims_for(cat, 1))
    assert out["category"] == cat and out["not_civic"] is False and out["confidence"] > 0.9


def test_interpret_severity_follows_the_severity_prompts():
    assert classifier.interpret(sims_for("pothole", 0))["severity"] == 1
    assert classifier.interpret(sims_for("pothole", 1))["severity"] == 3
    assert classifier.interpret(sims_for("pothole", 2))["severity"] == 5


def test_interpret_flags_non_civic_photos():
    out = classifier.interpret(sims_for("other"))
    assert out["not_civic"] is True and out["category"] is None and out["severity"] is None


def test_interpret_is_unsure_when_nothing_stands_out():
    out = classifier.interpret(np.full(len(P), 0.2))
    assert out["confidence"] < config.AI_MIN_CONFIDENCE


def test_every_category_has_prompts_and_severity_prompts():
    assert set(classifier.CLASS_IDX) == set(config.CATEGORIES) | {"other"}
    assert set(classifier.SEV_IDX) == set(config.CATEGORIES)


def test_predict_without_a_model_is_manual():
    out = classifier.predict(make_photo(1))
    assert out["source"] == "manual" and out["category"] is None


# ---------------------------------------------------------------- privacy blur
def test_faces_are_blurred_and_plain_photos_untouched():
    pytest.importorskip("cv2")
    data = pytest.importorskip("skimage.data")
    if not privacy.available():
        pytest.skip("OpenCV Haar cascades not available (needs opencv-python-headless < 5)")
    import cv2
    buf = io.BytesIO()
    Image.fromarray(data.astronaut()).save(buf, "JPEG", quality=95)
    out = images.process_upload(buf.getvalue())
    assert out.blurred >= 1
    before = cv2.cvtColor(data.astronaut(), cv2.COLOR_RGB2GRAY)[67:160, 177:270]
    after = cv2.cvtColor(np.array(Image.open(io.BytesIO(out.jpeg))), cv2.COLOR_RGB2GRAY)[67:160, 177:270]
    assert cv2.Laplacian(after, cv2.CV_64F).var() < 0.5 * cv2.Laplacian(before, cv2.CV_64F).var()
    assert images.process_upload(make_photo(3)).blurred == 0


# ---------------------------------------------------------------- tokens, e-mail, trends, export
def test_expired_token_is_rejected(client):
    r = client.post("/api/register", json={"username": "olduser", "password": "secret123"})
    token = r.json()["token"]
    assert client.get("/api/me", headers={"Authorization": "Bearer " + token}).status_code == 200
    with db.session() as conn:
        conn.execute("UPDATE tokens SET created_at = ? WHERE token = ?",
                     (time.time() - (config.TOKEN_TTL_DAYS + 1) * 86400, token))
    assert client.get("/api/me", headers={"Authorization": "Bearer " + token}).status_code == 401


def test_register_validates_email(client):
    bad = client.post("/api/register", json={"username": "mailbad", "password": "secret123", "email": "nope"})
    assert bad.status_code == 422
    ok = client.post("/api/register", json={"username": "mailok", "password": "secret123", "email": "a@b.co"})
    assert ok.status_code == 201 and ok.json()["user"]["email"] == "a@b.co"


def test_daily_trend_and_export_are_safe(client):
    h = register(client, "trendy")
    r = submit(client, h, 22.5000, 88.3300, make_photo(61), category="garbage",
               description="=HYPERLINK(\"http://evil\",\"click\")")
    assert r.status_code == 201, r.text
    st = client.get("/api/stats?tz=330").json()
    assert len(st["daily"]) == 14 and st["daily"][-1]["reported"] >= 1
    assert client.get("/api/admin/export.csv", headers=h).status_code == 403
    admin = login(client, "admin", "admin123")
    resp = client.get("/api/admin/export.csv", headers=admin)
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(resp.text)))
    mine = [x for x in rows if "evil" in x["description"]][0]
    assert mine["description"].startswith("'=")        # neutralised, will not run as a formula


# ---------------------------------------------------------------- notifications
def test_notifications_flow_and_email(client, monkeypatch):
    sent = []
    monkeypatch.setattr(config, "SMTP_HOST", "smtp.test")
    monkeypatch.setattr(notify, "send_email", lambda to, subject, body: sent.append((to, subject, body)) or True)
    monkeypatch.setattr(notify, "run_async", lambda fn, *a: fn(*a))

    citizen = register(client, "notifyme", email="notifyme@example.com")
    officer = login(client, "officer_saltlake", "officer123")

    r = submit(client, citizen, 22.5855, 88.4255, make_photo(71), category="waterlogging")
    rid = r.json()["report"]["id"]

    # the ward officer is told about the new report (but the reporter is not told about their own)
    inbox = client.get("/api/notifications", headers=officer).json()
    assert any(n["kind"] == "new_in_ward" and n["report_id"] == rid for n in inbox["items"])
    assert inbox["unread"] >= 1
    assert client.get("/api/notifications", headers=citizen).json()["items"] == []

    # work starts, then it is fixed: the reporter hears about both, in-app and by e-mail
    client.patch(f"/api/reports/{rid}/status", headers=officer, data={"status": "in_progress"})
    client.patch(f"/api/reports/{rid}/status", headers=officer, data={"status": "resolved"},
                 files={"after_photo": ("a.jpg", make_photo(72), "image/jpeg")})
    kinds = [n["kind"] for n in client.get("/api/notifications", headers=citizen).json()["items"]]
    assert kinds == ["status_resolved", "status_in_progress"]
    assert [s[0] for s in sent] == ["notifyme@example.com"] * 2
    assert "started" in sent[0][2] and "fixed" in sent[1][2]

    # reading clears the unread counter
    assert client.post("/api/notifications/read", headers=officer).json()["unread"] == 0
    assert client.get("/api/notifications", headers=officer).json()["unread"] == 0
    assert client.get("/api/notifications").status_code == 401


def test_escalation_notifies_officers(client):
    officer = login(client, "officer_jadavpur", "officer123")
    before = client.get("/api/notifications", headers=officer).json()["unread"]
    with db.session() as conn:
        uid = conn.execute("SELECT id FROM users WHERE username='citizen'").fetchone()["id"]
        db.insert_report(conn, user_id=uid, category="waterlogging", severity=3, lat=22.4985, lng=88.3705,
                         created_at=time.time() - 60 * 3600)    # waterlogging SLA is 24 h
        assert sla.escalate_overdue(conn) >= 1
    items = client.get("/api/notifications", headers=officer).json()
    assert items["unread"] > before and any(n["kind"] == "status_escalated" for n in items["items"])


def test_email_is_skipped_when_smtp_not_configured(monkeypatch):
    monkeypatch.setattr(config, "SMTP_HOST", "")
    assert notify.send_email("x@y.z", "s", "b") is False


# ---------------------------------------------------------------- zero-shot evaluation script
def test_zero_shot_evaluation_script(tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ml"))
    import eval_zero_shot

    for cls in ("pothole", "garbage", "other"):
        (tmp_path / cls).mkdir()
        for i in range(4):
            (tmp_path / cls / f"{cls}{i}.jpg").write_bytes(make_photo(hash(cls) % 50 + i))

    # the script walks folders alphabetically: garbage, other, pothole
    answers = iter(["garbage", "garbage", "garbage", "garbage",      # garbage folder: all right
                    None, None, None, "pothole",                     # other folder: 3 right (not civic), 1 wrong
                    "pothole", "pothole", "pothole", "garbage"])     # pothole folder: 3 right, 1 wrong

    def fake_predict(_bytes):
        cat = next(answers)
        return {"category": cat, "confidence": 0.9 if cat else 0.8, "not_civic": cat is None}

    res = eval_zero_shot.evaluate(tmp_path, fake_predict)
    assert res["photos"] == 12 and res["accuracy"] == pytest.approx(10 / 12)
    assert res["per_class"]["garbage"]["recall"] == 1.0
    assert res["per_class"]["other"]["recall"] == pytest.approx(3 / 4)
    assert len(res["most_confident_mistakes"]) == 2
