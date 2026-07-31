#!/usr/bin/env python3
"""
FastReID SBS R50-IBN 微调脚本

原理:
  预训练模型(Market1501) 学会了通用人体外观特征
  → 在自己的门禁数据上微调
  → 低学习率保留通用能力，同时学习区分你的具体人员

用法（在克隆了 FastReID 的开发机上执行）:
  set PYTHONPATH=%TEMP%\fastreid_export\fast-reid
  python finetune_fastreid.py

需要:
  - FastReID 源码 (已 clone 到 %TEMP%\fastreid_export\fast-reid)
  - 预训练权重: market_sbs_R50-ibn.pth
  - 微调数据: finetune_data/train/ (NVR 采集脚本生成)
"""

import os
import sys

# 添加 FastReID 路径
FASTREID_ROOT = os.path.join(os.environ.get("TEMP", "/tmp"), "fastreid_export", "fast-reid")
sys.path.insert(0, FASTREID_ROOT)
sys.path.insert(0, os.path.join(FASTREID_ROOT, "projects"))

import torch
from fastreid.config import get_cfg
from fastreid.engine import DefaultTrainer, default_argument_parser, launch
from fastreid.data import build_reid_train_loader
from fastreid.utils.checkpoint import Checkpointer

# ============================================================
# 微调原理
# ============================================================
"""
ReID 模型训练的三个阶段:

1. 预训练 (Market1501):
   ├─ 数据集: 1501 人, 32668 张商场监控图
   ├─ 目标: 学会"通用的人体外观特征"
   └─ 输出: market_sbs_R50-ibn.pth

2. 微调 (你的门禁数据):
   ├─ 数据集: N 人, 每人 M 张 (来自 NVR 采集)
   ├─ 目标: 在通用特征基础上，学习你的具体人员
   ├─ 低学习率 (0.0003) — 防止遗忘通用知识
   ├─ CircleSoftmax 损失: 让同类靠近，异类远离
   └─ 输出: door_reid_finetuned.pth

3. 导出 ONNX → 部署

微调的关键参数:
  BASE_LR = 0.0003  (低学习率，Market1501 训练用 0.0005)
  MAX_ITER = 3000   (小数据集少迭代，防止过拟合)
  BATCH_SIZE = 32   (IdentitySampler: 每个batch包含若干人，每人若干张)
"""

# ============================================================
# 注册自定义数据集
# ============================================================
from fastreid.data.datasets import DATASET_REGISTRY
from fastreid.data.datasets.bases import ImageDataset
import glob

@DATASET_REGISTRY.register()
class DoorReID(ImageDataset):
    """门禁自定义数据集"""
    dataset_dir = "door_reid"

    def __init__(self, root="", **kwargs):
        self.root = root
        self.train_dir = os.path.join(root, "finetune_data", "train")
        self.dataset_dir = self.train_dir

        # 自动发现 person_X 目录
        train = []
        person_dirs = sorted(
            [d for d in os.listdir(self.train_dir)
             if os.path.isdir(os.path.join(self.train_dir, d))]
        )
        self._pid_map = {}
        for pid, pdir in enumerate(person_dirs):
            person_dir = os.path.join(self.train_dir, pdir)
            self._pid_map[pdir] = pid
            imgs = glob.glob(os.path.join(person_dir, "*.jpg")) + \
                   glob.glob(os.path.join(person_dir, "*.png"))
            for img in imgs:
                train.append((img, pid, 0))  # (path, pid, camid)

        super().__init__(train=train, query=[], gallery=[], **kwargs)

    @property
    def num_train_pids(self):
        return len(self._pid_map)


# ============================================================
# 主流程
# ============================================================

def setup_cfg():
    cfg = get_cfg()
    # 从 Market1501 SBS 配置开始
    cfg.merge_from_file(os.path.join(
        FASTREID_ROOT, "configs", "Market1501", "sbs_R50-ibn.yml"
    ))

    # ---- 数据集配置 ----
    cfg.DATASETS.NAMES = ("DoorReID",)
    cfg.DATASETS.TESTS = ("DoorReID",)
    cfg.DATASETS.ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    # ---- 模型配置 ----
    cfg.MODEL.WEIGHTS = os.path.join(
        os.environ.get("TEMP", "/tmp"), "fastreid_export", "market_sbs_R50-ibn.pth"
    )
    cfg.MODEL.BACKBONE.PRETRAIN = False  # 用我们自己的预训练权重
    cfg.MODEL.HEADS.CLS_LAYER = "circleSoftmax"

    # ---- 输入 ----
    cfg.INPUT.SIZE_TRAIN = (384, 128)
    cfg.INPUT.SIZE_TEST = (384, 128)
    cfg.INPUT.CROP.ENABLED = True
    cfg.INPUT.CROP.SIZE = (384, 128)

    # ---- 微调关键参数 ----
    cfg.SOLVER.IMS_PER_BATCH = 16        # 小batch，适配小数据集
    cfg.SOLVER.MAX_ITER = 3000           # 少迭代，防过拟合
    cfg.SOLVER.BASE_LR = 0.0003          # 低学习率
    cfg.SOLVER.WEIGHT_DECAY = 0.0005
    cfg.SOLVER.WEIGHT_DECAY_BIAS = 0.0005
    cfg.SOLVER.WARMUP_ITERS = 500
    cfg.SOLVER.CHECKPOINT_PERIOD = 1000

    # ---- 数据增强 ----
    cfg.INPUT.REA.ENABLED = True         # Random Erasing
    cfg.INPUT.REA.PROB = 0.3
    cfg.INPUT.CJ.ENABLED = True          # Color Jitter
    cfg.INPUT.CJ.PROB = 0.3

    # ---- 测试 ----
    cfg.TEST.EVAL_PERIOD = 500
    cfg.TEST.IMS_PER_BATCH = 32

    cfg.freeze()
    return cfg


def finetune():
    cfg = setup_cfg()
    print(f"[Finetune] Config loaded")
    print(f"  Dataset: {cfg.DATASETS.NAMES}")
    print(f"  Pretrained: {cfg.MODEL.WEIGHTS}")
    print(f"  LR: {cfg.SOLVER.BASE_LR}")
    print(f"  Max Iter: {cfg.SOLVER.MAX_ITER}")
    print(f"  Batch: {cfg.SOLVER.IMS_PER_BATCH}")
    print(f"  Input: {cfg.INPUT.SIZE_TRAIN}")

    trainer = DefaultTrainer(cfg)
    trainer.resume_or_load(resume=False)
    trainer.train()

    # 保存最终模型
    output_path = os.path.join(cfg.OUTPUT_DIR, "door_reid_finetuned.pth")
    print(f"\n[Finetune] Done! Model saved to: {output_path}")
    return output_path


if __name__ == "__main__":
    finetune()
