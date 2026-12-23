# -*- coding: utf-8 -*-
"""
InsightFace 人脸识别模块
SCRFD 人脸检测 + ArcFace 特征提取 + 余弦相似度匹配
"""
import threading
import time

import cv2
import numpy as np

import person_db

MATCH_THRESHOLD = 0.42


def _pick_providers():
    """选择 onnxruntime providers：GPU 优先，不可用时回退 CPU"""
    try:
        import onnxruntime
        available = onnxruntime.get_available_providers()
        if "CUDAExecutionProvider" in available:
            return ["CUDAExecutionProvider", "CPUExecutionProvider"]
    except Exception:
        pass
    return ["CPUExecutionProvider"]


def _active_providers(face_app):
    """读取 InsightFace 各 ONNX 会话的实际 provider，而非请求值。"""
    models = list(getattr(face_app, "models", {}).values())
    det_model = getattr(face_app, "det_model", None)
    if det_model is not None and all(det_model is not model for model in models):
        models.append(det_model)
    providers = set()
    for model in models:
        session = getattr(model, "session", None)
        if session is None or not hasattr(session, "get_providers"):
            continue
        try:
            providers.update(session.get_providers())
        except Exception:
            continue
    return sorted(providers)


class FaceRecognizer:
    def __init__(self):
        self._app = None
        self._lock = threading.Lock()
        self._gallery = []
        self._gallery_ts = 0
        self._gallery_ttl = 30
        self._ready = False
        self._requested_providers = []
        self._active_providers = []

    def _ensure_model(self):
        if self._app is not None:
            return True
        with self._lock:
            if self._app is not None:
                return True
            try:
                from insightface.app import FaceAnalysis
                providers = _pick_providers()
                app = FaceAnalysis(
                    name="buffalo_l",
                    providers=providers,
                )
                app.prepare(ctx_id=0, det_size=(320, 320), det_thresh=0.3)
                self._app = app
                self._requested_providers = providers
                self._active_providers = _active_providers(app)
                self._ready = True
                actual = ",".join(self._active_providers) or "未知"
                print(f"[FaceRec] InsightFace buffalo_l 模型加载成功 (实际 providers: {actual})")
                return True
            except Exception as e:
                print(f"[FaceRec] 模型加载失败: {e}")
                return False

    @property
    def ready(self):
        return self._ready

    @property
    def runtime_info(self):
        active = list(self._active_providers)
        return {
            "ready": self._ready,
            "requested_providers": list(self._requested_providers),
            "active_providers": active,
            "device": "cuda" if "CUDAExecutionProvider" in active else "cpu" if active else "unknown",
        }

    def invalidate_gallery(self):
        """样本入库后调用，使下次 match 立即重建图库（不等 30s TTL）"""
        self._gallery_ts = 0

    def detect_and_embed(self, frame_bgr):
        """检测人脸并提取特征，返回 [(bbox, embedding, det_score), ...]"""
        if not self._ensure_model():
            return []
        faces = self._app.get(frame_bgr)
        results = []
        for f in faces:
            bbox = f.bbox.astype(int)
            embedding = f.normed_embedding
            det_score = float(f.det_score)
            results.append((bbox, embedding, det_score))
        return results

    def _refresh_gallery(self):
        now = time.time()
        if now - self._gallery_ts < self._gallery_ttl and self._gallery:
            return
        try:
            rows = person_db.get_all_face_embeddings()
            gallery = []
            for r in rows:
                emb = np.frombuffer(r["face_embedding"], dtype=np.float32)
                if emb.size == 512:
                    gallery.append({
                        "person_id": r["id"],
                        "name": r["name"],
                        "embedding": emb,
                    })
            # 融合多样本图库（门禁验证自举积累的正脸/多姿态样本）
            for s in person_db.get_all_face_samples("face"):
                emb = np.frombuffer(s["embedding"], dtype=np.float32)
                if emb.size == 512:
                    gallery.append({
                        "person_id": s["person_id"],
                        "name": s["name"],
                        "embedding": emb,
                    })
            self._gallery = gallery
            self._gallery_ts = now
        except Exception as e:
            print(f"[FaceRec] 加载人脸库失败: {e}")

    def match(self, embedding):
        """匹配人脸特征，返回 (person_id, name, similarity) 或 None"""
        self._refresh_gallery()
        if not self._gallery:
            return None
        best_sim = -1.0
        best_entry = None
        for entry in self._gallery:
            sim = float(np.dot(embedding, entry["embedding"]))
            if sim > best_sim:
                best_sim = sim
                best_entry = entry
        if best_sim >= MATCH_THRESHOLD and best_entry:
            return (best_entry["person_id"], best_entry["name"], round(best_sim, 3))
        return None

    def best_sim(self, embedding):
        """不看阈值，返回图库最近邻 (person_id, name, sim) 或 None（画面叠加显示用）"""
        self._refresh_gallery()
        if not self._gallery or embedding is None:
            return None
        best_entry = max(self._gallery, key=lambda e: float(np.dot(embedding, e["embedding"])))
        sim = float(np.dot(embedding, best_entry["embedding"]))
        return (best_entry["person_id"], best_entry["name"], round(sim, 3))

    def recognize(self, frame_bgr):
        """
        完整识别流程：检测人脸 → 提取特征 → 匹配身份
        返回 [{"bbox": [x1,y1,x2,y2], "det_score": float,
               "person_id": int|None, "name": str, "similarity": float|None}, ...]
        """
        detections = self.detect_and_embed(frame_bgr)
        results = []
        for bbox, embedding, det_score in detections:
            match = self.match(embedding)
            if match:
                pid, name, sim = match
                results.append({
                    "bbox": bbox.tolist(),
                    "det_score": det_score,
                    "person_id": pid,
                    "name": name,
                    "similarity": sim,
                })
            else:
                results.append({
                    "bbox": bbox.tolist(),
                    "det_score": det_score,
                    "person_id": None,
                    "name": "陌生人",
                    "similarity": None,
                })
        return results

    def crop_face(self, frame_bgr, bbox, expand=0.3):
        """裁剪人脸区域（扩展边界），返回 JPEG bytes"""
        h, w = frame_bgr.shape[:2]
        x1, y1, x2, y2 = [int(v) for v in bbox]
        fw, fh = x2 - x1, y2 - y1
        x1 = max(0, x1 - int(fw * expand))
        y1 = max(0, y1 - int(fh * expand))
        x2 = min(w, x2 + int(fw * expand))
        y2 = min(h, y2 + int(fh * expand))
        crop = frame_bgr[y1:y2, x1:x2]
        if crop.size == 0:
            return None
        _, jpeg = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
        return jpeg.tobytes()

    def register_face(self, person_id, frame_bgr):
        """
        从图像中注册人脸到指定人员
        返回 (success, message)
        """
        detections = self.detect_and_embed(frame_bgr)
        if not detections:
            return False, "未检测到人脸"
        bbox, embedding, det_score = max(detections, key=lambda d: d[2])
        if det_score < 0.3:
            return False, f"人脸质量过低 (score={det_score:.2f})"
        emb_bytes = embedding.astype(np.float32).tobytes()
        face_jpeg = self.crop_face(frame_bgr, bbox)
        photo_path = None
        if face_jpeg:
            photo_path = person_db.save_face_photo(person_id, face_jpeg)
        person_db.update_face_embedding(person_id, emb_bytes, photo_path)
        self._gallery_ts = 0
        return True, f"人脸注册成功 (score={det_score:.2f})"

    def draw_overlay(self, frame, face_results):
        """在帧上绘制人脸识别结果叠加层"""
        overlay = frame.copy()
        for r in face_results:
            x1, y1, x2, y2 = r["bbox"]
            is_known = r["person_id"] is not None
            color = (0, 230, 118) if is_known else (0, 100, 255)
            cv2.rectangle(overlay, (x1, y1), (x2, y2), color, 2)
            cv2.circle(overlay, ((x1 + x2) // 2, (y1 + y2) // 2), 3, color, -1)
            label = r["name"]
            if r["similarity"] is not None:
                label += f" {r['similarity']:.0%}"
            cv2.putText(overlay, label, (x1, y1 - 8),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1, cv2.LINE_AA)
            cv2.putText(overlay, f"det:{r['det_score']:.2f}", (x1, y2 + 16),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.35, (180, 180, 180), 1, cv2.LINE_AA)
        return overlay
