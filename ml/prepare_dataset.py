"""Turn a messy folder of collected photos into a clean, leak-free train / val / test dataset.

    ml/raw/pothole/*.jpg          <- you drop photos here, one folder per class
    ml/raw/garbage/*.jpg
    ...

    python ml/prepare_dataset.py                 # writes ml/data/{train,val,test}/<class>/*.jpg

What it does, and why it matters for your accuracy numbers:
  1. Drops corrupt files and tiny images; fixes phone rotation; shrinks big photos.
  2. Drops duplicates and near-duplicates (same photo re-saved, screenshots, burst shots).
     If the same picture sat in both train and test, your accuracy would be fake.
  3. Finds LABEL CONFLICTS (nearly identical photos filed under different classes) and
     removes them from the dataset - you should look at those photos and fix the labels.
  4. Splits by GROUP, not by photo. Name photos of the same spot with a shared prefix and
     a double underscore:   pothole_gate2__a.jpg, pothole_gate2__b.jpg, pothole_gate2__c.jpg
     All photos of one group land in the same split, so the model is never tested on
     the very pothole it studied. (No "__" in the name -> each photo is its own group.)
  5. Prints a report with counts and warnings, and writes ml/data/manifest.csv.
"""
import argparse
import csv
import io
import random
import sys
from collections import defaultdict
from pathlib import Path

from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend.images import dhash, hamming  # noqa: E402  same fingerprint the live app uses

HERE = Path(__file__).resolve().parent
EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
SPLITS = ("train", "val", "test")


def group_of(path):
    stem = Path(path).stem
    return stem.split("__")[0] if "__" in stem else stem


def collect(raw, min_side, max_side, stats):
    items = []
    class_dirs = sorted(p for p in Path(raw).iterdir() if p.is_dir() and not p.name.startswith("."))
    if not class_dirs:
        raise SystemExit(f"No class folders found in {raw}. Create e.g. {raw}/pothole/ and add photos.")
    for cdir in class_dirs:
        for path in sorted(cdir.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in EXTS:
                continue
            stats["found"][cdir.name] += 1
            try:
                img = Image.open(io.BytesIO(path.read_bytes()))
                img.load()
                img = ImageOps.exif_transpose(img).convert("RGB")
            except Exception:
                stats["corrupt"].append(str(path))
                continue
            if min(img.size) < min_side:
                stats["too_small"].append(str(path))
                continue
            img.thumbnail((max_side, max_side))
            items.append({"cls": cdir.name, "path": path, "img": img,
                          "group": cdir.name + "/" + group_of(path), "hash": dhash(img)})
    return items


def drop_duplicates(items, near_dup, stats):
    keep, conflicted = [], set()
    for i, it in enumerate(items):
        match = next((j for j in keep if hamming(it["hash"], items[j]["hash"]) <= near_dup), None)
        if match is None:
            keep.append(i)
        elif items[match]["cls"] == it["cls"]:
            stats["near_dup"].append(str(it["path"]))
        else:  # near-identical photo filed under two different classes
            conflicted.update((match, i))
            stats["conflicts"].append((str(items[match]["path"]), str(it["path"])))
    return [items[i] for i in keep if i not in conflicted]


def split_groups(items, ratios, rng):
    """Assign every photo to a split, keeping each group together and each class balanced."""
    by_class = defaultdict(lambda: defaultdict(list))
    for it in items:
        by_class[it["cls"]][it["group"]].append(it)
    for groups in by_class.values():
        total = sum(len(g) for g in groups.values())
        targets = [r * total for r in ratios]
        counts = [0, 0, 0]
        keys = sorted(groups)
        rng.shuffle(keys)
        keys.sort(key=lambda k: -len(groups[k]))  # big groups first; stable, so ties stay random
        for k in keys:
            s = max(range(3), key=lambda x: targets[x] - counts[x])
            for it in groups[k]:
                it["split"] = SPLITS[s]
            counts[s] += len(groups[k])


def prepare(raw, out, ratios=(0.70, 0.15, 0.15), min_side=128, max_side=640, near_dup=3,
            seed=42, overwrite=False, quiet=False):
    raw, out = Path(raw), Path(out)
    stats = {"found": defaultdict(int), "corrupt": [], "too_small": [], "near_dup": [], "conflicts": []}
    items = collect(raw, min_side, max_side, stats)
    items = drop_duplicates(items, near_dup, stats)
    if not items:
        raise SystemExit("No usable photos left after cleaning.")
    split_groups(items, ratios, random.Random(seed))

    existing = [out / s for s in SPLITS if (out / s).exists()]
    if existing and not overwrite:
        raise SystemExit(f"{out} already has data. Re-run with --overwrite to replace train/val/test.")
    for d in existing:
        for f in d.rglob("*.jpg"):
            f.unlink()

    counts = {s: defaultdict(int) for s in SPLITS}
    rows = []
    for it in sorted(items, key=lambda x: (x["cls"], str(x["path"]))):
        n = counts[it["split"]][it["cls"]]
        dest = out / it["split"] / it["cls"] / f"{n:05d}.jpg"
        dest.parent.mkdir(parents=True, exist_ok=True)
        it["img"].save(dest, "JPEG", quality=90)
        counts[it["split"]][it["cls"]] += 1
        rows.append([it["split"], it["cls"], str(dest.relative_to(out)), str(it["path"]), it["group"], it["hash"]])
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "manifest.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["split", "class", "file", "source", "group", "dhash"])
        w.writerows(rows)

    classes = sorted({it["cls"] for it in items})
    warnings = []
    totals = {c: sum(counts[s][c] for s in SPLITS) for c in classes}
    for c in classes:
        if totals[c] < 100:
            warnings.append(f"'{c}' has only {totals[c]} usable photos (aim for 150+).")
        for s in SPLITS:
            if counts[s][c] == 0:
                warnings.append(f"'{c}' has no photos in {s}: collect more distinct spots/groups.")
    if totals and max(totals.values()) > 3 * max(1, min(totals.values())):
        warnings.append("Classes are very unbalanced (largest > 3x smallest). Collect more of the small ones.")
    if stats["conflicts"]:
        warnings.append(f"{len(stats['conflicts'])} label conflict(s): near-identical photos in different "
                        "classes were removed. Look at them and fix the labels.")

    summary = {"classes": classes, "counts": {s: dict(counts[s]) for s in SPLITS},
               "dropped": {"corrupt": len(stats["corrupt"]), "too_small": len(stats["too_small"]),
                           "near_duplicates": len(stats["near_dup"]), "conflicts": len(stats["conflicts"])},
               "warnings": warnings, "conflict_pairs": stats["conflicts"]}
    if not quiet:
        print_report(summary, stats)
    return summary


def print_report(s, stats):
    print(f"\n{'class':<14}{'found':>7}{'train':>8}{'val':>7}{'test':>7}{'kept':>7}")
    for c in s["classes"]:
        c_counts = [s["counts"][sp].get(c, 0) for sp in SPLITS]
        print(f"{c:<14}{stats['found'][c]:>7}{c_counts[0]:>8}{c_counts[1]:>7}{c_counts[2]:>7}{sum(c_counts):>7}")
    d = s["dropped"]
    print(f"\ndropped: {d['corrupt']} corrupt, {d['too_small']} too small, "
          f"{d['near_duplicates']} duplicates, {d['conflicts']} label conflicts")
    for a, b in s["conflict_pairs"][:10]:
        print("  conflict:", a, "<->", b)
    for w in s["warnings"]:
        print("WARNING:", w)
    if not s["warnings"]:
        print("No warnings. Next: python ml/train_classifier.py")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", default=str(HERE / "raw"))
    ap.add_argument("--out", default=str(HERE / "data"))
    ap.add_argument("--split", type=float, nargs=3, default=(0.70, 0.15, 0.15), metavar=("TRAIN", "VAL", "TEST"))
    ap.add_argument("--near-dup", type=int, default=3, help="max fingerprint difference (of 64 bits) to call two photos duplicates")
    ap.add_argument("--min-side", type=int, default=128)
    ap.add_argument("--max-side", type=int, default=640)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--overwrite", action="store_true")
    a = ap.parse_args()
    if abs(sum(a.split) - 1) > 1e-6:
        raise SystemExit("--split must add up to 1")
    prepare(a.raw, a.out, tuple(a.split), a.min_side, a.max_side, a.near_dup, a.seed, a.overwrite)


if __name__ == "__main__":
    main()
