"""Tests for the dataset + metrics tools. They need only Pillow, so they run without PyTorch."""
import io
import random
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ml"))

import metrics  # noqa: E402
import prepare_dataset  # noqa: E402


def photo(seed, size=(200, 160), quality=92):
    rng = random.Random(seed)
    img = Image.new("RGB", size)
    d = ImageDraw.Draw(img)
    for gx in range(10):
        for gy in range(8):
            v = rng.randint(0, 255)
            d.rectangle([gx * 20, gy * 20, gx * 20 + 19, gy * 20 + 19], fill=(v, (v * 3) % 256, 255 - v))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


# ---------------------------------------------------------------- metrics
def test_metrics_known_example():
    labels = ["a", "b"]
    y_true = [0, 0, 0, 0, 1, 1]
    y_pred = [0, 0, 0, 1, 1, 0]
    cm = metrics.confusion_matrix(y_true, y_pred, 2)
    assert cm == [[3, 1], [1, 1]]
    assert metrics.accuracy(cm) == pytest.approx(4 / 6)
    rep = metrics.per_class(cm, labels)
    assert rep["a"]["precision"] == pytest.approx(3 / 4) and rep["a"]["recall"] == pytest.approx(3 / 4)
    assert rep["b"]["precision"] == pytest.approx(1 / 2) and rep["b"]["recall"] == pytest.approx(1 / 2)
    assert rep["b"]["support"] == 2
    assert metrics.macro_f1(rep) == pytest.approx((0.75 + 0.5) / 2)


def test_threshold_sweep_and_suggestion():
    conf = [0.95, 0.9, 0.85, 0.6, 0.55, 0.4]
    correct = [1, 1, 1, 1, 0, 0]
    rows = metrics.threshold_sweep(conf, correct, thresholds=(0.0, 0.5, 0.8))
    assert rows[0]["coverage"] == 1.0 and rows[0]["accuracy"] == pytest.approx(4 / 6)
    assert rows[2]["coverage"] == pytest.approx(3 / 6) and rows[2]["accuracy"] == 1.0
    assert metrics.suggest_threshold(rows, target_accuracy=0.95, min_coverage=0.5) == 0.8
    assert metrics.suggest_threshold(rows, target_accuracy=0.999, min_coverage=0.99) is None


def test_confusion_text_has_all_labels():
    text = metrics.format_confusion([[2, 0], [1, 3]], ["pothole", "garbage"])
    assert "pothole" in text and "garbage" in text


# ---------------------------------------------------------------- dataset preparation
@pytest.fixture()
def raw_folder(tmp_path):
    raw = tmp_path / "raw"
    seed = 0
    for cls in ("pothole", "garbage"):
        (raw / cls).mkdir(parents=True)
        # 8 spots x 3 photos each, named spotN__x.jpg  (24 photos per class)
        for spot in range(8):
            base = seed
            seed += 1
            for k, tag in enumerate("abc"):
                # photos of one spot are different shots, but we make them differ a little
                (raw / cls / f"spot{spot}__{tag}.jpg").write_bytes(photo(base * 1000 + k * 50 + 7 * k * k, quality=90))
    return raw


def test_prepare_splits_by_group_without_leakage(raw_folder, tmp_path):
    out = tmp_path / "data"
    s = prepare_dataset.prepare(raw_folder, out, min_side=64, near_dup=0, quiet=True)
    assert s["classes"] == ["garbage", "pothole"]
    # every class appears in every split
    for split in ("train", "val", "test"):
        assert set(s["counts"][split]) == {"garbage", "pothole"}, s["counts"]
    # a spot (group) must live in exactly one split
    import csv
    rows = list(csv.DictReader(open(out / "manifest.csv")))
    groups = {}
    for r in rows:
        groups.setdefault(r["group"], set()).add(r["split"])
    assert all(len(v) == 1 for v in groups.values())
    assert len(rows) == 48
    # files are on disk where the manifest says
    assert all((out / r["file"]).exists() for r in rows)


def test_prepare_drops_bad_files_duplicates_and_conflicts(tmp_path):
    raw = tmp_path / "raw"
    for c in ("pothole", "garbage"):
        (raw / c).mkdir(parents=True)
    for i in range(6):
        (raw / "pothole" / f"p{i}.jpg").write_bytes(photo(100 + i))
        (raw / "garbage" / f"g{i}.jpg").write_bytes(photo(200 + i))
    (raw / "pothole" / "broken.jpg").write_bytes(b"not an image")
    (raw / "pothole" / "tiny.jpg").write_bytes(photo(5, size=(40, 30)))
    (raw / "pothole" / "p0_copy.jpg").write_bytes((raw / "pothole" / "p0.jpg").read_bytes())      # exact duplicate
    (raw / "garbage" / "g1_resaved.jpg").write_bytes(photo(201, quality=40))                        # near duplicate
    (raw / "garbage" / "oops_pothole.jpg").write_bytes((raw / "pothole" / "p1.jpg").read_bytes())  # wrong folder
    s = prepare_dataset.prepare(raw, tmp_path / "data", min_side=64, near_dup=4, quiet=True)
    d = s["dropped"]
    assert d["corrupt"] == 1 and d["too_small"] == 1
    assert d["near_duplicates"] >= 2            # the exact copy and the re-saved copy
    assert d["conflicts"] == 1                  # same picture filed as pothole AND garbage
    assert any("label conflict" in w for w in s["warnings"])
    kept = sum(sum(c.values()) for c in s["counts"].values())
    # 12 originals; p1 is removed because the same picture also sat in the garbage folder,
    # and so is the misfiled copy. 11 are left.
    assert kept == 11


def test_prepare_refuses_to_overwrite_without_flag(raw_folder, tmp_path):
    out = tmp_path / "data"
    prepare_dataset.prepare(raw_folder, out, min_side=64, near_dup=0, quiet=True)
    with pytest.raises(SystemExit):
        prepare_dataset.prepare(raw_folder, out, min_side=64, near_dup=0, quiet=True)
    prepare_dataset.prepare(raw_folder, out, min_side=64, near_dup=0, overwrite=True, quiet=True)


def test_prepare_is_deterministic(raw_folder, tmp_path):
    a = prepare_dataset.prepare(raw_folder, tmp_path / "a", min_side=64, near_dup=0, quiet=True)
    b = prepare_dataset.prepare(raw_folder, tmp_path / "b", min_side=64, near_dup=0, quiet=True)
    assert a["counts"] == b["counts"]
