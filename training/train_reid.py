#!/usr/bin/env python3
"""
ReID 微调训练 — 使用本地 OSNet x0.5 权重（无需外网）

策略: 加载本地 osnet_x0_5.pth → 替换分类头 → Fine-tune → ONNX 导出
"""

import os, sys, glob
import torch, torch.nn as nn, torch.optim as optim
from torch.utils.data import Dataset, DataLoader
from torchvision import transforms
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))

# ============================================================
DATA_DIR    = "/opt/hik_control/finetune_data/reid_train/bounding_box_train"
OUTPUT_DIR  = "/opt/hik_control/backend/models"
OSNET_PATH  = os.path.join(OUTPUT_DIR, "osnet_x0_5.pth")
MODEL_NAME  = "reid_custom"
IMG_H, IMG_W = 256, 128
BATCH_SIZE   = 16
NUM_EPOCHS   = 80
LR           = 0.0003
# ============================================================

device = torch.device("cuda" if torch.cuda.is_available() else "cpu")


class ReidDataset(Dataset):
    def __init__(self, root):
        self.samples = []
        self.labels = []
        for fpath in sorted(glob.glob(os.path.join(root, "*.jpg"))):
            label = int(os.path.basename(fpath).split("_")[0]) - 1
            self.samples.append(fpath)
            self.labels.append(label)
        self.num_classes = max(self.labels) + 1 if self.labels else 0
        self._transform = transforms.Compose([
            transforms.Resize((IMG_H, IMG_W)),
            transforms.RandomHorizontalFlip(),
            transforms.ColorJitter(0.2, 0.2, 0.2, 0.1),
            transforms.ToTensor(),
            transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
        ])

    def __len__(self): return len(self.samples)

    def __getitem__(self, idx):
        from PIL import Image
        img = Image.open(self.samples[idx]).convert("RGB")
        return self._transform(img), self.labels[idx]


def load_osnet_backbone(weights_path, num_classes):
    """加载 OSNet x0.5 预训练权重，替换分类头"""
    import torchreid
    # 先以原类别数加载
    model = torchreid.models.build_model(
        name="osnet_x0_5", num_classes=1000, pretrained=False,
    )
    state = torch.load(weights_path, map_location="cpu")
    model.load_state_dict(state)  # strict load
    # 替换分类头
    in_features = model.classifier.in_features
    model.classifier = nn.Linear(in_features, num_classes)
    return model


def train():
    print("=" * 50)
    print(f"ReID 微调训练 (OSNet x0.5)  device={device}")
    print(f"数据: {DATA_DIR}")
    print("=" * 50)

    ds = ReidDataset(DATA_DIR)
    dl = DataLoader(ds, batch_size=BATCH_SIZE, shuffle=True, num_workers=0, drop_last=True)
    print(f"类别: {ds.num_classes}  样本: {len(ds)}  batch/epoch: {len(dl)}")

    print("加载 OSNet 权重...")
    model = load_osnet_backbone(OSNET_PATH, ds.num_classes).to(device)
    # OSNet 特征维度
    feat_dim = model.feature_dim if hasattr(model, 'feature_dim') else 512

    ce_loss = nn.CrossEntropyLoss(label_smoothing=0.1)
    opt = optim.AdamW(model.parameters(), lr=LR, weight_decay=1e-4)
    sched = optim.lr_scheduler.CosineAnnealingLR(opt, NUM_EPOCHS)

    best_acc = 0
    for epoch in range(1, NUM_EPOCHS + 1):
        model.train()
        total_loss, correct, total = 0, 0, 0
        for imgs, labels in dl:
            imgs, labels = imgs.to(device), labels.to(device)
            logits = model(imgs)
            loss = ce_loss(logits, labels)
            opt.zero_grad()
            loss.backward()
            opt.step()
            total_loss += loss.item()
            correct += (logits.argmax(1) == labels).sum().item()
            total += labels.size(0)
        sched.step()
        acc = correct / total * 100
        if acc > best_acc:
            best_acc = acc
        if epoch % 10 == 0 or epoch <= 2:
            print(f"  Epoch {epoch:3d}  Loss={total_loss/len(dl):.4f}  Acc={acc:5.1f}%  Best={best_acc:.1f}%")

    # ── 保存 ──
    pth_path = os.path.join(OUTPUT_DIR, f"{MODEL_NAME}.pth")
    torch.save(model.state_dict(), pth_path)
    print(f"\nPTH 保存: {pth_path}  (acc={best_acc:.1f}%)")

    # ── ONNX 导出（包装模型提取特征而非 logits）──
    onnx_path = os.path.join(OUTPUT_DIR, f"{MODEL_NAME}.onnx")

    class FeatureExtractor(nn.Module):
        def __init__(self, osnet_model):
            super().__init__()
            self.model = osnet_model

        def forward(self, x):
            # OSNet returns (logits, features) or logits depending on config
            out = self.model(x)
            if isinstance(out, tuple):
                return out[0]  # features
            return out  # logits (last layer features)

    model.eval()
    extractor = FeatureExtractor(model)
    dummy = torch.randn(1, 3, IMG_H, IMG_W, device=device)
    with torch.no_grad():
        emb = extractor(dummy)
    print(f"Embedding dim: {emb.shape[1]}")

    torch.onnx.export(
        extractor, dummy, onnx_path,
        input_names=["input"],
        output_names=["embedding"],
        dynamic_axes={"input": {0: "batch"}, "embedding": {0: "batch"}},
        opset_version=14,
    )
    size_mb = os.path.getsize(onnx_path) / 1024 / 1024
    print(f"ONNX: {onnx_path}  ({size_mb:.1f} MB)")
    print("=" * 50)
    print("训练完成!")


if __name__ == "__main__":
    train()
