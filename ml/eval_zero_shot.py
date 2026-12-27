"""How accurate is the zero-shot CLIP classifier on YOUR photos?  (No training involved.)

    python ml/prepare_dataset.py                 # makes ml/data/test/<class>/*.jpg (or point --data at any
                                                 # folder laid out as <class>/<photo>.jpg)
    pip install torch open_clip_torch
    python ml/eval_zero_shot.py --data ml/data/test

Prints accuracy, per-class precision / recall / F1, the confusion matrix and a confidence-threshold
table (use it to choose AI_MIN_CONFIDENCE in backend/config.py). Also saves ml/eval_zero_shot.json for
your project report. A folder called "other" holds photos that are NOT civic problems (selfies, indoor
photos, clean roads): the model is right when it says "not civic" for them.
Uses the same metrics code as evaluate.py, which scores a model you trained yourself.
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import metrics  # noqa: E402

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


def evaluate(root, predict, thresholds=(0.0, 0.5, 0.6, 0.7, 0.8, 0.9)):
    """Score `predict(image_bytes) -> classifier-style dict` on every <class>/<photo> under `root`."""
    root = Path(root)
    folders = sorted(d.name for d in root.iterdir() if d.is_dir())
    if not folders:
        raise SystemExit(f"No class folders found in {root}")
    labels = sorted(set(folders) | {"other"})
    index = {name: i for i, name in enumerate(labels)}
    y_true, y_pred, conf, correct = [], [], [], []
    mistakes = []
    for cls in folders:
        for path in sorted((root / cls).iterdir()):
            if path.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            out = predict(path.read_bytes())
            guess = "other" if (out.get("not_civic") or not out.get("category")) else out["category"]
            if guess not in index:
                guess = "other"
            y_true.append(index[cls]); y_pred.append(index[guess])
            conf.append(float(out.get("confidence") or 0.0))
            correct.append(int(guess == cls))
            if guess != cls:
                mistakes.append({"file": str(path), "true": cls, "predicted": guess, "confidence": conf[-1]})
    if not y_true:
        raise SystemExit(f"No photos found under {root}")
    cm = metrics.confusion_matrix(y_true, y_pred, len(labels))
    report = metrics.per_class(cm, labels)
    rows = metrics.threshold_sweep(conf, correct, thresholds)
    return {
        "photos": len(y_true), "labels": labels, "accuracy": metrics.accuracy(cm),
        "macro_f1": metrics.macro_f1(report), "per_class": report, "confusion_matrix": cm,
        "threshold_sweep": rows, "suggested_min_confidence": metrics.suggest_threshold(rows),
        "most_confident_mistakes": sorted(mistakes, key=lambda m: -m["confidence"])[:10],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(HERE / "data" / "test"))
    args = ap.parse_args()

    from backend import classifier
    classifier.start_loading(background=False)
    if not classifier.is_ai_enabled():
        raise SystemExit(f"The AI model did not load: {classifier.status()['error']}")
    print(f"Backend: {classifier.status()['backend']}")

    res = evaluate(args.data, classifier.predict)
    print(f"\nPhotos: {res['photos']}   accuracy: {res['accuracy']:.1%}   macro-F1: {res['macro_f1']:.3f}\n")
    for name, r in res["per_class"].items():
        if r["support"]:
            print(f"  {name:<14} precision {r['precision']:.0%}  recall {r['recall']:.0%}  "
                  f"F1 {r['f1']:.2f}  ({r['support']} photos)")
    print("\nConfusion matrix (rows = truth, columns = AI):")
    print(metrics.format_confusion(res["confusion_matrix"], res["labels"]))
    print("\nConfidence threshold  ->  share of photos answered / accuracy on those")
    for r in res["threshold_sweep"]:
        acc = "-" if r["accuracy"] is None else f"{r['accuracy']:.0%}"
        print(f"  >= {r['threshold']:.1f}   {r['coverage']:.0%} answered   {acc} accurate")
    print("Suggested AI_MIN_CONFIDENCE:", res["suggested_min_confidence"])
    print("\nMost confident mistakes (open these photos - often the label is wrong):")
    for m in res["most_confident_mistakes"]:
        print(f"  {m['confidence']:.0%}  true={m['true']}  AI said={m['predicted']}  {m['file']}")
    (HERE / "eval_zero_shot.json").write_text(json.dumps(res, indent=2))
    print(f"\nSaved {HERE / 'eval_zero_shot.json'}")


if __name__ == "__main__":
    main()
