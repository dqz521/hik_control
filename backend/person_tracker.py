# -*- coding: utf-8 -*-
"""
人员追踪模块 - YOLOv8n 人体检测 + YOLO11n-pose 骨骼 + 质心追踪 + 旋转门线跨越 + 彩色轨迹 + InsightFace 人脸识别
"""
import os
import time
from collections import deque
from datetime import datetime

import cv2
import numpy as np

try:
    from PIL import Image, ImageDraw, ImageFont
    _PIL_OK = True
except Exception:
    _PIL_OK = False

import person_db

# 调色板：为每个追踪目标分配不同颜色 (BGR)
_PALETTE = [
    (0, 200, 255),   # 橙
    (0, 255, 100),   # 绿
    (255, 100, 0),   # 蓝
    (0, 255, 255),   # 黄
    (255, 0, 255),   # 品红
    (255, 255, 0),   # 青
    (100, 200, 255), # 浅橙
    (200, 100, 255), # 紫
    (100, 255, 200), # 薄荷
    (255, 200, 100), # 天蓝
]

# COCO 17 关键点骨骼连接
_SKELETON = [
    (0, 1), (0, 2), (1, 3), (2, 4),       # 头部
    (5, 6), (5, 7), (7, 9), (6, 8), (8, 10),  # 手臂
    (5, 11), (6, 12), (11, 12),             # 躯干
    (11, 13), (13, 15), (12, 14), (14, 16), # 腿部
]
# 骨骼颜色 (BGR)：头/臂/躯干/腿
_SKELETON_COLORS = [
    (0, 200, 255), (0, 200, 255), (0, 200, 255), (0, 200, 255),
    (0, 255, 100), (0, 255, 100), (0, 255, 100), (0, 255, 100), (0, 255, 100),
    (255, 100, 0), (255, 100, 0), (255, 100, 0),
    (255, 0, 255), (255, 0, 255), (255, 0, 255), (255, 0, 255),
]
_KP_NAMES = [
    "nose", "l_eye", "r_eye", "l_ear", "r_ear",
    "l_sho", "r_sho", "l_elb", "r_elb", "l_wri", "r_wri",
    "l_hip", "r_hip", "l_kne", "r_kne", "l_ank", "r_ank",
]


def _pick_device():
    """选择推理设备：GPU 优先，不可用时回退 CPU"""
    try:
        import torch
        if torch.cuda.is_available():
            return "cuda"
    except Exception:
        pass
    return "cpu"


# Debug 文字放大倍数（200%）
DEBUG_FONT_SCALE = 2.0


def _dtext(img, text, org, scale, color, thickness=1, lineType=cv2.LINE_AA):
    """Debug 文字绘制：fontScale 与线宽按 DEBUG_FONT_SCALE 放大"""
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX,
                scale * DEBUG_FONT_SCALE, color,
                max(1, int(thickness * DEBUG_FONT_SCALE * 0.6)), lineType)


class PersonTracker:
    """YOLOv8n 人体检测 + 质心追踪 + 门线跨越 + 人脸识别"""

    def __init__(self):
        # YOLO 模型（懒加载）
        self._yolo = None
        self._yolo_pose = None

        # 追踪状态
        self.tracks = {}
        self.next_track_id = 1
        self.track_timeout = 3.0  # 遮挡断轨宽限（v4.24 由 2.0 上调，同时决定陌生人回溯窗口）
        self.stranger_grace_max = 60.0  # 陌生人回溯硬上限（正常随 track 删除结束，此为长期存活兜底）

        # 主画面叠加：人体框 F/R 大字身份行（v4.25）
        self.overlay_id_interval = 15  # 每 N 个叠加帧刷新一次各轨迹 face/reid 最近邻分数
        self._ov_tick = 0
        self._ov_font = None           # PIL 中文字体（懒加载）
        self._max_dist = 150

        # 门线参数（顺时针旋转45°，上端缩短40% Y跨度：起点 0.20w + 0.4×0.80w = 0.52w）
        self.door_line_ratio = 0.234
        self.door_line_angle = 45
        self.cross_zone_margin = 0.05
        self._line_start_x_ratio = 0.52

        # 跨越判定：新侧需连续确认的帧数 + 同一轨迹两次事件的最小间隔
        self.cross_confirm_frames = 2
        self.cross_cooldown = 1.0

        # 检测频率
        self.frame_count = 0
        self.detect_interval = 1  # 全帧率（GPU 负载 11%，有余量）

        # 轨迹级多帧人脸采样（跨越时 best-of-N 投票定身份，替代单帧赌博）
        self.face_sample_interval = 5   # 每 N 个处理帧采集一次
        self.face_sample_max = 5        # 单轨迹保留的最佳人脸 embedding 数

        # 高分自举阈值：高于显示阈值(0.42)，防止错误样本滚雪球污染图库
        self.harvest_threshold = 0.55

        # ReID 身份判定阈值：高于 match 阈值(0.55)，仅用于人脸投票失败时的兜底
        # 出门背对/低头场景人脸拿不到，ReID 靠衣着体型定身份（实测同人 0.87+）
        self.reid_id_threshold = 0.65
        self.reid_id_threshold_exit = 0.55  # 出门时人脸不可见，降低 ReID 阈值

        # Gait 步态：时序关键点序列，作为人脸/ReID 后的第三级身份票
        # v4.21 实测（官方预处理修复后）：同人 0.89-0.99 / 跨人 0.93-0.95，
        # 高位俯视角度下步态区分度弱，0.55 会大量误投，上调至近静音水平，
        # 仅保留极强匹配；待自有数据微调后再放开
        self.gait_id_threshold = 0.97   # 余弦相似度判定阈值
        self.gait_min_frames = 20       # 最少有效帧数
        self.gait_max_frames = 150      # 轨迹缓存最大帧数（全帧采集≈6s，v4.20 由 60 上调）

        # Pose 骨骼签名：弱身份特征（体型比例），不参与 person_id 判定
        # v4.20：全帧采集（SkeletonGait 官方 all_ordered 全帧率序列，抽稀会破坏时序）
        self.pose_sample_interval = 1   # 每 N 个处理帧采集一次
        self.pose_sample_max = 5        # 单轨迹保留的签名数
        self.pose_id_threshold = 0.90   # 弱特征用高阈值

        # 融合权重（方向相关）：出门时人脸不可见概率高，ReID/Gait 权重上调
        self.fusion_w_enter = {"face": 0.28, "reid": 0.14, "gait": 0.05, "pose": 0.0}
        self.fusion_w_exit = {"face": 0.12, "reid": 0.25, "gait": 0.08, "pose": 0.0}

        # 事件
        self.recent_events = deque(maxlen=50)

        # 坐标缩放
        self._scale_x = 1.0
        self._scale_y = 1.0

        # 人脸/行人/步态识别器（由 app.py 注入）
        self.face_recognizer = None
        self.reid_recognizer = None
        self.gait_recognizer = None
        # 门状态引用（由 app.py 注入，{visual_detected: bool, ...}）
        self.door_state = {"visual_detected": False}

        # 最近一次人脸检测结果（供 debug 流使用）
        self._last_face_results = []

        # 实时识别数据（供前端识别卡使用）
        self._live_detection = {
            "face_jpeg": None,       # 人脸裁剪 JPEG bytes
            "face_bbox": None,
            "name": None,
            "person_id": None,
            "similarity": None,
            "det_score": 0,
            "face_last_seen": None,  # 上次识别到人脸的时间
            "face_live": False,      # 当前帧是否实时检测到人脸
            "pose_kp_count": 0,      # 检测到的关键点数
            "pose_desc": "",         # 姿态描述
            "direction": None,       # enter/exit/None
            "zone": None,            # outside/inside/middle
            "track_id": None,
            "timestamp": None,
        }

    def _ensure_yolo(self):
        if self._yolo is not None:
            return True
        try:
            from ultralytics import YOLO
            self._yolo = YOLO("yolov8n.pt")
            self._yolo.to(_pick_device())
            print(f"[Tracker] YOLOv8n 模型加载成功 ({self._yolo.device})")
            return True
        except Exception as e:
            print(f"[Tracker] YOLO 加载失败: {e}")
            return False

    def _ensure_yolo_pose(self):
        if self._yolo_pose is not None:
            return True
        try:
            from ultralytics import YOLO
            self._yolo_pose = YOLO("yolo11n-pose.pt")
            self._yolo_pose.to(_pick_device())
            print(f"[Tracker] YOLO11n-pose 模型加载成功 ({self._yolo_pose.device})")
            return True
        except Exception as e:
            print(f"[Tracker] YOLO-pose 加载失败: {e}")
            return False

    # ============================================================
    # 门线几何
    # ============================================================
    def _door_line_y(self, x, w, h):
        """计算旋转门线在给定 x 处的 y 坐标"""
        center_y = h * self.door_line_ratio
        slope = np.tan(np.radians(self.door_line_angle))
        return center_y + (x - w / 2) * slope

    def _door_line_endpoints(self, w, h):
        """获取旋转门线的两端点（上端缩短）"""
        x_start = int(w * self._line_start_x_ratio)
        y_left = self._door_line_y(x_start, w, h)
        y_right = self._door_line_y(w, w, h)
        return (x_start, int(y_left)), (w, int(y_right))

    def _point_zone(self, cx, cy, w, h):
        """判断点在门线的哪个区域"""
        zone_margin = int(h * self.cross_zone_margin)
        line_y = self._door_line_y(cx, w, h)
        if cy < (line_y - zone_margin):
            return "outside"
        elif cy > (line_y + zone_margin):
            return "inside"
        return "middle"

    # ============================================================
    # 核心处理
    # ============================================================
    def process_frame(self, frame, original_frame=None):
        """
        处理一帧：YOLO 检测 → 质心追踪 → 门线跨越 → 人脸识别
        frame: 480x270 小帧
        original_frame: 原始分辨率帧（用于人脸识别）
        返回: (None, events)
        """
        h, w = frame.shape[:2]
        events = []
        self.frame_count += 1

        if original_frame is not None:
            self._scale_x = original_frame.shape[1] / w
            self._scale_y = original_frame.shape[0] / h
        else:
            self._scale_x = 1.0
            self._scale_y = 1.0

        # YOLO 检测（每 N 帧一次）
        if self.frame_count % self.detect_interval == 0:
            detections = self._detect_persons(frame)
            self._update_tracks(detections)

        # 轨迹存活期间周期采集人脸样本（供跨越时投票）
        if (original_frame is not None and self.face_recognizer is not None
                and self.frame_count % self.face_sample_interval == 0):
            self._collect_face_samples(original_frame)

        # 陌生人事件宽限回溯：人脸/ReID 后验命中即修正历史记录（v4.24）
        if self.tracks and self.frame_count % 5 == 1:
            self._retry_stranger_identities()

        # 轨迹存活期间周期采集 Pose 骨骼签名（第三级身份票）
        if self.tracks and self.frame_count % self.pose_sample_interval == 3:
            self._collect_pose_samples(frame)

        # 门线跨越判定
        events = self._check_crossings(h, w, original_frame)

        # 清理过期轨迹
        self._cleanup_tracks()

        return None, events

    def collect_reid_samples(self, frame):
        """对当前活动轨迹采集人体外观 embedding，供门禁会话确认后入库。"""
        if self.reid_recognizer is None:
            return []
        captured = []
        h, w = frame.shape[:2]
        for tid, track in self.tracks.items():
            x, y, bw, bh = track["bbox"]
            x1 = max(0, int(x)); y1 = max(0, int(y))
            x2 = min(w, int(x + bw)); y2 = min(h, int(y + bh))
            if x2 <= x1 or y2 <= y1 or (y2 - y1) < 80 or (x2 - x1) < 30:
                continue
            emb = self.reid_recognizer.embed(frame[y1:y2, x1:x2])
            if emb is None or emb.ndim != 1 or not np.all(np.isfinite(emb)):
                continue
            norm = float(np.linalg.norm(emb))
            if norm < 0.5:
                continue
            emb = (emb / norm).astype(np.float32)
            samples = track["reid_samples"]
            # 连续帧几乎相同的向量视为重复帧，只保留有效变化样本
            if samples and float(np.dot(samples[-1], emb)) >= 0.995:
                continue
            samples.append(emb)
            if len(samples) > 80:
                del samples[:-80]
            captured.append({
                "track_id": tid,
                "embedding": emb,
                "zone": track.get("zone"),
                "side": track.get("side"),
                "timestamp": time.time(),
            })
        return captured

    def _detect_persons(self, frame):
        """YOLO 人体检测，返回 [(x, y, w, h, conf), ...]"""
        if not self._ensure_yolo():
            return []
        try:
            results = self._yolo(frame, classes=[0], conf=0.4, verbose=False)
            boxes = []
            for r in results:
                for box in r.boxes:
                    x1, y1, x2, y2 = box.xyxy[0].tolist()
                    conf = float(box.conf[0])
                    bw = int(x2 - x1)
                    bh = int(y2 - y1)
                    boxes.append((int(x1), int(y1), bw, bh, conf))
            return boxes
        except Exception as e:
            print(f"[Tracker] YOLO 推理异常: {e}")
            return []

    # ============================================================
    # 公开接口：手动 ReID 上传 / 开门截图人体裁剪
    # ============================================================
    def detect_persons(self, img):
        """在任意图片上检测人体，返回裁剪后的 BGR 图像列表（按置信度降序）。
        用于手动 ReID 上传自动裁剪、开门截图人体框提取等场景。
        返回: [(crop_bgr, confidence, (x, y, w, h)), ...]"""
        if not self._ensure_yolo():
            return []
        try:
            results = self._yolo(img, classes=[0], conf=0.4, verbose=False)
            crops = []
            for r in results:
                for box in r.boxes:
                    x1, y1, x2, y2 = map(int, box.xyxy[0].tolist())
                    conf = float(box.conf[0])
                    crop = img[y1:y2, x1:x2]
                    if crop.size > 0 and (y2 - y1) >= 60:
                        crops.append((crop, conf, (x1, y1, x2 - x1, y2 - y1)))
            return sorted(crops, key=lambda x: x[1], reverse=True)
        except Exception as e:
            print(f"[Tracker] detect_persons 异常: {e}")
            return []

    def _update_tracks(self, detected_persons):
        """质心最近邻匹配追踪"""
        now = time.time()
        matched = set()

        for dp in detected_persons:
            x, y, bw, bh, conf = dp
            centroid = (x + bw // 2, y + bh // 2)

            best_tid = None
            best_dist = float('inf')

            for tid, track in self.tracks.items():
                if tid in matched:
                    continue
                tc = track["centroid"]
                dist = np.sqrt((centroid[0] - tc[0]) ** 2 + (centroid[1] - tc[1]) ** 2)
                if dist < best_dist and dist < self._max_dist:
                    best_dist = dist
                    best_tid = tid

            if best_tid is not None:
                track = self.tracks[best_tid]
                track["bbox"] = (x, y, bw, bh)
                track["centroid"] = centroid
                track["conf"] = conf
                track["last_seen"] = now
                track["path"].append(centroid)
                matched.add(best_tid)
            else:
                tid = self.next_track_id
                self.next_track_id += 1
                self.tracks[tid] = {
                    "centroid": centroid,
                    "bbox": (x, y, bw, bh),
                    "conf": conf,
                    "last_seen": now,
                    "first_seen": now,
                    "direction": None,
                    "crossed": False,
                    "zone": None,
                    "prev_zone": None,
                    "side": None,           # 稳定侧: outside/inside（不含 middle）
                    "pending_side": None,   # 待确认的新侧
                    "pending_count": 0,     # 新侧连续出现帧数
                    "last_event_ts": 0.0,   # 上次跨越事件时间（冷却用）
                    "path": deque([centroid], maxlen=60),
                    "color": _PALETTE[tid % len(_PALETTE)],
                    "name": None,
                    "person_id": None,
                    "reid_samples": [],       # 当前轨迹期间采集的 Re-ID embedding
                    "face_samples": [],       # [(embedding, det_score)] 最佳人脸样本，跨越时投票
                    "pose_samples": [],       # [(signature, quality)] Pose 骨骼签名，不参与身份判定
                    "gait_kpts": deque(maxlen=self.gait_max_frames),  # 时序 COCO17 关键点，供步态识别
                    "gait_score": None,       # 最近一次步态匹配分数
                    "gait_harvested": False,  # 本次跨越是否成功自举步态样本
                    "stranger_pending": [],   # 陌生人事件待回溯记录（v4.24，track 删除前持续后验）
                }

    def _head_region(self, track, original_frame):
        """从原分辨率帧裁出人体框上部 35% 的人脸搜索区"""
        x, y, bw, bh = track["bbox"]
        sx, sy = self._scale_x, self._scale_y
        ox1 = int(x * sx)
        oy1 = int(y * sy)
        ox2 = int((x + bw) * sx)
        oy2 = int((y + bh) * sy)
        sh, sw = original_frame.shape[:2]
        head_h = int((oy2 - oy1) * 0.35)
        return original_frame[
            max(0, oy1 - 10):min(sh, oy1 + head_h),
            max(0, ox1):min(sw, ox2)
        ]

    def _collect_face_samples(self, original_frame):
        """轨迹存活期间周期性采集人脸 embedding（best-of-N 投票用）

        人在走向门的过程中正脸机会远多于跨越瞬间，提前缓存最佳 K 个样本。
        """
        for tid, track in list(self.tracks.items()):
            region = self._head_region(track, original_frame)
            if region.size == 0:
                continue
            try:
                detections = self.face_recognizer.detect_and_embed(region)
            except Exception:
                continue
            if not detections:
                continue
            _, emb, det = max(detections, key=lambda d: d[2])
            if det < 0.3:
                continue
            buf = track["face_samples"]
            # 与已有样本几乎相同则跳过（连续帧重复）
            if any(float(np.dot(old, emb)) >= 0.995 for old, _ in buf):
                continue
            buf.append((emb, det))
            # 只保留 det_score 最高的 K 个
            buf.sort(key=lambda t: t[1], reverse=True)
            del buf[self.face_sample_max:]

    # ============================================================
    # Pose 骨骼签名（体型比例弱身份特征）
    # ============================================================
    @staticmethod
    def _pose_signature(xy, conf):
        """从 COCO 17 关键点提取尺度不变的体型比例签名（5 维，L2 归一化）

        特征：肩宽/躯干、胯宽/躯干、腿长/躯干、臂长/躯干、全身跨度/躯干。
        同一人在同方向行走时稳定；正/背面视角差异大，仅作弱身份票。
        """
        def ok(i):
            return conf[i] > 0.4

        def dist(a, b):
            return float(np.hypot(xy[a][0] - xy[b][0], xy[a][1] - xy[b][1]))

        if not (ok(5) and ok(6) and ok(11) and ok(12)):
            return None, 0
        sho_mid = ((xy[5][0] + xy[6][0]) / 2, (xy[5][1] + xy[6][1]) / 2)
        hip_mid = ((xy[11][0] + xy[12][0]) / 2, (xy[11][1] + xy[12][1]) / 2)
        torso = float(np.hypot(sho_mid[0] - hip_mid[0], sho_mid[1] - hip_mid[1]))
        if torso < 30:  # 人太小（太远），比例不可靠
            return None, 0

        feats = [dist(5, 6) / torso, dist(11, 12) / torso]
        legs = [(dist(h, k) + dist(k, a)) / torso
                for h, k, a in ((11, 13, 15), (12, 14, 16))
                if ok(h) and ok(k) and ok(a)]
        if not legs:
            return None, 0
        feats.append(sum(legs) / len(legs))
        arms = [(dist(s, e) + dist(e, w)) / torso
                for s, e, w in ((5, 7, 9), (6, 8, 10))
                if ok(s) and ok(e) and ok(w)]
        feats.append(sum(arms) / len(arms) if arms else 0.0)
        ys = [xy[i][1] for i in range(17) if conf[i] > 0.4]
        feats.append((max(ys) - min(ys)) / torso)

        v = np.array(feats, dtype=np.float32)
        n = float(np.linalg.norm(v))
        if n == 0:
            return None, 0
        quality = sum(1 for c in conf if c > 0.4)
        return v / n, quality

    def _collect_pose_samples(self, frame):
        """轨迹存活期间周期性采集 Pose 签名 + 步态时序关键点（按检测框中心关联到轨迹）"""
        if not self._ensure_yolo_pose():
            return
        h, w = frame.shape[:2]
        try:
            results = self._yolo_pose(frame, conf=0.4, verbose=False)
        except Exception:
            return
        for r in results:
            if r.keypoints is None or r.boxes is None:
                continue
            for kps, pbox in zip(r.keypoints, r.boxes.xyxy.tolist()):
                conf = kps.conf[0].tolist() if kps.conf is not None else [0] * 17
                xy = kps.xy[0].tolist()
                vec, quality = self._pose_signature(xy, conf)
                if vec is None:
                    continue
                # 关联：pose 框中心找最近轨迹质心
                pcx = (pbox[0] + pbox[2]) / 2
                pcy = (pbox[1] + pbox[3]) / 2
                best_tid, best_dist = None, self._max_dist
                for tid, track in self.tracks.items():
                    tcx, tcy = track["centroid"]
                    d = float(np.hypot(pcx - tcx, pcy - tcy))
                    if d < best_dist:
                        best_tid, best_dist = tid, d
                if best_tid is None:
                    continue
                track = self.tracks[best_tid]
                buf = track["pose_samples"]
                if any(float(np.dot(old, vec)) >= 0.995 for old, _ in buf):
                    continue
                buf.append((vec, quality))
                buf.sort(key=lambda t: t[1], reverse=True)
                del buf[self.pose_sample_max:]

                # 同时把归一化后的 COCO17 关键点追加到步态时序缓存
                kpts_norm = np.array([[pt[0] / w, pt[1] / h, c]
                                      for pt, c in zip(xy, conf)], dtype=np.float32)
                track["gait_kpts"].append(kpts_norm)

    def _pose_gallery(self):
        """Pose 签名图库（face_samples 中 sample_type='pose'）"""
        gallery = []
        for r in person_db.get_all_face_samples("pose"):
            v = np.frombuffer(r["embedding"], dtype=np.float32)
            if v.size:
                gallery.append((r["person_id"], r["name"], v))
        return gallery

    @staticmethod
    def _pose_match(vec, gallery):
        """返回 (person_id, name, sim) 或 None"""
        best = None
        for pid, name, v in gallery:
            if v.size != vec.size:
                continue
            s = float(np.dot(vec, v))
            if best is None or s > best[2]:
                best = (pid, name, s)
        return best

    def _track_pose_max_sim(self, track_id, person_id):
        """当前轨迹 Pose 签名与目标 person_id 的最大相似度（融合分用）"""
        if person_id is None:
            return 0.0
        track = self.tracks.get(track_id)
        if not track or not track.get("pose_samples"):
            return 0.0
        gallery = [(pid, n, v) for pid, n, v in self._pose_gallery()
                   if pid == person_id]
        if not gallery:
            return 0.0
        best = 0.0
        for vec, _ in track["pose_samples"][-5:]:
            m = self._pose_match(vec, gallery)
            if m and m[2] > best:
                best = m[2]
        return best

    def _extract_gait_embedding(self, track):
        """从轨迹时序关键点提取步态 embedding，失败返回 None。"""
        if self.gait_recognizer is None:
            return None
        kpts = list(track.get("gait_kpts", []))
        if len(kpts) < self.gait_min_frames:
            return None
        seq = np.stack(kpts, axis=0).astype(np.float32)
        try:
            return self.gait_recognizer.embed(seq)
        except Exception as e:
            print(f"[Tracker] 步态特征提取异常: {e}")
            return None

    def _track_gait_max_sim(self, track_id, person_id):
        """当前轨迹步态 embedding 与目标 person_id 的最大相似度（融合分用）"""
        if person_id is None or self.gait_recognizer is None:
            return 0.0
        track = self.tracks.get(track_id)
        if not track:
            return 0.0
        emb = self._extract_gait_embedding(track)
        if emb is None:
            return 0.0
        try:
            m = self.gait_recognizer.match(emb)
            if m and m[0] == person_id:
                return float(m[2])
        except Exception:
            pass
        return 0.0

    def _check_crossings(self, frame_h, frame_w, original_frame=None):
        """门线跨越判定：稳定侧状态机 + middle 迟滞 + 连续帧确认 + 冷却防抖

        旧逻辑要求 outside→inside 一帧直接跳变，经过 middle 带时 prev_zone
        被覆盖导致事件被吞。新逻辑只跟踪稳定侧（outside/inside）：
        稳定侧发生翻转且连续确认 N 帧 → 记为一次跨越。
        """
        events = []
        now = time.time()

        for tid, track in list(self.tracks.items()):
            cx, cy = track["centroid"]
            current_zone = self._point_zone(cx, cy, frame_w, frame_h)
            track["zone"] = current_zone

            # middle 迟滞带：不改变稳定侧，也不计入待确认帧
            if current_zone == "middle":
                continue

            side = track["side"]

            # 首次进入稳定侧：仅记录基线，不算跨越
            if side is None:
                track["side"] = current_zone
                continue

            # 仍在同一稳定侧：清除待确认状态
            if current_zone == side:
                track["pending_side"] = None
                track["pending_count"] = 0
                continue

            # 到达对侧：需连续 N 帧确认（抗 bbox 抖动）
            if track["pending_side"] == current_zone:
                track["pending_count"] += 1
            else:
                track["pending_side"] = current_zone
                track["pending_count"] = 1

            if track["pending_count"] < self.cross_confirm_frames:
                continue

            # 确认跨越：先更新稳定侧（即使冷却中也要更新，避免状态卡死）
            track["side"] = current_zone
            track["pending_side"] = None
            track["pending_count"] = 0

            # 冷却期：防止在门口徘徊时反复触发
            if now - track["last_event_ts"] < self.cross_cooldown:
                continue
            track["last_event_ts"] = now

            direction = "enter" if current_zone == "inside" else "exit"
            track["direction"] = direction
            track["crossed"] = True
            event = self._create_event(tid, track, direction, original_frame)
            if event:
                events.append(event)
                self.recent_events.append(event)
            print(f"[Tracker] Track#{tid} {direction} (side flip)")

        return events

    def _create_event(self, tid, track, direction, original_frame=None):
        """创建进出事件：轨迹期缓存人脸 + 跨越瞬间补采 → best-of-N 投票定身份"""
        now = datetime.now()

        person_name = f"人员#{tid}"
        person_id = None
        is_stranger = 1
        confidence = track.get("conf", 0.5)
        face_photo_path = None
        best_embedding = None
        best_det = 0.0
        identity_source = "unknown"
        face_score = 0.0
        reid_score = 0.0
        gait_id_score = 0.0
        gait_score = 0.0
        track["gait_score"] = None
        track["gait_harvested"] = False

        # 候选 embedding：轨迹存活期缓存的最佳样本
        candidates = list(track.get("face_samples", []))

        # 跨越瞬间再补一次实时检测（同时保存人脸截图）
        if original_frame is not None and self.face_recognizer is not None:
            try:
                face_region = self._head_region(track, original_frame)
                if face_region.size > 0:
                    detections = self.face_recognizer.detect_and_embed(face_region)
                    if detections:
                        bbox, embedding, det_score = max(detections, key=lambda d: d[2])
                        candidates.append((embedding, det_score))
                        # 保存人脸截图
                        face_jpeg = self.face_recognizer.crop_face(face_region, bbox)
                        if face_jpeg:
                            ts = now.strftime("%Y%m%d_%H%M%S")
                            fname = f"cross_{tid}_{direction}_{ts}.jpg"
                            fdir = os.path.join(os.path.dirname(__file__), "data", "faces")
                            os.makedirs(fdir, exist_ok=True)
                            fpath = os.path.join(fdir, fname)
                            with open(fpath, "wb") as f:
                                f.write(face_jpeg)
                            face_photo_path = f"data/faces/{fname}"
            except Exception as e:
                print(f"[Tracker] 人脸识别异常: {e}")

        # 头像回退（v4.25）：人脸检测失败（出门背对/低头等，不分方向）时，
        # 用人体全身框裁剪作为卡片头像，与 ReID 识别依据一致
        if face_photo_path is None and original_frame is not None:
            try:
                x, y, bw, bh = track["bbox"]
                sx, sy = self._scale_x, self._scale_y
                x1 = max(0, int(x * sx))
                y1 = max(0, int(y * sy))
                x2 = min(original_frame.shape[1], int((x + bw) * sx))
                y2 = min(original_frame.shape[0], int((y + bh) * sy))
                if x2 > x1 and y2 > y1:
                    crop = original_frame[y1:y2, x1:x2]
                    _, body_jpeg = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
                    ts = now.strftime("%Y%m%d_%H%M%S")
                    fname = f"cross_body_{tid}_{direction}_{ts}.jpg"
                    fdir = os.path.join(os.path.dirname(__file__), "data", "faces")
                    os.makedirs(fdir, exist_ok=True)
                    with open(os.path.join(fdir, fname), "wb") as f:
                        f.write(body_jpeg.tobytes())
                    face_photo_path = f"data/faces/{fname}"
            except Exception as e:
                print(f"[Tracker] 人体框头像回退异常: {e}")

        # ReID 样本照片（v4.28）：给自举入库的 reid 向量留可回溯的人体裁剪图，
        # photo_path 写入 face_samples，支撑季节微调数据集按图溯源。
        # 头像回退已存全身照则直接复用，否则单独裁剪存 data/reid_samples/
        reid_photo_path = None
        if original_frame is not None:
            try:
                if face_photo_path and "cross_body_" in face_photo_path:
                    reid_photo_path = face_photo_path
                else:
                    x, y, bw, bh = track["bbox"]
                    sx, sy = self._scale_x, self._scale_y
                    x1 = max(0, int(x * sx))
                    y1 = max(0, int(y * sy))
                    x2 = min(original_frame.shape[1], int((x + bw) * sx))
                    y2 = min(original_frame.shape[0], int((y + bh) * sy))
                    if x2 > x1 and y2 > y1:
                        crop = original_frame[y1:y2, x1:x2]
                        _, body_jpeg = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
                        ts = now.strftime("%Y%m%d_%H%M%S")
                        fname = f"cross_{tid}_{direction}_{ts}.jpg"
                        fdir = os.path.join(os.path.dirname(__file__), "data", "reid_samples")
                        os.makedirs(fdir, exist_ok=True)
                        with open(os.path.join(fdir, fname), "wb") as f:
                            f.write(body_jpeg.tobytes())
                        reid_photo_path = f"data/reid_samples/{fname}"
                        self._cap_reid_sample_photos(fdir)
            except Exception as e:
                print(f"[Tracker] ReID样本照片保存异常: {e}")

        # best-of-N 投票：票数优先，平票比最高相似度
        if candidates and self.face_recognizer is not None:
            votes = {}  # person_id -> [(sim, name), ...]
            for emb, det in candidates:
                if det > best_det:
                    best_embedding = emb
                    best_det = det
                try:
                    m = self.face_recognizer.match(emb)
                except Exception:
                    continue
                if m:
                    pid, pname, sim = m
                    votes.setdefault(pid, []).append((sim, pname))
            if votes:
                win_pid = max(votes, key=lambda p: (
                    len(votes[p]), max(s for s, _ in votes[p])))
                person_id = win_pid
                person_name = votes[win_pid][0][1]
                face_score = max(s for s, _ in votes[win_pid])
                is_stranger = 0
                confidence = face_score
                identity_source = "face"

        # ReID 加权投票：人脸失败时兜底（出门背对/低头场景，靠衣着体型）
        # v4.26：全窗口加权（每条样本 sim≥thresh 按 sim 累加，总分高者胜），
        # 替代原票数制（高分单票输给低分多票）且不再截断最后 30 条
        reid_id_score = 0.0
        if person_id is None and self.reid_recognizer is not None:
            # 出门时降低阈值（人脸不可见）
            thresh = self.reid_id_threshold_exit if direction == "exit" else self.reid_id_threshold
            v = self._reid_weighted_vote(self.get_reid_samples(tid), thresh)
            if v:
                person_id, person_name, vote_total, reid_id_score, _ = v
                is_stranger = 0
                confidence = reid_id_score
                identity_source = "reid"
                print(f"[Tracker] Track#{tid} ReID定身份: {person_name} "
                      f"sim={reid_id_score:.2f} total={vote_total:.2f}")

        # Gait 步态识别：人脸/ReID 均失败时，用时序关键点序列兜底
        gait_emb = None
        if self.gait_recognizer is not None:
            gait_emb = self._extract_gait_embedding(track)
        if person_id is None and gait_emb is not None:
            try:
                m = self.gait_recognizer.match(gait_emb)
                if m and m[2] >= self.gait_id_threshold:
                    person_id = m[0]
                    person_name = m[1]
                    gait_id_score = m[2]
                    is_stranger = 0
                    confidence = gait_id_score
                    identity_source = "gait"
                    print(f"[Tracker] Track#{tid} Gait定身份: {person_name} sim={gait_id_score:.2f}")
            except Exception:
                pass

        # Pose 骨骼签名：已禁用（v4.12 权重归零），不参与 person_id 判定
        pose_id_score = 0.0
        if False:  # 原: if person_id is None and track.get("pose_samples"):
            pose_gallery = self._pose_gallery()
            if pose_gallery:
                pose_votes = {}
                for vec, _ in track["pose_samples"]:
                    m = self._pose_match(vec, pose_gallery)
                    if m and m[2] >= self.pose_id_threshold:
                        pose_votes.setdefault(m[0], []).append((m[2], m[1]))
                if pose_votes:
                    win_pid = max(pose_votes, key=lambda p: (
                        len(pose_votes[p]), max(s for s, _ in pose_votes[p])))
                    person_id = win_pid
                    person_name = pose_votes[win_pid][0][1]
                    pose_id_score = max(s for s, _ in pose_votes[win_pid])
                    is_stranger = 0
                    confidence = pose_id_score
                    identity_source = "pose"
                    print(f"[Tracker] Track#{tid} Pose定身份: {person_name} sim={pose_id_score:.2f}")

        track["name"] = person_name
        track["person_id"] = person_id

        # 写入数据库
        try:
            record_id = person_db.insert_access_record(
                person_id=person_id,
                person_name=person_name,
                direction=direction,
                confidence=confidence,
                face_photo_path=face_photo_path,
                is_stranger=is_stranger,
            )
            if direction == "enter":
                person_db.upsert_daily_personnel()
            else:
                person_db.upsert_daily_personnel_exit()

            track["identity_source"] = identity_source
            track["identity_score"] = round(float(confidence), 3)
            reid_score = self._track_reid_max_sim(tid, person_id)
            pose_score = self._track_pose_max_sim(tid, person_id)
            # 步态融合分：若已定身份，看与该身份的相似度；否则为 0
            gait_score = 0.0
            if person_id is not None and gait_emb is not None:
                try:
                    m = self.gait_recognizer.match(gait_emb)
                    if m and m[0] == person_id:
                        gait_score = float(m[2])
                except Exception:
                    pass
            track["gait_score"] = round(gait_score, 3) if gait_score > 0 else None
            door_score = 0.0  # 门禁窗口绑定已停用，door 分量恒为 0
            w = self.fusion_w_exit if direction == "exit" else self.fusion_w_enter
            fusion = {
                "door": round(door_score, 3),
                "face": round(face_score, 3),
                "reid": round(reid_score, 3),
                "gait": round(gait_score, 3),
                "pose": round(pose_score, 3),
                "score": round(door_score * 0.55 + min(face_score, 1.0) * w["face"]
                               + max(reid_score, 0.0) * w["reid"]
                               + max(gait_score, 0.0) * w["gait"]
                               + max(pose_score, 0.0) * w["pose"], 3),
                "source": identity_source,
            }
            track["fusion"] = fusion

            # 高分自举：人脸确认存人脸+ReID+Pose；ReID确认存ReID+Pose；
            # Gait 仅在正面进入且人脸已识别到时自举（ regardless of face harvest threshold）
            face_confirmed = (identity_source == "face"
                              and face_score >= self.harvest_threshold)
            reid_confirmed = (identity_source == "reid"
                              and reid_id_score >= self.reid_id_threshold)
            face_recognized = (identity_source == "face")
            if person_id is not None and (face_confirmed or reid_confirmed):
                self._harvest_track_samples(
                    person_id, tid,
                    best_embedding if face_confirmed else None,
                    best_det, face_photo_path, direction,
                    reid_photo_path=reid_photo_path)

            gait_harvest_ok = False
            if (person_id is not None and direction == "enter"
                    and face_recognized and gait_emb is not None):
                gait_harvest_ok = self._harvest_gait_sample(person_id, gait_emb)
            track["gait_harvested"] = gait_harvest_ok

            # 出门时生成步态候选，供前端步态关联页绑定
            gait_candidate = self._capture_gait_candidate(tid, track, direction, original_frame)

            ev = {
                "id": record_id,
                "track_id": tid,
                "type": direction,
                "person_id": person_id,
                "person_name": person_name,
                "is_stranger": bool(is_stranger),
                "direction": direction,
                "confidence": round(confidence, 3),
                "face_photo": face_photo_path,
                "timestamp": now.strftime("%Y-%m-%d %H:%M:%S"),
                "fusion": fusion,
                "gait_candidate": gait_candidate,
            }
            if person_id is None or identity_source == "reid":
                # 身份回溯 watch（v4.24 陌生人 / v4.26 reid 来源复审改判）：
                # 跨越瞬间背影样本最差，轨迹存活期用全窗口持续重投修正；
                # 人脸来源不挂 watch（最强模态，不被背影 reid 推翻）
                track["stranger_pending"].append({
                    "record_id": record_id,
                    "event": ev,
                    "direction": direction,
                    "person_id": person_id,
                    "ts": time.time(),
                    "flip_pid": None,
                    "flip_count": 0,
                })
            return ev
        except Exception as e:
            print(f"[Tracker] 事件写入失败: {e}")
            return None

    def _capture_gait_candidate(self, tid, track, direction, original_frame):
        """出门时保存步态候选：人体截图 + 关键点序列对应的 gait embedding。

        仅在出门方向、且已采集到足够时序关键点时生成候选，供前端步态关联页使用。
        返回 candidate 字典（含原始帧截图 bytes、embedding bytes、bbox），失败返回 None。
        """
        if direction != "exit" or original_frame is None:
            return None
        gait_kpts = list(track.get("gait_kpts", []))
        if len(gait_kpts) < self.gait_min_frames:
            return None
        try:
            emb = self._extract_gait_embedding(track)
            if emb is None:
                return None
            # 从小帧 bbox 缩放裁剪原帧人体区域
            x, y, bw, bh = track["bbox"]
            sx, sy = self._scale_x, self._scale_y
            x1 = max(0, int(x * sx))
            y1 = max(0, int(y * sy))
            x2 = min(original_frame.shape[1], int((x + bw) * sx))
            y2 = min(original_frame.shape[0], int((y + bh) * sy))
            if x2 <= x1 or y2 <= y1:
                return None
            crop = original_frame[y1:y2, x1:x2]
            _, jpeg = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
            return {
                "jpeg": jpeg.tobytes(),
                "embedding": emb.tobytes(),
                "bbox": [x1, y1, x2, y2],
            }
        except Exception as e:
            print(f"[Tracker] 步态候选采集异常: {e}")
            return None

    def _reid_weighted_vote(self, samples, thresh):
        """ReID 加权投票（v4.26）：全窗口样本逐条匹配，sim≥thresh 才计票并按 sim 累加，
        总分高者胜，平分比最高单分。替代旧票数制（高分单票会输给低分多票）。

        返回 (win_pid, win_name, total, max_sim, scores) 或 None；
        scores={pid: [total, max_sim, name]} 供复审比较原身份当前得分。
        """
        if not samples or self.reid_recognizer is None:
            return None
        scores = {}
        for emb in samples:
            try:
                m = self.reid_recognizer.match(emb)
            except Exception:
                continue
            if not m or m[2] < thresh:
                continue
            e = scores.setdefault(m[0], [0.0, 0.0, m[1]])
            e[0] += m[2]
            if m[2] > e[1]:
                e[1] = m[2]
        if not scores:
            return None
        win = max(scores, key=lambda p: (scores[p][0], scores[p][1]))
        return win, scores[win][2], scores[win][0], scores[win][1], scores

    def _retry_stranger_identities(self):
        """轨迹身份回溯（v4.24 陌生人定身份 + v4.26 reid 来源复审改判）。

        跨越瞬间（尤其出门背影刚转身）样本最差，轨迹存活期内用全窗口缓存
        持续重投，命中即修正 access_records 与卡片事件对象（同一 dict 引用）。
        纯缓存投票无新推理，宽限随 track 删除结束（硬上限 stranger_grace_max）。
        """
        now = time.time()
        for tid, track in list(self.tracks.items()):
            pending = track.get("stranger_pending")
            if not pending:
                continue
            # 丢弃超宽限硬上限的记录（正常随 track 删除结束，此为长期存活兜底）
            pending[:] = [p for p in pending if now - p["ts"] <= self.stranger_grace_max]
            if not pending:
                continue
            for p in list(pending):
                if p["person_id"] is None:
                    self._resolve_stranger_record(tid, track, p, pending)
                else:
                    self._review_reid_record(tid, track, p, pending)

    def _resolve_stranger_record(self, tid, track, p, pending):
        """陌生人记录后验定身份：track 已定身份沿用 → 人脸投票 → ReID 加权投票。"""
        person_id = person_name = source = None
        score = 0.0
        best_emb, best_det = None, 0.0

        # 1) 轨迹已被后续跨越定身份：同一轨迹即同一人，直接沿用
        if track.get("person_id") is not None:
            person_id = track["person_id"]
            person_name = track.get("name")
            score = float(track.get("identity_score") or 0.0)
            source = track.get("identity_source") or "track"
        else:
            # 2) 人脸投票（轨迹期缓存样本，规则同 _create_event）
            if track.get("face_samples") and self.face_recognizer is not None:
                votes = {}  # person_id -> [(sim, name), ...]
                for emb, det in track["face_samples"]:
                    if det > best_det:
                        best_emb, best_det = emb, det
                    try:
                        m = self.face_recognizer.match(emb)
                    except Exception:
                        continue
                    if m:
                        votes.setdefault(m[0], []).append((m[2], m[1]))
                if votes:
                    win = max(votes, key=lambda x: (
                        len(votes[x]), max(s for s, _ in votes[x])))
                    person_id = win
                    person_name = votes[win][0][1]
                    score = max(s for s, _ in votes[win])
                    source = "face"
            # 3) ReID 加权投票（阈值按记录方向）
            if person_id is None:
                thresh = (self.reid_id_threshold_exit
                          if p["direction"] == "exit" else self.reid_id_threshold)
                v = self._reid_weighted_vote(self.get_reid_samples(tid), thresh)
                if v:
                    person_id, person_name, _t, score, _s = v
                    source = "reid"
        if person_id is None:
            return
        self._apply_retro_identity(tid, track, p, pending,
                                   person_id, person_name, source, score,
                                   best_emb, best_det, "回溯定身份")

    def _review_reid_record(self, tid, track, p, pending):
        """ReID 来源记录复审：全窗口加权投票，挑战者持续明显领先才改判。

        护栏：挑战者总分 ≥ 现身份当前总分×1.15 且绝对领先 0.3，
        且同一挑战者连续 2 轮领先，防止误翻/反复横跳。
        """
        thresh = (self.reid_id_threshold_exit
                  if p["direction"] == "exit" else self.reid_id_threshold)
        v = self._reid_weighted_vote(self.get_reid_samples(tid), thresh)
        if not v:
            return
        win_pid, win_name, win_total, win_max, scores = v
        if win_pid == p["person_id"]:
            p["flip_pid"] = None
            p["flip_count"] = 0
            return
        cur = scores.get(p["person_id"])
        cur_total = cur[0] if cur else 0.0
        if win_total < max(cur_total * 1.15, cur_total + 0.3):
            p["flip_pid"] = None
            p["flip_count"] = 0
            return
        if p.get("flip_pid") == win_pid:
            p["flip_count"] += 1
        else:
            p["flip_pid"] = win_pid
            p["flip_count"] = 1
        if p["flip_count"] < 2:
            return
        old_name = (p.get("event") or {}).get("person_name")
        print(f"[Tracker] Track#{tid} 回溯改判: {old_name}->{win_name} "
              f"total={win_total:.2f} vs {cur_total:.2f} (record#{p['record_id']})")
        self._apply_retro_identity(tid, track, p, pending,
                                   win_pid, win_name, "reid", win_max,
                                   None, 0.0, "回溯改判")

    def _apply_retro_identity(self, tid, track, p, pending,
                              person_id, person_name, source, score,
                              best_emb, best_det, tag):
        """回溯命中：UPDATE access_records + 卡片事件对象 + 轨迹身份 + 高分自举。"""
        try:
            person_db.update_access_record_identity(p["record_id"], person_id, person_name)
        except Exception as e:
            print(f"[Tracker] {tag}更新失败: {e}")
            return
        ev = p.get("event")
        if ev is not None:
            ev["person_id"] = person_id
            ev["person_name"] = person_name
            ev["is_stranger"] = False
            ev["confidence"] = round(score, 3)
            fusion = ev.get("fusion")
            if fusion is not None:
                fusion["source"] = source
                if source == "face":
                    fusion["face"] = round(score, 3)
                elif source == "reid":
                    fusion["reid"] = round(score, 3)
        print(f"[Tracker] Track#{tid} {tag}: {person_name} "
              f"sim={score:.2f} (record#{p['record_id']}, {source})")
        track["name"] = person_name
        track["person_id"] = person_id
        track["identity_source"] = source
        track["identity_score"] = round(score, 3)
        pending.remove(p)
        # 自举沿用高分护栏（face≥0.55 / reid≥0.65）
        face_confirmed = source == "face" and score >= self.harvest_threshold
        reid_confirmed = source == "reid" and score >= self.reid_id_threshold
        if face_confirmed or reid_confirmed:
            self._harvest_track_samples(
                person_id, tid,
                best_emb if face_confirmed else None,
                best_det, None, p.get("direction"))

    _REID_SAMPLE_PHOTO_KEEP = 200000  # reid_samples 照片磁盘上限（v4.28）

    def _cap_reid_sample_photos(self, fdir):
        """reid_samples 目录照片超上限时按文件名（时间序）删最旧"""
        try:
            files = sorted(os.listdir(fdir))
            excess = len(files) - self._REID_SAMPLE_PHOTO_KEEP
            for old in files[:max(0, excess)]:
                os.remove(os.path.join(fdir, old))
        except Exception:
            pass

    def _harvest_track_samples(self, person_id, tid, face_emb, face_det, photo_path,
                               direction=None, reid_photo_path=None):
        """跨越事件身份确认后，立即把人脸 + ReID + Pose 签名写入图库（替代原门禁绑定自举）

        防污染护栏：
        - 该 person_id 必须在 known_persons 中有主人脸特征，
          否则不写入 ReID/Pose 样本，避免无主脸人员被错误标注后
          持续污染图库。
        - ReID 样本入库前逐条比对：更像他人则丢弃。
        """
        try:
            # 检查该人员是否有主人脸特征（防污染护栏）
            person = person_db.get_person_by_id(person_id)
            if not person or not person.get("face_embedding"):
                print(f"[Tracker] 自举拦截: person_id={person_id} 无主脸特征，跳过所有样本自举")
                return

            if face_emb is not None:
                if person_db.store_sample_dedup(
                        person_id, face_emb, det_score=face_det,
                        source="auto_cross", photo_path=photo_path,
                        sample_type="face"):
                    if self.face_recognizer:
                        self.face_recognizer.invalidate_gallery()
                    print(f"[Tracker] 自举人脸样本: person_id={person_id} det={face_det:.2f}")
            if self.reid_recognizer is not None:
                # v4.27: 按跨越方向标注来源（auto_cross_enter/exit），
                # 供正背配对数据集（embedding 翻译器训练）使用
                reid_source = f"auto_cross_{direction}" if direction else "auto_cross"
                added = 0
                for emb in self.get_reid_samples(tid)[-30:]:
                    # 防污染：该样本更像他人则丢弃
                    m = self.reid_recognizer.match(emb)
                    if m and m[0] != person_id:
                        continue
                    # 质量分（v4.18）：命中图库用匹配分，未命中给中性默认，
                    # 配额淘汰时优先保留高质样本（此前恒为 0，退化为纯按新旧淘汰）
                    quality = m[2] if m else 0.5
                    if person_db.store_sample_dedup(
                            person_id, emb, det_score=quality,
                            source=reid_source, sample_type="reid",
                            # v4.28: 回链事件时人体裁剪图（同一事件 ≤5 条共用一张，
                            # 均来自同一 track 同一穿着，近似可溯源）
                            photo_path=reid_photo_path):
                        added += 1
                    if added >= 5:
                        break
                if added:
                    print(f"[Tracker] 自举ReID样本: person_id={person_id} +{added}")
            # Pose 签名：弱特征，身份已被 face/reid 确认时顺带入库
            track = self.tracks.get(tid)
            if track and track.get("pose_samples"):
                added = 0
                for vec, quality in track["pose_samples"]:
                    if person_db.store_sample_dedup(
                            person_id, vec, det_score=quality / 17.0,
                            source="auto_cross", sample_type="pose"):
                        added += 1
                    if added >= 3:
                        break
                if added:
                    print(f"[Tracker] 自举Pose签名: person_id={person_id} +{added}")
        except Exception as e:
            print(f"[Tracker] 样本自举异常: {e}")

    def _harvest_gait_sample(self, person_id, gait_emb):
        """步态样本自举：仅在人脸已识别且正面进入时入库。

        同样执行防污染护栏：该 person_id 必须有主人脸特征。
        """
        try:
            person = person_db.get_person_by_id(person_id)
            if not person or not person.get("face_embedding"):
                print(f"[Tracker] 步态自举拦截: person_id={person_id} 无主脸特征")
                return False
            if gait_emb is None or gait_emb.ndim != 1:
                return False
            ok = person_db.store_sample_dedup(
                person_id, gait_emb, det_score=0.0,
                source="auto_cross", sample_type="gait",
                max_keep=person_db.MAX_AUTO_GAIT_SAMPLES)
            if ok:
                print(f"[Tracker] 自举步态样本: person_id={person_id}")
            return ok
        except Exception as e:
            print(f"[Tracker] 步态样本自举异常: {e}")
            return False

    def _cleanup_tracks(self):
        now = time.time()
        expired = [tid for tid, t in self.tracks.items()
                   if now - t["last_seen"] > self.track_timeout]
        for tid in expired:
            del self.tracks[tid]

    # ============================================================
    # 主帧叠加
    # ============================================================
    _OV_FONT_PATHS = [
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",  # 文泉驿正黑（生产服务器已装）
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ]

    def _get_ov_font(self):
        """叠加用中文字体懒加载（cv2.putText 无法渲染中文）"""
        if not _PIL_OK:
            return None
        if self._ov_font is None:
            for p in self._OV_FONT_PATHS:
                if os.path.isfile(p):
                    try:
                        self._ov_font = ImageFont.truetype(p, 40)
                        break
                    except Exception:
                        continue
            if self._ov_font is None:
                try:
                    self._ov_font = ImageFont.load_default()
                except Exception:
                    return None
        return self._ov_font

    def _update_overlay_ids(self):
        """刷新各轨迹的 face/reid 最近邻分数（纯余弦点积，无推理）"""
        for tid, track in self.tracks.items():
            face_best = None
            if self.face_recognizer is not None:
                for emb, _ in track.get("face_samples", []):
                    try:
                        m = self.face_recognizer.best_sim(emb)
                    except Exception:
                        continue
                    if m and (face_best is None or m[2] > face_best[2]):
                        face_best = m
            track["ov_face"] = (face_best[1], face_best[2]) if face_best else None
            reid_best = None
            if self.reid_recognizer is not None:
                for emb in list(track.get("reid_samples", []))[-10:]:
                    try:
                        m = self.reid_recognizer.best_sim(emb)
                    except Exception:
                        continue
                    if m and (reid_best is None or m[2] > reid_best[2]):
                        reid_best = m
            track["ov_reid"] = (reid_best[1], reid_best[2]) if reid_best else None

    def _draw_overlay_ids(self, frame):
        """PIL 绘制人体框上方的 F/R 大字身份行（达阈值绿色，未达橙色）"""
        font = self._get_ov_font()
        if font is None:
            return frame
        img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(img)
        sx, sy = self._scale_x, self._scale_y
        line_h = 48
        for tid, track in self.tracks.items():
            lines = []
            fv = track.get("ov_face")
            if fv:
                lines.append((f"F {fv[0]} {fv[1]:.2f}",
                              (0, 230, 100) if fv[1] >= 0.42 else (255, 170, 40)))
            rv = track.get("ov_reid")
            if rv:
                lines.append((f"R {rv[0]} {rv[1]:.2f}",
                              (0, 230, 100) if rv[1] >= 0.55 else (255, 170, 40)))
            if not lines:
                continue
            x, y, bw, bh = track["bbox"]
            ox, oy = int(x * sx), int(y * sy)
            ty = oy - line_h * len(lines) - 4
            if ty < 0:
                ty = oy + 4  # 顶部越界则放框内
            for text, color in lines:
                tw = int(draw.textlength(text, font=font))
                draw.rectangle([ox - 2, ty - 2, ox + tw + 8, ty + line_h - 6],
                               fill=(10, 14, 22))
                draw.text((ox + 3, ty), text, font=font, fill=color)
                ty += line_h
        return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)

    def overlay_bodies(self, frame):
        """主帧叠加：人体框 + 彩色轨迹 + 方向箭头 + 门线"""
        h, w = frame.shape[:2]
        sx, sy = self._scale_x, self._scale_y

        # 门线
        pt1, pt2 = self._door_line_endpoints(w, h)
        cv2.line(frame, pt1, pt2, (0, 255, 255), 1, cv2.LINE_AA)

        for tid, track in self.tracks.items():
            x, y, bw, bh = track["bbox"]
            ox, oy = int(x * sx), int(y * sy)
            ow, oh = int(bw * sx), int(bh * sy)
            color = track["color"]

            # 人体框
            cv2.rectangle(frame, (ox, oy), (ox + ow, oy + oh), color, 2)

            # 彩色轨迹
            path = track["path"]
            if len(path) >= 2:
                pts = np.array([(int(px * sx), int(py * sy)) for px, py in path], np.int32)
                for i in range(1, len(pts)):
                    alpha = i / len(pts)
                    c = tuple(int(v * alpha) for v in color)
                    cv2.line(frame, tuple(pts[i - 1]), tuple(pts[i]), c, 2, cv2.LINE_AA)

            # 质心
            cx = ox + ow // 2
            cy = oy + oh // 2
            cv2.circle(frame, (cx, cy), 4, color, -1)

            # 方向箭头
            direction = track.get("direction")
            if direction:
                arrow_color = (0, 255, 100) if direction == "enter" else (0, 100, 255)
                if direction == "enter":
                    cv2.arrowedLine(frame, (cx, cy - 20), (cx, cy + 20),
                                    arrow_color, 2, tipLength=0.4)
                else:
                    cv2.arrowedLine(frame, (cx, cy + 20), (cx, cy - 20),
                                    arrow_color, 2, tipLength=0.4)

        # F/R 大字身份行（v4.25）：分数每 overlay_id_interval 帧刷新一次，逐帧 PIL 绘制
        self._ov_tick += 1
        if self._ov_tick % self.overlay_id_interval == 0:
            self._update_overlay_ids()
        frame = self._draw_overlay_ids(frame)

        return frame

    # ============================================================
    # Debug 帧生成（3路）
    # ============================================================
    def generate_debug_frame(self, frame):
        """Debug 流1：门线区域着色 + 轨迹 + 参数面板"""
        h, w = frame.shape[:2]
        sx, sy = self._scale_x, self._scale_y
        debug = frame.copy()

        x_start = int(w * self._line_start_x_ratio)
        y_left = int(self._door_line_y(x_start, w, h))
        y_right = int(self._door_line_y(w, w, h))
        zone_margin = int(h * self.cross_zone_margin)

        # 区域着色
        overlay = debug.copy()
        pts_out = np.array([(x_start, 0), (w, 0), (w, y_right - zone_margin),
                            (x_start, y_left - zone_margin)], np.int32)
        cv2.fillPoly(overlay, [pts_out], (255, 100, 0))
        pts_in = np.array([(x_start, y_left + zone_margin), (w, y_right + zone_margin),
                           (w, h), (x_start, h)], np.int32)
        cv2.fillPoly(overlay, [pts_in], (0, 150, 0))
        pts_mid = np.array([(x_start, y_left - zone_margin), (w, y_right - zone_margin),
                            (w, y_right + zone_margin), (x_start, y_left + zone_margin)], np.int32)
        cv2.fillPoly(overlay, [pts_mid], (0, 255, 255))
        debug = cv2.addWeighted(overlay, 0.15, debug, 0.85, 0)

        # 区域标签
        _dtext(debug, "OUTSIDE", (x_start + 5, 30), 0.5, (255, 150, 50))
        _dtext(debug, "INSIDE", (x_start + 5, h - 15), 0.5, (0, 200, 50))

        # 门线
        cv2.line(debug, (x_start, y_left), (w, y_right), (0, 255, 255), 3, cv2.LINE_AA)
        cv2.line(debug, (x_start, y_left - zone_margin), (w, y_right - zone_margin),
                 (255, 100, 0), 1, cv2.LINE_AA)
        cv2.line(debug, (x_start, y_left + zone_margin), (w, y_right + zone_margin),
                 (0, 150, 0), 1, cv2.LINE_AA)

        # 轨迹 + 框
        for tid, track in self.tracks.items():
            x, y, bw, bh = track["bbox"]
            ox, oy = int(x * sx), int(y * sy)
            ow, oh = int(bw * sx), int(bh * sy)
            color = track["color"]
            zone_state = track.get("zone", "?")

            cv2.rectangle(debug, (ox, oy), (ox + ow, oy + oh), color, 2)
            label = f"#{tid} [{zone_state}]"
            if track.get("direction"):
                label += f" {track['direction']}"
            _dtext(debug, label, (ox, oy - 8), 0.4, color)

            # 彩色轨迹
            path = track["path"]
            if len(path) >= 2:
                pts = np.array([(int(px * sx), int(py * sy)) for px, py in path], np.int32)
                for i in range(1, len(pts)):
                    alpha = i / len(pts)
                    c = tuple(int(v * alpha) for v in color)
                    cv2.line(debug, tuple(pts[i - 1]), tuple(pts[i]), c, 2, cv2.LINE_AA)

            cx, cy = int(track["centroid"][0] * sx), int(track["centroid"][1] * sy)
            cv2.circle(debug, (cx, cy), 5, color, -1)

        # 参数面板
        panel = [
            f"door_line_ratio: {self.door_line_ratio:.3f}",
            f"angle: {self.door_line_angle}deg",
            f"zone_margin: {self.cross_zone_margin:.2f}",
            f"detect_interval: {self.detect_interval}",
            f"active_tracks: {len(self.tracks)}",
        ]
        line_h = int(18 * DEBUG_FONT_SCALE * 0.6)
        py = int(15 * DEBUG_FONT_SCALE * 0.6)
        for line in panel:
            _dtext(debug, line, (w - int(260 * DEBUG_FONT_SCALE * 0.6), py), 0.4, (200, 200, 200))
            py += line_h

        _dtext(debug, "DEBUG 1: Door Line + Tracker", (10, h - 30), 0.5, (0, 255, 255))
        return debug

    def generate_body_debug_frame(self, frame):
        """Debug 流2：YOLO 人体框 + 彩色质心轨迹（暗化实际画面）"""
        h, w = frame.shape[:2]
        sx, sy = self._scale_x, self._scale_y
        # 暗化实际画面作为背景（而非纯黑）
        debug = cv2.addWeighted(frame, 0.3, np.zeros_like(frame), 0.7, 0)

        # 门线
        pt1, pt2 = self._door_line_endpoints(w, h)
        cv2.line(debug, pt1, pt2, (0, 200, 255), 1, cv2.LINE_AA)

        for tid, track in self.tracks.items():
            x, y, bw, bh = track["bbox"]
            ox, oy = int(x * sx), int(y * sy)
            ow, oh = int(bw * sx), int(bh * sy)
            color = track["color"]

            # 彩色轨迹（渐隐）
            path = track["path"]
            if len(path) >= 2:
                pts = np.array([(int(px * sx), int(py * sy)) for px, py in path], np.int32)
                for i in range(1, len(pts)):
                    alpha = i / len(pts)
                    c = tuple(int(v * alpha) for v in color)
                    cv2.line(debug, tuple(pts[i - 1]), tuple(pts[i]), c, 2, cv2.LINE_AA)

            # 质心（大圆 + 光环）
            cx, cy = int(track["centroid"][0] * sx), int(track["centroid"][1] * sy)
            cv2.circle(debug, (cx, cy), 6, color, -1)
            cv2.circle(debug, (cx, cy), 12, color, 1)

            # 人体框
            cv2.rectangle(debug, (ox, oy), (ox + ow, oy + oh), color, 2)
            label = track.get("name") or f"#{tid}"
            conf = track.get("conf", 0)
            _dtext(debug, f"{label} {conf:.0%}", (ox, oy - 8), 0.45, color)

            # 步态识别分数 + 自举状态（跨越后显示）
            gait_score = track.get("gait_score")
            gait_harvested = track.get("gait_harvested", False)
            if gait_score is not None:
                gait_text = f"gait:{gait_score:.2f}"
                if gait_harvested:
                    gait_text += " H"
                _dtext(debug, gait_text, (ox, oy + oh + 18), 0.38,
                       (0, 255, 100) if gait_harvested else (0, 200, 255))

        _dtext(debug, "DEBUG 2: YOLO Body + Trajectory", (10, 30), 0.5, (0, 200, 255))
        _dtext(debug, f"Tracks: {len(self.tracks)}", (10, 60), 0.4, (150, 150, 150))
        if not self.tracks:
            _dtext(debug, "No persons detected", (w // 2 - 100, h // 2), 0.6, (80, 80, 80))
        return debug

    def generate_face_debug_frame(self, frame):
        """Debug 流3：InsightFace 人脸识别叠加"""
        h, w = frame.shape[:2]
        debug = frame.copy()

        if self._last_face_results and self.face_recognizer:
            debug = self.face_recognizer.draw_overlay(debug, self._last_face_results)

        _dtext(debug, "DEBUG 3: InsightFace", (10, 30), 0.5, (0, 200, 255))
        n_faces = len(self._last_face_results) if self._last_face_results else 0
        _dtext(debug, f"Faces: {n_faces}", (10, 60), 0.4, (150, 150, 150))
        model_ok = self.face_recognizer and self.face_recognizer.ready
        _dtext(debug, f"Model: {'READY' if model_ok else 'LOADING'}", (10, 84), 0.35, (100, 200, 100))
        return debug

    def run_face_detection(self, frame):
        """对当前帧运行人脸检测（供 debug 流3 使用，独立于跨越事件）"""
        if self.face_recognizer is None:
            self._last_face_results = []
            return
        try:
            self._last_face_results = self.face_recognizer.recognize(frame)
        except Exception:
            self._last_face_results = []

    # ============================================================
    # 实时识别（供前端识别卡）
    # ============================================================
    def run_live_detection(self, frame):
        """运行人脸+姿态+进出推测，存储到 _live_detection"""
        ld = self._live_detection
        ld["timestamp"] = datetime.now().strftime("%H:%M:%S")

        # ---- 人脸（保留上一个识别到的人，无人脸时不清空）----
        if self.face_recognizer:
            try:
                faces = self.face_recognizer.recognize(frame)
                if faces:
                    best = max(faces, key=lambda f: f["det_score"])
                    ld["name"] = best["name"]
                    ld["person_id"] = best["person_id"]
                    ld["similarity"] = best.get("similarity")
                    ld["det_score"] = best["det_score"]
                    ld["face_bbox"] = best["bbox"]
                    face_jpeg = self.face_recognizer.crop_face(frame, best["bbox"])
                    if face_jpeg:
                        ld["face_jpeg"] = face_jpeg
                    ld["face_last_seen"] = datetime.now().strftime("%H:%M:%S")
                    ld["face_live"] = True
                else:
                    # 无人脸：标记为非实时，但保留上次识别的身份与照片
                    ld["face_live"] = False
            except Exception:
                pass

        # ---- 姿态 ----
        if self._ensure_yolo_pose():
            try:
                results = self._yolo_pose(frame, conf=0.4, verbose=False)
                best_kp = 0
                best_desc = ""
                for r in results:
                    if r.keypoints is None:
                        continue
                    for kps in r.keypoints:
                        conf = kps.conf[0].tolist() if kps.conf is not None else [0] * 17
                        cnt = sum(1 for c in conf if c > 0.3)
                        if cnt > best_kp:
                            best_kp = cnt
                            best_desc = self._describe_pose(conf, kps.xy[0].tolist())
                ld["pose_kp_count"] = best_kp
                ld["pose_desc"] = best_desc
            except Exception:
                pass

        # ---- 进出推测（取最活跃轨迹）----
        if self.tracks:
            # 选最近更新的轨迹
            active = max(self.tracks.values(), key=lambda t: t["last_seen"])
            ld["zone"] = active.get("zone")
            ld["direction"] = active.get("direction")
            ld["track_id"] = next(
                (tid for tid, t in self.tracks.items() if t is active), None
            )
        else:
            ld["zone"] = None
            ld["direction"] = None
            ld["track_id"] = None

    @staticmethod
    def _describe_pose(conf, xy):
        """根据关键点生成姿态描述"""
        visible = [i for i, c in enumerate(conf) if c > 0.3]
        if len(visible) < 5:
            return "部分可见"
        # 手腕高于肩膀 → 举手
        l_wrist, r_wrist = 9, 10
        l_sho, r_sho = 5, 6
        hands_up = False
        if l_wrist in visible and l_sho in visible and xy[l_wrist][1] < xy[l_sho][1] - 20:
            hands_up = True
        if r_wrist in visible and r_sho in visible and xy[r_wrist][1] < xy[r_sho][1] - 20:
            hands_up = True
        if hands_up:
            return "举手"
        # 臀部接近脚踝 → 蹲下
        l_hip, l_ank = 11, 15
        r_hip, r_ank = 12, 16
        if l_hip in visible and l_ank in visible:
            if abs(xy[l_hip][1] - xy[l_ank][1]) < 60:
                return "蹲下"
        if r_hip in visible and r_ank in visible:
            if abs(xy[r_hip][1] - xy[r_ank][1]) < 60:
                return "蹲下"
        # 膝盖弯曲角度大 → 行走
        l_kne = 13
        if l_hip in visible and l_kne in visible and l_ank in visible:
            hip_y, kne_y, ank_y = xy[l_hip][1], xy[l_kne][1], xy[l_ank][1]
            if kne_y < (hip_y + ank_y) / 2 - 15:
                return "行走"
        return "站立"

    def get_live_detection(self):
        """返回实时识别数据（不含 face_jpeg）"""
        ld = self._live_detection
        return {
            "name": ld["name"],
            "person_id": ld["person_id"],
            "similarity": ld["similarity"],
            "det_score": ld["det_score"],
            "has_face": ld["face_jpeg"] is not None,
            "face_live": ld["face_live"],
            "face_last_seen": ld["face_last_seen"],
            "pose_kp_count": ld["pose_kp_count"],
            "pose_desc": ld["pose_desc"],
            "direction": ld["direction"],
            "zone": ld["zone"],
            "track_id": ld["track_id"],
            "timestamp": ld["timestamp"],
        }

    def get_live_face_jpeg(self):
        """返回最新人脸裁剪 JPEG bytes"""
        return self._live_detection.get("face_jpeg")

    # ============================================================
    # Pose 骨骼检测
    # ============================================================
    def generate_pose_debug_frame(self, frame):
        """Debug 流4：YOLO11-pose 人体骨骼 + 门线人数 + 跨越事件（文字×6）"""
        h, w = frame.shape[:2]
        debug = cv2.addWeighted(frame, 0.4, np.zeros_like(frame), 0.6, 0)
        # 本面板文字倍率（6x = 基础 2x × P4=3）
        P4 = 3.0

        # ---- 画实际门线 + 内外人数 ----
        pt1, pt2 = self._door_line_endpoints(w, h)
        cv2.line(debug, pt1, pt2, (0, 255, 255), 2, cv2.LINE_AA)

        outside_count = sum(1 for t in self.tracks.values()
                          if t.get("zone") == "outside")
        inside_count = sum(1 for t in self.tracks.values()
                         if t.get("zone") == "inside")
        middle_count = sum(1 for t in self.tracks.values()
                         if t.get("zone") == "middle")

        lx = int(5 * P4)  # 左边界
        # 顶栏：标题 + 内外人数（同一字号，纵向排列）
        ty = int(15 * P4)  # 第一行基线
        row_h = int(16 * P4)
        _dtext(debug, "DEBUG 4: Skeleton + Door Line", (lx, ty), 0.5 * P4, (0, 200, 255))
        ty += row_h
        _dtext(debug, f"OUTSIDE: {outside_count}", (lx, ty), 0.5 * P4, (255, 150, 50))
        ty += row_h
        _dtext(debug, f"INSIDE:  {inside_count}", (lx, ty), 0.5 * P4, (0, 200, 50))
        if middle_count > 0:
            ty += row_h
            _dtext(debug, f"CROSSING: {middle_count}", (lx, ty), 0.5 * P4, (0, 255, 255))

        # 跨越事件（底部，最近 3 条）
        recent = list(self.recent_events)[-3:]
        line_h = int(18 * P4)   # 行高
        ey = h - int(6 * P4)    # 底边距
        if recent:
            _dtext(debug, "Cross events:", (lx, ey - line_h * 3 - int(5 * P4)), 0.4 * P4, (255, 200, 100))
            for ev in reversed(recent):
                direction = ev.get("direction", "?")
                name = ev.get("person_name", "?")
                ev_color = (0, 255, 100) if direction == "enter" else (0, 100, 255)
                arrow = "ENTER" if direction == "enter" else "EXIT"
                _dtext(debug, f"{arrow} {name}", (lx, ey), 0.4 * P4, ev_color)
                ey -= line_h
        else:
            _dtext(debug, "No cross events yet", (lx, ey), 0.4 * P4, (100, 100, 100))

        if self._ensure_yolo_pose():
            try:
                results = self._yolo_pose(frame, conf=0.4, verbose=False)
                for r in results:
                    if r.keypoints is None:
                        continue
                    for kps in r.keypoints:
                        xy = kps.xy[0].tolist()      # [[x,y], ...] 17个点
                        conf = kps.conf[0].tolist() if kps.conf is not None else [0] * 17
                        # 画骨骼连线
                        for i, (a, b) in enumerate(_SKELETON):
                            if conf[a] > 0.3 and conf[b] > 0.3:
                                pa = (int(xy[a][0]), int(xy[a][1]))
                                pb = (int(xy[b][0]), int(xy[b][1]))
                                cv2.line(debug, pa, pb, _SKELETON_COLORS[i], 2, cv2.LINE_AA)
                        # 画关键点
                        for j, (x, y) in enumerate(xy):
                            if conf[j] > 0.3:
                                cv2.circle(debug, (int(x), int(y)), 3, (0, 255, 255), -1)
            except Exception as e:
                _dtext(debug, f"Pose error: {e}", (lx, h - int(3 * P4)), 0.35 * P4, (0, 0, 255))

        return debug

    # ============================================================
    # 四画面合成 Debug + 单面板
    # ============================================================
    def generate_debug_panel(self, frame, panel, door_detector=None):
        """生成单个调试面板（full 分辨率）。panel: door/face/body/pose"""
        if panel == "door":
            p = self.generate_debug_frame(frame)
            if door_detector:
                p = door_detector.draw_rois(p)  # 门扇/门缝 ROI 画在门面板内
            return p
        elif panel == "face":
            return self.generate_face_debug_frame(frame)
        elif panel == "body":
            return self.generate_body_debug_frame(frame)
        elif panel == "pose":
            return self.generate_pose_debug_frame(frame)
        return self.generate_debug_frame(frame)

    def generate_combined_debug_frame(self, frame, door_detector=None):
        """2×2 四画面：门线 | 人脸 | 人体 | 骨骼"""
        h, w = frame.shape[:2]
        pw, ph = w // 2, h // 2

        # 生成四个子画面（门 ROI 画在门面板内）
        p1 = self.generate_debug_panel(frame, "door", door_detector)
        p2 = self.generate_debug_panel(frame, "face", door_detector)
        p3 = self.generate_debug_panel(frame, "body", door_detector)
        p4 = self.generate_debug_panel(frame, "pose", door_detector)

        # 缩放到子画面尺寸
        def _resize(p):
            return cv2.resize(p, (pw, ph), interpolation=cv2.INTER_AREA)

        p1, p2, p3, p4 = _resize(p1), _resize(p2), _resize(p3), _resize(p4)

        # 拼接 2×2
        top = np.hstack([p1, p2])
        bottom = np.hstack([p3, p4])
        combined = np.vstack([top, bottom])

        # 分隔线
        cv2.line(combined, (pw, 0), (pw, h), (0, 200, 255), 2)
        cv2.line(combined, (0, ph), (w, ph), (0, 200, 255), 2)

        # 中央标题
        _dtext(combined, "4-IN-1 DEBUG", (pw - 60, ph - 8), 0.45, (0, 200, 255))
        return combined

    # ============================================================
    # 查询接口
    # ============================================================
    def get_tracked_persons(self):
        result = []
        for tid, track in self.tracks.items():
            x, y, bw, bh = track["bbox"]
            result.append({
                "track_id": tid,
                "person_id": track.get("person_id"),
                "person_name": track.get("name") or f"人员#{tid}",
                "bbox": [int(x), int(y), int(bw), int(bh)],
                "direction": track.get("direction"),
                "zone": track.get("zone"),
                "is_stranger": track.get("person_id") is None,
            })
        return result

    def get_recent_events(self):
        return list(self.recent_events)

    def get_recent_recognitions(self, limit=3):
        """最近若干条带人脸+姿态+方向+融合分数的识别记录。"""
        events = list(self.recent_events)[-limit:][::-1]
        out = []
        for ev in events:
            tid = ev.get("track_id")
            track = self.tracks.get(tid) if tid is not None else None
            # v4.24：身份字段一律用事件冻结值（track 活体值仅在老事件缺 fusion 时兜底），
            # 避免同一轨迹再次跨越后旧卡片混显新事件的分数/来源
            fusion = ev.get("fusion") or (track.get("fusion") if track else None) or {
                "door": 0.0, "face": float(ev.get("confidence", 0.0) or 0.0),
                "reid": 0.0, "gait": 0.0, "pose": 0.0,
                "score": float(ev.get("confidence", 0.0) or 0.0),
                "source": "unknown",
            }
            out.append({
                "id": ev.get("id"),
                "track_id": tid,
                "name": ev.get("person_name") or (track.get("name") if track else None),
                "person_id": ev.get("person_id") or (track.get("person_id") if track else None),
                "is_stranger": ev.get("is_stranger", track is None or track.get("person_id") is None),
                "face_photo": ev.get("face_photo"),
                "direction": ev.get("direction"),
                "zone": ev.get("zone"),
                "pose_desc": track.get("pose_desc") if track else None,
                "pose_kp_count": track.get("pose_kp_count") if track else 0,
                "identity_source": fusion.get("source", "unknown"),
                "identity_score": float(ev.get("confidence", 0.0) or 0.0),
                "fusion": fusion,
                "timestamp": ev.get("timestamp"),
            })
        return out

    def _track_reid_max_sim(self, track_id, person_id):
        """当前轨迹最近 Re-ID 样本与目标 person_id 的最大相似度。"""
        if person_id is None or self.reid_recognizer is None:
            return 0.0
        samples = self.get_reid_samples(track_id)
        if not samples:
            return 0.0
        best = 0.0
        for emb in samples[-10:]:
            match = self.reid_recognizer.match(emb)
            if match and match[0] == person_id:
                if match[2] > best:
                    best = float(match[2])
        return best

    def get_reid_samples(self, track_id):
        """获取当前轨迹期间采集的 Re-ID embedding。"""
        track = self.tracks.get(track_id)
        return list(track.get("reid_samples", [])) if track else []
