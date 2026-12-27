"""Start CivicLens:  python run.py   (then open http://localhost:8000)

    python run.py --demo                  also loads 40 fake reports so the dashboard has data
    python run.py --demo --city vijayawada   choose the demo city (visakhapatnam, vijayawada, guntur, tirupati)
    python run.py --demo --reset          delete the old database first (needed after changing the city)
"""
import os
import sys


def _arg(name):
    if name in sys.argv:
        i = sys.argv.index(name)
        return sys.argv[i + 1] if i + 1 < len(sys.argv) else None
    return None


if _arg("--city"):                      # must be set before the backend is imported
    os.environ["CIVICLENS_CITY"] = _arg("--city")

import uvicorn  # noqa: E402

from backend import admin_tools, config, db  # noqa: E402

if __name__ == "__main__":
    if "--reset" in sys.argv and os.path.exists(config.DB_PATH):
        try:
            os.remove(config.DB_PATH)
            print("Old database deleted.")
        except PermissionError:
            raise SystemExit("Can't delete the old database because CivicLens is still running. "
                             "Stop it (Ctrl+C in its terminal) and try again.")
    db.init_db()
    print("City:", config.CITY_LABEL)
    if "--demo" in sys.argv:
        with db.session() as conn:
            if conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0] == 0:
                db.seed_demo_reports(conn, 40)
                print("Loaded 40 demo reports.")
            first = conn.execute("SELECT name FROM wards ORDER BY id LIMIT 1").fetchone()
        if first:
            if config.STAFF_PASSWORD:
                print("Demo logins:  citizen / citizen123   |   officer_%s and admin use YOUR staff password"
                      % admin_tools.slug(first["name"]))
            else:
                print("Demo logins:  citizen / citizen123   |   officer_%s / officer123   |   admin / admin123"
                      % admin_tools.slug(first["name"]))
    # host 0.0.0.0 lets phones on the same Wi-Fi open http://<your-pc-ip>:8000
    # Hosting services (Render, Railway...) tell us which port to use through the PORT variable.
    uvicorn.run("backend.main:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
