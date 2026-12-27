"""AI for CivicLens: what is in the photo, and how bad is it?

Three modes (CIVICLENS_AI environment variable):

  auto     (default) use your own trained model if ml/model.pt exists, otherwise zero-shot CLIP
  clip     zero-shot CLIP: no training data needed. CLIP compares the photo with sentences such as
           "a photo of a pothole in a road" and picks the closest.   pip install torch open_clip_torch
  trained  only the MobileNet model from ml/train_classifier.py
  off      no AI: the citizen picks the category and severity

Models load in a background thread at start-up (CLIP downloads ~600 MB the first time), so the app
never blocks. Until a model is ready the app simply works in manual mode.

predict() always returns the same shape:
    {"category": "pothole"|None, "confidence": 0-1, "severity": 1-5|None,
     "not_civic": bool, "source": "manual"|"ai-clip"|"ai-trained"}

Zero-shot accuracy is decent for potholes, garbage and flooding, and weaker for "broken streetlight"
(a daytime photo of a pole looks the same either way). Severity is a rough estimate. Always let the
citizen correct it, and measure accuracy on photos from your own city for the project report.
"""
import io
import json
import threading

import numpy as np
from PIL import Image

from . import config

# ---------------------------------------------------------------- prompts
CLASS_PROMPTS = {
    "pothole": [
        "a photo of a pothole in a road",
        "a photo of a damaged road surface with a hole in the asphalt",
        "a photo of a broken road full of potholes",
    ],
    "garbage": [
        "a photo of a pile of garbage on a street",
        "a photo of uncollected trash and litter beside a road",
        "a photo of an overflowing garbage dump",
    ],
    "waterlogging": [
        "a photo of a flooded street with standing water",
        "a photo of a waterlogged road after heavy rain",
        "a photo of dirty floodwater covering a road",
    ],
    "streetlight": [
        "a photo of a broken street light pole",
        "a photo of a damaged street lamp that is not working",
        "a photo of a street lamp post with a broken lamp",
    ],
    # Things that are NOT a civic problem. Used to reject selfies, indoor photos, screenshots...
    "other": [
        "a photo of a clean well maintained road",
        "a selfie of a person",
        "a photo inside a room",
        "a screenshot or a photo of a document",
        "a photo of food on a plate",
        "a photo of a pet or an animal",
    ],
}
SEVERITY_PROMPTS = {  # minor / moderate / severe
    "pothole": [
        "a photo of a small shallow crack or tiny pothole in a road",
        "a photo of a medium sized pothole in a road",
        "a photo of a very large deep dangerous pothole in a road",
    ],
    "garbage": [
        "a photo of a few pieces of litter on the ground",
        "a photo of a moderate pile of garbage on a street",
        "a photo of a huge overflowing mountain of garbage blocking a street",
    ],
    "waterlogging": [
        "a photo of a small puddle on a road",
        "a photo of a street with shallow standing water",
        "a photo of a street badly flooded with deep water",
    ],
    "streetlight": [
        "a photo of a slightly tilted street light pole",
        "a photo of a street light with a broken lamp",
        "a photo of a fallen or severely damaged street light pole",
    ],
}
SEVERITY_VALUES = np.array([1.0, 3.0, 5.0])
CLASS_SCALE = 100.0     # CLIP's own temperature
SEVERITY_SCALE = 50.0   # softer, so the estimate is not always an extreme


def _build_index():
    prompts, class_idx, sev_idx = [], {}, {}
    for name, texts in CLASS_PROMPTS.items():
        class_idx[name] = list(range(len(prompts), len(prompts) + len(texts)))
        prompts += texts
    for name, texts in SEVERITY_PROMPTS.items():
        sev_idx[name] = list(range(len(prompts), len(prompts) + len(texts)))
        prompts += texts
    return prompts, class_idx, sev_idx


PROMPTS, CLASS_IDX, SEV_IDX = _build_index()


def _softmax(x):
    x = np.asarray(x, dtype=float)
    e = np.exp(x - x.max())
    return e / e.sum()


def interpret(sims):
    """Pure maths (no model): turn image-vs-prompt similarities into the final answer.

    `sims` has one cosine similarity per entry of PROMPTS. Kept separate so it can be unit-tested.
    """
    sims = np.asarray(sims, dtype=float)
    names = list(CLASS_IDX)
    class_sims = np.array([sims[CLASS_IDX[n]].max() for n in names])
    probs = _softmax(CLASS_SCALE * class_sims)
    best = int(probs.argmax())
    name, conf = names[best], float(probs[best])
    if name == "other":
        return {"category": None, "confidence": round(conf, 3), "severity": None,
                "not_civic": True, "source": "ai-clip"}
    sev_probs = _softmax(SEVERITY_SCALE * sims[SEV_IDX[name]])
    severity = int(np.clip(round(float((sev_probs * SEVERITY_VALUES).sum())), 1, 5))
    return {"category": name, "confidence": round(conf, 3), "severity": severity,
            "not_civic": False, "source": "ai-clip"}


# ---------------------------------------------------------------- loading
_state = {"status": "idle", "backend": None, "predict": None, "error": None}
_lock = threading.Lock()


def _load_clip():
    import torch
    import open_clip

    model, _, preprocess = open_clip.create_model_and_transforms(
        config.CLIP_MODEL, pretrained=config.CLIP_WEIGHTS)
    tokenizer = open_clip.get_tokenizer(config.CLIP_MODEL)
    model.eval()
    with torch.no_grad():
        text = model.encode_text(tokenizer(PROMPTS))
        text = text / text.norm(dim=-1, keepdim=True)
    run_lock = threading.Lock()

    def run(image_bytes):
        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        with run_lock, torch.no_grad():
            vec = model.encode_image(preprocess(img).unsqueeze(0))
            vec = vec / vec.norm(dim=-1, keepdim=True)
            sims = (vec @ text.T)[0].cpu().numpy()
        return interpret(sims)

    return run


def _load_trained():
    import torch
    from torchvision import models, transforms

    labels = json.loads(config.LABELS_PATH.read_text())
    net = models.mobilenet_v2()
    net.classifier[1] = torch.nn.Linear(net.last_channel, len(labels))
    net.load_state_dict(torch.load(config.MODEL_PATH, map_location="cpu"))
    net.eval()
    tf = transforms.Compose([
        transforms.Resize((224, 224)), transforms.ToTensor(),
        transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])])
    run_lock = threading.Lock()

    def run(image_bytes):
        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        with run_lock, torch.no_grad():
            probs = torch.softmax(net(tf(img).unsqueeze(0)), dim=1)[0]
        conf, idx = probs.max(dim=0)
        label = labels[int(idx)]
        civic = label in config.CATEGORIES
        return {"category": label if civic else None, "confidence": round(float(conf), 3),
                "severity": None,  # TODO(ML teammate): add a severity head
                "not_civic": not civic, "source": "ai-trained"}

    return run


def _load_worker():
    mode = config.AI_MODE
    attempts = []
    if mode in ("auto", "trained") and config.MODEL_PATH.exists() and config.LABELS_PATH.exists():
        attempts.append(("trained", _load_trained))
    if mode in ("auto", "clip"):
        attempts.append(("clip", _load_clip))
    errors = []
    for name, loader in attempts:
        try:
            fn = loader()
        except Exception as exc:  # missing packages, no internet for the first download, bad file...
            errors.append(f"{name}: {exc}")
            continue
        with _lock:
            _state.update(status="ready", backend=name, predict=fn, error=None)
        print(f"[ai] ready: {name}")
        return
    with _lock:
        _state.update(status="unavailable", error="; ".join(errors) or "no model found")
    print("[ai] manual mode (", _state["error"], ")")


def start_loading(background=True):
    """Begin loading the model. Safe to call more than once."""
    if config.AI_MODE == "off":
        _state.update(status="off")
        return
    with _lock:
        if _state["status"] in ("loading", "ready"):
            return
        _state.update(status="loading", error=None)
    if background:
        threading.Thread(target=_load_worker, daemon=True, name="ai-loader").start()
    else:
        _load_worker()


def status():
    return {"status": _state["status"], "backend": _state["backend"], "error": _state["error"]}


def is_ai_enabled():
    return _state["status"] == "ready" and _state["predict"] is not None


def predict(image_bytes):
    fn = _state["predict"]
    if fn is not None:
        try:
            return fn(image_bytes)
        except Exception as exc:
            print("[ai] prediction failed, using manual mode for this photo:", exc)
    return {"category": None, "confidence": 0.0, "severity": None, "not_civic": False, "source": "manual"}
