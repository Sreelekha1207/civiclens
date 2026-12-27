"""Notifications: always stored in-app, and e-mailed too when SMTP is configured.

Kinds: new_in_ward (to ward officers), status_in_progress / status_resolved (to the reporter and
everyone who voted), status_escalated (officers, admins and the reporter / voters).
The browser translates the stored `kind` into English / Hindi / Bengali; e-mails are in English.
"""
import json
import smtplib
import threading
import time
from email.message import EmailMessage

from . import config

EMAIL_TEXT = {
    "new_in_ward": ("New {cat} reported in {ward}",
                    "A new {cat} (report #{id}) was reported in {ward}. Open CivicLens to see it in your queue."),
    "status_in_progress": ("Work has started on your report #{id}",
                           "Good news: work has started on your {cat} report #{id}."),
    "status_resolved": ("Your report #{id} has been fixed",
                        "Your {cat} report #{id} was marked as fixed. Open CivicLens to see the before and after photos."),
    "status_escalated": ("Report #{id} missed its deadline",
                         "The {cat} report #{id} in {ward} missed its deadline and was escalated to level {level}."),
}


def email_enabled():
    return bool(config.SMTP_HOST)


def send_email(to, subject, body):
    """Send one e-mail through the configured SMTP server. Returns True on success."""
    if not email_enabled() or not to:
        return False
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = config.SMTP_FROM, to, "CivicLens: " + subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=15) as s:
            s.starttls()
            if config.SMTP_USER:
                s.login(config.SMTP_USER, config.SMTP_PASSWORD)
            s.send_message(msg)
        return True
    except Exception as exc:  # a mail problem must never break a report
        print("[notify] e-mail failed:", exc)
        return False


def run_async(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True).start()


def staff_ids(conn, ward_id):
    """Officers of that ward plus all admins."""
    rows = conn.execute(
        "SELECT id FROM users WHERE role='admin' OR (role='officer' AND (ward_id = ? OR ward_id IS NULL))",
        (ward_id,)).fetchall()
    return [r["id"] for r in rows]


def interested_ids(conn, report_id):
    """The reporter and everyone who voted for the report."""
    rows = conn.execute(
        """SELECT user_id AS id FROM reports WHERE id = ? AND user_id IS NOT NULL
           UNION SELECT user_id FROM upvotes WHERE report_id = ?""", (report_id, report_id)).fetchall()
    return [r["id"] for r in rows]


def create(conn, user_ids, kind, report_id, data=None, skip=None):
    """Store a notification for each user (deduplicated, minus `skip`) and e-mail those with an address."""
    ids = [u for u in dict.fromkeys(user_ids) if u != skip]
    if not ids:
        return 0
    rep = conn.execute(
        "SELECT r.id, r.category, w.name AS ward FROM reports r LEFT JOIN wards w ON w.id = r.ward_id "
        "WHERE r.id = ?", (report_id,)).fetchone()
    now = time.time()
    payload = json.dumps(data or {})
    for uid in ids:
        conn.execute("INSERT INTO notifications (user_id, kind, report_id, data, created_at) VALUES (?,?,?,?,?)",
                     (uid, kind, report_id, payload, now))
    if email_enabled() and rep:
        subject_t, body_t = EMAIL_TEXT[kind]
        fields = {"id": rep["id"], "cat": config.CATEGORIES[rep["category"]]["label"].lower(),
                  "ward": rep["ward"] or "your area", **(data or {})}
        marks = ",".join("?" * len(ids))
        for row in conn.execute(f"SELECT email FROM users WHERE id IN ({marks}) AND email IS NOT NULL", ids):
            run_async(send_email, row["email"], subject_t.format(**fields), body_t.format(**fields))
    return len(ids)
