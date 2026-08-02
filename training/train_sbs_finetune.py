#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SBS R50-IBN 微调训练（FastReID，官方 market_sbs_R50-ibn.pth 出发）

在服务器 192.168.0.77 上运行:
  cd /opt/hik_control/backend
  .venv/bin/python3 /opt/hik_control/training/train_sbs_finetune.py \
      --lr 1e-4 --epochs 60 --run-name lr1e4_e60

数据: /opt/hik_control/finetune_data/labeled_reid/person_XX-姓名/body/*.jpg
划分: 固定 seed，每人留出 max(1, 20%) 作 query（<4 张的人全进 train），
      train 集评估时兼作 gallery。与 eval_reid.py 使用同一划分逻辑。
"""
import os, sys, math, argparse, random, json
from collections import defaultdict

import numpy as np
import torch
import torch.optim as optim
from torch.utils.data import Dataset, DataLoader, Sampler
from torchvision import transforms

sys.path.insert(0, "/opt/fast-reid")

# ============================================================
DATA_DIR    = "/opt/hik_control/finetune_data/labeled_reid"
WEIGHTS     = "/opt/hik_control/backend/models/market_sbs_R50-ibn.pth"
CFG_FILE    = "/opt/fast-reid/configs/Market1501/sbs_R50-ibn.yml"
OUT_ROOT    = "/opt/hik_control/finetune_data/sbs_runs"
IMG_H, IMG_W = 384, 128
SPLIT_SEED  = 42
# ============================================================


def make_split(data_dir, seed=SPLIT_SEED, holdout_ratio=0.2, min_eval=4):
    """按人分层划分。返回 (train, query)，元素为 (path, pid, person_dir)。"""
    persons = sorted(d for d in os.listdir(data_dir) if d.startswith("person_"))
    train, query = [], []
    pid = 0
    for d in persons:
        body = os.path.join(data_dir, d, "body")
        if not os.path.isdir(body):
            continue
        files = sorted(f for f in os.listdir(body) if f.lower().endswith(".jpg"))
        if not files:
            continue
        files = list(files)
        random.Random(seed).shuffle(files)
        n_hold = max(1, round(len(files) * holdout_ratio)) if len(files) >= min_eval else 0
        query += [(os.path.join(body, f), pid, d) for f in files[:n_hold]]
        train += [(os.path.join(body, f), pid, d) for f in files[n_hold:]]
        pid += 1
    return train, query


class ReidDataset(Dataset):
    def __init__(self, samples, transform):
        self.samples = samples
        self.labels = [s[1] for s in samples]
        self.transform = transform

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, idx):
        from PIL import Image
        path, label, _ = self.samples[idx]
        img = Image.open(path).convert("RGB")
        return self.transform(img), label


class PKSampler(Sampler):
    """每个 batch 采 P 个人 × K 张图，triplet hard mining 需要。"""

    def __init__(self, labels, p=8, k=4):
        self.p, self.k = p, k
        self.by_label = defaultdict(list)
        for i, l in enumerate(labels):
            self.by_label[l].append(i)
        self._len = sum(max(len(v), k) for v in self.by_label.values())

    def __len__(self):
        return self._len

    def __iter__(self):
        per_label = {}
        for l, idxs in self.by_label.items():
            idxs = np.array(idxs)
            n_chunks = max(1, len(idxs) // self.k)
            sel = np.random.choice(idxs, size=n_chunks * self.k,
                                   replace=len(idxs) < self.k)
            np.random.shuffle(sel)
            per_label[l] = [sel[i * self.k:(i + 1) * self.k].tolist()
                            for i in range(n_chunks)]
        batches = []
        while True:
            avail = [l for l in per_label if per_label[l]]
            if not avail:
                break
            if len(avail) >= self.p:
                chosen = np.random.choice(avail, size=self.p, replace=False)
            else:
                chosen = np.random.choice(avail, size=self.p, replace=True)
            batch = []
            for l in chosen:
                if per_label[l]:
                    batch.extend(per_label[l].pop())
                else:
                    batch.extend(np.random.choice(
                        self.by_label[l], size=self.k, replace=True).tolist())
            batches.append(batch)
        for b in batches:
            yield from b


def build_sbs(num_classes, cls_layer=None, tri_margin=0.3, tri_norm=True):
    from fastreid.config import get_cfg
    from fastreid.modeling import build_model
    cfg = get_cfg()
    cfg.merge_from_file(CFG_FILE)
    cfg.MODEL.BACKBONE.PRETRAIN = False   # 官方 market 权重已含 backbone，跳过 ImageNet 预训练下载
    cfg.MODEL.HEADS.NUM_CLASSES = num_classes
    # 小数据下官方 soft-margin + 未归一化 triplet 会诱导"公共方向膨胀"锥形坍缩，
    # 改为归一化特征 + hinge margin 0.3（经典稳定配方）
    cfg.MODEL.LOSSES.TRI.NORM_FEAT = tri_norm
    cfg.MODEL.LOSSES.TRI.MARGIN = tri_margin
    if cls_layer:
        cfg.MODEL.HEADS.CLS_LAYER = cls_layer
        if cls_layer == "Linear":
            cfg.MODEL.HEADS.SCALE = 16
            cfg.MODEL.HEADS.MARGIN = 0.0
    model = build_model(cfg)
    # 加载官方权重：backbone + neck 严格，分类头（类别数不同）跳过
    ckpt = torch.load(WEIGHTS, map_location="cpu")
    state = ckpt["model"] if "model" in ckpt else ckpt
    # fastreid 版本键名差异：官方 ckpt 的 heads.bnneck.* → 当前代码 heads.bottleneck.0.*
    state = {k.replace("heads.bnneck.", "heads.bottleneck.0.")
             if k.startswith("heads.bnneck.") else k: v
             for k, v in state.items()}
    # 分类头（类别数不同）跳过
    state = {k: v for k, v in state.items()
             if not k.startswith("heads.classifier") and k != "heads.weight"}
    missing, unexpected = model.load_state_dict(state, strict=False)
    hard_missing = [k for k in missing if "classifier" not in k and k != "heads.weight"]
    if hard_missing:
        print(f"[警告] 非分类头缺失权重: {hard_missing[:5]}")
    return model


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lr", type=float, default=1e-4,
                    help="heads 学习率（backbone 默认取其 0.1）")
    ap.add_argument("--lr-backbone", type=float, default=None,
                    help="单独指定 backbone 学习率，覆盖 0.1 倍规则")
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--freeze-backbone", action="store_true")
    ap.add_argument("--no-triplet", action="store_true")
    ap.add_argument("--run-name", type=str, required=True)
    ap.add_argument("--batch-p", type=int, default=8)
    ap.add_argument("--batch-k", type=int, default=4)
    ap.add_argument("--cls-layer", type=str, default=None,
                    help="覆盖分类头类型，如 Linear（诊断用）")
    ap.add_argument("--tri-margin", type=float, default=0.3)
    ap.add_argument("--no-tri-norm", action="store_true",
                    help="triplet 用未归一化欧氏距离（官方默认，小数据易坍缩）")
    ap.add_argument("--class-mode", choices=["person", "event"], default="person",
                    help="event: 类=人×事件(当次穿着)，同衣判别，生产同日进出匹配")
    ap.add_argument("--weak-aug", action="store_true",
                    help="只用 Resize+Flip 弱增强（诊断用）")
    args = ap.parse_args()

    out_dir = os.path.join(OUT_ROOT, args.run_name)
    os.makedirs(out_dir, exist_ok=True)

    train_samples, query_samples = make_split(DATA_DIR)
    if args.class_mode == "event":
        # 类 = (人, 事件)：同一天同一段录像 = 同穿着，学习目标变为同衣判别
        ev_keys = {}
        def event_of(path):
            return os.path.basename(path).rsplit("_f", 1)[0]
        def relabel(samples):
            out = []
            for path, pid, pdir in samples:
                key = (pdir, event_of(path))
                if key not in ev_keys:
                    ev_keys[key] = len(ev_keys)
                out.append((path, ev_keys[key], pdir))
            return out
        train_samples = relabel(train_samples)
        query_samples = relabel(query_samples)
        print(f"[模式] event 级分类: {len(ev_keys)} 个 人×事件 类", flush=True)
    num_classes = max(s[1] for s in train_samples) + 1
    print(f"[数据] train={len(train_samples)} query={len(query_samples)} "
          f"classes={num_classes}", flush=True)
    with open(os.path.join(out_dir, "split.json"), "w") as f:
        json.dump({"train": [s[0] for s in train_samples],
                   "query": [s[0] for s in query_samples]}, f, ensure_ascii=False)

    if args.weak_aug:
        train_tf = transforms.Compose([
            transforms.Resize((IMG_H, IMG_W)),
            transforms.RandomHorizontalFlip(),
            transforms.ToTensor(),
            transforms.Lambda(lambda x: x * 255.0),  # fastreid 约定：输入 0~255
        ])
    else:
        train_tf = transforms.Compose([
            transforms.RandomResizedCrop((IMG_H, IMG_W), scale=(0.65, 1.0)),
            transforms.RandomHorizontalFlip(),
            transforms.RandomRotation(5),
            transforms.ColorJitter(0.3, 0.3, 0.3, 0.1),
            transforms.ToTensor(),          # 0~1
            transforms.RandomErasing(p=0.5, scale=(0.02, 0.15), value="random"),
            transforms.Lambda(lambda x: x * 255.0),  # fastreid 约定：输入 0~255
        ])
    ds = ReidDataset(train_samples, train_tf)
    sampler = PKSampler(ds.labels, p=args.batch_p, k=args.batch_k)
    dl = DataLoader(ds, batch_size=args.batch_p * args.batch_k,
                    sampler=sampler, num_workers=2, drop_last=True)
    print(f"[数据] batch={args.batch_p}x{args.batch_k} "
          f"约 {len(dl)} batch/epoch", flush=True)

    model = build_sbs(num_classes, args.cls_layer,
                      tri_margin=args.tri_margin,
                      tri_norm=not args.no_tri_norm)
    if args.no_triplet:
        model.loss_kwargs["loss_names"] = ("CrossEntropyLoss",)
    device = torch.device("cuda")
    model.to(device)

    # 每 epoch 训练集准确率（eval 模式手动算 logits）
    eval_tf = transforms.Compose([
        transforms.Resize((IMG_H, IMG_W)),
        transforms.ToTensor(),
        transforms.Lambda(lambda x: x * 255.0),
    ])
    acc_dl = DataLoader(ReidDataset(train_samples, eval_tf),
                        batch_size=64, shuffle=False, num_workers=2)

    import torch.nn.functional as F
    @torch.no_grad()
    def train_acc():
        model.eval()
        correct = total = 0
        for imgs, targets in acc_dl:
            imgs = imgs.to(device)
            targets = targets.to(device)
            x = (imgs - model.pixel_mean) / model.pixel_std
            feat = model.backbone(x)
            pool = model.heads.pool_layer(feat)
            neck = model.heads.bottleneck(pool)[..., 0, 0]
            logits = F.linear(F.normalize(neck), F.normalize(model.heads.weight))
            correct += (logits.argmax(1) == targets).sum().item()
            total += targets.numel()
        model.train()
        return correct / max(total, 1)

    if args.freeze_backbone:
        for p in model.backbone.parameters():
            p.requires_grad_(False)
        print("[策略] 冻结 backbone，只训 heads", flush=True)

    backbone_lr = args.lr_backbone if args.lr_backbone is not None else args.lr * 0.1
    opt = optim.Adam([
        {"params": [p for p in model.backbone.parameters() if p.requires_grad],
         "lr": backbone_lr},
        {"params": list(model.heads.parameters()), "lr": args.lr},
    ], weight_decay=5e-4)
    print(f"[优化] heads lr={args.lr}  backbone lr={backbone_lr}", flush=True)

    warmup = 2
    def lr_lambda(ep):
        if ep < warmup:
            return 0.1 + 0.9 * ep / max(warmup, 1)
        t = (ep - warmup) / max(args.epochs - warmup, 1)
        return 0.5 * (1 + math.cos(math.pi * t))
    sched = optim.lr_scheduler.LambdaLR(opt, lr_lambda)

    scaler = torch.amp.GradScaler("cuda")

    # fastreid 的 losses() 内部 log_accuracy 需要 EventStorage 上下文
    from fastreid.utils.events import EventStorage

    log_path = os.path.join(out_dir, "train.log")
    with EventStorage(), open(log_path, "w") as logf:
        for epoch in range(1, args.epochs + 1):
            model.train()
            tot = defaultdict(float)
            nb = 0
            for imgs, targets in dl:
                imgs = imgs.to(device, non_blocking=True)
                targets = targets.to(device, non_blocking=True)
                with torch.amp.autocast("cuda"):
                    loss_dict = model({"images": imgs, "targets": targets})
                    loss = sum(loss_dict.values())
                opt.zero_grad()
                scaler.scale(loss).backward()
                scaler.step(opt)
                scaler.update()
                for k, v in loss_dict.items():
                    tot[k] += v.item()
                nb += 1
            sched.step()
            acc = train_acc() if (epoch % 5 == 0 or epoch <= 3 or epoch == args.epochs) else None
            msg = (f"epoch {epoch:3d}  " +
                   "  ".join(f"{k}={v/nb:.4f}" for k, v in sorted(tot.items())) +
                   (f"  train_acc={acc*100:.1f}%" if acc is not None else ""))
            print(msg, flush=True)
            logf.write(msg + "\n")
            logf.flush()

    ckpt_path = os.path.join(out_dir, "model_final.pth")
    torch.save({"model": model.state_dict(), "num_classes": num_classes,
                "args": vars(args)}, ckpt_path)
    print(f"[保存] {ckpt_path}", flush=True)


if __name__ == "__main__":
    main()
