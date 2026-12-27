"""Train the photo classifier (MobileNetV2 transfer learning).

Workflow (full details in ml/DATASET_GUIDE.md):

    1. Collect photos into ml/raw/<class>/            (pothole, garbage, waterlogging, streetlight, other)
    2. python ml/prepare_dataset.py                    -> clean ml/data/{train,val,test}
    3. pip install torch torchvision
    4. python ml/train_classifier.py --epochs 8 --finetune 6
    5. python ml/evaluate.py                           -> honest numbers on the untouched test split
    6. Restart the server; backend/classifier.py loads ml/model.pt automatically.

Phase 1 trains only the new last layer (fast, safe). Phase 2 (--finetune N) also lets the last
few blocks of the network adapt to your photos, which usually adds a few accuracy points.
The model kept is the one with the best validation macro-F1 (fairer than accuracy when classes
are unbalanced). The test split is never touched here.

Note: this script is written for your team to run on your own dataset. The starter build could not
run it (no dataset, and no PyTorch in the build sandbox) - run `--no-pretrained --epochs 1` on a
tiny folder first to check your setup works end to end.
"""
import argparse
import json
import random
import time
from pathlib import Path

import torch
from torch import nn
from torch.utils.data import DataLoader
from torchvision import datasets

import metrics
from model_def import build_model, eval_transform, predict_loader, train_transform

HERE = Path(__file__).resolve().parent


def set_train_mode(net, first_trainable_block):
    """Keep BatchNorm of frozen blocks in eval mode so small batches do not disturb them."""
    net.train()
    for i, block in enumerate(net.features):
        if i < first_trainable_block:
            block.eval()


def main():
    ap = argparse.ArgumentParser(description="Train the CivicLens photo classifier")
    ap.add_argument("--data", default=str(HERE / "data"))
    ap.add_argument("--epochs", type=int, default=8, help="phase 1: train only the last layer")
    ap.add_argument("--finetune", type=int, default=0, help="phase 2: extra epochs that also tune the last blocks")
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--finetune-lr", type=float, default=1e-4)
    ap.add_argument("--no-pretrained", action="store_true", help="skip ImageNet weights (only for setup checks)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default=str(HERE))
    args = ap.parse_args()

    random.seed(args.seed)
    torch.manual_seed(args.seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    data = Path(args.data)
    for split in ("train", "val"):
        if not (data / split).is_dir():
            raise SystemExit(f"{data / split} not found. Run: python ml/prepare_dataset.py")

    train_ds = datasets.ImageFolder(data / "train", transform=train_transform())
    val_ds = datasets.ImageFolder(data / "val", transform=eval_transform())
    if train_ds.classes != val_ds.classes:
        raise SystemExit(f"train and val have different classes: {train_ds.classes} vs {val_ds.classes}")
    classes = train_ds.classes
    n = len(classes)
    print(f"device: {device} | classes: {classes} | train: {len(train_ds)} val: {len(val_ds)}")

    train_dl = DataLoader(train_ds, batch_size=args.batch, shuffle=True, num_workers=2)
    val_dl = DataLoader(val_ds, batch_size=args.batch, shuffle=False, num_workers=2)

    # rarer classes count for more, so a small class is not ignored
    counts = torch.bincount(torch.tensor(train_ds.targets), minlength=n).float()
    weights = (counts.sum() / (n * counts.clamp(min=1))).to(device)
    loss_fn = nn.CrossEntropyLoss(weight=weights)

    net = build_model(n, pretrained=not args.no_pretrained).to(device)
    n_blocks = len(net.features)

    history, best = [], {"f1": -1.0}
    out = Path(args.out)

    def run_phase(name, epochs, lr, first_trainable_block, params):
        opt = torch.optim.Adam(params, lr=lr)
        for epoch in range(1, epochs + 1):
            set_train_mode(net, first_trainable_block)
            t0, running = time.time(), 0.0
            for x, y in train_dl:
                x, y = x.to(device), y.to(device)
                opt.zero_grad()
                loss = loss_fn(net(x), y)
                loss.backward()
                opt.step()
                running += loss.item() * len(y)
            y_true, y_pred, _ = predict_loader(net, val_dl, device)
            cm = metrics.confusion_matrix(y_true, y_pred, n)
            rep = metrics.per_class(cm, classes)
            acc, f1 = metrics.accuracy(cm), metrics.macro_f1(rep)
            history.append({"phase": name, "epoch": epoch, "train_loss": running / len(train_ds),
                            "val_accuracy": acc, "val_macro_f1": f1})
            mark = ""
            if f1 > best["f1"]:
                best.update(f1=f1, acc=acc)
                torch.save(net.state_dict(), out / "model.pt")
                (out / "labels.json").write_text(json.dumps(classes))
                mark = "  <- saved"
            print(f"[{name}] epoch {epoch}/{epochs}  loss {running / len(train_ds):.3f}  "
                  f"val acc {acc:.1%}  macro-F1 {f1:.3f}  ({time.time() - t0:.0f}s){mark}")

    # phase 1: only the new last layer learns
    for p in net.parameters():
        p.requires_grad = False
    for p in net.classifier.parameters():
        p.requires_grad = True
    run_phase("head", args.epochs, args.lr, n_blocks, net.classifier.parameters())

    # phase 2: also tune the last 4 blocks, gently
    if args.finetune > 0:
        net.load_state_dict(torch.load(out / "model.pt", map_location=device))  # start from the best so far
        unfrozen = []
        for block in net.features[-4:]:
            for p in block.parameters():
                p.requires_grad = True
                unfrozen.append(p)
        run_phase("finetune", args.finetune, args.finetune_lr, n_blocks - 4, unfrozen + list(net.classifier.parameters()))

    (out / "train_report.json").write_text(json.dumps(
        {"args": vars(args), "classes": classes, "best_val_macro_f1": best["f1"],
         "best_val_accuracy": best.get("acc"), "history": history}, indent=2))
    print(f"\nbest validation macro-F1 {best['f1']:.3f} (accuracy {best.get('acc', 0):.1%})")
    print(f"saved {out / 'model.pt'} and {out / 'labels.json'}")
    print("Next: python ml/evaluate.py   (measures the untouched test split)")


if __name__ == "__main__":
    main()
