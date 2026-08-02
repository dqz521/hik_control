#!/usr/bin/env python3
"""
FastReID 预训练数据集构建：NVR 录像 → 人体框 + 人脸裁剪（原图）

从 finetune_data/videos/ 的 mp4 文件中：
  1. YOLOv8n 人体检测 → 提取人体框（原始分辨率）
  2. InsightFace 人脸识别 → 自动标注 person_id
  3. 感知哈希去重（aHash）→ 丢弃高度相似的冗余帧
  4. 按 person_id-姓名 组织目录
  5. 未识别的放入 manual_body / manual_face 待人工标注

目录结构:
  finetune_data/
    person_43-邓钦之/
      body/      ← 人体框原图
      face/      ← 人脸裁剪原图
    person_1-彭理/
      body/
      face/
    ...
    manual_body/     ← 未识别人体（待人工分类到对应 person_XX-姓名/body/）
    manual_face/     ← 未识别人脸
    reid/            ← ReID 特征 JSON（按视频分文件）

用法(远端):
  cd /opt/hik_control/backend
  .venv/bin/python3 ../deploy/build_reid_dataset.py [--video CH3_20260731_0850-0910] [--dedup-thresh 8]

  --video        只处理指定视频（文件名，不含路径），省略则处理全部
  --dedup-thresh 去重汉明距离阈值（默认5，越小越严格，5≈去重率~30%）
"""

import os, sys, argparse, json
from datetime import datetime
from pathlib import Path
import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from ultralytics import YOLO

# ============================================================
INPUT_DIR    = "/opt/hik_control/finetune_data/videos"
OUTPUT_ROOT  = "/opt/hik_control/finetune_data"
MANUAL_BODY  = os.path.join(OUTPUT_ROOT, "manual_body")
MANUAL_FACE  = os.path.join(OUTPUT_ROOT, "manual_face")
REID_DIR     = os.path.join(OUTPUT_ROOT, "reid")
PERSON_DB    = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "backend", "data", "personnel.db"
)

FRAME_SKIP     = 5
MIN_BODY_H     = 80
MIN_FACE_W     = 40
JPEG_Q         = 92
FACE_MIN_SIM   = 0.50
YOLO_CONF      = 0.4
HASH_SIZE      = 16          # aHash 尺寸（16×16=256bit）
DEDUP_THRESH   = 5           # 默认汉明距离阈值
# ============================================================


def load_person_names():
    """从 personnel.db 读取 person_id → name 映射"""
    import sqlite3
    try:
        db = sqlite3.connect(PERSON_DB)
        rows = db.execute("SELECT id, name FROM known_persons").fetchall()
        db.close()
        return {r[0]: r[1] for r in rows}
    except Exception:
        return {}


def person_dir(person_id, names):
    """返回 person_{id}-{name} 目录路径"""
    name = names.get(person_id, f"unknown{person_id}")
    safe_name = name.replace("/", "_").replace("\\", "_").strip()
    return os.path.join(OUTPUT_ROOT, f"person_{person_id}-{safe_name}")


def ahash(img_bgr, size=HASH_SIZE):
    """平均哈希（aHash）"""
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    resized = cv2.resize(gray, (size, size))
    avg = resized.mean()
    return resized > avg


def hamming(h1, h2):
    """汉明距离"""
    return np.sum(h1 != h2)


def load_models():
    print("[模型] 加载 YOLOv8n-seg...")
    project_root = os.path.join(os.path.dirname(__file__), "..")
    yolo = YOLO(os.path.join(project_root, "backend", "yolov8n-seg.pt"))

    face_rec = None
    try:
        from face_recognizer import FaceRecognizer
        face_rec = FaceRecognizer()
        print("[模型] InsightFace: OK")
    except Exception as e:
        print(f"[模型] 人脸识别: 跳过 ({e})")

    reid = None
    try:
        from reid_recognizer import ReIDRecognizer
        reid = ReIDRecognizer()
        reid._ensure_model()       # 强制加载（ReIDRecognizer 是懒加载）
        if reid.ready:
            print("[模型] FastReID ONNX: OK")
        else:
            print("[模型] ReID: 模型加载失败")
    except Exception as e:
        print(f"[模型] ReID: 跳过 ({e})")

    return yolo, face_rec, reid


def process_video(video_path, yolo, face_rec, reid, names, dedup_thresh):
    fname = video_path.stem
    print(f"\n{'='*60}")
    print(f"[视频] {fname}")
    print(f"{'='*60}")

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        print("  FAIL: 无法打开")
        return

    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25
    print(f"  总帧: {total_frames}  FPS: {fps:.1f}  时长: {total_frames/fps:.0f}s")

    fc = 0
    # 去重按 person_id 分组维护已见 hash
    seen_hashes = {}          # "person_{pid}" → [h1, h2, ...]
    seen_hashes["_manual"] = []  # 未识别

    stats = {
        "body": 0, "face": 0,
        "manual_body": 0, "manual_face": 0,
        "dup_skip": 0, "reid": 0,
    }
    reid_embs = {}

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        fc += 1
        if fc % FRAME_SKIP != 0:
            continue

        h, w = frame.shape[:2]
        scale = 720 / h
        small = cv2.resize(frame, (int(w * scale), 720))
        results = yolo(small, classes=[0], conf=YOLO_CONF, verbose=False)

        for r in results:
            if r.boxes is None:
                continue
            masks_data = r.masks.data if r.masks is not None else None

            for i, box in enumerate(r.boxes):
                coords = (box.xyxy[0].cpu().numpy() / scale).astype(int)
                x1, y1, x2, y2 = coords[0], coords[1], coords[2], coords[3]
                if (y2 - y1) < MIN_BODY_H:
                    continue

                body = frame[y1:y2, x1:x2]
                if body.size == 0:
                    continue

                # ── 抠除背景（seg mask）──
                if masks_data is not None and i < len(masks_data):
                    # mask 在 small 图坐标空间，需 resize → crop → 应用到 body
                    m_raw = masks_data[i].cpu().numpy()  # [H_mask, W_mask]
                    m_raw = (m_raw * 255).astype(np.uint8)
                    # resize mask 到 small 图尺寸
                    m_small = cv2.resize(m_raw, (small.shape[1], small.shape[0]),
                                         interpolation=cv2.INTER_LINEAR)
                    # crop mask 到 bbox 区域（box 坐标也在 small 空间）
                    bx1, by1, bx2, by2 = (box.xyxy[0].cpu().numpy() / scale).astype(int)
                    sx1 = int(bx1 * scale)
                    sy1 = int(by1 * scale)
                    sx2 = int(bx2 * scale)
                    sy2 = int(by2 * scale)
                    m_crop = m_small[sy1:sy2, sx1:sx2]
                    if m_crop.size == 0:
                        continue
                    # resize mask crop 到 body 尺寸
                    m_full = cv2.resize(m_crop, (x2 - x1, y2 - y1),
                                        interpolation=cv2.INTER_LINEAR)
                    m_bin = (m_full > 127).astype(np.uint8)
                    # 形态学去噪
                    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
                    m_bin = cv2.morphologyEx(m_bin, cv2.MORPH_CLOSE, kernel)
                    m_bin = cv2.morphologyEx(m_bin, cv2.MORPH_OPEN, kernel)
                    # 应用 mask：背景置 0
                    body = cv2.bitwise_and(body, body, mask=m_bin)
                    # 裁剪到前景区域
                    rows = np.any(m_bin, axis=1)
                    cols = np.any(m_bin, axis=0)
                    if rows.any() and cols.any():
                        rmin, rmax = np.where(rows)[0][[0, -1]]
                        cmin, cmax = np.where(cols)[0][[0, -1]]
                        rh, rw = rmax - rmin, cmax - cmin
                        rmin = max(0, rmin - int(rh * 0.05))
                        rmax = min(body.shape[0], rmax + int(rh * 0.05))
                        cmin = max(0, cmin - int(rw * 0.05))
                        cmax = min(body.shape[1], cmax + int(rw * 0.05))
                        body = body[rmin:rmax, cmin:cmax]

                if body.size == 0:
                    continue

                # ── 人脸识别 ──
                pid = None
                face_crop = None
                if face_rec and face_rec.ready:
                    faces = face_rec.detect(body)
                    for fb in faces:
                        ffx1, ffy1, ffx2, ffy2 = fb
                        if (ffx2 - ffx1) >= MIN_FACE_W:
                            fcrop = body[ffy1:ffy2, ffx1:ffx2]
                            emb = face_rec.embed_face(fcrop)
                            if emb is not None:
                                m = face_rec.match(emb)
                                if m and m[2] >= FACE_MIN_SIM:
                                    pid = m[0]
                                    face_crop = fcrop
                                    stats["face"] += 1
                                    break

                # ── 去重检查 ──
                body_hash = ahash(body, HASH_SIZE)
                key = f"person_{pid}" if pid else "_manual"
                if key not in seen_hashes:
                    seen_hashes[key] = []

                is_dup = False
                for prev_h in seen_hashes[key]:
                    if hamming(body_hash, prev_h) <= dedup_thresh:
                        is_dup = True
                        stats["dup_skip"] += 1
                        break

                if is_dup:
                    continue  # 跳过高度相似帧

                seen_hashes[key].append(body_hash)

                bname = f"{fname}_f{fc}.jpg"

                if pid is not None:
                    # ── 已标注：person_{id}-{name}/body/ 和 /face/ ──
                    pdir = person_dir(pid, names)
                    body_dir = os.path.join(pdir, "body")
                    face_dir = os.path.join(pdir, "face")
                    os.makedirs(body_dir, exist_ok=True)
                    os.makedirs(face_dir, exist_ok=True)

                    cv2.imwrite(os.path.join(body_dir, bname), body,
                                [cv2.IMWRITE_JPEG_QUALITY, JPEG_Q])
                    stats["body"] += 1

                    if face_crop is not None:
                        cv2.imwrite(os.path.join(face_dir, bname), face_crop,
                                    [cv2.IMWRITE_JPEG_QUALITY, JPEG_Q])

                    # ReID 特征（embed() 内部懒加载模型）
                    if reid is not None:
                        emb = reid.embed(body)
                        if emb is not None:
                            reid_embs.setdefault(str(pid), []).append(emb.tolist())
                            stats["reid"] += 1
                else:
                    # ── 未标注 → manual ──
                    os.makedirs(MANUAL_BODY, exist_ok=True)
                    cv2.imwrite(os.path.join(MANUAL_BODY, bname), body,
                                [cv2.IMWRITE_JPEG_QUALITY, JPEG_Q])
                    stats["manual_body"] += 1

                    if face_crop is not None:
                        os.makedirs(MANUAL_FACE, exist_ok=True)
                        fname_face = f"{fname}_f{fc}_face.jpg"
                        cv2.imwrite(os.path.join(MANUAL_FACE, fname_face), face_crop,
                                    [cv2.IMWRITE_JPEG_QUALITY, JPEG_Q])
                        stats["manual_face"] += 1

        if fc % 500 == 0:
            print(f"  帧 {fc}/{total_frames} | "
                  f"body:{stats['body']} face:{stats['face']} "
                  f"manual:{stats['manual_body']} "
                  f"skip:{stats['dup_skip']} reid:{stats['reid']}")

    cap.release()

    # 保存 ReID 特征
    if reid_embs:
        os.makedirs(REID_DIR, exist_ok=True)
        reid_path = os.path.join(REID_DIR, f"{fname}.json")
        with open(reid_path, "w") as f:
            json.dump(reid_embs, f)
        print(f"  ReID → {stats['reid']} 条 → {reid_path}")

    print(f"  结果: body={stats['body']} face={stats['face']} "
          f"manual_body={stats['manual_body']} manual_face={stats['manual_face']} "
          f"dup_skip={stats['dup_skip']} reid={stats['reid']}")
    return stats


def main():
    parser = argparse.ArgumentParser(description="FastReID 预训练数据集构建")
    parser.add_argument("--video", type=str, default=None,
                        help="只处理指定视频文件（文件名，不含路径）")
    parser.add_argument("--dedup-thresh", type=int, default=DEDUP_THRESH,
                        help=f"去重汉明距离阈值（默认{DEDUP_THRESH}）")
    args = parser.parse_args()

    print("=" * 60)
    print("FastReID 预训练数据集构建")
    print(f"  去重阈值: 汉明距离 ≤ {args.dedup_thresh}")
    print(f"  帧间隔:   每 {FRAME_SKIP} 帧")
    print(f"  保存格式: 原始分辨率 JPEG Q{JPEG_Q}")
    print("=" * 60)

    names = load_person_names()
    print(f"[人员] 已加载 {len(names)} 人")

    yolo, face_rec, reid = load_models()

    all_videos = sorted(Path(INPUT_DIR).glob("*.mp4"))
    if args.video:
        videos = [p for p in all_videos if args.video in p.name]
        if not videos:
            print(f"错误: 未找到匹配 '{args.video}' 的视频")
            sys.exit(1)
    else:
        videos = all_videos

    print(f"\n待处理: {len(videos)} 个视频")
    for vf in videos:
        print(f"  {vf.name}  ({vf.stat().st_size/1024/1024:.1f} MB)")

    grand = {"body": 0, "face": 0, "manual_body": 0, "manual_face": 0, "dup_skip": 0, "reid": 0}
    for vf in videos:
        s = process_video(vf, yolo, face_rec, reid, names, args.dedup_thresh)
        if s:
            for k in grand:
                grand[k] += s[k]

    print(f"\n{'='*60}")
    print(f"全部完成!")
    print(f"  人体框(已标注): {grand['body']}")
    print(f"  人脸  (已标注): {grand['face']}")
    print(f"  人体框(待标注): {grand['manual_body']}")
    print(f"  人脸  (待标注): {grand['manual_face']}")
    print(f"  去重跳过:       {grand['dup_skip']}")
    print(f"  ReID 特征:      {grand['reid']} 条")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
