#!/usr/bin/env python3
"""
全自动人体框采集管线

步骤:
  ① NVR 录像下载 (默认60工作日, 08:50-09:10 + 17:30-17:35)
  ② YOLOv8n 人体检测 → 原图保存
  ③ 删除 mp4 源文件
  ④ FastReID 去重 (同批 cosine sim > 0.95 仅保留一张)
  ⑤ FastReID 预分类 (sim ≥ 0.75 自动归入 person_XX/body/)

用法:
  .venv/bin/python3 ../deploy/auto_collect.py --days 60
  .venv/bin/python3 ../deploy/auto_collect.py --days 1 --dry-run
"""

import os, sys, subprocess, json, time
from datetime import datetime, timedelta, date
from pathlib import Path
import cv2, numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from ultralytics import YOLO

# ============================================================
# ① NVR 下载配置
NVR_IP = "192.168.0.29"
NVR_USER = "admin"
NVR_PASS = "asdASD321"
TRACK_ID = 301
TIME_WINDOWS = [("08:50", "09:10", 1200), ("17:30", "17:35", 300)]
# ② 检测配置
YOLO_CONF = 0.4
MIN_BODY_H = 80
FRAME_SKIP = 5
# ④ 去重阈值
DEDUP_SIM = 0.95
# ⑤ 预分类阈值
AUTO_SIM = 0.75
GALLERY_MAX = 10  # 每人最多选几张做锚点
# ============================================================

ROOT = "/opt/hik_control/finetune_data"
VIDEO_DIR = os.path.join(ROOT, "videos")
MANUAL_DIR = os.path.join(ROOT, "manual_body")


def get_workdays(n):
    """最近 n 个工作日"""
    days = []
    d = date.today()
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    return list(reversed(days))


def download_nvr(day, start_t, end_t, duration):
    """下载 NVR 录像片段，返回文件路径或 None"""
    date_str = day.strftime("%Y%m%d")
    name = f"CH3_{date_str}_{start_t.replace(':', '')}-{end_t.replace(':', '')}.mp4"
    path = os.path.join(VIDEO_DIR, name)
    if os.path.isfile(path) and os.path.getsize(path) > 1024:
        return path  # 已存在
    start_ts = f"{date_str}T{start_t.replace(':', '')}00"
    end_ts = f"{date_str}T{end_t.replace(':', '')}00"
    url = (f"rtsp://{NVR_USER}:{NVR_PASS}@{NVR_IP}:554"
           f"/Streaming/tracks/{TRACK_ID}"
           f"?starttime={start_ts}Z&endtime={end_ts}Z")
    cmd = (f"ffmpeg -y -rtsp_transport tcp -i '{url}' "
           f"-c:v copy -an -t {duration} '{path}'")
    # 先用 8 秒探测 NVR 是否有录像
    probe = (f"ffmpeg -y -rtsp_transport tcp -i '{url}' "
             f"-c:v copy -an -t 5 -f null /dev/null")
    try:
        pr = subprocess.run(probe, shell=True, capture_output=True, timeout=12)
        if pr.returncode != 0:
            return None
    except subprocess.TimeoutExpired:
        return None
    # 确认有录像，完整下载
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, timeout=duration + 60)
        if os.path.isfile(path) and os.path.getsize(path) > 1024:
            return path
    except Exception:
        pass
    return None


def extract_bodies(video_path, yolo, output_dir):
    """YOLOv8n 人体检测 → 保存原图 crop"""
    fname = Path(video_path).stem
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return 0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fc = saved = 0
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
            for box in r.boxes:
                x1, y1, x2, y2 = (box.xyxy[0].cpu().numpy() / scale).astype(int)
                if (y2 - y1) < MIN_BODY_H:
                    continue
                body = frame[y1:y2, x1:x2]
                if body.size == 0:
                    continue
                bname = f"{fname}_f{fc}_{saved:05d}.jpg"
                cv2.imwrite(os.path.join(output_dir, bname), body,
                            [cv2.IMWRITE_JPEG_QUALITY, 92])
                saved += 1
        if fc % 1000 == 0 and saved > 0:
            print(f"  {fname}: 帧 {fc}/{total}, 人体 {saved}")
    cap.release()
    return saved


def load_reid():
    """加载 FastReID ONNX 模型"""
    from reid_recognizer import ReIDRecognizer
    r = ReIDRecognizer()
    r._ensure_model()
    if not r.ready:
        print("[ReID] 模型加载失败!")
        return None
    return r


def build_gallery(reid):
    """从 person_XX/body/ 建 ReID 锚点库，每人 ≤ GALLERY_MAX 张"""
    gallery = {}
    for d in sorted(Path(ROOT).glob("person_*/body")):
        person_dir = d.parent.name
        files = sorted(d.glob("*.jpg"))
        if not files:
            continue
        # 均匀采样
        step = max(1, len(files) // GALLERY_MAX)
        sampled = files[::step][:GALLERY_MAX]
        embs = []
        for f in sampled:
            img = cv2.imread(str(f))
            if img is None:
                continue
            emb = reid.embed(img)
            if emb is not None:
                embs.append(emb)
        if embs:
            gallery[person_dir] = np.mean(embs, axis=0)  # 平均向量做锚点
    return gallery


def reid_dedup(image_paths, reid, batch_size=64):
    """FastReID 去重: 同批内 cosine sim > DEDUP_SIM 仅保留一张"""
    if len(image_paths) <= 1:
        return image_paths
    # 分批提特征
    all_embs = []
    valid = []
    for i in range(0, len(image_paths), batch_size):
        batch = image_paths[i:i + batch_size]
        for p in batch:
            img = cv2.imread(str(p))
            if img is None:
                continue
            emb = reid.embed(img)
            if emb is not None:
                all_embs.append(emb)
                valid.append(p)
    if len(valid) <= 1:
        return valid
    embs = np.array(all_embs)
    # 余弦相似度矩阵
    sim = np.dot(embs, embs.T)
    kept = []
    removed = set()
    for i in range(len(valid)):
        if i in removed:
            continue
        kept.append(valid[i])
        for j in range(i + 1, len(valid)):
            if j in removed:
                continue
            if sim[i, j] > DEDUP_SIM:
                removed.add(j)
    return kept


def reid_classify(image_paths, reid, gallery):
    """FastReID 预分类: sim ≥ AUTO_SIM → 自动归入 person, 其余留 manual"""
    auto = {}   # person_dir → [paths]
    manual = []

    for p in image_paths:
        img = cv2.imread(str(p))
        if img is None:
            continue
        emb = reid.embed(img)
        if emb is None:
            manual.append(p)
            continue
        best_sim, best_person = 0, None
        for person_dir, anchor in gallery.items():
            s = float(np.dot(emb, anchor))
            if s > best_sim:
                best_sim, best_person = s, person_dir
        if best_sim >= AUTO_SIM and best_person:
            auto.setdefault(best_person, []).append((p, best_sim))
        else:
            manual.append(p)
    return auto, manual


def main():
    import argparse, threading, queue
    p = argparse.ArgumentParser()
    p.add_argument("--days", type=int, default=60)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--skip-download", action="store_true")
    p.add_argument("--skip-dedup", action="store_true")
    p.add_argument("--workers", type=int, default=4, help="并行下载线程数")
    args = p.parse_args()

    print("=" * 55)
    print(f"  自动采集管线  |  {args.days} 工作日  |  {args.workers} 线程下载")
    print("=" * 55)

    os.makedirs(VIDEO_DIR, exist_ok=True)
    os.makedirs(MANUAL_DIR, exist_ok=True)
    days = get_workdays(args.days)
    print(f"日期范围: {days[0]} → {days[-1]} ({len(days)} 天)")

    if args.dry_run:
        yolo = reid = None
    else:
        print("\n[模型] 加载 YOLOv8n...")
        project_root = os.path.join(os.path.dirname(__file__), "..")
        yolo = YOLO(os.path.join(project_root, "backend", "yolov8n.pt"))
        reid = load_reid()

    total_download = total_extract = total_dedup_skip = [0]  # list for mutability in threads

    # 构建下载任务队列: (day_str, start_t, end_t, duration)
    dl_tasks = []
    for day in days:
        day_str = day.strftime("%Y%m%d")
        for st, et, dur in TIME_WINDOWS:
            dl_tasks.append((day_str, st, et, dur))

    downloaded = queue.Queue()  # 下载完成的视频路径
    dl_lock = threading.Lock()
    dl_idx = [0]

    def download_worker():
        while True:
            with dl_lock:
                if dl_idx[0] >= len(dl_tasks):
                    return
                day_str, st, et, dur = dl_tasks[dl_idx[0]]
                dl_idx[0] += 1
            vp = download_nvr(date(int(day_str[:4]), int(day_str[4:6]), int(day_str[6:])), st, et, dur)
            if vp:
                mb = os.path.getsize(vp) / 1024 / 1024
                downloaded.put((vp, day_str, f"{mb:.0f}MB"))
            else:
                downloaded.put((None, day_str, "无录像"))

    # 启动下载线程
    threads = []
    for _ in range(args.workers):
        t = threading.Thread(target=download_worker, daemon=True)
        t.start()
        threads.append(t)

    # 主线程：消费下载结果，检测
    pending = 0
    while pending < len(dl_tasks):
        vp, day_str, info = downloaded.get()
        pending += 1
        if vp:
            print(f"\n[下载] {day_str}: {info}")
            total_download[0] += 1
            if not args.dry_run:
                print(f"[检测] {os.path.basename(vp)}")
                n = extract_bodies(vp, yolo, MANUAL_DIR)
                total_extract[0] += n
                print(f"  → {n} 人体框")
                if not args.skip_dedup and reid:
                    day_new = sorted(Path(MANUAL_DIR).glob(f"{Path(vp).stem}_f*.jpg"))
                    if day_new:
                        before = len(day_new)
                        day_new = reid_dedup(day_new, reid)
                        total_dedup_skip[0] += before - len(day_new)
                        if before != len(day_new):
                            print(f"  [去重] {before} → {len(day_new)}")
                os.remove(vp)
            else:
                time.sleep(0.1)
        else:
            dl_idx_str = f"{pending}/{len(dl_tasks)}"
            print(f"\r[下载] {day_str}: 无录像  ({dl_idx_str})", end="", flush=True)

    # 汇总
    manual_remain = len(list(Path(MANUAL_DIR).glob("*.jpg")))
    print(f"\n\n{'=' * 55}")
    print(f"  完成!  下载: {total_download[0]}  提取: {total_extract[0]}")
    print(f"  去重: {total_dedup_skip[0]}")
    print(f"  待人工: {manual_remain}")
    print(f"{'=' * 55}")


if __name__ == "__main__":
    main()
