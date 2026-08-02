#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""NVR 录像 ReID 标注验收视频

在服务器 192.168.0.77 上运行:
  cd /opt/hik_control/backend
  # 1) 随机下载一段录像（早上 08:50-09:10 或下午 17:28-17:33）
  .venv/bin/python3 /opt/hik_control/training/annotate_video_reid.py --download
  # 2) 或指定已有录像
  .venv/bin/python3 /opt/hik_control/training/annotate_video_reid.py \
      --video /opt/hik_control/finetune_data/videos/CH3_xxx.mp4 \
      --onnx  /opt/hik_control/finetune_data/sbs_runs/_export/sbs_r50_ibn_ft.onnx \
      --threshold 0.60

输出标注视频到 /opt/hik_control/finetune_data/acceptance/，
人名 + 相似度大字叠加（文泉驿字体），未命中标"陌生人"。
"""
import os, sys, glob, random, argparse, subprocess
from datetime import date, datetime, timedelta

import cv2
import numpy as np

# ============================================================
NVR_IP, NVR_USER, NVR_PASS = "192.168.0.29", "admin", "asdASD321"
TRACK_ID = 301                      # CH3 前台
DATA_DIR    = "/opt/hik_control/finetune_data/labeled_reid"
VIDEO_DIR   = "/opt/hik_control/finetune_data/videos"
OUT_DIR     = "/opt/hik_control/finetune_data/acceptance"
YOLO_PATH   = "/opt/hik_control/backend/yolov8n.pt"
FONT_PATH   = "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"
IMG_H, IMG_W = 384, 128
MEAN = [0.485, 0.456, 0.406]
STD  = [0.229, 0.224, 0.225]
YOLO_CONF   = 0.4
MIN_BODY_H  = 120
EMBED_EVERY = 3        # 每 N 帧提一次特征
IOU_TH      = 0.3
SPLIT_SEED  = 42
# ============================================================


# ── 录像下载 ─────────────────────────────────────────────────

def get_workdays(n=5):
    days, d = [], date.today()
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    return days


def download_random_clip():
    """随机选最近一个工作日 + 随机时间窗，RTSP 回放下载片段。"""
    day = random.choice(get_workdays(5))
    if random.random() < 0.5:
        # 早上 08:50-09:10 内随机起点，4 分钟
        start_min = random.randint(0, 16)
        t0 = datetime(day.year, day.month, day.day, 8, 50) + timedelta(minutes=start_min)
        t1 = t0 + timedelta(minutes=4)
    else:
        # 下午 17:28-17:33
        t0 = datetime(day.year, day.month, day.day, 17, 28)
        t1 = datetime(day.year, day.month, day.day, 17, 33)
    fmt = "%Y%m%dT%H%M%SZ"
    url = (f"rtsp://{NVR_USER}:{NVR_PASS}@{NVR_IP}:554"
           f"/Streaming/tracks/{TRACK_ID}"
           f"?starttime={t0.strftime(fmt)}&endtime={t1.strftime(fmt)}")
    os.makedirs(VIDEO_DIR, exist_ok=True)
    out = os.path.join(VIDEO_DIR,
                       f"accept_{day.strftime('%Y%m%d')}_{t0.strftime('%H%M')}-{t1.strftime('%H%M')}.mp4")
    cmd = (f"ffmpeg -y -rtsp_transport tcp -i '{url}' "
           f"-c:v copy -an -t 600 '{out}'")
    print(f"[下载] {t0} ~ {t1}")
    r = subprocess.run(cmd, shell=True, capture_output=True, timeout=1800)
    if r.returncode != 0 or not os.path.isfile(out):
        print("[下载] 失败:", r.stderr.decode(errors="ignore")[-300:])
        sys.exit(1)
    print(f"[下载] {out} ({os.path.getsize(out)//1024//1024} MB)")
    return out


# ── ReID 特征（与生产预处理一致）──────────────────────────────

class OnnxReid:
    def __init__(self, onnx_path):
        import onnxruntime as ort
        self.sess = ort.InferenceSession(
            onnx_path, providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
        self.input_name = self.sess.get_inputs()[0].name

    def embed(self, bgr_crop):
        rgb = cv2.cvtColor(bgr_crop, cv2.COLOR_BGR2RGB)
        x = cv2.resize(rgb, (IMG_W, IMG_H)).astype(np.float32) / 255.0
        for c in range(3):
            x[:, :, c] = (x[:, :, c] - MEAN[c]) / STD[c]
        t = np.transpose(x, (2, 0, 1))[np.newaxis, ...].astype(np.float32)
        f = self.sess.run(None, {self.input_name: t})[0].reshape(-1)
        n = np.linalg.norm(f)
        return f / n if n > 0 else None


def build_gallery(reid):
    """labeled_reid 全部标注图片作 gallery（同评估的 train 划分）。"""
    gallery = []   # (name, emb)
    for d in sorted(os.listdir(DATA_DIR)):
        if not d.startswith("person_"):
            continue
        name = d.split("-", 1)[1] if "-" in d else d
        body = os.path.join(DATA_DIR, d, "body")
        if not os.path.isdir(body):
            continue
        for f in sorted(os.listdir(body)):
            if not f.lower().endswith(".jpg"):
                continue
            img = cv2.imread(os.path.join(body, f))
            if img is None:
                continue
            e = reid.embed(img)
            if e is not None:
                gallery.append((name, e))
    print(f"[图库] {len(gallery)} 条 embedding")
    return gallery


# ── 简易 IoU 跟踪 ─────────────────────────────────────────────

def iou(a, b):
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    if inter == 0:
        return 0.0
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua


class Track:
    __slots__ = ("bbox", "embs", "label", "sim", "miss", "tid")

    def __init__(self, tid, bbox):
        self.tid = tid
        self.bbox = bbox
        self.embs = []
        self.label, self.sim = None, 0.0
        self.miss = 0


# ── 大字标注渲染（PIL + 中文字体）──────────────────────────────

from PIL import Image, ImageDraw, ImageFont

_fonts = {}
def get_font(px):
    if px not in _fonts:
        _fonts[px] = ImageFont.truetype(FONT_PATH, px)
    return _fonts[px]


def draw_label(frame, bbox, text, color):
    """在人体框上方画大字标签（半透明底色块 + 中文）。字号按画面高度。"""
    h, w = frame.shape[:2]
    font = get_font(max(28, h // 22))
    pil = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(pil, "RGBA")
    x1, y1, x2, y2 = [int(v) for v in bbox]
    tw = draw.textlength(text, font=font)
    th = font.size + 12
    tx = min(max(0, x1), max(0, w - int(tw) - 16))
    ty = max(0, y1 - th - 8)
    draw.rectangle([tx, ty, tx + tw + 16, ty + th], fill=(0, 0, 0, 140))
    draw.text((tx + 8, ty + 4), text, font=font,
              fill=(color[2], color[1], color[0], 255))
    draw.rectangle([x1, y1, x2, y2],
                   outline=(color[2], color[1], color[0], 255), width=4)
    return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)


# ── 主流程 ────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--download", action="store_true", help="随机下载一段 NVR 录像")
    ap.add_argument("--video", type=str, default=None)
    ap.add_argument("--onnx", type=str, required=True)
    ap.add_argument("--threshold", type=float, default=0.60)
    ap.add_argument("--max-frames", type=int, default=0, help="调试用，限制帧数")
    args = ap.parse_args()

    video = download_random_clip() if args.download or not args.video else args.video
    os.makedirs(OUT_DIR, exist_ok=True)
    out_path = os.path.join(
        OUT_DIR, os.path.basename(video).replace(".mp4", "_labeled.mp4"))

    reid = OnnxReid(args.onnx)
    gallery = build_gallery(reid)
    g_names = [g[0] for g in gallery]
    g_emb = np.stack([g[1] for g in gallery]) if gallery else np.zeros((0, 2048))

    sys.path.insert(0, "/opt/hik_control/backend")
    from ultralytics import YOLO
    yolo = YOLO(YOLO_PATH)

    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25
    W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    n_total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    print(f"[视频] {os.path.basename(video)}  {W}x{H} @{fps:.0f}fps {n_total}帧")
    writer = cv2.VideoWriter(out_path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (W, H))

    tracks, next_tid = [], 0
    fi = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        fi += 1
        if args.max_frames and fi > args.max_frames:
            break

        if fi % EMBED_EVERY == 1:
            # YOLO 检测 + 特征提取
            res = yolo(frame, verbose=False, conf=YOLO_CONF, classes=[0])
            dets = []
            for box in (res[0].boxes if res else []):
                x1, y1, x2, y2 = box.xyxy[0].tolist()
                if y2 - y1 < MIN_BODY_H:
                    continue
                dets.append([x1, y1, x2, y2])
            # 关联到已有 track
            used = set()
            for t in tracks:
                best, bi = IOU_TH, -1
                for i, d in enumerate(dets):
                    if i in used:
                        continue
                    v = iou(t.bbox, d)
                    if v > best:
                        best, bi = v, i
                if bi >= 0:
                    t.bbox = dets[bi]
                    used.add(bi)
                    t.miss = 0
                    x1, y1, x2, y2 = [int(v) for v in t.bbox]
                    crop = frame[max(0, y1):y2, max(0, x1):x2]
                    if crop.size:
                        e = reid.embed(crop)
                        if e is not None:
                            t.embs.append(e)
                            if len(t.embs) > 10:
                                t.embs.pop(0)
                else:
                    t.miss += 1
            for i, d in enumerate(dets):
                if i not in used:
                    tracks.append(Track(next_tid, d))
                    next_tid += 1
            tracks = [t for t in tracks if t.miss <= 5]
            # 更新标签（用滑窗均值 embedding）
            for t in tracks:
                if t.embs and len(g_emb):
                    m = np.mean(t.embs, axis=0)
                    m /= (np.linalg.norm(m) + 1e-9)
                    sims = g_emb @ m
                    bi = int(np.argmax(sims))
                    if sims[bi] >= args.threshold:
                        t.label, t.sim = g_names[bi], float(sims[bi])
                    else:
                        t.label, t.sim = None, float(sims[bi])

        # 渲染
        for t in tracks:
            if t.miss > 2:
                continue
            if t.label:
                color = (60, 180, 75)   # 绿：命中
                text = f"{t.label} {t.sim:.2f}"
            else:
                color = (40, 40, 230)   # 红：陌生人
                text = f"陌生人 {t.sim:.2f}" if t.embs else "陌生人"
            frame = draw_label(frame, t.bbox, text, color)

        writer.write(frame)
        if fi % 200 == 0:
            print(f"  帧 {fi}/{n_total}", flush=True)

    cap.release()
    writer.release()
    print(f"[完成] {out_path}")


if __name__ == "__main__":
    main()
