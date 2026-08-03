# -*- coding: utf-8 -*-
"""SkeletonGait++ 步态识别推理器（剪影+骨架双分支，AAAI'24，GREW 85.8/87.0）

骨架分支预处理复用 skeleton_gait.py 的官方管线（pretreatment_heatmap）；
剪影分支：YOLO-seg 二值 mask → OpenGait 标准对齐（datasets/pretreatment.py）。

输入: (T,17,3) COCO 关键点序列 + (T,) 二值剪影序列
输出: 4096 维归一化 embedding
"""

import os

import cv2
import numpy as np

from skeleton_gait import SkeletonGaitRecognizer, _FINAL_IMG


class SkeletonGaitPPRecognizer(SkeletonGaitRecognizer):
    """SkeletonGait++：剪影(sil) + 骨架热力图(bone+joint) 3 通道输入。"""

    def __init__(self, weights_path=None):
        super().__init__(weights_path or os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "models", "SkeletonGaitPP-180000.pt"))

    def _ensure_model(self):
        if self._model is not None:
            return True
        try:
            import torch
            from skeletongaitpp import SkeletonGaitPP

            model_cfg = {
                "Backbone": {"in_channels": 3, "blocks": [1, 4, 4, 1], "C": 2},
                "SeparateBNNecks": {"class_num": 20000},
            }
            model = SkeletonGaitPP(model_cfg)
            model.eval()
            ckpt = torch.load(self.weights_path, map_location="cpu",
                              weights_only=True)
            state = ckpt["model"] if "model" in ckpt else ckpt
            missing, unexpected = model.load_state_dict(state, strict=False)
            hard = [k for k in missing
                    if "BNNecks" not in k and "classifier" not in k]
            if hard:
                print(f"[Gait++] 非分类头缺失权重: {hard[:5]}")
            if torch.cuda.is_available():
                model = model.cuda()
                self._device = "cuda"
            else:
                self._device = "cpu"
            self._model = model
            print(f"[Gait++] SkeletonGaitPP GREW 加载成功 (device={self._device})")
            return True
        except Exception as e:
            print(f"[Gait++] 模型加载失败: {e}")
            return False

    @staticmethod
    def align_silhouette(mask, img_size=64):
        """OpenGait 标准剪影对齐（datasets/pretreatment.py 非 GREW 分支）。

        二值 mask → 顶/底非零行裁剪 → 按高度等比 resize →
        x 轴中位数居中 → 裁/补到 img_size 宽。返回 float [0,1]。
        """
        img = (np.asarray(mask) > 0).astype(np.uint8) * 255
        if img.sum() == 0:
            return np.zeros((img_size, img_size), dtype=np.float32)
        y_sum = img.sum(axis=1)
        y_top = (y_sum != 0).argmax(axis=0)
        y_btm = (y_sum != 0).cumsum(axis=0).argmax(axis=0)
        img = img[y_top: y_btm + 1, :]
        ratio = img.shape[1] / img.shape[0]
        img = cv2.resize(img, (max(1, int(img_size * ratio)), img_size),
                         interpolation=cv2.INTER_CUBIC)
        x_csum = img.sum(axis=0).cumsum()
        x_center = img.shape[1] // 2
        for idx, csum in enumerate(x_csum):
            if csum > img.sum() / 2:
                x_center = idx
                break
        half = img_size // 2
        left, right = x_center - half, x_center + half
        if left <= 0 or right >= img.shape[1]:
            left += half
            right += half
            pad = np.zeros((img.shape[0], half), dtype=img.dtype)
            img = np.concatenate([pad, img, pad], axis=1)
        return (img[:, left:right] / 255.0).astype(np.float32)

    def embed(self, keypoints_sequence, silhouettes=None):
        """提取 4096-d gait embedding。

        Args:
            keypoints_sequence: (T, 17, 3)，x/y 已归一化到 [0,1]
            silhouettes: 与关键点同帧的二值 mask 序列（H 可各异）；
                         None 时剪影通道置零（分布外，仅调试）
        """
        if not self._ensure_model():
            return None
        try:
            import torch

            T = len(keypoints_sequence)
            if T < 10:
                return None
            maps = self._keypoints_to_heatmaps(keypoints_sequence)  # (2,T,64,64)
            if silhouettes is not None and len(silhouettes) == T:
                sil = np.stack([self.align_silhouette(m)
                                for m in silhouettes], axis=0)
            else:
                sil = np.zeros((T, _FINAL_IMG, _FINAL_IMG), dtype=np.float32)
            data = np.concatenate([maps, sil[np.newaxis]], axis=0)  # (3,T,64,64)
            data = data[..., 10:-10]                                # (3,T,64,44)
            tensor = torch.from_numpy(data).float().unsqueeze(0)
            tensor = tensor.permute(0, 2, 1, 3, 4).contiguous()     # [1,T,3,64,44]
            if self._device == "cuda":
                tensor = tensor.cuda(non_blocking=True)

            with torch.no_grad():
                result = self._model([[tensor], None, None, None, None])
                feat = result["inference_feat"]["embeddings"]
            feat = feat.detach().float().cpu().numpy().reshape(-1)
            norm = np.linalg.norm(feat)
            return (feat / norm).astype(np.float32) if norm > 0 else None
        except Exception as e:
            print(f"[Gait++] embedding 异常: {e}")
            return None
