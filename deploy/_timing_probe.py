# -*- coding: utf-8 -*-
"""临时诊断：分段计时 rtsp_capture_loop 各环节耗时（在服务器 venv 下运行）"""
import sys, time, os
sys.path.insert(0, "/opt/hik_control/backend")
os.chdir("/opt/hik_control/backend")
import cv2
import numpy as np

URL = "rtsp://admin:asdASD321@192.168.0.15:554/Streaming/Channels/101"

def main():
    cap = cv2.VideoCapture(URL, cv2.CAP_FFMPEG)
    assert cap.isOpened()
    # 预热
    for _ in range(30):
        cap.read()

    from door_detector import GlassDoorDetector
    from person_tracker import PersonTracker
    dd = GlassDoorDetector()
    pt = PersonTracker()
    t_read = t_raw = t_door = t_resize = t_proc = t_reid = t_enc = 0.0
    n = 0
    N = 200
    while n < N:
        t0 = time.perf_counter()
        ret, frame = cap.read()
        t1 = time.perf_counter()
        if not ret:
            print("read fail"); break
        t_read += t1 - t0
        # raw jpeg（每帧）
        cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
        t2 = time.perf_counter(); t_raw += t2 - t1
        if n % 2 != 0:
            n += 1; continue
        # door detect
        dd.detect(frame)
        t3 = time.perf_counter(); t_door += t3 - t2
        small = cv2.resize(frame, (960, 540))
        pt.process_frame(small, original_frame=frame)
        t4 = time.perf_counter(); t_resize += 0; t_proc += t4 - t3
        pt.collect_reid_samples(small)
        t5 = time.perf_counter(); t_reid += t5 - t4
        frame2 = pt.overlay_bodies(frame)
        cv2.imencode(".jpg", frame2, [cv2.IMWRITE_JPEG_QUALITY, 70])
        t6 = time.perf_counter(); t_enc += t6 - t5
        n += 1
    k = n / 2
    print(f"frames={n}")
    print(f"read       {t_read/n*1000:7.1f} ms/frame(全帧)")
    print(f"raw_jpeg85 {t_raw/n*1000:7.1f} ms/frame(全帧)")
    print(f"door       {t_door/k*1000:7.1f} ms/处理帧")
    print(f"process    {t_proc/k*1000:7.1f} ms/处理帧")
    print(f"reid       {t_reid/k*1000:7.1f} ms/处理帧")
    print(f"overlay+enc{t_enc/k*1000:7.1f} ms/处理帧")
    total = (t_read + t_raw) / n + (t_door + t_proc + t_reid + t_enc) / k / 2
    print(f"折合每帧平均 {total*1000:.1f} ms  (预算 40ms @25fps)")
    cap.release()

if __name__ == "__main__":
    main()
