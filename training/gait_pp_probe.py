#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SkeletonGait vs SkeletonGait++ 真实数据对比探针（服务器上运行）。

处理晚间录像 → 逐轨迹收集 (关键点, 剪影) → 同人分段 vs 跨人余弦对比。
"""
import sys
sys.path.insert(0, '/opt/hik_control/backend')
import numpy as np
import cv2

VIDEO = '/opt/hik_control/finetune_data/videos/accept_20260731_1728-1733.mp4'
MAX_FRAMES = 4500

from ultralytics import YOLO
pose_model = YOLO('yolo11n-pose.pt')
seg_model = YOLO('yolov8n-seg.pt')

cap = cv2.VideoCapture(VIDEO)
H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))

tracks = {}   # tid -> {'c': (cx,cy), 'kpts': [], 'masks': []}
next_tid = 0
fi = 0
while fi < MAX_FRAMES:
    ok, frame = cap.read()
    if not ok:
        break
    fi += 1
    if fi % 3:
        continue
    seg_res = seg_model(frame, verbose=False, conf=0.4, classes=[0])
    pose_res = pose_model(frame, conf=0.4, verbose=False)

    # seg 检出 → 跟踪 + mask
    dets = []  # (tid, box, mask)
    for r in seg_res:
        if r.masks is None or r.boxes is None:
            continue
        masks = r.masks.data.cpu().numpy()
        for mi, box in enumerate(r.boxes.xyxy.tolist()):
            x1, y1, x2, y2 = box
            if y2 - y1 < 120:
                continue
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            best, bt = 250, None
            for tid, t in tracks.items():
                d = np.hypot(cx - t['c'][0], cy - t['c'][1])
                if d < best:
                    best, bt = d, tid
            if bt is None:
                bt = next_tid
                next_tid += 1
                tracks[bt] = {'c': (cx, cy), 'kpts': [], 'masks': [], 'box': box}
            tracks[bt]['c'] = (cx, cy)
            tracks[bt]['box'] = box
            m = cv2.resize(masks[mi], (W, H), interpolation=cv2.INTER_NEAREST)
            m = (m > 0.5).astype(np.uint8)
            ix1, iy1, ix2, iy2 = [int(v) for v in box]
            cm = np.zeros((H, W), dtype=np.uint8)
            cm[max(0, iy1):iy2, max(0, ix1):ix2] = m[max(0, iy1):iy2, max(0, ix1):ix2]
            dets.append((bt, box, cm))
    used = set()
    for bt, box, cm in dets:
        tracks[bt]['masks'].append(cm)
        used.add(bt)
    # pose 关键点按中心归属
    for r in pose_res:
        if r.keypoints is None or r.boxes is None:
            continue
        for kps, pbox in zip(r.keypoints, r.boxes.xyxy.tolist()):
            pcx, pcy = (pbox[0] + pbox[2]) / 2, (pbox[1] + pbox[3]) / 2
            for bt, box, cm in dets:
                if box[0] <= pcx <= box[2] and box[1] <= pcy <= box[3]:
                    conf = kps.conf[0].tolist() if kps.conf is not None else [0] * 17
                    xy = kps.xy[0].tolist()
                    kn = np.array([[px / W, py / H, c] for (px, py), c in zip(xy, conf)],
                                  dtype=np.float32)
                    tracks[bt]['kpts'].append(kn)
                    break
cap.release()

big = {k: v for k, v in tracks.items()
       if len(v['kpts']) >= 40 and len(v['masks']) >= 40}
print('有效轨迹:', {k: (len(v['kpts']), len(v['masks'])) for k, v in big.items()})

# masks 按 seg 帧频率收集，kpts 频率可能不同——按较小者截断对齐
from skeleton_gait import SkeletonGaitRecognizer
from skeleton_gait_pp import SkeletonGaitPPRecognizer
g_old = SkeletonGaitRecognizer(); g_old._ensure_model()
g_pp = SkeletonGaitPPRecognizer(); g_pp._ensure_model()

def report(name, embs):
    keys = sorted(embs)
    print(f'\n=== {name} ===')
    print('同一人两段序列:')
    for k in keys:
        e, h1, h2 = embs[k]
        print(f'  track{k}: full-h1={float(e@h1):.3f} full-h2={float(e@h2):.3f} h1-h2={float(h1@h2):.3f}')
    print('不同人:')
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            print(f'  track{keys[i]} vs track{keys[j]}: {float(embs[keys[i]][0] @ embs[keys[j]][0]):.3f}')

embs_old, embs_pp = {}, {}
for k, v in big.items():
    n = min(len(v['kpts']), len(v['masks']))
    s = np.stack(v['kpts'][:n], axis=0)
    masks = v['masks'][:n]
    half = n // 2
    e = g_old.embed(s)
    if e is not None:
        embs_old[k] = (e, g_old.embed(s[:half]), g_old.embed(s[half:]))
    e2 = g_pp.embed(s, masks)
    if e2 is not None:
        embs_pp[k] = (e2, g_pp.embed(s[:half], masks[:half]),
                      g_pp.embed(s[half:], masks[half:]))

report('SkeletonGait（骨架-only，现网）', embs_old)
report('SkeletonGait++（骨架+剪影）', embs_pp)
