"""Central settings. Change values here (or via environment variables)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _flag(name, default):
    return os.environ.get(name, "1" if default else "0").strip().lower() not in ("0", "false", "no", "off", "")


DB_PATH = os.environ.get("CIVICLENS_DB", str(BASE_DIR / "civiclens.db"))
UPLOAD_DIR = Path(os.environ.get("CIVICLENS_UPLOADS", str(BASE_DIR / "uploads")))
FRONTEND_DIR = BASE_DIR / "frontend"
MODEL_PATH = Path(os.environ.get("CIVICLENS_MODEL", str(BASE_DIR / "ml" / "model.pt")))
LABELS_PATH = Path(os.environ.get("CIVICLENS_LABELS", str(BASE_DIR / "ml" / "labels.json")))

# Demo wards + demo accounts are created on an empty database. Set CIVICLENS_DEMO=0 for real use
# (then create your admin with:  python manage.py create-user admin --role admin).
DEMO_DATA = _flag("CIVICLENS_DEMO", True)

# Set CIVICLENS_STAFF_PASSWORD to give the demo admin and officer accounts your own password instead of the
# well-known demo ones. Do this before sharing the app with anyone (see README "Sharing it").
STAFF_PASSWORD = os.environ.get("CIVICLENS_STAFF_PASSWORD") or None

# Which city the demo wards / map start in (see backend/cities.py). Used only for demo data and the map's
# starting view; real deployments import their own wards.
from . import cities as _cities  # noqa: E402
CITY_KEY, _CITY = _cities.get_city(os.environ.get("CIVICLENS_CITY"))
CITY_LABEL = _CITY["label"]

# Complaint categories -> SLA (hours allowed before a report is escalated)
CATEGORIES = {
    "pothole": {"label": "Pothole", "sla_hours": 72},
    "garbage": {"label": "Garbage", "sla_hours": 48},
    "waterlogging": {"label": "Waterlogging", "sla_hours": 24},
    "streetlight": {"label": "Broken streetlight", "sla_hours": 96},
}

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_REPORTS_PER_HOUR = 10          # anti-spam: per citizen
DUPLICATE_RADIUS_M = 50            # same category within this distance = candidate duplicate
DUPLICATE_CLOSE_M = 15             # within this distance it is a duplicate regardless of the photo
DUPLICATE_HASH_DISTANCE = 16       # max image-hash difference (of 64 bits) to call photos "similar"
CRITICAL_PLACE_RADIUS_M = 200      # school / hospital proximity boost
TOKEN_TTL_DAYS = 30                # login sessions expire after this long

# ---- AI -------------------------------------------------------------------------------------
# CIVICLENS_AI = auto (trained model if present, else zero-shot CLIP) | clip | trained | off
AI_MODE = os.environ.get("CIVICLENS_AI", "auto").strip().lower()
CLIP_MODEL = os.environ.get("CIVICLENS_CLIP_MODEL", "ViT-B-32")
CLIP_WEIGHTS = os.environ.get("CIVICLENS_CLIP_WEIGHTS", "laion2b_s34b_b79k")
AI_MIN_CONFIDENCE = 0.60           # below this the AI guess is ignored
AI_REJECT_CONFIDENCE = 0.85        # "this is not a civic issue" must be this sure to block an upload

# ---- Privacy --------------------------------------------------------------------------------
BLUR_FACES = _flag("CIVICLENS_BLUR", True)
BLUR_PLATES = _flag("CIVICLENS_BLUR_PLATES", False)  # experimental: the bundled detector is for Russian plates

# ---- Email notifications (optional). Without CIVICLENS_SMTP_HOST only in-app notifications are used.
SMTP_HOST = os.environ.get("CIVICLENS_SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("CIVICLENS_SMTP_PORT", "587"))
SMTP_USER = os.environ.get("CIVICLENS_SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("CIVICLENS_SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("CIVICLENS_SMTP_FROM", SMTP_USER or "civiclens@localhost")

# Priority score weights (must add up to 1.0)
W_SEVERITY = 0.40
W_UPVOTES = 0.25
W_AGE = 0.20
W_CRITICAL = 0.15
UPVOTES_FOR_MAX = 10

MAX_ESCALATION_LEVEL = 3
ESCALATION_CHECK_SECONDS = 60
