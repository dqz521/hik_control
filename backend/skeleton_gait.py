# -*- coding: utf-8 -*-
"""SkeletonGait 步态识别推理器

基于 OpenGait DeepGaitV2 架构 + GREW 预训练权重。
输入: YOLO11n-pose 的 COCO 17 关键点序列
输出: 256 维 gait embedding（可做余弦匹配）

注意: 需要 models/opengait/ 目录下的模型代码文件。
"""

import os
import sys

import cv2
import numpy as np

# 将本地 opengait 模型代码加入路径
_OPENTGAIT_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "models", "opengait"
)
if _OPENTGAIT_DIR not in sys.path:
    sys.path.insert(0, _OPENTGAIT_DIR)

# ── 官方 skeleton map 参数（configs/skeletongait/pretreatment_heatmap.yaml）──
_IMG_H = 128            # 渲染画布
_SIGMA = 8.0            # 高斯核
_FINAL_IMG = 64         # 对齐裁剪后尺寸（推理再左右各裁 10 → 64×44）
_COCO_SKELETONS = ((0, 1), (0, 2), (1, 3), (2, 4), (0, 5), (5, 7),
                   (7, 9), (0, 6), (6, 8), (8, 10), (5, 11), (11, 13),
                   (13, 15), (6, 12), (12, 14), (14, 16), (11, 12))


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

            # 关键点 → 官方 skeleton maps: (2, T, 64, 64) → 左右各裁10 → (2, T, 64, 44)
            heatmaps = self._keypoints_to_heatmaps(keypoints_sequence)
            heatmaps = heatmaps[..., 10:-10]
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

    def _keypoints_to_heatmaps(self, kpts_seq):
        """COCO17 关键点序列 → 官方 SkeletonGait skeleton maps（v4.21 重写）。

        严格复刻 OpenGait datasets/pretreatment_heatmap.py 管线：
          1) PadKeypoints：低置信关节置 0 → KNN 时序补齐
          2) CenterAndScaleNormalizer：髋部居中 + 身高缩放到 128/1.5，置 128 画布中心
          3) GeneratePoseTarget：sigma=8.0，ch0=17 条肢体连线高斯图，ch1=17 个关节点高斯图
          4) HeatmapAlignment：逐帧非零纵向范围中心裁剪 → resize 64×64
        返回 (2, T, 64, 64) float [0,1]；推理时再左右各裁 10px → 64×44。
        """
        seq = self._pad_keypoints(np.asarray(kpts_seq, dtype=np.float32))
        seq = self._center_scale_norm(seq)
        T = len(seq)
        bone = np.zeros((T, _FINAL_IMG, _FINAL_IMG), dtype=np.float32)
        joint = np.zeros((T, _FINAL_IMG, _FINAL_IMG), dtype=np.float32)
        for t in range(T):
            kps = seq[t, :, :2]
            scr = seq[t, :, 2]
            bone[t] = self._align_crop(
                self._gen_heatmap(kps, scr, with_limb=True))
            joint[t] = self._align_crop(
                self._gen_heatmap(kps, scr, with_limb=False))
        return np.stack([bone, joint], axis=0)

    # ── 官方管线各步骤（datasets/pretreatment_heatmap.py 移植）──

    def _pad_keypoints(self, seq):
        """低置信关节置 0 后 KNN 时序补齐（官方 PadKeypoints, knn n=4）。

        keep_empty_features=True 防止全缺失关节列被丢弃；仍缺失的
        用该帧髋部位置兜底（中性点）。
        """
        T, V, C = seq.shape
        seq = seq.copy()
        seq[seq[..., 2] < 0.3, :2] = 0.0
        flat = seq[..., :2].reshape(T, V * 2)
        try:
            from sklearn.impute import KNNImputer
            flat = KNNImputer(missing_values=0.0, n_neighbors=4,
                              weights="distance",
                              keep_empty_features=True).fit_transform(flat)
        except Exception:
            pass
        flat = np.nan_to_num(flat, nan=0.0)
        seq[..., :2] = flat.reshape(T, V, 2)
        # 仍全缺失的关节：用该帧髋部位置兜底
        hip = (seq[:, 11, :2] + seq[:, 12, :2]) / 2.0
        still = (seq[..., :2] == 0.0).all(axis=0)     # (V, 2) 全 0 的关节
        for j in range(V):
            if still[j].all():
                seq[:, j, :2] = hip
        return seq

    def _center_scale_norm(self, seq):
        """髋部(kp11/12 均值)居中 + 按身高缩放到 128//1.5 + 画布居中。"""
        out = seq.copy()
        hip = (out[:, 11, :2] + out[:, 12, :2]) / 2.0
        out[..., :2] -= hip[:, np.newaxis, :]
        y_span = np.maximum(out[..., 1].max(-1) - out[..., 1].min(-1), 1e-3)
        out[..., :2] *= ((_IMG_H // 1.5) / y_span)[:, np.newaxis, np.newaxis]
        out[..., :2] += _IMG_H // 2
        return out

    def _gen_heatmap(self, kps, scores, with_limb):
        """单帧多通道高斯图，取通道间 max 合并（官方 GeneratePoseTarget+HeatmapToImage）。"""
        layers = len(_COCO_SKELETONS) if with_limb else len(kps)
        ret = np.zeros((layers, _IMG_H, _IMG_H), dtype=np.float32)
        if with_limb:
            for i, (a, b) in enumerate(_COCO_SKELETONS):
                self._gauss_limb(ret[i], kps[a], kps[b],
                                 min(scores[a], scores[b]))
        else:
            for i in range(len(kps)):
                self._gauss_point(ret[i], kps[i][0], kps[i][1], scores[i])
        return ret.max(axis=0)

    def _gauss_point(self, arr, mu_x, mu_y, max_value):
        if max_value < 1e-3:
            return
        s = _SIGMA
        st_x, ed_x = max(int(mu_x - 3 * s), 0), min(int(mu_x + 3 * s) + 1, _IMG_H)
        st_y, ed_y = max(int(mu_y - 3 * s), 0), min(int(mu_y + 3 * s) + 1, _IMG_H)
        x = np.arange(st_x, ed_x, dtype=np.float32)
        y = np.arange(st_y, ed_y, dtype=np.float32)[:, None]
        if not len(x) or not len(y):
            return
        patch = np.exp(-((x - mu_x) ** 2 + (y - mu_y) ** 2) / 2 / s ** 2) * max_value
        arr[st_y:ed_y, st_x:ed_x] = np.maximum(arr[st_y:ed_y, st_x:ed_x], patch)

    def _gauss_limb(self, arr, start, end, value):
        if value < 1e-3:
            return
        s = _SIGMA
        min_x = max(int(min(start[0], end[0]) - 3 * s), 0)
        max_x = min(int(max(start[0], end[0]) + 3 * s) + 1, _IMG_H)
        min_y = max(int(min(start[1], end[1]) - 3 * s), 0)
        max_y = min(int(max(start[1], end[1]) + 3 * s) + 1, _IMG_H)
        x = np.arange(min_x, max_x, dtype=np.float32)
        y = np.arange(min_y, max_y, dtype=np.float32)[:, None]
        if not len(x) or not len(y):
            return
        d2_start = (x - start[0]) ** 2 + (y - start[1]) ** 2
        d2_end = (x - end[0]) ** 2 + (y - end[1]) ** 2
        d2_ab = (start[0] - end[0]) ** 2 + (start[1] - end[1]) ** 2
        if d2_ab < 1:
            self._gauss_point(arr, start[0], start[1], value)
            return
        coeff = (d2_start - d2_end + d2_ab) / 2.0 / d2_ab
        a_dom = coeff <= 0
        b_dom = coeff >= 1
        seg_dom = 1 - a_dom - b_dom
        position = np.stack(np.broadcast_arrays(x, y), axis=-1)
        projection = start + coeff[..., None] * (end - start)
        d2_line = ((position - projection) ** 2).sum(-1)
        d2_seg = a_dom * d2_start + b_dom * d2_end + seg_dom * d2_line
        patch = np.exp(-d2_seg / 2.0 / s ** 2) * value
        arr[min_y:max_y, min_x:max_x] = np.maximum(
            arr[min_y:max_y, min_x:max_x], patch)

    def _align_crop(self, img):
        """官方 HeatmapAlignment：非零纵向范围 → 水平中心方块 → resize 64。"""
        y_sum = img.sum(axis=1)
        nz = y_sum != 0
        if not nz.any():
            return np.zeros((_FINAL_IMG, _FINAL_IMG), dtype=np.float32)
        y_top = int(nz.argmax())
        y_btm = int(nz.cumsum().argmax())
        hgt = y_btm - y_top + 1
        cx = _IMG_H // 2
        crop = img[y_top:y_btm + 1, cx - hgt // 2: cx + hgt // 2 + 1]
        if crop.size == 0:
            return np.zeros((_FINAL_IMG, _FINAL_IMG), dtype=np.float32)
        return cv2.resize(crop, (_FINAL_IMG, _FINAL_IMG),
                          interpolation=cv2.INTER_AREA)
