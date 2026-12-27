"""Blur faces (and, optionally, number plates) before a photo is stored.

Uses OpenCV's bundled Haar cascades: fast and dependency-light, but not perfect. They find clear,
roughly frontal faces; they will miss some (small, side-on, hidden, dark) and may blur a few
non-faces. Treat this as a privacy *safety net*, not a guarantee. A stronger detector (e.g. a
YOLO/RetinaFace model) can replace `_detect()` later without touching the rest of the app.

Needs opencv-python-headless < 5 (version 5 no longer ships the cascade files).
"""
import numpy as np
from PIL import Image

from . import config

try:
    import cv2
except Exception:  # OpenCV not installed -> privacy blur is skipped
    cv2 = None

_cascades = None


def available():
    return cv2 is not None and bool(_load())


def _load():
    global _cascades
    if _cascades is None:
        _cascades = {}
        if cv2 is not None:
            base = cv2.data.haarcascades
            files = {"face": "haarcascade_frontalface_default.xml", "profile": "haarcascade_profileface.xml"}
            if config.BLUR_PLATES:
                files["plate"] = "haarcascade_russian_plate_number.xml"
            for name, fname in files.items():
                c = cv2.CascadeClassifier(base + fname)
                if not c.empty():
                    _cascades[name] = c
    return _cascades


def _iou(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    return inter / float(aw * ah + bw * bh - inter) if inter else 0.0


def _detect(gray):
    """Return a list of (x, y, w, h) boxes in the coordinates of `gray`."""
    scale = min(1.0, 800.0 / max(gray.shape))
    small = cv2.resize(gray, None, fx=scale, fy=scale) if scale < 1 else gray
    small = cv2.equalizeHist(small)
    boxes = []
    for name, cascade in _load().items():
        if name == "plate":
            found = cascade.detectMultiScale(small, 1.1, 6, minSize=(70, 22))
        else:
            found = cascade.detectMultiScale(small, 1.1, 5, minSize=(24, 24))
        boxes += [tuple(int(v / scale) for v in b) for b in found]
    kept = []
    for b in sorted(boxes, key=lambda b: -b[2] * b[3]):
        if all(_iou(b, k) < 0.3 for k in kept):
            kept.append(b)
    return kept


def blur_sensitive(img):
    """img: RGB PIL image -> (blurred PIL image, number of regions blurred)."""
    if cv2 is None or not (config.BLUR_FACES or config.BLUR_PLATES) or not _load():
        return img, 0
    arr = np.array(img)
    boxes = _detect(cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY))
    h_img, w_img = arr.shape[:2]
    for (x, y, w, h) in boxes:
        pad_x, pad_y = int(w * 0.15), int(h * 0.15)
        x0, y0 = max(0, x - pad_x), max(0, y - pad_y)
        x1, y1 = min(w_img, x + w + pad_x), min(h_img, y + h + pad_y)
        k = max(15, (w // 3) | 1)          # strong blur, odd kernel size
        arr[y0:y1, x0:x1] = cv2.GaussianBlur(arr[y0:y1, x0:x1], (k, k), 0)
    return Image.fromarray(arr), len(boxes)
