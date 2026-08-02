# -*- coding: utf-8 -*-
"""步态识别封装：SkeletonGait 关键点序列 → embedding → 余弦匹配。

输入为 COCO 17 关键点时序序列 (T, 17, 3)，输出 4096-dim 归一化特征。
图库来自 person_db.face_samples(sample_type='gait')。
"""
import numpy as np

import person_db
from skeleton_gait import SkeletonGaitRecognizer

MATCH_THRESHOLD = 0.55  # 余弦相似度匹配阈值，需根据实际场景调优
MIN_SEQUENCE_LENGTH = 20  # 最少有效帧数


class GaitRecognizer:
    """SkeletonGait 步态识别器封装，懒加载，缺少权重时安全降级。"""

    def __init__(self, weights_path=None):
        self._core = SkeletonGaitRecognizer(weights_path)
        self._gallery = []

    @property
    def ready(self):
        return self._core.ready

    def embed(self, keypoints_sequence):
        """从关键点序列提取归一化步态 embedding。

        Args:
            keypoints_sequence: np.ndarray, shape (T, 17, 3), dtype float32,
                                3=(x, y, conf)，x/y 建议已归一化到 [0,1]。

        Returns:
            np.float32 归一化向量 (4096,)，失败返回 None。
        """
        if keypoints_sequence is None or len(keypoints_sequence) < MIN_SEQUENCE_LENGTH:
            return None
        return self._core.embed(keypoints_sequence)

    def _refresh_gallery(self):
        rows = person_db.get_all_face_samples("gait")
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
