# -*- coding: utf-8 -*-
"""监督训练会话：NVR 回放直读 + 三模态识别 + 大字标注 + 样本关联入库

页面流程：选择日期+时段 → 直读 NVR RTSP 回放（不落盘）→ 逐帧
YOLO 检测/跟踪 → face/reid/gait 识别打分 → 大字标注 MJPEG 输出；
track 结束生成样本卡片，前端可对 人脸/ReID/步态 样本做人工关联入库。
"""

import os
import threading
import time
from collections import deque
from datetime import datetime

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import person_db

# ============================================================
NVR_IP, NVR_USER, NVR_PASS = "192.168.0.29", "admin", "asdASD321"
NVR_TRACK = 301                       # CH3 前台
WINDOWS = {
    "morning": ("08:50:00", "09:10:00"),
    "evening": ("17:29:30", "17:35:00"),
}
CROP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "data", "supervised_crops")
FONT_PATH = "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"

EMBED_EVERY = 3          # 每 N 帧做一次检测+识别
IOU_TH = 0.3
MIN_BODY_H = 120
TRACK_MISS_MAX = 5
GAIT_MIN_FRAMES = 20
GAIT_MAX_FRAMES = 60
SAMPLE_MAX = 60          # 样本卡片上限
READ_TIMEOUT = 10        # RTSP 读帧连续失败秒数 → 结束会话
# ============================================================


def _iou(a, b):
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    if inter == 0:
        return 0.0
    ua = ((a[2] - a[0]) * (a[3] - a[1])
          + (b[2] - b[0]) * (b[3] - b[1]) - inter)
    return inter / ua


_fonts = {}
def _font(px):
    if px not in _fonts:
        _fonts[px] = ImageFont.truetype(FONT_PATH, px)
    return _fonts[px]


def draw_label(frame, bbox, lines, color):
    """人体框上方画大字标签（半透明底 + 中文），lines 为多行文本。"""
    h, w = frame.shape[:2]
    font = _font(max(30, h // 24))
    pil = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(pil, "RGBA")
    x1, y1, x2, y2 = [int(v) for v in bbox]
    tw = max(draw.textlength(t, font=font) for t in lines)
    th = (font.size + 8) * len(lines) + 8
    tx = min(max(0, x1), max(0, w - int(tw) - 20))
    ty = max(0, y1 - th - 10)
    draw.rectangle([tx, ty, tx + tw + 20, ty + th], fill=(0, 0, 0, 150))
    for i, t in enumerate(lines):
        draw.text((tx + 10, ty + 6 + i * (font.size + 8)), t, font=font,
                  fill=(color[2], color[1], color[0], 255))
    draw.rectangle([x1, y1, x2, y2],
                   outline=(color[2], color[1], color[0], 255), width=4)
    return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)


def _best_score(recognizer, emb):
    """绕过阈值取图库最高分，返回 (person_id, name, sim)。"""
    recognizer._refresh_gallery()
    gallery = getattr(recognizer, "_gallery", None)
    if not gallery:
        return None, None, 0.0
    best = max(gallery, key=lambda x: float(np.dot(emb, x["embedding"])))
    sim = float(np.dot(emb, best["embedding"]))
    return best["person_id"], best["name"], sim


class _Track:
    __slots__ = ("tid", "bbox", "miss", "first_ts", "reid_embs",
                 "face_best", "gait_kpts", "gait_emb", "gait_seq_at",
                 "body_crop", "face_crop", "reid_crop",
                 "face_info", "reid_info", "gait_info")

    def __init__(self, tid, bbox, ts=""):
        self.tid = tid
        self.bbox = bbox
        self.miss = 0
        self.first_ts = ts
        self.reid_embs = []
        self.face_best = None          # (det_score, emb, crop)
        self.gait_kpts = deque(maxlen=GAIT_MAX_FRAMES)
        self.gait_emb = None
        self.gait_seq_at = 0
        self.body_crop = None
        self.face_crop = None
        self.reid_crop = None
        self.face_info = (None, None, 0.0)
        self.reid_info = (None, None, 0.0)
        self.gait_info = (None, None, 0.0)


class SupervisedTraining:
    """监督训练会话单例（同时只允许一个）。"""

    def __init__(self):
        self.face_recognizer = None    # 由 app.py 注入
        self.reid_recognizer = None
        self.gait_recognizer = None
        self._yolo = None
        self._yolo_pose = None
        self._lock = threading.Lock()
        self._thread = None
        self._stop = threading.Event()
        self.state = "idle"            # idle/running/done/stopped/error
        self.error = ""
        self.source_desc = ""
        self.frame_idx = 0
        self.started_at = 0.0
        self._frame_jpg = None
        self._frame_lock = threading.Lock()
        self._tracks = {}
        self._next_tid = 0
        self.samples = []              # 样本卡片（新→旧）
        self._embs = {}                # sample_id -> {kind: emb}
        self._t0_seconds = 0           # 窗口起点（秒），用于换算视频时间
        self._fps = 25.0

    # ── 模型懒加载 ────────────────────────────────────────────

    def _ensure_yolo(self):
        if self._yolo is None:
            from ultralytics import YOLO
            self._yolo = YOLO("yolov8n.pt")
        return self._yolo

    def _ensure_yolo_pose(self):
        if self._yolo_pose is None:
            from ultralytics import YOLO
            self._yolo_pose = YOLO("yolo11n-pose.pt")
        return self._yolo_pose

    # ── 会话控制 ─────────────────────────────────────────────

    @staticmethod
    def _parse_hms(s):
        """'HH:MM' 或 'HH:MM:SS' → 当日秒数，非法返回 None。"""
        if not s:
            return None
        parts = str(s).split(":")
        try:
            if len(parts) == 2:
                h, m, sec = int(parts[0]), int(parts[1]), 0
            elif len(parts) == 3:
                h, m, sec = int(parts[0]), int(parts[1]), int(parts[2])
            else:
                return None
            if not (0 <= h < 24 and 0 <= m < 60 and 0 <= sec < 60):
                return None
            return h * 3600 + m * 60 + sec
        except ValueError:
            return None

    def start(self, date_str, window, start_time=None, end_time=None):
        with self._lock:
            if self.state == "running":
                return False, "已有会话在运行"
            try:
                datetime.strptime(date_str, "%Y-%m-%d")
            except ValueError:
                return False, f"日期格式错误: {date_str}"

            if window == "custom":
                t0s = self._parse_hms(start_time)
                t1s = self._parse_hms(end_time)
                if t0s is None or t1s is None:
                    return False, "时间格式错误，需 HH:MM 或 HH:MM:SS"
                if t1s <= t0s:
                    return False, "结束时间必须晚于开始时间"
                if t1s - t0s > 2400:
                    return False, "自定义时段最长 40 分钟"
            elif window in WINDOWS:
                t0, t1 = WINDOWS[window]
                t0s = self._parse_hms(t0)
                t1s = self._parse_hms(t1)
            else:
                return False, f"未知时段: {window}"

            self._t0_seconds = t0s
            fmt = lambda s: f"{s//3600:02d}{s%3600//60:02d}{s%60:02d}"
            d = date_str.replace("-", "")
            url = (f"rtsp://{NVR_USER}:{NVR_PASS}@{NVR_IP}:554"
                   f"/Streaming/tracks/{NVR_TRACK}"
                   f"?starttime={d}T{fmt(t0s)}Z"
                   f"&endtime={d}T{fmt(t1s)}Z")
            self.state = "running"
            self.error = ""
            hm = lambda s: f"{s//3600:02d}:{s%3600//60:02d}"
            self.source_desc = f"{date_str} {hm(t0s)}-{hm(t1s)}"
            self.frame_idx = 0
            self.started_at = time.time()
            self._tracks = {}
            self._next_tid = 0
            self.samples = []
            self._embs = {}
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run, args=(url,), daemon=True)
            self._thread.start()
            return True, self.source_desc

    def stop(self):
        self._stop.set()
        with self._lock:
            if self.state == "running":
                self.state = "stopped"
        return True

    def status(self):
        with self._lock:
            return {
                "state": self.state,
                "error": self.error,
                "source_desc": self.source_desc,
                "frame_idx": self.frame_idx,
                "n_tracks": len(self._tracks),
                "n_samples": len(self.samples),
                "elapsed": round(time.time() - self.started_at, 1)
                           if self.started_at else 0,
            }

    def get_frame(self):
        with self._frame_lock:
            return self._frame_jpg

    # ── 工作线程 ─────────────────────────────────────────────

    def _run(self, url):
        os.makedirs(CROP_DIR, exist_ok=True)
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"
        cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
        if not cap.isOpened():
            with self._lock:
                self.state = "error"
                self.error = "RTSP 回放连接失败（该时段可能无录像）"
            return
        fps = cap.get(cv2.CAP_PROP_FPS)
        if fps and fps > 1:
            self._fps = fps
        last_ok = time.time()
        try:
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    if time.time() - last_ok > READ_TIMEOUT:
                        break
                    time.sleep(0.2)
                    continue
                last_ok = time.time()
                self.frame_idx += 1
                try:
                    self._process_frame(frame)
                except Exception as e:
                    print(f"[Supervised] 帧处理异常: {e}")
        finally:
            cap.release()
            # 会话结束：所有存活 track 收尾成样本卡片
            for t in list(self._tracks.values()):
                self._finalize_track(t)
            self._tracks = {}
            with self._lock:
                if self.state == "running":
                    self.state = "done"
            print(f"[Supervised] 会话结束 frames={self.frame_idx} "
                  f"samples={len(self.samples)}")

    # ── 帧处理 ───────────────────────────────────────────────

    def _process_frame(self, frame):
        h, w = frame.shape[:2]
        if self.frame_idx % EMBED_EVERY == 1:
            self._detect_and_update(frame)
        self._collect_gait(frame)   # 步态关键点全帧采集（v4.20，贴近官方全帧率序列）
        # 绘制（每帧，用最近一次 track 信息）
        for t in self._tracks.values():
            if t.miss > 2:
                continue
            name, color = self._display_name(t)
            f, r, g = t.face_info[2], t.reid_info[2], t.gait_info[2]
            lines = [name, f"F{f:.2f} R{r:.2f} G{g:.2f}"]
            frame = draw_label(frame, t.bbox, lines, color)
        ok, buf = cv2.imencode(".jpg", frame,
                               [cv2.IMWRITE_JPEG_QUALITY, 80])
        if ok:
            with self._frame_lock:
                self._frame_jpg = buf.tobytes()

    def _display_name(self, t):
        """取过阈值且分数最高的模态作为显示名。"""
        import face_recognizer as fr_mod
        import reid_recognizer as rr_mod
        import gait_recognizer as gr_mod
        cands = []
        if t.face_info[1] and t.face_info[2] >= fr_mod.MATCH_THRESHOLD:
            cands.append((t.face_info[2], t.face_info[1]))
        if t.reid_info[1] and t.reid_info[2] >= rr_mod.MATCH_THRESHOLD:
            cands.append((t.reid_info[2], t.reid_info[1]))
        if t.gait_info[1] and t.gait_info[2] >= gr_mod.MATCH_THRESHOLD:
            cands.append((t.gait_info[2], t.gait_info[1]))
        if cands:
            return max(cands)[1], (60, 180, 75)      # 绿：已识别
        return "陌生人", (40, 40, 230)                # 红：未识别

    def _detect_and_update(self, frame):
        h, w = frame.shape[:2]
        yolo = self._ensure_yolo()
        res = yolo(frame, verbose=False, conf=0.4, classes=[0])
        dets = []
        for box in (res[0].boxes if res else []):
            x1, y1, x2, y2 = box.xyxy[0].tolist()
            if y2 - y1 >= MIN_BODY_H:
                dets.append([x1, y1, x2, y2])

        # IoU 关联到已有 track
        used = set()
        for t in list(self._tracks.values()):
            best, bi = IOU_TH, -1
            for i, d in enumerate(dets):
                if i in used:
                    continue
                v = _iou(t.bbox, d)
                if v > best:
                    best, bi = v, i
            if bi >= 0:
                t.bbox = dets[bi]
                used.add(bi)
                t.miss = 0
                self._enrich_track(t, frame)
            else:
                t.miss += 1
                if t.miss > TRACK_MISS_MAX:
                    self._finalize_track(t)
                    del self._tracks[t.tid]
        for i, d in enumerate(dets):
            if i not in used:
                vsec = self._t0_seconds + self.frame_idx / self._fps
                ts = f"{int(vsec//3600):02d}:{int(vsec%3600//60):02d}:{int(vsec%60):02d}"
                t = _Track(self._next_tid, d, ts)
                self._next_tid += 1
                self._enrich_track(t, frame)
                self._tracks[t.tid] = t

    def _enrich_track(self, t, frame):
        """对命中的 track 做三模态特征更新。"""
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = [int(v) for v in t.bbox]
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(w, x2), min(h, y2)
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return
        t.body_crop = crop

        # ReID
        if self.reid_recognizer is not None:
            emb = self.reid_recognizer.embed(crop)
            if emb is not None:
                t.reid_embs.append(emb)
                if len(t.reid_embs) > 10:
                    t.reid_embs.pop(0)
                m = np.mean(t.reid_embs, axis=0)
                m = m / (np.linalg.norm(m) + 1e-9)
                t.reid_info = _best_score(self.reid_recognizer, m)
                if t.reid_crop is None or t.reid_info[2] > 0:
                    t.reid_crop = crop

        # 人脸（人体上部 35%）
        if self.face_recognizer is not None:
            hh = y2 - y1
            head = frame[y1:y1 + int(hh * 0.35), x1:x2]
            if head.size:
                for bbox, femb, det in self.face_recognizer.detect_and_embed(head):
                    if t.face_best is None or det > t.face_best[0]:
                        fx1, fy1, fx2, fy2 = bbox
                        t.face_best = (det, femb, head[max(0, fy1):fy2, max(0, fx1):fx2])
                    t.face_info = _best_score(self.face_recognizer, femb)
                    t.face_crop = head
                    break

    def _collect_gait(self, frame):
        """每帧采集步态关键点并分配到各 track（v4.20 全帧率）。

        若 track 关键点达到下限则（定期）更新其 gait embedding 与匹配分。
        """
        if self.gait_recognizer is None or not self._tracks:
            return
        h, w = frame.shape[:2]
        try:
            pose = self._ensure_yolo_pose()
            pres = pose(frame, conf=0.4, verbose=False)
        except Exception:
            return
        for r in pres:
            if r.keypoints is None or r.boxes is None:
                continue
            for kps, pbox in zip(r.keypoints, r.boxes.xyxy.tolist()):
                pcx = (pbox[0] + pbox[2]) / 2
                pcy = (pbox[1] + pbox[3]) / 2
                # 按关键点中心归属到包含它的 track
                target = None
                for t in self._tracks.values():
                    if t.miss > 2:
                        continue
                    x1, y1, x2, y2 = t.bbox
                    if x1 <= pcx <= x2 and y1 <= pcy <= y2:
                        target = t
                        break
                if target is None:
                    continue
                conf = (kps.conf[0].tolist() if kps.conf is not None
                        else [0] * 17)
                xy = kps.xy[0].tolist()
                kn = np.array([[px / w, py / h, c]
                               for (px, py), c in zip(xy, conf)],
                              dtype=np.float32)
                target.gait_kpts.append(kn)
        # gait embedding：达到下限后每新增 25 帧（≈1s）更新一次
        for t in self._tracks.values():
            if (len(t.gait_kpts) >= GAIT_MIN_FRAMES
                    and (t.gait_emb is None
                         or len(t.gait_kpts) - t.gait_seq_at >= 25)):
                seq = np.stack(list(t.gait_kpts), axis=0).astype(np.float32)
                emb = self.gait_recognizer.embed(seq)
                if emb is not None:
                    t.gait_emb = emb
                    t.gait_seq_at = len(t.gait_kpts)
                    t.gait_info = _best_score(self.gait_recognizer, emb)

    # ── 样本卡片 ─────────────────────────────────────────────

    def _finalize_track(self, t):
        """track 结束 → 生成样本卡片（无任何有效特征的跳过）。"""
        if not t.reid_embs and t.face_best is None and t.gait_emb is None:
            return
        sid = f"{int(self.started_at)}_{t.tid}"
        os.makedirs(CROP_DIR, exist_ok=True)
        if t.body_crop is not None:
            cv2.imwrite(os.path.join(CROP_DIR, f"{sid}_body.jpg"), t.body_crop)
        if t.face_crop is not None:
            cv2.imwrite(os.path.join(CROP_DIR, f"{sid}_face.jpg"), t.face_crop)
        if t.reid_crop is not None:
            cv2.imwrite(os.path.join(CROP_DIR, f"{sid}_reid.jpg"), t.reid_crop)

        embs = {}
        if t.face_best is not None:
            embs["face"] = t.face_best[1]
        if t.reid_embs:
            m = np.mean(t.reid_embs, axis=0)
            embs["reid"] = (m / (np.linalg.norm(m) + 1e-9)).astype(np.float32)
        if t.gait_emb is not None:
            embs["gait"] = t.gait_emb
        self._embs[sid] = embs

        card = {
            "id": sid,
            "tid": t.tid,
            "ts": t.first_ts,
            "face": {"name": t.face_info[1], "sim": round(t.face_info[2], 3),
                     "det": round(t.face_best[0], 3) if t.face_best else 0},
            "reid": {"name": t.reid_info[1], "sim": round(t.reid_info[2], 3),
                     "n": len(t.reid_embs)},
            "gait": {"name": t.gait_info[1], "sim": round(t.gait_info[2], 3),
                     "n": len(t.gait_kpts)},
            "associated": {},
        }
        self.samples.insert(0, card)
        del self.samples[SAMPLE_MAX:]

    def get_samples(self):
        return list(self.samples)

    def get_photo_path(self, sample_id, kind):
        if kind not in ("body", "face", "reid"):
            return None
        p = os.path.join(CROP_DIR, f"{sample_id}_{kind}.jpg")
        return p if os.path.isfile(p) else None

    # ── 关联入库 ─────────────────────────────────────────────

    def associate(self, sample_id, kind, person_id):
        if kind not in ("face", "reid", "gait"):
            return False, f"未知样本类型: {kind}"
        emb = self._embs.get(sample_id, {}).get(kind)
        if emb is None:
            return False, "该样本无此模态特征"
        quality = 0.9  # 人工关联：高质量分，淘汰时优先保留
        stored = person_db.store_sample_dedup(
            person_id, emb, det_score=quality,
            source="supervised", sample_type=kind)
        if kind == "face" and stored and self.face_recognizer is not None:
            self.face_recognizer.invalidate_gallery()
        for card in self.samples:
            if card["id"] == sample_id:
                card["associated"][kind] = person_id
                break
        person = person_db.get_person_by_id(person_id)
        name = person.get("name", str(person_id)) if person else str(person_id)
        return True, ("已关联 " + name) if stored else "样本重复，已跳过"
