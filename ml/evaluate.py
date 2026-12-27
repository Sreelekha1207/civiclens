"""Measure the trained model honestly on the test split it has never seen.

    python ml/evaluate.py

Prints accuracy, per-class precision / recall / F1, the confusion matrix, a confidence-threshold
table (use it to choose AI_MIN_CONFIDENCE in backend/config.py) and the most confident MISTAKES -
open those photos: they usually reveal bad labels or a missing kind of photo in your dataset.
Everything is also saved to ml/eval_report.json for your project report.
"""
import argparse
import json
from pathlib import Path

import torch
from torch.utils.data import DataLoader
from torchvision import datasets

import metrics
from model_def import build_model, eval_transform, predict_loader

HERE = Path(__file__).resolve().parent


def main():
    ap = argparse.ArgumentParser(description="Evaluate the CivicLens classifier")
    ap.add_argument("--data", default=str(HERE / "data"))
    ap.add_argument("--split", default="test", choices=["test", "val", "train"])
    ap.add_argument("--model", default=str(HERE / "model.pt"))
    ap.add_argument("--labels", default=str(HERE / "labels.json"))
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--target-accuracy", type=float, default=0.90)
    args = ap.parse_args()

    labels = json.loads(Path(args.labels).read_text())
    ds = datasets.ImageFolder(Path(args.data) / args.split, transform=eval_transform())
    if ds.classes != labels:
        raise SystemExit(f"classes in {args.split} {ds.classes} do not match the model's {labels}")
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    net = build_model(len(labels), pretrained=False)
    net.load_state_dict(torch.load(args.model, map_location=device))
    net.to(device)

    loader = DataLoader(ds, batch_size=args.batch, shuffle=False)  # keep dataset order for error analysis
    y_true, y_pred, conf = predict_loader(net, loader, device)
    cm = metrics.confusion_matrix(y_true, y_pred, len(labels))
    rep = metrics.per_class(cm, labels)
    acc, f1 = metrics.accuracy(cm), metrics.macro_f1(rep)

    print(f"\n{args.split} split: {len(ds)} photos")
    print(f"accuracy {acc:.1%}   macro-F1 {f1:.3f}\n")
    print(f"{'class':<14}{'precision':>10}{'recall':>8}{'F1':>7}{'photos':>8}")
    for name, r in rep.items():
        print(f"{name:<14}{r['precision']:>10.2f}{r['recall']:>8.2f}{r['f1']:>7.2f}{r['support']:>8}")
    print("\n" + metrics.format_confusion(cm, labels))

    correct = [int(t == p) for t, p in zip(y_true, y_pred)]
    rows = metrics.threshold_sweep(conf, correct)
    print("\nconfidence cut-off -> share of photos the AI answers, and its accuracy on those")
    for r in rows:
        a = "-" if r["accuracy"] is None else f"{r['accuracy']:.1%}"
        print(f"  >= {r['threshold']:.1f}   answers {r['coverage']:.0%}   accurate {a}")
    sug = metrics.suggest_threshold(rows, args.target_accuracy)
    if sug is None:
        print(f"\nNo cut-off reaches {args.target_accuracy:.0%} accuracy while answering at least half the photos. "
              "Improve the dataset first.")
    else:
        print(f"\nSuggested AI_MIN_CONFIDENCE in backend/config.py: {sug}")

    wrong = sorted((i for i in range(len(ds)) if y_true[i] != y_pred[i]), key=lambda i: -conf[i])[:15]
    mistakes = [{"file": ds.samples[i][0], "true": labels[y_true[i]], "predicted": labels[y_pred[i]],
                 "confidence": round(conf[i], 3)} for i in wrong]
    if mistakes:
        print("\nmost confident mistakes (check these photos and their labels):")
        for m in mistakes:
            print(f"  {m['confidence']:.2f}  true={m['true']:<13} predicted={m['predicted']:<13} {m['file']}")

    (HERE / "eval_report.json").write_text(json.dumps({
        "split": args.split, "photos": len(ds), "accuracy": acc, "macro_f1": f1, "per_class": rep,
        "confusion_matrix": cm, "labels": labels, "threshold_sweep": rows,
        "suggested_threshold": sug, "top_mistakes": mistakes}, indent=2))
    print(f"\nsaved {HERE / 'eval_report.json'}")


if __name__ == "__main__":
    main()
