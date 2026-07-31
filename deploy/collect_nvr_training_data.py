#!/usr/bin/env python3
"""
海康 NVR D3 实时流 → 人体框 + 人脸 采集

连接 NVR D3 通道 (301) RTSP 实时流，抽帧 + YOLO人体检测 +
人脸自动标注，输出到 finetune_data/。

用法(在远端):
  cd /opt/hik_control/backend
  .venv/bin/python3 ../deploy/collect_nvr_training_data.py [--duration 1800]

  --duration: 采集时长(秒), 默认1800(30分钟)
"""

import os, sys, time, argparse
from datetime import datetime
from collections import defaultdict
import cv2, numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from ultralytics import YOLO

# ============================================================
NVR_USER = "admin"; NVR_PASS = "asdASD321"; NVR_HOST = "192.168.0.29"
NVR_CH = "301"  # D3 主码流, 2560x1440, 25fps
RTSP_URL = f"rtsp://{NVR_USER}:{NVR_PASS}@{NVR_HOST}:554/Streaming/tracks/{NVR_CH}/"
OUTPUT = "/opt/hik_control/finetune_data"
FRAME_SKIP = 5; MIN_BODY_H = 80; MIN_FACE_W = 40; JPEG_Q = 92
FACE_MIN_SIM = 0.50
# ============================================================

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--duration", type=int, default=1800, help="采集时长(秒)")
    args = parser.parse_args()

    print("=" * 60)
    print("NVR D3 实时流 → 人体框 + 人脸 采集")
    print(f"  RTSP: {RTSP_URL[:60]}...")
    print(f"  时长: {args.duration}s ({args.duration//60}min)")
    print("=" * 60)

    body_dir = os.path.join(OUTPUT, "train");        os.makedirs(body_dir, exist_ok=True)
    face_dir = os.path.join(OUTPUT, "faces");         os.makedirs(face_dir, exist_ok=True)
    m_body_dir = os.path.join(OUTPUT, "manual_body"); os.makedirs(m_body_dir, exist_ok=True)
    m_face_dir = os.path.join(OUTPUT, "manual_face"); os.makedirs(m_face_dir, exist_ok=True)

    # 加载模型
    print("[1/3] 加载 YOLO...")
    yolo = YOLO(os.path.join(os.path.dirname(__file__), "..", "backend", "yolov8n.pt"))
    face_rec = None
    try:
        from face_recognizer import FaceRecognizer
        face_rec = FaceRecognizer()
        print("  人脸识别: OK")
    except Exception as e:
        print(f"  人脸识别: skip ({e})")

    # 连接 RTSP
    print("[2/3] 连接 D3 RTSP...")
    cap = cv2.VideoCapture(RTSP_URL, cv2.CAP_FFMPEG)
    if not cap.isOpened():
        print("  FAIL! 请确认 NVR 在线且 D3 有信号")
        sys.exit(1)
    print("  已连接, 开始采集...")
    
    fc = 0; auto_body = 0; auto_face = 0
    t0 = time.time()
    date_str = datetime.now().strftime("%Y%m%d")

    try:
        while time.time() - t0 < args.duration:
            ret, frame = cap.read()
            if not ret: continue
            fc += 1
            if fc % FRAME_SKIP != 0: continue

            # 降采样到 720p 加速推理
            h, w = frame.shape[:2]
            scale = 720 / h
            small = cv2.resize(frame, (int(w*scale), 720))

            results = yolo(small, classes=[0], conf=0.4, verbose=False)
            for r in results:
                for box in r.boxes:
                    coords = (box.xyxy[0].cpu().numpy() / scale).astype(int)
                    x1, y1, x2, y2 = coords[0], coords[1], coords[2], coords[3]
                    bh = y2 - y1
                    if bh < MIN_BODY_H: continue
                    body = frame[y1:y2, x1:x2]
                    if body.size == 0: continue

                    # 人脸识别
                    pid = None
                    if face_rec and face_rec.ready:
                        faces = face_rec.detect(body)
                        for fb in faces:
                            ffx1, ffy1, ffx2, ffy2 = fb
                            if (ffx2-ffx1) >= MIN_FACE_W:
                                fcrop = body[ffy1:ffy2, ffx1:ffx2]
                                emb = face_rec.embed_face(fcrop)
                                if emb is not None:
                                    m = face_rec.match(emb)
                                    if m and m[2] >= FACE_MIN_SIM:
                                        pid = m[0]
                                        # 保存人脸
                                        fdir = os.path.join(face_dir, f"person_{pid}")
                                        os.makedirs(fdir, exist_ok=True)
                                        fn = f"{date_str}_f{fc}_face{auto_face}.jpg"
                                        cv2.imwrite(os.path.join(fdir, fn), fcrop, [1, JPEG_Q])
                                        auto_face += 1
                                        break

                    # 保存人体框
                    bname = f"{date_str}_f{fc}_{datetime.now().strftime('%f')}.jpg"
                    body = cv2.resize(body, (128, 384))
                    if pid:
                        d = os.path.join(body_dir, f"person_{pid}")
                        os.makedirs(d, exist_ok=True)
                        cv2.imwrite(os.path.join(d, bname), body, [1, JPEG_Q])
                        auto_body += 1
                    else:
                        cv2.imwrite(os.path.join(m_body_dir, bname), body, [1, JPEG_Q])

            elapsed = time.time() - t0
            if fc % 500 == 0:
                print(f"  {elapsed:.0f}s | frames:{fc} | body:{auto_body} face:{auto_face}")

    except KeyboardInterrupt:
        pass
    finally:
        cap.release()
        print(f"\n[3/3] 完成! {auto_body} body crops + {auto_face} face crops")
        print(f"  train/ (人体框自动标注): {auto_body}")
        print(f"  faces/ (人脸自动标注):   {auto_face}")
        n = len(os.listdir(m_body_dir)) if os.path.isdir(m_body_dir) else 0
        print(f"  manual_body/ (需人工):   {n}")


if __name__ == "__main__":
    main()
