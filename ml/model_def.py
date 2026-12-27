"""Model and data transforms shared by train_classifier.py and evaluate.py.

IMPORTANT: backend/classifier.py rebuilds the same network (MobileNetV2 + a new last layer)
to load model.pt. If you change the architecture here, change it there too.
"""
import torch
from torch import nn
from torchvision import models, transforms

MEAN = [0.485, 0.456, 0.406]
STD = [0.229, 0.224, 0.225]


def build_model(n_classes, pretrained=True):
    weights = models.MobileNet_V2_Weights.DEFAULT if pretrained else None
    net = models.mobilenet_v2(weights=weights)
    net.classifier[1] = nn.Linear(net.last_channel, n_classes)
    return net


def train_transform():
    return transforms.Compose([
        transforms.RandomResizedCrop(224, scale=(0.6, 1.0)),
        transforms.RandomHorizontalFlip(),
        transforms.ColorJitter(0.35, 0.35, 0.35, 0.05),  # different light, phones, times of day
        transforms.ToTensor(),
        transforms.Normalize(MEAN, STD),
    ])


def eval_transform():
    return transforms.Compose([
        transforms.Resize((224, 224)),
        transforms.ToTensor(),
        transforms.Normalize(MEAN, STD),
    ])


def predict_loader(net, loader, device):
    """Run the model over a DataLoader (shuffle=False). Returns true labels, predictions, confidences."""
    net.eval()
    y_true, y_pred, conf = [], [], []
    with torch.no_grad():
        for x, y in loader:
            probs = torch.softmax(net(x.to(device)), dim=1)
            c, p = probs.max(dim=1)
            y_true += y.tolist()
            y_pred += p.cpu().tolist()
            conf += c.cpu().tolist()
    return y_true, y_pred, conf
