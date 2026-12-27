"""SLA timers: overdue reports are escalated automatically."""
import time

from . import config, notify


def escalate_overdue(conn, now=None):
    """Mark overdue reports as escalated and give them half a new SLA window. Returns how many."""
    now = now or time.time()
    rows = conn.execute(
        """SELECT id, category, ward_id, escalation_level FROM reports
           WHERE status IN ('open','in_progress','escalated') AND due_at < ?
             AND escalation_level < ?""",
        (now, config.MAX_ESCALATION_LEVEL),
    ).fetchall()
    for r in rows:
        level = r["escalation_level"] + 1
        extra = config.CATEGORIES[r["category"]]["sla_hours"] * 3600 * 0.5
        conn.execute(
            "UPDATE reports SET status='escalated', escalation_level=?, due_at=? WHERE id=?",
            (level, now + extra, r["id"]),
        )
        conn.execute(
            "INSERT INTO status_log (report_id, status, by_user, note, at) VALUES (?,?,?,?,?)",
            (r["id"], "escalated", None, f"SLA missed - escalated to level {level}", now),
        )
        who = notify.staff_ids(conn, r["ward_id"]) + notify.interested_ids(conn, r["id"])
        notify.create(conn, who, "status_escalated", r["id"], {"level": level})
    return len(rows)
