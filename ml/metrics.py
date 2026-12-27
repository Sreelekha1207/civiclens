"""Evaluation maths in plain Python (no numpy / torch), so it is easy to read and to unit-test."""


def confusion_matrix(y_true, y_pred, n_classes):
    """cm[true][predicted] = how many photos."""
    cm = [[0] * n_classes for _ in range(n_classes)]
    for t, p in zip(y_true, y_pred):
        cm[t][p] += 1
    return cm


def accuracy(cm):
    total = sum(sum(row) for row in cm)
    return sum(cm[i][i] for i in range(len(cm))) / total if total else 0.0


def per_class(cm, labels):
    """Precision, recall, F1 and support for every class."""
    n = len(labels)
    out = {}
    for i, name in enumerate(labels):
        tp = cm[i][i]
        fn = sum(cm[i]) - tp
        fp = sum(cm[r][i] for r in range(n)) - tp
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        out[name] = {"precision": precision, "recall": recall, "f1": f1, "support": tp + fn}
    return out


def macro_f1(report):
    """Average F1 over classes that actually appear. Fairer than accuracy when classes are unbalanced."""
    vals = [v["f1"] for v in report.values() if v["support"] > 0]
    return sum(vals) / len(vals) if vals else 0.0


def threshold_sweep(confidences, correct, thresholds=(0.0, 0.5, 0.6, 0.7, 0.8, 0.9)):
    """For each confidence cut-off: what share of photos the AI would answer (coverage),
    and how accurate it is on those. This is how you choose AI_MIN_CONFIDENCE in backend/config.py."""
    n = len(confidences)
    rows = []
    for t in thresholds:
        kept = [c for conf, c in zip(confidences, correct) if conf >= t]
        rows.append({
            "threshold": t,
            "coverage": len(kept) / n if n else 0.0,
            "accuracy": sum(kept) / len(kept) if kept else None,
        })
    return rows


def suggest_threshold(rows, target_accuracy=0.90, min_coverage=0.50):
    """Lowest cut-off that is accurate enough while still answering most photos, or None."""
    for r in rows:
        if r["accuracy"] is not None and r["accuracy"] >= target_accuracy and r["coverage"] >= min_coverage:
            return r["threshold"]
    return None


def format_confusion(cm, labels):
    width = max(len(l) for l in labels) + 2
    head = " " * width + "".join(f"{l[:9]:>10}" for l in labels) + "   <- predicted"
    lines = [head]
    for i, l in enumerate(labels):
        lines.append(f"{l:<{width}}" + "".join(f"{v:>10}" for v in cm[i]))
    lines.append("(rows = true class)")
    return "\n".join(lines)
