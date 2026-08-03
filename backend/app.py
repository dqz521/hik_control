# -*- coding: utf-8 -*-
"""
海康威视门禁控制系统 - 后端服务
Hikvision Access Control System - Backend Service
"""
import base64
import io
import json
import os
import random
import sys
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta

import cv2
import numpy as np
import requests
from requests.auth import HTTPDigestAuth
from flask import Flask, Response, jsonify, request, send_file
from flask_cors import CORS
from flask_socketio import SocketIO, emit

# 运行日志不刷 HTTP 请求行（GET /api/... 200），只看业务输出
import logging
logging.getLogger("werkzeug").setLevel(logging.ERROR)

from door_detector import GlassDoorDetector
from door_capture import DoorCapture
from face_recognizer import FaceRecognizer
from reid_recognizer import ReIDRecognizer
from gait_recognizer import GaitRecognizer
import db
import person_db
from person_tracker import PersonTracker
from door_event_listener import DoorEventPoller, VerificationCorrelator

app = Flask(__name__)
CORS(app, resources={r"/*": {"origins": "*"}})
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

# ============================================================
# MQTT 配置
# ============================================================
MQTT_CONFIG = {
    "enabled": True,
    "broker": "test.mosquitto.org",
    "port": 1883,
    "topic_status": "hikvision/door/status",
    "topic_query": "hikvision/door/query",
    "topic_response": "hikvision/door/response",
    "publish_interval": 5,  # 每5秒发布一次状态
}

# ============================================================
# 摄像头配置
# ============================================================
CAMERA_CONFIG = {
    "ip": "192.168.0.15",
    "port": 554,
    "username": "admin",
    "password": "asdASD321",
    "rtsp_main": "rtsp://admin:asdASD321@192.168.0.15:554/Streaming/Channels/101",
    "rtsp_sub": "rtsp://admin:asdASD321@192.168.0.15:554/Streaming/Channels/102",
}

# ============================================================
# 门禁设备配置 (海康 DS-K1T341M)
# ============================================================
DOOR_DEVICE_CONFIG = {
    "ip": "192.168.1.110",
    "username": "admin",
    "password": "asdASD321",
    "model": "DS-K1T341M",
    "brand": "Hikvision",
    "timeout": 8,
}

# ============================================================
# 开关门次数统计
# ============================================================
door_stats = {
    "daily": defaultdict(int),        # {"2026-07-16": 15}
    "hourly_today": defaultdict(int), # {"09": 3}
    "today_total": 0,
}
last_visual_state = False


def record_door_event():
    """根据视觉检测状态变化记录开门事件（写入数据库 + 保存截图）"""
    global last_visual_state
    current_visual = door_state.get("visual_detected", False)
    if current_visual and not last_visual_state:
        confidence = door_state.get("visual_confidence", 0)

        # 抓取当前原始帧（无HUD叠加）作为开门截图
        snapshot_bytes = None
        with rtsp_frame_lock:
            if rtsp_raw_jpeg is not None:
                snapshot_bytes = rtsp_raw_jpeg

        # 开门截图人体框缓存（供 ReID 关联页使用）
        _capture_door_body_crops(snapshot_bytes)

        # 写入数据库
        db.insert_door_event("open", confidence, snapshot_bytes)
        db.upsert_daily_stats()

        # 更新内存统计（兼容）
        today = datetime.now().strftime("%Y-%m-%d")
        hour = datetime.now().strftime("%H")
        door_stats["daily"][today] += 1
        door_stats["hourly_today"][hour] += 1
        door_stats["today_total"] = door_stats["daily"][today]

        socketio.emit("door_stats_changed", get_door_stats_data())
        print(f"[STATS] 视觉检测到开门 #{door_stats['today_total']} (今日) [已写入DB]")
    last_visual_state = current_visual


# ============================================================
# 开门截图人体框缓存（供 ReID 关联页使用）
# ============================================================
_reid_body_crops = []        # 最近 N 个人体框截图
_reid_body_crops_lock = threading.Lock()
_REID_CROP_DIR = os.path.join(os.path.dirname(__file__), "data", "reid_crops")
_REID_CROP_MAX = 9           # 前端显示数量
_REID_CROP_KEEP = 10000      # 磁盘最多保留张数（v4.27: 1k→1w，攒配对数据集）


def _capture_door_body_crops(snapshot_bytes):
    """开门事件触发时，从原始帧中提取人体框截图"""
    global _reid_body_crops
    if not snapshot_bytes:
        return
    try:
        if not person_tracker._ensure_yolo():
            return
        nparr = np.frombuffer(snapshot_bytes, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return
        crops = person_tracker.detect_persons(img)
        if not crops:
            return

        os.makedirs(_REID_CROP_DIR, exist_ok=True)
        now = datetime.now()
        ts = now.strftime("%Y%m%d_%H%M%S_%f")

        with _reid_body_crops_lock:
            for i, (crop, conf, bbox) in enumerate(crops):
                fname = f"door_{ts}_{i}.jpg"
                fpath = os.path.join(_REID_CROP_DIR, fname)
                _, jpeg = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
                with open(fpath, "wb") as f:
                    f.write(jpeg.tobytes())
                _reid_body_crops.insert(0, {
                    "id": fname,
                    "path": f"data/reid_crops/{fname}",
                    "ts": now.isoformat(),
                    "conf": round(conf, 2),
                    "bbox": list(bbox),
                })
            # 保留最近 KEEP 条
            if len(_reid_body_crops) > _REID_CROP_KEEP:
                for old in _reid_body_crops[_REID_CROP_KEEP:]:
                    old_path = os.path.join(os.path.dirname(__file__), old["path"])
                    if os.path.isfile(old_path):
                        os.remove(old_path)
                _reid_body_crops = _reid_body_crops[:_REID_CROP_KEEP]
    except Exception as e:
        print(f"[ReID] 开门截图人体框提取异常: {e}")


def _restore_body_crops_from_disk():
    """从磁盘恢复 _reid_body_crops 列表（进程重启后调用）"""
    global _reid_body_crops
    if not os.path.isdir(_REID_CROP_DIR):
        return
    files = sorted(
        [f for f in os.listdir(_REID_CROP_DIR) if f.endswith(".jpg")],
        reverse=True
    )
    for fname in files[:_REID_CROP_KEEP]:
        fpath = os.path.join(_REID_CROP_DIR, fname)
        try:
            mtime = os.path.getmtime(fpath)
            from datetime import datetime as dt
            ts = dt.fromtimestamp(mtime).isoformat()
        except Exception:
            ts = ""
        _reid_body_crops.append({
            "id": fname,
            "path": f"data/reid_crops/{fname}",
            "ts": ts,
            "conf": 0,
            "bbox": [],
        })


# ============================================================
# 出门步态候选缓存（供步态关联页使用）
# ============================================================
_gait_candidates = []        # 最近 N 个出门步态候选
_gait_candidates_lock = threading.Lock()
_GAIT_CROP_DIR = os.path.join(os.path.dirname(__file__), "data", "gait_crops")
_GAIT_CROP_MAX = 9           # 前端显示数量
_GAIT_CROP_KEEP = 1000       # 磁盘最多保留张数


def _store_gait_candidate(candidate):
    """保存出门步态候选截图 + embedding 到磁盘，并加入内存列表。"""
    global _gait_candidates
    if not candidate:
        return
    try:
        os.makedirs(_GAIT_CROP_DIR, exist_ok=True)
        now = datetime.now()
        ts = now.strftime("%Y%m%d_%H%M%S_%f")
        fname = f"gait_{ts}"
        jpg_path = os.path.join(_GAIT_CROP_DIR, f"{fname}.jpg")
        emb_path = os.path.join(_GAIT_CROP_DIR, f"{fname}.npy")

        with open(jpg_path, "wb") as f:
            f.write(candidate["jpeg"])
        np.save(emb_path, np.frombuffer(candidate["embedding"], dtype=np.float32))

        with _gait_candidates_lock:
            _gait_candidates.insert(0, {
                "id": fname,
                "path": f"data/gait_crops/{fname}.jpg",
                "embedding_path": emb_path,
                "ts": now.isoformat(),
                "bbox": candidate["bbox"],
                "associated": False,
                "associated_person_id": None,
            })
            # 保留最近 KEEP 条
            if len(_gait_candidates) > _GAIT_CROP_KEEP:
                for old in _gait_candidates[_GAIT_CROP_KEEP:]:
                    old_jpg = os.path.join(os.path.dirname(__file__), old["path"])
                    old_npy = old["embedding_path"]
                    if os.path.isfile(old_jpg):
                        os.remove(old_jpg)
                    if os.path.isfile(old_npy):
                        os.remove(old_npy)
                _gait_candidates = _gait_candidates[:_GAIT_CROP_KEEP]
    except Exception as e:
        print(f"[Gait] 保存候选异常: {e}")


def _restore_gait_candidates_from_disk():
    """从磁盘恢复 _gait_candidates 列表（进程重启后调用）。"""
    global _gait_candidates
    if not os.path.isdir(_GAIT_CROP_DIR):
        return
    files = sorted(
        [f for f in os.listdir(_GAIT_CROP_DIR) if f.endswith(".jpg")],
        reverse=True
    )
    for fname_jpg in files[:_GAIT_CROP_KEEP]:
        fname = fname_jpg[:-4]
        fpath = os.path.join(_GAIT_CROP_DIR, fname_jpg)
        emb_path = os.path.join(_GAIT_CROP_DIR, f"{fname}.npy")
        try:
            mtime = os.path.getmtime(fpath)
            from datetime import datetime as dt
            ts = dt.fromtimestamp(mtime).isoformat()
        except Exception:
            ts = ""
        _gait_candidates.append({
            "id": fname,
            "path": f"data/gait_crops/{fname}.jpg",
            "embedding_path": emb_path,
            "ts": ts,
            "bbox": [],
            "associated": False,
            "associated_person_id": None,
        })


def get_door_stats_data():
    """获取统计数据（优先从数据库读取）"""
    try:
        return db.get_all_stats()
    except Exception as e:
        print(f"[STATS] 数据库读取失败，回退内存: {e}")
        today = datetime.now().strftime("%Y-%m-%d")
        week_data = {}
        for i in range(6, -1, -1):
            d = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
            week_data[d] = door_stats["daily"].get(d, 0)
        return {
            "today": door_stats["daily"].get(today, 0),
            "today_total": door_stats.get("today_total", 0),
            "hourly_today": dict(door_stats["hourly_today"]),
            "week": week_data,
            "total": sum(door_stats["daily"].values()),
        }

# ============================================================
# 识别自动开门配置（识别到指定人员出门时自动触发开门）
# ============================================================
AUTO_OPEN_CONFIG = {
    "enabled": True,
    "person_ids": [43],   # person_id 列表（43 = 邓钦之）
    "cooldown": 30,       # 同一人两次自动开门最小间隔（秒）
    "work_days": [0, 1, 2, 3, 4],   # 工作日：周一~周五
    "work_start_hour": 8,            # 工作时间 8:00 ~ 18:00
    "work_end_hour": 18,
}
_auto_open_last = {}      # {person_id: timestamp}
door_state = {
    "door_id": "D001",
    "door_name": "主入口",
    "is_open": False,
    "last_action": None,
    "last_action_time": None,
    "camera_url": "/api/camera/live",
    "visual_detected": False,
    "visual_confidence": 0.0,
    "scores": {                     # 七项子评分（含夜晚模式标识）
        "seam": 0.0,
        "motion": 0.0,
        "diff": 0.0,
        "variance": 0.0,
        "edge": 0.0,
        "panel": 0.0,
        "night": 0.0,
    },
}

# ============================================================
# 视觉门检测器
# ============================================================
door_detector = GlassDoorDetector()

# ============================================================
# 人员追踪器 + 人脸识别器
# ============================================================
person_tracker = PersonTracker()
face_recognizer = FaceRecognizer()
reid_recognizer = ReIDRecognizer()
gait_recognizer = GaitRecognizer()
person_tracker.face_recognizer = face_recognizer
person_tracker.reid_recognizer = reid_recognizer
person_tracker.gait_recognizer = gait_recognizer

# 监督训练会话（NVR 回放识别 + 样本关联）
from supervised_training import SupervisedTraining
supervised = SupervisedTraining()
supervised.face_recognizer = face_recognizer
supervised.reid_recognizer = reid_recognizer
supervised.gait_recognizer = gait_recognizer

door_capture = DoorCapture(DOOR_DEVICE_CONFIG, face_recognizer, reid_recognizer)

# 门禁验证轮询（降级：仅记录+即时正脸采样，不再做窗口跨越绑定）
door_event_poller = DoorEventPoller(DOOR_DEVICE_CONFIG)
correlator = VerificationCorrelator(
    door_capture=door_capture, face_recognizer=face_recognizer)

person_events = []  # 最近的人员进出事件
person_events_lock = threading.Lock()

# ============================================================
# 海康门禁设备 ISAPI 控制
# ============================================================
hik_device_connected = False


def hik_door_control(cmd):
    """
    通过 ISAPI 协议控制海康门禁设备
    cmd: 'open' | 'close' | 'alwaysOpen' | 'alwaysClose'
    返回: (success: bool, message: str)
    """
    global hik_device_connected
    cfg = DOOR_DEVICE_CONFIG
    base_url = f"http://{cfg['ip']}"
    auth = HTTPDigestAuth(cfg['username'], cfg['password'])

    # 门禁控制端点（按优先级排列）
    endpoints = [
        "/ISAPI/AccessControl/RemoteControl/door/1",
        "/ISAPI/AccessControl/RemoteControl/Door/1",
    ]

    xml_body = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<RemoteControlDoor>'
        f'<cmd>{cmd}</cmd>'
        '</RemoteControlDoor>'
    )

    last_error = None
    for ep in endpoints:
        try:
            r = requests.put(
                f"{base_url}{ep}",
                data=xml_body,
                auth=auth,
                timeout=cfg["timeout"],
                headers={"Content-Type": "application/xml"}
            )
            if r.status_code == 200:
                hik_device_connected = True
                print(f"[HIK] {cmd} 命令成功 => {ep} HTTP 200")
                return (True, f"{cmd} 命令已发送至 {cfg['model']}")
            else:
                last_error = f"HTTP {r.status_code}: {r.text[:100]}"
                print(f"[HIK] {ep} => HTTP {r.status_code}")
        except Exception as e:
            last_error = str(e)[:80]
            print(f"[HIK] {ep} => {last_error}")

    hik_device_connected = False
    return (False, f"设备通信失败: {last_error}")


def hik_check_connection():
    """检查海康门禁设备连接状态"""
    global hik_device_connected
    cfg = DOOR_DEVICE_CONFIG
    auth = HTTPDigestAuth(cfg['username'], cfg['password'])
    try:
        r = requests.get(
            f"http://{cfg['ip']}/ISAPI/System/deviceInfo",
            auth=auth,
            timeout=5
        )
        hik_device_connected = (r.status_code == 200)
        return hik_device_connected
    except Exception:
        hik_device_connected = False
        return False


# ============================================================
# RTSP 视频流捕获
# ============================================================
rtsp_frame = None          # 最新帧（bytes，含HUD叠加）
rtsp_raw_jpeg = None       # 最新原始帧（bytes，无任何叠加，供开门截图使用）
rtsp_debug_frame = None    # 调试帧（四画面合一或单面板）
rtsp_frame_lock = threading.Lock()
rtsp_connected = False
rtsp_cap = None
rtsp_thread = None
rtsp_process_thread = None
# 读取线程 → 处理线程的最新帧槽位（处理不过来就丢帧，绝不让 socket 缓冲积压）
rtsp_latest_frame = None   # (seq, frame)
rtsp_latest_cond = threading.Condition()
debug_viewers = 0          # 调试流活跃观看者计数
debug_mode = "combined"    # 调试画面模式: combined/door/face/body/pose
detect_frame_counter = 0   # 门检测帧计数器

def rtsp_reader_loop():
    """读取线程：全速从 RTSP 拉流解码，只保留最新帧。

    v4.23 拆分原因：单线程边读边处理时，1440p 双路 JPEG 编码+检测约 66ms/帧
    超过 40ms 帧间隔，UDP socket 缓冲溢出丢包 → H264 花屏/断流重连 → 面板卡顿。
    读取独立成线程后始终按 25fps 排空 socket，处理慢只丢帧、不丢包。
    """
    global rtsp_latest_frame, rtsp_connected, rtsp_cap

    rtsp_url = CAMERA_CONFIG["rtsp_main"]  # 主码流 H.264 1440p
    seq = 0

    while True:
        try:
            print(f"[RTSP] 正在连接摄像头 {CAMERA_CONFIG['ip']}...")
            cap = cv2.VideoCapture(rtsp_url, cv2.CAP_FFMPEG)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 2)

            if not cap.isOpened():
                print(f"[RTSP] 连接失败，5秒后重试...")
                time.sleep(5)
                continue

            rtsp_cap = cap
            rtsp_connected = True
            print(f"[RTSP] 摄像头连接成功！分辨率: {cap.get(cv2.CAP_PROP_FRAME_WIDTH)}x{cap.get(cv2.CAP_PROP_FRAME_HEIGHT)}")

            while True:
                ret, frame = cap.read()
                if not ret:
                    print("[RTSP] 读取帧失败，重新连接...")
                    break
                seq += 1
                with rtsp_latest_cond:
                    rtsp_latest_frame = (seq, frame)
                    rtsp_latest_cond.notify()

        except Exception as e:
            print(f"[RTSP] 读取异常: {e}，5秒后重试...")
        finally:
            rtsp_connected = False
            if rtsp_cap is not None:
                rtsp_cap.release()
                rtsp_cap = None
            time.sleep(5)


def rtsp_process_loop():
    """处理线程：消费最新帧做检测/追踪/叠加/编码，追不上就丢帧保实时。"""
    global rtsp_frame, rtsp_debug_frame, rtsp_raw_jpeg
    global detect_frame_counter
    global person_events

    print(f"[DoorDetector] 视觉门检测器已启动（前30帧用于校准参考帧）")

    # 缓存上次门检测结果（降频复用）
    last_scores = door_state["scores"]
    last_is_open = False
    last_confidence = 0.0

    last_seq = 0
    while True:
        # 等待新帧（读取线程断流时继续等待）
        with rtsp_latest_cond:
            while rtsp_latest_frame is None or rtsp_latest_frame[0] == last_seq:
                rtsp_latest_cond.wait(timeout=5)
            last_seq, frame = rtsp_latest_frame

        try:
            detect_frame_counter += 1

            # ---- 保存原始帧（无叠加，供开门截图人体检测使用）----
            _, raw_jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
            with rtsp_frame_lock:
                rtsp_raw_jpeg = raw_jpeg.tobytes()

            # ---- 视觉门状态检测 ----
            is_open_visual, confidence, _, scores = door_detector.detect(frame)
            last_is_open = bool(is_open_visual)
            last_confidence = round(float(confidence), 2)
            last_scores = scores

            door_state["visual_detected"] = last_is_open
            door_state["visual_confidence"] = last_confidence
            door_state["scores"] = last_scores
            door_state["is_open"] = last_is_open
            person_tracker.door_state = door_state  # 注入门状态供计数判断

            # ---- 记录开门事件 ----
            record_door_event()

            # ---- 人员追踪（YOLO: 960x540 高分辨率推理）----
            small_frame = cv2.resize(frame, (960, 540))
            _, pevents = person_tracker.process_frame(small_frame, original_frame=frame)
            # ==== 自动开门（工作日 8:00~18:00，exit 方向，30s 冷却） ====
            if AUTO_OPEN_CONFIG.get("enabled"):
                now_dt = datetime.now()
                wday = now_dt.weekday()
                hour = now_dt.hour
                if wday in AUTO_OPEN_CONFIG.get("work_days", [0,1,2,3,4]) and \
                   AUTO_OPEN_CONFIG.get("work_start_hour", 8) <= hour < AUTO_OPEN_CONFIG.get("work_end_hour", 18):
                    for ev in (pevents or []):
                        if ev.get("direction") == "exit" and not ev.get("is_stranger") \
                           and ev.get("person_id") in AUTO_OPEN_CONFIG.get("person_ids", []):
                            pid = ev["person_id"]
                            if time.time() - _auto_open_last.get(pid, 0) >= AUTO_OPEN_CONFIG.get("cooldown", 30):
                                _auto_open_last[pid] = time.time()
                                hik_door_control("open")
            # ==== 自动开门结束 ====
            try:
                # 逐帧填充轨迹 ReID 样本（供跨越高分自举使用）
                person_tracker.collect_reid_samples(small_frame)
            except Exception as e:
                print(f"[ReID] 逐帧采集异常: {e}")
            if pevents:
                with person_events_lock:
                    person_events.extend(pevents)
                    if len(person_events) > 50:
                        person_events = person_events[-50:]
                socketio.emit("person_events", pevents)
                # 保存出门步态候选
                for ev in pevents:
                    if ev.get("gait_candidate"):
                        _store_gait_candidate(ev["gait_candidate"])
                try:
                    inside = person_db.get_currently_inside()
                    socketio.emit("personnel_update", {
                        "inside_count": len(inside),
                        "inside_persons": inside
                    })
                except Exception:
                    pass

            # ---- 实时识别（人脸+姿态+进出推测，约每0.6s一次）----
            if detect_frame_counter % 6 == 0:
                person_tracker.run_live_detection(frame)

            # ---- 人体框 + 方向箭头叠加 ----
            frame = person_tracker.overlay_bodies(frame)

            # ---- 叠加 HUD 信息到原帧 ----
            frame = overlay_hud(frame)

            # ---- 编码主帧 ----
            _, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])

            # ---- 调试帧：仅有人观看时生成（懒加载，按 debug_mode） ----
            if debug_viewers > 0:
                person_tracker.run_face_detection(frame)
                if debug_mode == "combined":
                    dbg = person_tracker.generate_combined_debug_frame(frame, door_detector)
                else:
                    dbg = person_tracker.generate_debug_panel(frame, debug_mode, door_detector)
                _, dbg_jpeg = cv2.imencode(".jpg", dbg, [cv2.IMWRITE_JPEG_QUALITY, 65])
                with rtsp_frame_lock:
                    rtsp_frame = jpeg.tobytes()
                    rtsp_debug_frame = dbg_jpeg.tobytes()
            else:
                with rtsp_frame_lock:
                    rtsp_frame = jpeg.tobytes()

        except Exception as e:
            print(f"[RTSP] 处理异常: {e}")
            time.sleep(0.5)


# 主画面 HUD 文字放大倍数（400%）
HUD_FONT_SCALE = 4.0


def overlay_hud(frame):
    """在视频帧上加 HUD 信息叠加层（文字放大，右对齐防溢出）"""
    h, w = frame.shape[:2]
    S = HUD_FONT_SCALE
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    margin = int(3 * S)

    def _ht(text, org, scale, color, thickness=1):
        cv2.putText(frame, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale * S, color,
                    max(1, int(thickness * S * 0.5)), cv2.LINE_AA)

    def _ht_right(text, y, scale, color, thickness=1):
        """右对齐到右边距，确保不超出画面"""
        thk = max(1, int(thickness * S * 0.5))
        (tw, _), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale * S, thk)
        x = max(margin, w - tw - margin)
        cv2.putText(frame, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale * S, color, thk, cv2.LINE_AA)

    # 半透明顶部栏
    bar_h = int(11 * S)
    overlay = frame.copy()
    cv2.rectangle(overlay, (0, 0), (w, bar_h), (0, 0, 0), -1)
    frame = cv2.addWeighted(overlay, 0.5, frame, 0.5, 0)
    ty = int(bar_h * 0.75)

    # 顶栏：时间戳 / 摄像头（左），门状态（右对齐）
    _ht(timestamp, (margin, ty), 0.5, (0, 200, 255))
    _ht(f"CAM-01 | {CAMERA_CONFIG['ip']}", (int(w * 0.30), ty), 0.5, (0, 180, 255))
    vis_detected = door_state.get("visual_detected", False)
    vis_conf = door_state.get("visual_confidence", 0)
    status = "OPEN" if vis_detected else "CLOSED"
    door_color = (0, 255, 100) if vis_detected else (255, 50, 50)
    _ht_right(f"DOOR: {status}", ty, 0.5, door_color)

    # 右下：AI 视觉状态（右对齐）
    vis_color = (0, 255, 100) if vis_detected else (0, 150, 255)
    _ht_right(f"AI: {status}", h - int(22 * S), 0.9, vis_color, 2)
    _ht_right(f"conf: {vis_conf:.0%}", h - int(12 * S), 0.45, vis_color)

    # 左下：统计
    today_opens = door_stats.get("today_total", 0)
    _ht(f"TODAY: {today_opens} opens", (margin, h - int(22 * S)), 0.55, (0, 255, 255))
    try:
        inside_count = person_db.get_inside_count()
        _ht(f"INSIDE: {inside_count}", (margin, h - int(12 * S)), 0.5, (0, 255, 100))
    except Exception:
        pass

    # 底部：REC / LIVE（左）+ 型号（右对齐）
    _ht("REC", (margin, h - int(3 * S)), 0.45, (0, 0, 255))
    if int(time.time()) % 2 == 0:
        cv2.circle(frame, (int(margin + 12 * S), h - int(4 * S)), max(2, int(1.2 * S)), (0, 0, 255), -1)
    _ht("LIVE", (int(margin + 16 * S), h - int(3 * S)), 0.45, (0, 200, 255))
    _ht_right("DS-2CD1345V2-LA", h - int(3 * S), 0.45, (0, 150, 255))

    return frame


def start_rtsp_capture():
    """启动 RTSP 读取线程 + 处理线程"""
    global rtsp_thread, rtsp_process_thread
    if rtsp_thread is None or not rtsp_thread.is_alive():
        rtsp_thread = threading.Thread(target=rtsp_reader_loop, daemon=True)
        rtsp_thread.start()
        print("[RTSP] 视频读取线程已启动")
    if rtsp_process_thread is None or not rtsp_process_thread.is_alive():
        rtsp_process_thread = threading.Thread(target=rtsp_process_loop, daemon=True)
        rtsp_process_thread.start()
        print("[RTSP] 帧处理线程已启动")

# ============================================================
# 模拟监控画面生成（RTSP 不可用时的回退方案）
# ============================================================
def generate_simulated_frame():
    """生成模拟监控画面（仅 RTSP 不可用时使用）"""
    width, height = 640, 480
    img = np.zeros((height, width, 3), dtype=np.uint8)
    img[:] = (30, 10, 5)  # BGR dark blue

    # 网格
    for x in range(0, width, 40):
        cv2.line(img, (x, 0), (x, height), (55, 25, 15), 1)
    for y in range(0, height, 40):
        cv2.line(img, (0, y), (width, y), (55, 25, 15), 1)

    # 提示文字
    cv2.putText(img, "RTSP 连接中...", (width//2 - 120, height//2 - 20),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 200, 0), 2, cv2.LINE_AA)
    cv2.putText(img, "等待摄像头视频流", (width//2 - 120, height//2 + 20),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 180, 0), 2, cv2.LINE_AA)

    # HUD 叠加
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cv2.putText(img, timestamp, (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 200, 0), 1, cv2.LINE_AA)
    cv2.putText(img, "CAM-01 | 主入口", (200, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 180, 0), 1, cv2.LINE_AA)
    cv2.putText(img, "REC", (10, height-10), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 255), 1, cv2.LINE_AA)
    cv2.putText(img, "CONNECTING...", (55, height-10), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 200, 0), 1, cv2.LINE_AA)
    cv2.putText(img, f"RTSP://{CAMERA_CONFIG['ip']}", (width - 250, height-10),
                cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 150, 0), 1, cv2.LINE_AA)

    _, jpeg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return jpeg.tobytes()


# ============================================================
# 门禁操作日志
# ============================================================
access_log = []


def add_log(action, details=""):
    log_entry = {
        "id": len(access_log) + 1,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "action": action,
        "details": details,
    }
    access_log.insert(0, log_entry)
    if len(access_log) > 50:
        access_log.pop()
    return log_entry


# ============================================================
# REST API
# ============================================================
@app.route("/api/health", methods=["GET"])
def health_check():
    """健康检查"""
    return jsonify({
        "status": "ok",
        "service": "门禁控制服务",
        "version": "2.0.0",
        "rtsp_connected": rtsp_connected,
        "camera_ip": CAMERA_CONFIG["ip"],
        "door_device": {
            "connected": hik_device_connected,
            "ip": DOOR_DEVICE_CONFIG["ip"],
            "model": DOOR_DEVICE_CONFIG["model"],
            "brand": DOOR_DEVICE_CONFIG["brand"],
        },
    })


@app.route("/api/door/status", methods=["GET"])
def get_door_status():
    """获取门禁状态"""
    return jsonify(
        {
            "code": 0,
            "data": {
                **door_state,
                "camera_url": "/api/camera/live",
                "rtsp_connected": rtsp_connected,
            },
            "message": "success",
        }
    )


@app.route("/api/door/open", methods=["POST"])
def open_door():
    """开门 - 通过 ISAPI 控制海康 DS-K1T341M 门禁设备（每次触发均执行）"""
    # DS-K1T341M 开门为脉冲触发，允许重复发送
    # 发送开门命令到海康设备
    success, msg = hik_door_control("open")

    if success:
        door_state["is_open"] = True
        door_state["last_action"] = "open"
        door_state["last_action_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        add_log("开门", f"ISAPI远程开门 → {DOOR_DEVICE_CONFIG['model']}")
        socketio.emit("door_state_changed", door_state)
        return jsonify({"code": 0, "message": msg, "data": door_state})
    else:
        add_log("开门失败", msg)
        return jsonify({"code": 2, "message": msg, "data": door_state})


@app.route("/api/door/close", methods=["POST"])
def close_door():
    """关门 - 通过 ISAPI 控制海康 DS-K1T341M 门禁设备"""
    if not door_state["is_open"]:
        return jsonify({"code": 1, "message": "门已处于关闭状态", "data": door_state})

    # 发送关门命令到海康设备
    success, msg = hik_door_control("close")

    if success:
        door_state["is_open"] = False
        door_state["last_action"] = "close"
        door_state["last_action_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        add_log("关门", f"ISAPI远程关门 → {DOOR_DEVICE_CONFIG['model']}")
        socketio.emit("door_state_changed", door_state)
        return jsonify({"code": 0, "message": msg, "data": door_state})
    else:
        add_log("关门失败", msg)
        return jsonify({"code": 2, "message": msg, "data": door_state})


@app.route("/api/door/toggle", methods=["POST"])
def toggle_door():
    """切换门状态（开/关）"""
    if door_state["is_open"]:
        return close_door()
    else:
        return open_door()


@app.route("/api/camera/live", methods=["GET"])
def camera_live():
    """获取监控画面（单帧JPEG）- 优先使用 RTSP 实时流"""
    with rtsp_frame_lock:
        if rtsp_frame is not None:
            return send_file(io.BytesIO(rtsp_frame), mimetype="image/jpeg")
    # RTSP 不可用时回退到模拟画面
    frame = generate_simulated_frame()
    return send_file(io.BytesIO(frame), mimetype="image/jpeg")


@app.route("/api/camera/stream")
def camera_stream():
    """MJPEG 视频流 - 持续推送帧"""
    def generate():
        while True:
            with rtsp_frame_lock:
                if rtsp_frame is not None:
                    frame = rtsp_frame
                else:
                    frame = generate_simulated_frame()
            yield (b"--frame\r\n"
                   b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n")
            time.sleep(0.05)
    return Response(generate(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.route("/api/camera/debug/stream")
def camera_debug_stream():
    """MJPEG 调试流 - 四画面合一（懒加载：无人观看时不生成）"""
    global debug_viewers, debug_mode

    def generate():
        global debug_viewers, debug_mode
        debug_mode = "combined"
        debug_viewers += 1
        try:
            while True:
                with rtsp_frame_lock:
                    if rtsp_debug_frame is not None:
                        frame = rtsp_debug_frame
                    else:
                        frame = generate_simulated_frame()
                yield (b"--frame\r\n"
                       b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n")
                time.sleep(0.05)
        except GeneratorExit:
            pass
        finally:
            debug_viewers = max(0, debug_viewers - 1)

    return Response(generate(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.route("/api/camera/debug/panel/<name>")
def camera_debug_panel(name):
    """MJPEG 调试单面板流 - name: door/face/body/pose"""
    global debug_viewers, debug_mode
    if name not in ("door", "face", "body", "pose"):
        name = "door"

    def generate():
        global debug_viewers, debug_mode
        debug_mode = name
        debug_viewers += 1
        try:
            while True:
                with rtsp_frame_lock:
                    if rtsp_debug_frame is not None:
                        frame = rtsp_debug_frame
                    else:
                        frame = generate_simulated_frame()
                yield (b"--frame\r\n"
                       b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n")
                time.sleep(0.05)
        except GeneratorExit:
            pass
        finally:
            debug_viewers = max(0, debug_viewers - 1)

    return Response(generate(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.route("/api/camera/status", methods=["GET"])
def camera_status():
    """获取摄像头连接状态"""
    return jsonify({
        "code": 0,
        "data": {
            "rtsp_connected": rtsp_connected,
            "camera_ip": CAMERA_CONFIG["ip"],
            "camera_model": "DS-2CD1345V2-LA",
            "rtsp_url": CAMERA_CONFIG["rtsp_main"],
            "visual_detection": {
                "enabled": True,
                "door_detected_open": door_state.get("visual_detected", False),
                "confidence": door_state.get("visual_confidence", 0),
            },
        },
        "message": "success",
    })


# ============================================================
# 实时识别 API
# ============================================================
@app.route("/api/detection/live", methods=["GET"])
def detection_live():
    """获取实时识别数据（人脸+姿态+进出推测）"""
    data = person_tracker.get_live_detection()
    data["door"] = {
        "visual_detected": door_state.get("visual_detected", False),
        "visual_confidence": door_state.get("visual_confidence", 0),
    }
    return jsonify({"code": 0, "data": data, "message": "success"})


@app.route("/api/recognition/recent", methods=["GET"])
def recognition_recent():
    """最近若干条人脸+姿态+方向+融合分数识别记录，供第一页浮动展示"""
    limit = min(request.args.get("limit", 3, type=int), 30)  # v4.25: 识别记录卡片滚动查看 30 条
    return jsonify({
        "code": 0,
        "data": person_tracker.get_recent_recognitions(limit=limit),
        "message": "success",
    })


@app.route("/api/detection/face.jpg", methods=["GET"])
def detection_face_jpeg():
    """获取最新检测到的人脸裁剪图"""
    jpeg = person_tracker.get_live_face_jpeg()
    if jpeg:
        return send_file(io.BytesIO(jpeg), mimetype="image/jpeg")
    return jsonify({"code": 1, "message": "暂无人脸"}), 404


@app.route("/api/door/stats", methods=["GET"])
def get_door_stats():
    """获取开关门统计数据"""
    return jsonify({
        "code": 0,
        "data": get_door_stats_data(),
        "message": "success",
    })


@app.route("/api/door/recent-opens", methods=["GET"])
def get_recent_opens():
    """获取最近 N 次开门记录（含截图信息）"""
    limit = request.args.get("limit", 10, type=int)
    try:
        records = db.get_recent_opens(limit)
        return jsonify({"code": 0, "data": records, "message": "success"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/door/snapshot/<int:event_id>", methods=["GET"])
def get_snapshot(event_id):
    """获取开门截图"""
    try:
        path = db.get_snapshot_path(event_id)
        if path and os.path.exists(path):
            return send_file(path, mimetype="image/jpeg")
        return jsonify({"code": 1, "message": "截图不存在"}), 404
    except Exception as e:
        return jsonify({"code": 1, "message": str(e)}), 500


# ============================================================
# 人员管理 API
# ============================================================

@app.route("/api/personnel/inside", methods=["GET"])
def get_inside_persons():
    """获取当前在公司内的人员列表"""
    try:
        inside = person_db.get_currently_inside()
        return jsonify({
            "code": 0,
            "data": {
                "count": len(inside),
                "persons": inside
            },
            "message": "success"
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/personnel/records", methods=["GET"])
def get_personnel_records():
    """获取人员进出记录"""
    limit = request.args.get("limit", 50, type=int)
    offset = request.args.get("offset", 0, type=int)
    date = request.args.get("date", None, type=str)
    try:
        records = person_db.get_access_records(limit=limit, offset=offset, date=date)
        inside_count = person_db.get_inside_count()
        return jsonify({
            "code": 0,
            "data": {
                "records": records,
                "inside_count": inside_count
            },
            "message": "success"
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/personnel/known", methods=["GET"])
def get_known_persons():
    """获取所有已知人员"""
    try:
        persons = person_db.get_all_known_persons()
        return jsonify({"code": 0, "data": persons, "message": "success"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/personnel/known", methods=["POST"])
def add_known_person_api():
    """添加已知人员"""
    try:
        data = request.get_json() or {}
        name = data.get("name", "").strip()
        if not name:
            return jsonify({"code": 1, "message": "姓名不能为空"})
        department = data.get("department", "")
        phone = data.get("phone", "")
        pid = person_db.add_known_person(name=name, department=department, phone=phone)
        return jsonify({"code": 0, "data": {"id": pid}, "message": "添加成功"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/personnel/known/<int:person_id>", methods=["DELETE"])
def delete_known_person(person_id):
    """删除已知人员"""
    try:
        person_db.delete_person(person_id)
        return jsonify({"code": 0, "message": "删除成功"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})
@app.route("/api/personnel/known/<int:person_id>", methods=["PUT"])
def update_person_api(person_id):
    """更新已知人员信息（人工标注）"""
    try:
        data = request.get_json() or {}
        name = data.get("name", "").strip()
        if name:
            person_db.update_person_name(person_id, name)
        return jsonify({"code": 0, "message": "更新成功"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/personnel/stats", methods=["GET"])
def get_personnel_stats():
    """获取人员统计"""
    date = request.args.get("date", None, type=str)
    try:
        stats = person_db.get_daily_personnel_stats(date)
        inside_count = person_db.get_inside_count()
        stats["current_inside"] = inside_count
        return jsonify({"code": 0, "data": stats, "message": "success"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/personnel/daily-stats", methods=["GET"])
def daily_people_stats():
    """今日人员统计（累计进入/离开/在内/峰值）"""
    try:
        stats = person_db.get_daily_stats_for_frontend()
        return jsonify({"code": 0, "data": stats, "message": "success"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/personnel/person/<int:person_id>/stats", methods=["GET"])
def get_person_stats_api(person_id):
    """获取特定人员统计"""
    try:
        stats = person_db.get_person_today_stats(person_id)
        return jsonify({"code": 0, "data": stats, "message": "success"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/personnel/tracked", methods=["GET"])
def get_tracked_persons_api():
    """获取当前追踪中的人员"""
    try:
        tracked = person_tracker.get_tracked_persons()
        return jsonify({"code": 0, "data": tracked, "message": "success"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/personnel/events", methods=["GET"])
def get_person_events_api():
    """获取最近的人员进出事件"""
    with person_events_lock:
        events = list(person_events)
    return jsonify({"code": 0, "data": events, "message": "success"})


# ============================================================
# 人脸管理 API
# ============================================================

@app.route("/api/faces", methods=["GET"])
def get_faces():
    """获取所有人员（含人脸注册状态）"""
    try:
        persons = person_db.get_persons_with_faces()
        return jsonify({"code": 0, "data": persons, "message": "success"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/faces/register", methods=["POST"])
def register_face():
    """注册人脸：上传照片 → 检测人脸 → 提取特征 → 绑定人员"""
    try:
        person_id = request.form.get("person_id", type=int)
        if not person_id:
            return jsonify({"code": 1, "message": "缺少 person_id"})

        # 从上传文件或 base64 获取图片
        if "photo" in request.files:
            file = request.files["photo"]
            img_bytes = file.read()
        elif request.is_json and request.get_json().get("image_base64"):
            img_bytes = base64.b64decode(request.get_json()["image_base64"])
        else:
            return jsonify({"code": 1, "message": "缺少照片（photo 文件或 image_base64）"})

        # 解码图片
        nparr = np.frombuffer(img_bytes, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return jsonify({"code": 1, "message": "图片解码失败"})

        # 先保存照片（不依赖 InsightFace）
        _, jpeg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
        photo_path = person_db.save_face_photo(person_id, jpeg.tobytes())
        person_db.update_face_embedding(person_id, None, photo_path)

        # 尝试提取人脸特征（InsightFace 可能未就绪）
        if face_recognizer.ready:
            success, msg = face_recognizer.register_face(person_id, img)
            if success:
                return jsonify({"code": 0, "message": msg})
            else:
                return jsonify({"code": 0, "message": f"照片已保存，但{msg}"})
        else:
            return jsonify({"code": 0, "message": "照片已保存，人脸特征待模型就绪后提取"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/faces/capture/<int:person_id>", methods=["POST"])
def capture_face(person_id):
    """从当前摄像头画面捕获人脸并注册"""
    try:
        with rtsp_frame_lock:
            if rtsp_frame is None:
                return jsonify({"code": 1, "message": "摄像头无画面"})
            frame_bytes = rtsp_frame

        nparr = np.frombuffer(frame_bytes, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return jsonify({"code": 1, "message": "帧解码失败"})

        success, msg = face_recognizer.register_face(person_id, img)
        if success:
            return jsonify({"code": 0, "message": msg})
        else:
            return jsonify({"code": 1, "message": msg})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/faces/<int:person_id>", methods=["DELETE"])
def delete_face(person_id):
    """删除人员的人脸特征"""
    try:
        person_db.update_face_embedding(person_id, None, None)
        return jsonify({"code": 0, "message": "人脸特征已删除"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})


@app.route("/api/samples/<int:person_id>/<sample_type>", methods=["DELETE"])
def delete_person_samples(person_id, sample_type):
    """删除某人的某类图库样本（v4.22 体征管理）。

    sample_type: face/reid/gait；face 同时清主特征与照片。
    """
    try:
        if sample_type not in ("face", "reid", "gait"):
            return jsonify({"code": 1, "message": "不支持的样本类型"}), 400
        n = person_db.delete_samples(person_id, sample_type)
        if sample_type == "face":
            face_recognizer.invalidate_gallery()
        label = {"face": "人脸", "reid": "ReID", "gait": "步态"}[sample_type]
        return jsonify({"code": 0, "message": f"已删除 {n} 条{label}样本"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/faces/register-reid/<int:person_id>", methods=["POST"])
def register_reid(person_id):
    """手动注册 ReID 样本：上传全身/半身照 → 提取 ReID 特征 → 入库

    支持 multipart/form-data（photo 文件字段）或 JSON（image_base64）。
    ReID 模型未就绪时返回 code=0 并提示稍后重试。
    """
    try:
        from reid_recognizer import MATCH_THRESHOLD

        # 获取图片
        if "photo" in request.files:
            file = request.files["photo"]
            img_bytes = file.read()
        elif request.is_json and request.get_json().get("image_base64"):
            img_bytes = base64.b64decode(request.get_json()["image_base64"])
        else:
            return jsonify({"code": 1, "message": "缺少照片（photo 文件或 image_base64）"})

        # 解码图片
        nparr = np.frombuffer(img_bytes, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return jsonify({"code": 1, "message": "图片解码失败"})

        # 检查模型可用
        if not reid_recognizer.ready:
            return jsonify({"code": 0, "message": "ReID 模型未就绪，请稍后重试"})

        # YOLO 自动人体检测裁剪：用户可上传全身照，自动检测人体区域
        crops = person_tracker.detect_persons(img) if person_tracker._ensure_yolo() else []
        if crops:
            # 取置信度最高的人体框
            body_crop, body_conf, body_bbox = crops[0]
            print(f"[ReID] 手动上传自动检测人体: conf={body_conf:.2f} "
                  f"bbox={body_bbox}")
        else:
            # 未检测到人体，使用原图（可能是用户已手动裁剪）
            body_crop = img
            print("[ReID] 手动上传未检测到人体，使用原图")

        # 提取 ReID embedding
        emb = reid_recognizer.embed(body_crop)
        if emb is None:
            return jsonify({"code": 1, "message": "ReID 特征提取失败"})

        # 去重入库
        stored = person_db.store_sample_dedup(
            person_id, emb,
            det_score=0.0,
            source="manual",
            sample_type="reid",
        )
        if stored:
            person = person_db.get_person_by_id(person_id)
            name = person.get("name", str(person_id)) if person else str(person_id)
            return jsonify({
                "code": 0,
                "data": {"sample_type": "reid", "source": "manual"},
                "message": f"{name} ReID 样本注册成功",
            })
        else:
            return jsonify({"code": 0, "message": "样本与已有样本相似，已跳过（去重）"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/reid/body-crops", methods=["GET"])
def get_body_crops():
    """返回最近 N 个开门截图人体框，供 ReID 关联页使用"""
    try:
        global _reid_body_crops
        limit = request.args.get("limit", _REID_CROP_MAX, type=int)
        with _reid_body_crops_lock:
            # 如果内存为空，从磁盘恢复
            if not _reid_body_crops and os.path.isdir(_REID_CROP_DIR):
                _restore_body_crops_from_disk()
            result = list(_reid_body_crops[:limit])
        for item in result:
            item["associated"] = item.get("associated_person_id") is not None
        return jsonify({"code": 0, "data": result, "message": "success"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/reid/body-crops/<crop_id>/photo", methods=["GET"])
def get_body_crop_photo(crop_id):
    """返回指定人体框截图"""
    try:
        fpath = os.path.join(os.path.dirname(__file__), "data", "reid_crops", crop_id)
        if not os.path.isfile(fpath):
            return jsonify({"code": 1, "message": "文件不存在"}), 404
        return send_file(fpath, mimetype="image/jpeg")
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/reid/associate", methods=["POST"])
def associate_body_crop():
    """将开门截图人体框与已知人员关联 → 提取 ReID → 入库

    JSON body: {"crop_id": "door_20260731_120000.jpg", "person_id": 43}
    """
    try:
        data = request.get_json() or {}
        crop_id = data.get("crop_id", "")
        person_id = data.get("person_id")
        if not crop_id or not person_id:
            return jsonify({"code": 1, "message": "缺少 crop_id 或 person_id"})
        person_id = int(person_id)

        # 读取裁剪图
        fpath = os.path.join(os.path.dirname(__file__), "data", "reid_crops", crop_id)
        if not os.path.isfile(fpath):
            return jsonify({"code": 1, "message": f"文件不存在: {crop_id}"}), 404

        img = cv2.imread(fpath)
        if img is None:
            return jsonify({"code": 1, "message": "图片读取失败"})

        if not reid_recognizer.ready:
            return jsonify({"code": 0, "message": "ReID 模型未就绪"})

        emb = reid_recognizer.embed(img)
        if emb is None:
            return jsonify({"code": 1, "message": "特征提取失败"})

        stored = person_db.store_sample_dedup(
            person_id, emb,
            det_score=0.0,
            source="manual",
            # v4.28: 回链裁剪图，DB 样本可溯源到 reid_crops 照片
            # （注意 reid_crops 磁盘上限 1w 张，超限清理后链接会失效）
            photo_path=f"data/reid_crops/{crop_id}",
            sample_type="reid",
        )

        # 标记已关联
        with _reid_body_crops_lock:
            for item in _reid_body_crops:
                if item["id"] == crop_id:
                    item["associated_person_id"] = person_id
                    break

        if stored:
            person = person_db.get_person_by_id(person_id)
            name = person.get("name", str(person_id)) if person else str(person_id)
            return jsonify({"code": 0, "message": f"已关联 {name}"})
        else:
            return jsonify({"code": 0, "message": "样本重复，已跳过"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})


@app.route("/api/gait/candidates", methods=["GET"])
def get_gait_candidates():
    """返回最近 N 个出门步态候选，供步态关联页使用。"""
    try:
        global _gait_candidates
        limit = request.args.get("limit", _GAIT_CROP_MAX, type=int)
        with _gait_candidates_lock:
            if not _gait_candidates and os.path.isdir(_GAIT_CROP_DIR):
                _restore_gait_candidates_from_disk()
            result = []
            for item in _gait_candidates[:limit]:
                result.append({
                    "id": item["id"],
                    "path": item["path"],
                    "ts": item["ts"],
                    "bbox": item["bbox"],
                    "associated": item.get("associated", False),
                    "associated_person_id": item.get("associated_person_id"),
                })
            return jsonify({"code": 0, "data": result, "message": "success"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})


@app.route("/api/gait/candidates/<crop_id>/photo", methods=["GET"])
def get_gait_candidate_photo(crop_id):
    """返回指定步态候选截图。"""
    try:
        fpath = os.path.join(os.path.dirname(__file__), "data", "gait_crops", f"{crop_id}.jpg")
        if not os.path.isfile(fpath):
            return jsonify({"code": 1, "message": "文件不存在"}), 404
        return send_file(fpath, mimetype="image/jpeg")
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})


@app.route("/api/gait/associate", methods=["POST"])
def associate_gait_candidate():
    """将出门步态候选与已知人员关联 → 把预存 gait embedding 入库。

    JSON body: {"crop_id": "gait_20260731_120000_000000", "person_id": 43}
    """
    try:
        data = request.get_json() or {}
        crop_id = data.get("crop_id", "")
        person_id = data.get("person_id")
        if not crop_id or person_id is None:
            return jsonify({"code": 1, "message": "缺少 crop_id 或 person_id"})
        person_id = int(person_id)

        # 从内存或磁盘定位候选
        candidate = None
        with _gait_candidates_lock:
            for item in _gait_candidates:
                if item["id"] == crop_id:
                    candidate = item
                    break
        if candidate is None:
            return jsonify({"code": 1, "message": f"候选不存在: {crop_id}"}), 404

        emb_path = candidate["embedding_path"]
        if not os.path.isfile(emb_path):
            return jsonify({"code": 1, "message": "embedding 文件不存在"}), 404
        emb = np.load(emb_path).astype(np.float32)

        stored = person_db.store_sample_dedup(
            person_id, emb,
            det_score=0.0,
            source="manual",
            sample_type="gait",
        )

        # 标记已关联
        with _gait_candidates_lock:
            for item in _gait_candidates:
                if item["id"] == crop_id:
                    item["associated"] = True
                    item["associated_person_id"] = person_id
                    break

        if stored:
            person = person_db.get_person_by_id(person_id)
            name = person.get("name", str(person_id)) if person else str(person_id)
            return jsonify({"code": 0, "message": f"已关联 {name}"})
        else:
            return jsonify({"code": 0, "message": "样本重复，已跳过"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})


@app.route("/api/faces/photo/<int:person_id>", methods=["GET"])
def get_face_photo(person_id):
    """供调试用的人员头像"""
    person = person_db.get_person_by_id(person_id)
    if not person or not person.get("face_photo_path"):
        return jsonify({"code": 1, "message": "无照片"}), 404
    photo_path = os.path.join(os.path.dirname(__file__), person["face_photo_path"])
    return send_file(photo_path, mimetype="image/jpeg")


# ============================================================
# 监督训练（NVR 回放识别 + 样本关联）
# ============================================================

@app.route("/api/supervised/start", methods=["POST"])
def supervised_start():
    """启动监督训练会话。

    JSON: {"date":"2026-07-31","window":"morning|evening|custom",
           "start_time":"10:00","end_time":"10:20"}  # custom 时必传
    """
    try:
        data = request.get_json() or {}
        date_str = data.get("date", "")
        window = data.get("window", "")
        ok, msg = supervised.start(
            date_str, window,
            start_time=data.get("start_time"),
            end_time=data.get("end_time"))
        return jsonify({"code": 0 if ok else 1, "message": msg})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})


@app.route("/api/supervised/stop", methods=["POST"])
def supervised_stop():
    supervised.stop()
    return jsonify({"code": 0, "message": "已停止"})


@app.route("/api/supervised/status", methods=["GET"])
def supervised_status():
    return jsonify({"code": 0, "data": supervised.status(), "message": "success"})


@app.route("/api/supervised/stream")
def supervised_stream():
    """监督训练标注画面 MJPEG 流"""
    def generate():
        while True:
            frame = supervised.get_frame()
            if frame is None:
                frame = generate_simulated_frame()
            yield (b"--frame\r\n"
                   b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n")
            time.sleep(0.05)
    return Response(generate(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.route("/api/supervised/samples", methods=["GET"])
def supervised_samples():
    return jsonify({"code": 0, "data": supervised.get_samples(), "message": "success"})


@app.route("/api/supervised/samples/<sample_id>/photo/<kind>", methods=["GET"])
def supervised_sample_photo(sample_id, kind):
    p = supervised.get_photo_path(sample_id, kind)
    if not p:
        return jsonify({"code": 1, "message": "图片不存在"}), 404
    return send_file(p, mimetype="image/jpeg")


@app.route("/api/supervised/associate", methods=["POST"])
def supervised_associate():
    """样本与已知人员关联入库。JSON: {"sample_id":"...","kind":"face|reid|gait","person_id":43}"""
    try:
        data = request.get_json() or {}
        sample_id = data.get("sample_id", "")
        kind = data.get("kind", "")
        person_id = data.get("person_id")
        if not sample_id or not kind or person_id is None:
            return jsonify({"code": 1, "message": "缺少 sample_id/kind/person_id"})
        ok, msg = supervised.associate(sample_id, kind, int(person_id))
        return jsonify({"code": 0 if ok else 1, "message": msg})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})


@app.route("/api/recognition/photo", methods=["GET"])
def recognition_photo():
    """按相对路径返回识别记录对应的人脸照片"""
    rel = request.args.get("path", "")
    if not rel or ".." in rel:
        return jsonify({"code": 1, "message": "非法路径"}), 400
    full = os.path.normpath(os.path.join(os.path.dirname(__file__), rel))
    base = os.path.normpath(os.path.join(os.path.dirname(__file__), "data"))
    if not full.startswith(base):
        return jsonify({"code": 1, "message": "越界"}), 400
    if not os.path.isfile(full):
        return jsonify({"code": 1, "message": "文件不存在"}), 404
    return send_file(full, mimetype="image/jpeg")


@app.route("/api/faces/re-extract", methods=["POST"])
def re_extract_embeddings():
    """为所有有照片但无特征的人员重新提取人脸特征"""
    try:
        persons = person_db.get_persons_with_faces()
        updated = 0
        failed = 0
        for p in persons:
            if p["has_face"] and not p.get("has_embedding") and p.get("face_photo_path"):
                photo_path = os.path.join(os.path.dirname(__file__), p["face_photo_path"])
                if not os.path.exists(photo_path):
                    failed += 1
                    continue
                img = cv2.imread(photo_path)
                if img is None:
                    failed += 1
                    continue
                success, msg = face_recognizer.register_face(p["id"], img)
                if success:
                    updated += 1
                    print(f"[FaceRec] 补提特征: {p['name']} (id={p['id']})")
                else:
                    failed += 1
        return jsonify({
            "code": 0,
            "message": f"特征提取完成：成功 {updated} 人，失败 {failed} 人",
            "data": {"updated": updated, "failed": failed},
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

# ============================================================
# 门禁取流 API（DS-K1T341M）
# ============================================================

@app.route("/api/door-capture/stream")
def door_capture_stream():
    """MJPEG 门禁设备视频流"""
    def generate():
        while True:
            frame = door_capture.get_frame()
            if frame:
                yield (b"--frame\r\n"
                       b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n")
            else:
                yield (b"--frame\r\n"
                       b"Content-Type: image/jpeg\r\n\r\n"
                       + generate_simulated_frame() + b"\r\n")
            time.sleep(0.1)
    return Response(generate(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.route("/api/door-capture/status", methods=["GET"])
def door_capture_status():
    """门禁取流状态"""
    return jsonify({
        "code": 0,
        "data": {
            "connected": door_capture.connected,
            "device_ip": DOOR_DEVICE_CONFIG["ip"],
            "device_model": DOOR_DEVICE_CONFIG["model"],
            "auto_capture": door_capture._auto_capture,
        },
        "message": "success",
    })


@app.route("/api/door-capture/candidates", methods=["GET"])
def door_capture_candidates():
    """获取抓拍候选人列表"""
    return jsonify({"code": 0, "data": door_capture.get_candidates(), "message": "success"})


@app.route("/api/door-capture/enroll", methods=["POST"])
def door_capture_enroll():
    """将候选人注册为已知人员"""
    try:
        data = request.get_json() or {}
        cid = data.get("candidate_id")
        name = data.get("name", "").strip()
        department = data.get("department", "")
        if not cid or not name:
            return jsonify({"code": 1, "message": "缺少 candidate_id 或 name"})
        ok, msg = door_capture.enroll_candidate(cid, name, department)
        return jsonify({"code": 0 if ok else 1, "message": msg})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/door-capture/candidates/<int:cid>", methods=["DELETE"])
def door_capture_delete_candidate(cid):
    """删除候选人"""
    door_capture.delete_candidate(cid)
    return jsonify({"code": 0, "message": "已删除"})


@app.route("/api/door-capture/photo/<path:filename>", methods=["GET"])
def door_capture_photo(filename):
    """获取抓拍照片"""
    filepath = os.path.join(os.path.dirname(__file__), "data", "captures", filename)
    if os.path.exists(filepath):
        return send_file(filepath, mimetype="image/jpeg")
    return jsonify({"code": 1, "message": "照片不存在"}), 404


@app.route("/api/door-capture/pull-persons", methods=["POST"])
def door_capture_pull_persons():
    """从门禁设备拉取已注册人员"""
    try:
        persons = door_capture.pull_device_persons()
        return jsonify({"code": 0, "data": persons, "message": f"拉取到 {len(persons)} 名人员"})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/door-capture/sync-to-facedb", methods=["POST"])
def door_capture_sync_to_facedb():
    """将设备人员同步到人脸库（创建 known_persons 记录）"""
    try:
        data = request.get_json() or {}
        persons = data.get("persons", [])
        if not persons:
            return jsonify({"code": 1, "message": "无人员数据"})
        created = 0
        skipped = 0
        existing = {p["name"] for p in person_db.get_all_known_persons()}
        for p in persons:
            name = p.get("name", "").strip()
            if not name:
                continue
            if name in existing:
                skipped += 1
                continue
            person_db.add_known_person(
                name=name,
                department=p.get("employee_no", ""),
                phone="",
            )
            existing.add(name)
            created += 1
        return jsonify({
            "code": 0,
            "message": f"同步完成：新增 {created} 人，跳过 {skipped} 人（已存在）",
            "data": {"created": created, "skipped": skipped},
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

@app.route("/api/door/detector/reset", methods=["POST"])
def reset_door_detector():
    """重置视觉检测器（重新采集参考帧）"""
    door_detector.reset_calibration()
    add_log("系统", "视觉检测器已重置，重新校准中...")
    return jsonify({"code": 0, "message": "检测器已重置，将在30帧后完成校准"})


@app.route("/api/logs", methods=["GET"])
def get_logs():
    """获取操作日志"""
    limit = request.args.get("limit", 20, type=int)
    return jsonify({"code": 0, "data": access_log[:limit], "message": "success"})


@app.route("/api/logs/backend", methods=["GET"])
def get_backend_logs():
    """读取后端运行日志，供前端调试页使用"""
    limit = min(request.args.get("limit", 200, type=int), 1000)
    log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "logs", "backend.log")
    log_path = os.path.abspath(log_path)
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-limit:]
        return jsonify({"code": 0, "data": lines, "message": "success"})
    except Exception as e:
        return jsonify({"code": 1, "data": [], "message": str(e)})


@app.route("/api/door/verifications", methods=["GET"])
def get_door_verifications():
    """门禁验证事件调试：最近验证记录 + 绑定结果"""
    return jsonify({
        "code": 0,
        "data": {
            "pending": correlator.get_recent_verifications(20),
            "bindings": correlator.get_bindings(20),
            "listener_connected": door_event_poller.connected,
        },
        "message": "success",
    })


@app.route("/api/door/face-samples/<int:person_id>", methods=["GET"])
def get_face_samples(person_id):
    """查看某人的多样本图库（调试用）"""
    try:
        samples = person_db.get_face_samples_for_person(person_id, "face")
        person = person_db.get_person_by_id(person_id)
        return jsonify({
            "code": 0,
            "data": {
                "person_name": person["name"] if person else None,
                "count": len(samples),
                "samples": [{"id": s["id"], "det_score": s["det_score"]} for s in samples],
            },
            "message": "success",
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"code": 1, "message": str(e)})

# ============================================================
# WebSocket 事件
# ============================================================
@socketio.on("connect")
def handle_connect():
    print("客户端已连接")
    emit("door_state_changed", door_state)
    emit("door_stats_changed", get_door_stats_data())
    # 推送当前人员信息
    try:
        inside = person_db.get_currently_inside()
        emit("personnel_update", {
            "inside_count": len(inside),
            "inside_persons": inside
        })
    except Exception as e:
        print(f"[WS] 人员数据推送失败: {e}")


@socketio.on("disconnect")
def handle_disconnect():
    print("客户端已断开")


@socketio.on("request_door_open")
def handle_request_door_open():
    if not door_state["is_open"]:
        door_state["is_open"] = True
        door_state["last_action"] = "open"
        door_state["last_action_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        add_log("开门", "WebSocket远程开门")
        socketio.emit("door_state_changed", door_state)


# ============================================================
# MQTT 客户端
# ============================================================
mqtt_client = None


def mqtt_thread_loop():
    """MQTT 后台线程：发布状态 + 响应查询"""
    global mqtt_client
    try:
        import paho.mqtt.client as mqtt
    except ImportError:
        print("[MQTT] paho-mqtt 未安装，MQTT 功能禁用")
        return

    def on_connect(client, userdata, flags, rc):
        if rc == 0:
            print(f"[MQTT] 已连接到 {MQTT_CONFIG['broker']}:{MQTT_CONFIG['port']}")
            client.subscribe(MQTT_CONFIG["topic_query"])
        else:
            print(f"[MQTT] 连接失败，rc={rc}")

    def on_message(client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode())
        except Exception:
            payload = {}
        if msg.topic == MQTT_CONFIG["topic_query"]:
            response = {
                "door_open": door_state["is_open"],
                "visual_detected": door_state.get("visual_detected", False),
                "visual_confidence": door_state.get("visual_confidence", 0),
                "today_opens": door_stats.get("today_total", 0),
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            client.publish(MQTT_CONFIG["topic_response"],
                          json.dumps(response, ensure_ascii=False))
            print(f"[MQTT] 响应查询: today_opens={response['today_opens']}")

    client = mqtt.Client(client_id=f"hikdoor_{os.getpid()}")
    client.on_connect = on_connect
    client.on_message = on_message
    mqtt_client = client

    last_publish = 0
    while True:
        try:
            client.connect(MQTT_CONFIG["broker"], MQTT_CONFIG["port"], 60)
            client.loop_start()
            while True:
                now = time.time()
                if now - last_publish >= MQTT_CONFIG["publish_interval"]:
                    status = {
                        "door_open": door_state["is_open"],
                        "visual_detected": door_state.get("visual_detected", False),
                        "today_opens": door_stats.get("today_total", 0),
                        "scores": door_state.get("scores", {}),
                        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    }
                    client.publish(MQTT_CONFIG["topic_status"],
                                  json.dumps(status, ensure_ascii=False))
                    last_publish = now
                time.sleep(1)
        except Exception as e:
            print(f"[MQTT] 连接断开: {e}，10秒后重连...")
            time.sleep(10)


def start_mqtt():
    """启动 MQTT 线程"""
    if not MQTT_CONFIG.get("enabled", True):
        print("[MQTT] 已禁用")
        return
    t = threading.Thread(target=mqtt_thread_loop, daemon=True)
    t.start()
    print("[MQTT] 线程已启动")


# ============================================================
# 静态文件托管（生产环境托管 Angular 前端）
# ============================================================
import os as _os

# 前端构建产物目录（Angular 17+ 输出到 dist/browser）
_FRONTEND_DIR = _os.path.join(_os.path.dirname(__file__), "..", "frontend", "dist", "browser")


@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def serve_frontend(path):
    """托管 Angular 前端静态文件，支持 SPA 路由回退"""
    MIME_MAP = {
        ".js": "application/javascript",
        ".css": "text/css",
        ".html": "text/html",
        ".json": "application/json",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".svg": "image/svg+xml",
        ".ico": "image/x-icon",
        ".woff": "font/woff",
        ".woff2": "font/woff2",
    }
    if path and _os.path.exists(_os.path.join(_FRONTEND_DIR, path)):
        filepath = _os.path.join(_FRONTEND_DIR, path)
        ext = _os.path.splitext(path)[1].lower()
        mimetype = MIME_MAP.get(ext, "application/octet-stream")
        with open(filepath, "rb") as f:
            content = f.read()
        resp = Response(content, mimetype=mimetype)
        resp.headers["Content-Type"] = mimetype  # 覆盖 Flask 自动添加的 charset
        return resp
    # SPA fallback
    with open(_os.path.join(_FRONTEND_DIR, "index.html"), "rb") as f:
        content = f.read()
    resp = Response(content, mimetype="text/html")
    resp.headers["Content-Type"] = "text/html"
    return resp


# ============================================================
# 启动服务
# ============================================================
if __name__ == "__main__":
    print("=" * 60)
    print("  海康威视门禁控制服务 v2.0.0")
    print("  HIKVISION Access Control Service")
    print("=" * 60)
    print(f"  REST API:    http://localhost:5000")
    print(f"  监控画面:    http://localhost:5000/api/camera/live")
    print(f"  MJPEG 流:    http://localhost:5000/api/camera/stream")
    print(f"  摄像头 RTSP: {CAMERA_CONFIG['rtsp_main']}")
    print(f"  门禁设备:    {DOOR_DEVICE_CONFIG['model']} @ {DOOR_DEVICE_CONFIG['ip']}")
    print("=" * 60)

    # 初始化数据库
    db.init_db()
    person_db.init_person_db()
    print("[PersonTracker] 人员追踪系统已启动")

    # 检查门禁设备连接
    print("[HIK] 正在检查门禁设备连接...")
    if hik_check_connection():
        print(f"[HIK] DS-K1T341M 设备连接成功！({DOOR_DEVICE_CONFIG['ip']})")
    else:
        print(f"[HIK] 设备连接失败，开门/关门将通过 ISAPI 尝试发送")

    # 启动 RTSP 视频捕获线程
    start_rtsp_capture()

    # 启动门禁设备取流（DS-K1T341M）
    door_capture.start()

    # 启动门禁验证轮询（AcsEvent 轮询，替代 alertStream）
    door_event_poller.start(on_verification=correlator.on_verification)
    print("[DoorEvt] 门禁验证轮询已启动")

    # 启动 MQTT 客户端
    start_mqtt()

    socketio.run(app, host="0.0.0.0", port=10110, debug=False, allow_unsafe_werkzeug=True)
