# CivicLens

Report a civic problem with a photo. AI recognises what it is and how bad it looks, a priority score ranks it,
it is routed to the right ward with a deadline, officers fix it and must upload proof, and the public can see
whether it really got fixed. Works in English, Hindi and Bengali, and installs on a phone like an app.

## Run it

```bash
python -m venv venv
venv\Scripts\activate            # Windows      (macOS/Linux: source venv/bin/activate)
pip install -r requirements.txt
pip install torch open_clip_torch   # optional but recommended: switches the AI on (see "The AI")
python run.py --demo             # --demo adds 40 fake reports so the dashboard has something to show
```

Open http://localhost:8000. The demo city is **Visakhapatnam (Andhra Pradesh)**. Pick another with
`python run.py --demo --reset --city vijayawada` (also: guntur, tirupati). `--reset` deletes the old database, which
you need after changing the city because wards are only created on an empty database. `run.py --demo` prints the
demo logins when it starts. Tests: `python -m pytest -q tests` (48 tests).

**Demo accounts** (created automatically; remove them before real use, see "Real data"):

| Role | Username | Password |
|---|---|---|
| Citizen | `citizen` | `citizen123` |
| Officer (first ward, e.g. Dwaraka Nagar) | `officer_dwarakanagar` | `officer123` |
| Admin | `admin` | `admin123` |

**On a phone:** join the same Wi-Fi and open `http://<your-pc-ip>:8000`. Phone GPS and "Install app" need HTTPS
(or localhost), so for a real deployment put the app behind HTTPS (e.g. a reverse proxy or a hosting platform that
provides it). Over plain http you can still tap the map to set a location.

## Sharing it

**Same Wi-Fi (quickest):** run the app, find your PC's address with `ipconfig` (the "IPv4 Address"), and friends open
`http://<that address>:8000`. Allow Python through Windows Firewall (private networks) when asked.

**Public link from your laptop (temporary):** install Cloudflare's tunnel once (`winget install Cloudflare.cloudflared`),
then in a second terminal run `cloudflared tunnel --url http://localhost:8000`. It prints an `https://....trycloudflare.com`
link that works from anywhere while your laptop and the app are running.

**Before you share any link,** give the admin and officer accounts your own password, because the demo ones are public:

    $env:CIVICLENS_STAFF_PASSWORD = "choose-something-long"
    python run.py --demo --reset

Friends should register their own citizen accounts. Free hosts (Render, Railway) lose the SQLite file and uploaded photos
on restart unless you attach a disk, so use them for demos only.

## What it does

| | |
|---|---|
| **AI triage** | Zero-shot CLIP names the problem (pothole / garbage / waterlogging / streetlight) and estimates severity 1-5. Rejects selfies, indoor photos and screenshots. |
| **Privacy** | Faces are blurred and GPS/EXIF data is stripped before a photo is stored. |
| **Duplicates** | Same type, within 50 m, and (within 15 m *or* a similar photo) becomes a vote on the existing report. |
| **Priority score** | 40% severity + 25% votes + 20% waiting time + 15% near school/hospital, with a "Why this score?" breakdown. |
| **Wards** | Real boundaries (GeoJSON) via point-in-polygon; demo ward centres until you import them. |
| **SLA + escalation** | Waterlogging 24 h, garbage 48 h, pothole 72 h, streetlight 96 h. Overdue reports escalate automatically (up to level 3). |
| **Proof of fix** | An officer can only resolve a report by uploading an "after" photo; the public sees before/after. |
| **Notifications** | In-app bell for officers (new reports, escalations) and reporters/voters (work started, fixed, escalated). Optional e-mail. |
| **Dashboard** | Hotspot heatmap, 14-day trend, average time to fix, % fixed within SLA, ward leaderboard. Admin CSV export. |
| **Languages** | English, Hindi, Bengali (add more in `frontend/i18n.js`). Error messages from the server are English. |
| **Phone app** | Installable (PWA): manifest, icons and service worker. |
| **Safety** | Login tokens expire after 30 days, 10 reports/hour per citizen, photos validated, user text never rendered as HTML, CSV export neutralises spreadsheet formulas. |

## The AI

`CIVICLENS_AI` chooses the mode:

| Value | Meaning |
|---|---|
| `auto` (default) | Use your trained model if `ml/model.pt` exists, otherwise zero-shot CLIP, otherwise manual |
| `clip` | Zero-shot CLIP only |
| `trained` | Only the MobileNetV2 model from `ml/train_classifier.py` |
| `off` | No AI: the citizen picks the category and severity |

**Zero-shot CLIP needs no dataset.** It compares the photo with sentences such as "a photo of a pothole in a road".
Install `torch` and `open_clip_torch`; the first start downloads about 600 MB in the background (the app stays
usable and shows "AI model is still loading" until it is ready). Check it with `python manage.py ai-status`.

How a report is decided: the citizen's category choice always wins; if they left it on "Let AI decide" the AI's
category is used when its confidence is at least 0.60 (`AI_MIN_CONFIDENCE`). The AI's severity estimate is used
whenever it describes the category the report is filed under. A photo that CLIP is at least 85% sure is *not*
a street problem is refused, with a "Submit anyway" button.

**Be honest about accuracy.** Zero-shot is good for potholes, garbage and flooding, weaker for "broken streetlight"
(a daytime photo of a working and a broken pole look alike), and severity is a rough estimate. Measure it on photos
from your own city before you claim numbers:

```bash
python ml/prepare_dataset.py                 # clean and split photos you collected into ml/raw/<class>/
python ml/eval_zero_shot.py                  # accuracy, per-class precision/recall, confusion matrix, threshold table
```

To go beyond zero-shot, train your own model: `ml/train_classifier.py` (then `ml/evaluate.py`). The server loads
`ml/model.pt` automatically. A trained model gives the category only; severity then falls back to the citizen's value.

## Real data (before any real deployment)

```bash
set CIVICLENS_DEMO=0                                   # Windows (macOS/Linux: export CIVICLENS_DEMO=0)
python manage.py wipe-demo --yes                       # remove demo wards, accounts and fake reports
python manage.py import-wards my_wards.geojson --create-officers   # prints one login per ward - save them
python manage.py import-places schools_hospitals.csv   # columns: name,kind,lat,lng
python manage.py create-user admin --role admin        # prints a random password
python run.py
```

Real ward boundaries and school/hospital locations have to come from your municipality's open data or an
OpenStreetMap export. `data/sample_wards.geojson` and `data/sample_places.csv` are **samples only** (rough squares).

## E-mail notifications (optional)

Set these before starting the server; without `CIVICLENS_SMTP_HOST` only in-app notifications are used.

`CIVICLENS_SMTP_HOST`, `CIVICLENS_SMTP_PORT` (587), `CIVICLENS_SMTP_USER`, `CIVICLENS_SMTP_PASSWORD`, `CIVICLENS_SMTP_FROM`

Users add an e-mail address when they sign up. E-mails are in English.

## Other settings (environment variables)

`CIVICLENS_DB`, `CIVICLENS_UPLOADS` (where data lives) · `CIVICLENS_BLUR=0` (turn face blur off) ·
`CIVICLENS_BLUR_PLATES=1` (experimental, see below) · all tunable numbers are in `backend/config.py`.

## Project layout

```
backend/   main.py (API)  classifier.py (AI)  privacy.py (face blur)  notify.py (in-app + e-mail)
           scoring.py (priority, wards)  dedupe.py  sla.py  images.py  admin_tools.py  db.py  config.py
frontend/  index.html  app.js  i18n.js  style.css  sw.js  manifest.webmanifest  icons/   (no build step)
ml/        prepare_dataset.py  train_classifier.py  evaluate.py  eval_zero_shot.py  metrics.py  model_def.py
data/      sample ward boundaries and places (samples only)
tests/     48 tests
manage.py  admin command line
```

API docs are generated at http://localhost:8000/docs.

## What was tested, and what was not

Tested (automated tests, plus a headless-Chrome walk-through at phone size of: report, duplicate, AI result,
not-a-civic-photo override, face blur, officer resolve with proof, notifications, all three languages,
dashboard, service-worker registration and manifest):

scoring, duplicates, permissions, SLA escalation, notifications, token expiry, CSV safety, ward boundaries
(including holes), importers and `manage.py`, upgrading an old database, the CLIP decision logic, face blur on a
real face photo, the evaluation scripts, concurrency (400 simultaneous requests).

**Not tested here - please check on your own machine:**

* **The real CLIP model.** The sandbox this was built in cannot download model weights, so the model-loading and
  inference code (`_load_clip` in `backend/classifier.py`) has not run end to end. Everything around it (the
  decision maths, thresholds, reject/override, severity rules, the UI) is tested with a stand-in. Run
  `python manage.py ai-status` first; if it prints an error, that is the place to look.
* **Training your own model** (`ml/train_classifier.py`, `ml/evaluate.py`): written, not run (needs your dataset and PyTorch).
* **Real e-mail delivery** (the sending logic is tested with a fake mail server function, not a real SMTP server).
* **Number-plate blur** is off by default: OpenCV's bundled detector is for Russian plates and is untested on Indian ones.
  Face blur uses classic Haar detectors: it catches clear, front-facing faces and will miss some, so treat it as a safety net.
* **Hindi and Bengali text** was machine-written; have a native speaker proof-read it before a demo.
* Phone GPS, the install prompt and push-style behaviour on real phones (only headless Chrome was used).

## Known limits (say these in your viva)

* The officer side is a simulated portal; no real municipal system is connected.
* Demo reports and sample wards are fake.
* No offline reporting queue: the installed app opens offline, but submitting needs a connection.
* Needs OpenStreetMap tiles and the Leaflet library from the internet.
* `ml/DATASET_GUIDE.md` is referenced by `ml/train_classifier.py` but was not in the folder when this was packaged.

## Ideas for the next version

SMS/WhatsApp alerts · a stronger face/plate detector · severity from pothole area (object detection) ·
hotspot prediction from past reports · an offline queue for photos taken without signal · real municipal integration.
