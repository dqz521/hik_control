#!/usr/bin/env python3
"""
NVR 录像文件离线处理：人体框 + 人脸 + ReID 特征提取

处理 finetune_data/videos/ 下已下载的 mp4 文件，抽帧、YOLO 人体检测、
InsightFace 人脸自动标注、FastReID 特征提取。

输出结构:
  finetune_data/
    train/person_XX/    有人脸标注的人体框 (128x384)
    faces/person_XX/    人脸裁剪
    manual_body/        未识别人体框（需人工分类）
    manual_face/        未识别人脸
    reid_features/      ReID 特征 JSON（按视频+person_id 分组）

用法(在远端):
  cd /opt/hik_control/backend
  .venv/bin/python3 ../deploy/process_nvr_videos.py [--video CH3_20260801_0850-0910]

  不加 --video 即处理所有 mp4 文件。
"""

import os, sys, argparse, json
from datetime import datetime
from pathlib import Path
import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from ultralytics import YOLO

# ============================================================
INPUT_DIR   = "/opt/hik_control/finetune_data/videos"
OUTPUT_ROOT = "/opt/hik_control/finetune_data"
TRAIN_DIR   = os.path.join(OUTPUT_ROOT, "train")
FACE_DIR    = os.path.join(OUTPUT_ROOT, "faces")
MANUAL_BODY = os.path.join(OUTPUT_ROOT, "manual_body")
MANUAL_FACE = os.path.join(OUTPUT_ROOT, "manual_face")
REID_DIR    = os.path.join(OUTPUT_ROOT, "reid_features")

FRAME_SKIP    = 5
MIN_BODY_H    = 80
MIN_FACE_W    = 40
JPEG_Q        = 92
FACE_MIN_SIM  = 0.50
YOLO_CONF     = 0.4
BODY_TARGET   = (128, 384)   # W×H，对应 FastReID 384×128 输入
# ============================================================


def load_models():
    print("[模型] 加载 YOLOv8n...")
    project_root = os.path.join(os.path.dirname(__file__), "..")
    yolo_path = os.path.join(project_root, "backend", "yolov8n.pt")
    yolo = YOLO(yolo_path)

    face_rec = None
    try:
        from face_recognizer import FaceRecognizer
        face_rec = FaceRecognizer()
        print("[模型] InsightFace 人脸识别: OK")
    except Exception as e:
        print(f"[模型] 人脸识别: 跳过 ({e})")

    reid = None
    try:
        from reid_recognizer import ReIDRecognizer
        reid = ReIDRecognizer()
        if reid.ready:
            print(f"[模型] FastReID ONNX: OK")
        else:
            print("[模型] ReID: 模型未加载（跳过特征提取）")
    except Exception as e:
        print(f"[模型] ReID: 跳过 ({e})")

    return yolo, face_rec, reid


def process_video(video_path, yolo, face_rec, reid):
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
    duration = total_frames / fps if fps > 0 else 0
    print(f"  总帧: {total_frames}  FPS: {fps:.1f}  时长: {duration:.0f}s")

    fc = 0
    stats = {"auto_body": 0, "auto_face": 0, "manual_body": 0, "reid": 0}
    reid_embs = {}   # person_id → [embedding_list]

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
            for box in r.boxes:
                coords = (box.xyxy[0].cpu().numpy() / scale).astype(int)
                x1, y1, x2, y2 = coords[0], coords[1], coords[2], coords[3]
                bh = y2 - y1
                if bh < MIN_BODY_H:
                    continue

                body = frame[y1:y2, x1:x2]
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
                                    stats["auto_face"] += 1
                                    break

                # ── 保存人体框 ──
                body_save = cv2.resize(body, BODY_TARGET)
                bname = f"{fname}_f{fc}.jpg"

                if pid is not None:
                    # 有人脸标注 → train/person_XX/
                    person_dir = os.path.join(TRAIN_DIR, f"person_{pid}")
                    os.makedirs(person_dir, exist_ok=True)
                    cv2.imwrite(os.path.join(person_dir, bname), body_save,
                                [cv2.IMWRITE_JPEG_QUALITY, JPEG_Q])
                    stats["auto_body"] += 1

                    # 保存人脸
                    if face_crop is not None:
                        face_dir = os.path.join(FACE_DIR, f"person_{pid}")
                        os.makedirs(face_dir, exist_ok=True)
                        fn = f"{fname}_f{fc}.jpg"
                        cv2.imwrite(os.path.join(face_dir, fn), face_crop,
                                    [cv2.IMWRITE_JPEG_QUALITY, JPEG_Q])

                    # ── ReID 特征 ──
                    if reid and reid.ready:
                        emb = reid.embed(body)
                        if emb is not None:
                            key = str(pid)
                            reid_embs.setdefault(key, []).append(emb.tolist())
                            stats["reid"] += 1
                else:
                    # 无标注 → manual_body/
                    cv2.imwrite(os.path.join(MANUAL_BODY, bname), body_save,
                                [cv2.IMWRITE_JPEG_QUALITY, JPEG_Q])
                    stats["manual_body"] += 1

        if fc % 500 == 0:
            print(f"  帧 {fc}/{total_frames} | "
                  f"body:{stats['auto_body']} face:{stats['auto_face']} "
                  f"manual:{stats['manual_body']} reid:{stats['reid']}")

    cap.release()

    # ── 保存 ReID 特征 JSON ──
    if reid_embs:
        reid_path = os.path.join(REID_DIR, f"{fname}.json")
        os.makedirs(REID_DIR, exist_ok=True)
        with open(reid_path, "w") as f:
            json.dump(reid_embs, f)
        print(f"  ReID → {reid_path}  ({len(reid_embs)} 人, {stats['reid']} 条)")

    print(f"  结果: body={stats['auto_body']} face={stats['auto_face']} "
          f"manual={stats['manual_body']} reid={stats['reid']}")
    return stats


def main():
    parser = argparse.ArgumentParser(description="NVR 离线视频 → 人体框+人脸+ReID")
    parser.add_argument("--video", type=str, default=None,
                        help="只处理指定视频（文件名，不含路径）")
    args = parser.parse_args()

    print("=" * 60)
    print("NVR 录像离线处理 → 人体框 + 人脸 + ReID 特征")
    print(f"  输入: {INPUT_DIR}")
    print("=" * 60)

    # 确保输出目录
    for d in [TRAIN_DIR, FACE_DIR, MANUAL_BODY, MANUAL_FACE, REID_DIR]:
        os.makedirs(d, exist_ok=True)

    yolo, face_rec, reid = load_models()

    # 获取视频文件
    all_videos = sorted(Path(INPUT_DIR).glob("*.mp4"))
    if args.video:
        videos = [p for p in all_videos if args.video in p.name]
        if not videos:
            print(f"错误: 未找到匹配 '{args.video}' 的视频")
            sys.exit(1)
    else:
        videos = all_videos

    print(f"\n待处理: {len(videos)} 个文件")
    for vf in videos:
        print(f"  {vf.name}  ({vf.stat().st_size/1024/1024:.1f} MB)")

    # 逐个处理
    grand = {"auto_body": 0, "auto_face": 0, "manual_body": 0, "reid": 0}
    for vf in videos:
        s = process_video(vf, yolo, face_rec, reid)
        if s:
            for k in grand:
                grand[k] += s[k]

    print(f"\n{'='*60}")
    print(f"全部完成!")
    print(f"  train/person_XX/  人体框: {grand['auto_body']}")
    print(f"  faces/person_XX/   人脸:  {grand['auto_face']}")
    print(f"  manual_body/      待分类: {grand['manual_body']}")
    print(f"  reid_features/     ReID:  {grand['reid']} 条")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
