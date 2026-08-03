# -*- coding: utf-8 -*-
"""行人重识别：人体外观 embedding + 余弦匹配。

支持多种模型，通过 MODEL_NAME 切换：
  - osnet_x0_5 (128-dim, 0.6M)   当前默认
  - osnet_x1_0 (512-dim, 2.2M)   迁移成本最低的升级
  - osnet_ain_x1_0 (512-dim)     跨域/光照鲁棒性更强
  - sbs_r50_ibn (2048-dim ONNX)  FastReID SBS R50-IBN（需先导出 ONNX）

模型格式：
  .pth → torchreid 加载（osnet 系列）
  .onnx → onnxruntime 加载（FastReID 等）
"""

import os
import threading

import cv2
import numpy as np

import person_db

# ----- 配置 -----
MODEL_NAME = "sbs_r50_ibn"           # FastReID SBS R50-IBN (ONNX, 2048-dim, Market mAP 89.3)
MATCH_THRESHOLD = 0.55              # 余弦相似度匹配阈值
# -----------------


class ReIDRecognizer:
    """行人 Re-ID 特征提取器，懒加载，缺少模型时安全降级。"""

    def __init__(self, model_name=None, weights_path=None):
        self.model_name = model_name or MODEL_NAME
        self.weights_path = weights_path or _resolve_weights(self.model_name)
        self._model = None
        self._load_failed = False
        self._transform = None
        self._lock = threading.Lock()
        self._gallery = []
        self._input_size = None          # (H, W)，由 _ensure_model 设定
        self._input_mean = [0.485, 0.456, 0.406]
        self._input_std = [0.229, 0.224, 0.225]
        self._is_onnx = self.weights_path and self.weights_path.endswith(".onnx")

    @property
    def ready(self):
        return self._model is not None

    # ── 模型加载 ──────────────────────────────────────────────

    def _ensure_model(self):
        if self._model is not None:
            return True
        if self._load_failed:
            return False
        with self._lock:
            if self._model is not None:
                return True
            try:
                if self._is_onnx:
                    self._load_onnx()
                else:
                    self._load_torchreid()
                return True
            except Exception as e:
                self._load_failed = True
                print(f"[ReID] 模型加载失败（暂不启用）: {e}")
                return False

    def _load_torchreid(self):
        import torch
        import torchreid
        from torchvision import transforms

        has_local = os.path.isfile(self.weights_path)
        model = torchreid.models.build_model(
            name=self.model_name, num_classes=1000, pretrained=not has_local,
        )
        if has_local:
            state = torch.load(self.weights_path, map_location="cpu")
            model.load_state_dict(state, strict=False)
        model.eval()
        if torch.cuda.is_available():
            model = model.cuda()
        self._model = model
        self._input_size = (256, 128)
        self._transform = transforms.Compose([
            transforms.ToPILImage(),
            transforms.Resize(self._input_size),
            transforms.ToTensor(),
            transforms.Normalize(mean=self._input_mean, std=self._input_std),
        ])
        print(f"[ReID] torchreid {self.model_name} 加载成功")

    def _load_onnx(self):
        import onnxruntime as ort

        if not os.path.isfile(self.weights_path):
            raise FileNotFoundError(f"ONNX 模型不存在: {self.weights_path}")
        providers = [
            ("CUDAExecutionProvider", {"device_id": 0}),
            "CPUExecutionProvider",
        ]
        self._model = ort.InferenceSession(self.weights_path, providers=providers)
        # FastReID SBS 默认 384×128，其他模型可能不同
        self._input_size = (384, 128)
        print(f"[ReID] ONNX {self.model_name} 加载成功 "
              f"device={self._model.get_providers()[0]} "
              f"input={self._input_size[0]}x{self._input_size[1]}")

    # ── 特征提取 ──────────────────────────────────────────────

    def embed(self, frame_bgr):
        """提取人体 crop 的归一化 embedding。

        Args:
            frame_bgr: BGR 格式的 numpy 数组（人体裁剪区域）

        Returns:
            np.float32 归一化向量，失败返回 None
        """
        if frame_bgr is None or frame_bgr.size == 0 or not self._ensure_model():
            return None
        try:
            if self._is_onnx:
                return self._embed_onnx(frame_bgr)
            else:
                return self._embed_torchreid(frame_bgr)
        except Exception as e:
            print(f"[ReID] embedding 异常: {e}")
            return None

    def _embed_torchreid(self, frame_bgr):
        import torch
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        tensor = self._transform(rgb).unsqueeze(0)
        if torch.cuda.is_available():
            tensor = tensor.cuda(non_blocking=True)
        with torch.no_grad():
            feat = self._model(tensor)
        if isinstance(feat, tuple):
            feat = feat[0]
        feat = feat.detach().float().cpu().numpy().reshape(-1)
        norm = np.linalg.norm(feat)
        return (feat / norm).astype(np.float32) if norm > 0 else None

    def _embed_onnx(self, frame_bgr):
        h, w = self._input_size
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        resized = cv2.resize(rgb, (w, h))
        img = resized.astype(np.float32) / 255.0
        for c in range(3):
            img[:, :, c] = (img[:, :, c] - self._input_mean[c]) / self._input_std[c]
        tensor = np.transpose(img, (2, 0, 1))[np.newaxis, ...].astype(np.float32)
        outputs = self._model.run(None, {"input": tensor})
        feat = outputs[0].reshape(-1)
        norm = np.linalg.norm(feat)
        return (feat / norm).astype(np.float32) if norm > 0 else None

    # ── 图库匹配 ──────────────────────────────────────────────

    def _refresh_gallery(self):
        rows = person_db.get_all_face_samples("reid")
        gallery = []
        for row in rows:
            emb = np.frombuffer(row["embedding"], dtype=np.float32)
            if emb.size:
                gallery.append({
                    "person_id": row["person_id"],
                    "name": row["name"],
                    "embedding": emb,
                })
        self._gallery = gallery

    def match(self, embedding):
        """余弦匹配图库，返回 (person_id, name, sim) 或 None。"""
        if embedding is None:
            return None
        self._refresh_gallery()
        if not self._gallery:
            return None
        best = max(self._gallery, key=lambda x: float(
            np.dot(embedding, x["embedding"])
        ))
        sim = float(np.dot(embedding, best["embedding"]))
        if sim >= MATCH_THRESHOLD:
            return best["person_id"], best["name"], round(sim, 3)
        return None

    def best_sim(self, embedding):
        """不看阈值，返回图库最近邻 (person_id, name, sim) 或 None（画面叠加显示用）"""
        if embedding is None:
            return None
        self._refresh_gallery()
        if not self._gallery:
            return None
        best = max(self._gallery, key=lambda x: float(
            np.dot(embedding, x["embedding"])
        ))
        sim = float(np.dot(embedding, best["embedding"]))
        return best["person_id"], best["name"], round(sim, 3)


# ── 辅助 ──────────────────────────────────────────────────────

def _resolve_weights(model_name):
    """根据模型名解析权重文件路径。

    优先级：models/{model_name}.onnx > models/{model_name}.pth
    """
    base = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "models"
    )
    for ext in (".onnx", ".pth"):
        path = os.path.join(base, f"{model_name}{ext}")
        if os.path.isfile(path):
            return path
    # 默认回退到 .pth（可由 torchreid 自动下载）
    return os.path.join(base, f"{model_name}.pth")
