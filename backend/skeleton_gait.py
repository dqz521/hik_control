# -*- coding: utf-8 -*-
"""SkeletonGait 步态识别推理器

基于 OpenGait DeepGaitV2 架构 + GREW 预训练权重。
输入: YOLO11n-pose 的 COCO 17 关键点序列
输出: 256 维 gait embedding（可做余弦匹配）

注意: 需要 models/opengait/ 目录下的模型代码文件。
"""

import os
import sys

import numpy as np

# 将本地 opengait 模型代码加入路径
_OPENTGAIT_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "models", "opengait"
)
if _OPENTGAIT_DIR not in sys.path:
    sys.path.insert(0, _OPENTGAIT_DIR)


class SkeletonGaitRecognizer:
    """SkeletonGait 步态识别器，懒加载。"""

    def __init__(self, weights_path=None):
        self.weights_path = weights_path or os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "models", "skeletongait_grew.pt",
        )
        self._model = None
        self._device = None

    @property
    def ready(self):
        return self._model is not None

    def _ensure_model(self):
        if self._model is not None:
            return True
        try:
            import torch

            # 动态导入 OpenGait 模块
            from deepgaitv2 import DeepGaitV2
            from base_model import BaseModel

            # 构造最小配置
            model_cfg = {
                "Backbone": {
                    "in_channels": 2,
                    "mode": "p3d",
                    "layers": [1, 4, 4, 1],
                    "channels": [64, 128, 256, 512],
                },
                "SeparateBNNecks": {"class_num": 20000},
                "use_emb2": False,
            }

            # 实例化模型
            model = DeepGaitV2(model_cfg)
            model.eval()

            # 加载权重
            ckpt = torch.load(self.weights_path, map_location="cpu",
                              weights_only=True)
            model.load_state_dict(ckpt["model"], strict=False)

            # 设备
            if torch.cuda.is_available():
                model = model.cuda()
                self._device = "cuda"
            else:
                self._device = "cpu"

            self._model = model
            print(f"[Gait] SkeletonGait GREW 加载成功 (device={self._device})")
            return True
        except Exception as e:
            print(f"[Gait] 模型加载失败: {e}")
            return False

    def embed(self, keypoints_sequence):
        """从关键点序列提取 gait embedding。

        Args:
            keypoints_sequence: numpy 数组, shape (T, 17, 3)
                T = 帧数 (建议 30-60)
                17 = COCO 关键点数
                3 = (x, y, conf)

        Returns:
            np.float32 归一化向量 (256,), 失败返回 None
        """
        if not self._ensure_model():
            return None
        try:
            import torch

            T = len(keypoints_sequence)
            if T < 10:
                return None  # 帧数太少

            # 关键点 → 2 通道热力图: shape (T, 2, 64, 44)
            heatmaps = self._keypoints_to_heatmaps(keypoints_sequence)
            # 转为模型输入: [1, 2, T, 64, 44]
            tensor = torch.from_numpy(heatmaps).float().unsqueeze(0)
            # 调整维度: [1, 2, T, 64, 44] → [1, T, 2, 64, 44]
            tensor = tensor.permute(0, 2, 1, 3, 4).contiguous()

            if self._device == "cuda":
                tensor = tensor.cuda(non_blocking=True)

            with torch.no_grad():
                result = self._model([[tensor], None, None, None,
                                      None])
                feat = result["inference_feat"]["embeddings"]

            feat = feat.detach().float().cpu().numpy().reshape(-1)
            norm = np.linalg.norm(feat)
            return (feat / norm).astype(np.float32) if norm > 0 else None
        except Exception as e:
            print(f"[Gait] embedding 异常: {e}")
            return None

    def _keypoints_to_heatmaps(self, kpts_seq, size=(64, 44)):
        """将 COCO 17 关键点序列转为 2 通道热力图序列。

        OpenGait 的 skeleton 输入格式：每帧 2 通道 (x, y) 的
        heatmap，尺寸默认 64×44。
        """
        T = len(kpts_seq)
        H, W = size
        heatmaps = np.zeros((2, T, H, W), dtype=np.float32)

        for t in range(T):
            kpts = kpts_seq[t]  # (17, 3)
            for kp in kpts:
                x, y, conf = kp
                if conf < 0.3:
                    continue
                # 归一化坐标 → 热力图位置
                px = int(x * W)
                py = int(y * H)
                px = max(0, min(W - 1, px))
                py = max(0, min(H - 1, py))
                # 高斯核
                sigma = 1.5
                for dx in range(-2, 3):
                    for dy in range(-2, 3):
                        nx, ny = px + dx, py + dy
                        if 0 <= nx < W and 0 <= ny < H:
                            g = np.exp(-(dx**2 + dy**2) / (2 * sigma**2))
                            heatmaps[0, t, ny, nx] = max(
                                heatmaps[0, t, ny, nx], g)  # x 通道
                            heatmaps[1, t, ny, nx] = max(
                                heatmaps[1, t, ny, nx], g)  # y 通道

        return heatmaps  # (2, T, H, W)
