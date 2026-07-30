# -*- coding: utf-8 -*-
"""OSNet 行人重识别：人体外观 embedding + 余弦匹配。"""
import os
import threading

import cv2
import numpy as np

import person_db

MATCH_THRESHOLD = 0.55


class ReIDRecognizer:
    """OSNet x0.5 行人 Re-ID，懒加载，缺少模型时安全降级。"""

    def __init__(self, model_name="osnet_x0_5", weights_path=None):
        self.model_name = model_name
        self.weights_path = weights_path or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "models", "osnet_x0_5.pth")
        self._model = None
        self._load_failed = False
        self._transform = None
        self._lock = threading.Lock()
        self._gallery = []
        self._gallery_ts = 0

    @property
    def ready(self):
        return self._model is not None

    def _ensure_model(self):
        if self._model is not None:
            return True
        if self._load_failed:
            return False
        with self._lock:
            if self._model is not None:
                return True
            try:
                import torch
                import torchreid
                from torchvision import transforms
                has_local_weights = os.path.isfile(self.weights_path)
                model = torchreid.models.build_model(
                    name=self.model_name, num_classes=1000, pretrained=not has_local_weights)
                if has_local_weights:
                    state = torch.load(self.weights_path, map_location="cpu")
                    model.load_state_dict(state, strict=False)
                model.eval()
                if torch.cuda.is_available():
                    model = model.cuda()
                self._model = model
                self._transform = transforms.Compose([
                    transforms.ToPILImage(),
                    transforms.Resize((256, 128)),
                    transforms.ToTensor(),
                    transforms.Normalize(
                        mean=[0.485, 0.456, 0.406],
                        std=[0.229, 0.224, 0.225]),
                ])
                print(f"[ReID] OSNet {self.model_name} 加载成功")
                return True
            except Exception as e:
                self._load_failed = True
                print(f"[ReID] OSNet 加载失败（暂不启用）: {e}")
                return False

    def embed(self, frame_bgr):
        """提取单个人体 crop 的归一化 embedding。"""
        if frame_bgr is None or frame_bgr.size == 0 or not self._ensure_model():
            return None
        try:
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
        except Exception as e:
            print(f"[ReID] embedding 异常: {e}")
            return None

    def _refresh_gallery(self):
        rows = person_db.get_all_face_samples("reid")
        gallery = []
        for row in rows:
            emb = np.frombuffer(row["embedding"], dtype=np.float32)
            if emb.size:
                gallery.append({"person_id": row["person_id"], "name": row["name"], "embedding": emb})
        self._gallery = gallery

    def match(self, embedding):
        if embedding is None:
            return None
        self._refresh_gallery()
        if not self._gallery:
            return None
        best = max(self._gallery, key=lambda x: float(np.dot(embedding, x["embedding"])))
        sim = float(np.dot(embedding, best["embedding"]))
        if sim >= MATCH_THRESHOLD:
            return best["person_id"], best["name"], round(sim, 3)
        return None
