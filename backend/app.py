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

from door_detector import GlassDoorDetector
from hik_event_reader import HikEventReader
import db
import person_db
from person_tracker import PersonTracker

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

        # 抓取当前帧作为开门截图
        snapshot_bytes = None
        with rtsp_frame_lock:
            if rtsp_frame is not None:
                snapshot_bytes = rtsp_frame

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
# 门禁状态管理
# ============================================================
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
# 人员追踪器
# ============================================================
person_tracker = PersonTracker()
person_events = []  # 最近的人员进出事件
person_events_lock = threading.Lock()

# ============================================================
# 海康门禁设备事件读取器
# ============================================================
hik_event_reader = HikEventReader(DOOR_DEVICE_CONFIG)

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
rtsp_debug_frame = None    # 调试帧（bytes，含检测ROI标注）
rtsp_frame_lock = threading.Lock()
rtsp_connected = False
rtsp_cap = None
rtsp_thread = None
debug_viewers = 0          # 调试流活跃观看者计数
detect_frame_counter = 0   # 门检测帧计数器

def rtsp_capture_loop():
    """后台线程：持续从 RTSP 流读取帧"""
    global rtsp_frame, rtsp_debug_frame, rtsp_connected, rtsp_cap, detect_frame_counter

    rtsp_url = CAMERA_CONFIG["rtsp_sub"]  # 子码流 640x360，CPU友好

    # 缓存上次门检测结果（降频复用）
    last_scores = door_state["scores"]
    last_is_open = False
    last_confidence = 0.0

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
            print(f"[DoorDetector] 视觉门检测器已启动（前30帧用于校准参考帧）")

            while True:
                ret, frame = cap.read()
                if not ret:
                    print("[RTSP] 读取帧失败，重新连接...")
                    break

                detect_frame_counter += 1

                # ---- 跳帧：每3帧只处理1帧，其余复用上次编码结果 ----
                if detect_frame_counter % 3 != 0:
                    continue

                # ---- 视觉门状态检测（每3帧一次，与跳帧同步） ----
                is_open_visual, confidence, _, scores = door_detector.detect(frame)
                last_is_open = bool(is_open_visual)
                last_confidence = round(float(confidence), 2)
                last_scores = scores

                door_state["visual_detected"] = last_is_open
                door_state["visual_confidence"] = last_confidence
                door_state["scores"] = last_scores
                door_state["is_open"] = last_is_open

                # ---- 记录开门事件 ----
                record_door_event()

                # ---- 人员追踪（HOG: 480x270）----
                small_frame = cv2.resize(frame, (480, 270))
                _, pevents = person_tracker.process_frame(small_frame, original_frame=frame)
                if pevents:
                    with person_events_lock:
                        person_events.extend(pevents)
                        if len(person_events) > 50:
                            person_events = person_events[-50:]
                    socketio.emit("person_events", pevents)
                    try:
                        inside = person_db.get_currently_inside()
                        socketio.emit("personnel_update", {
                            "inside_count": len(inside),
                            "inside_persons": inside
                        })
                    except Exception:
                        pass

                # ---- 人体框 + 方向箭头叠加 ----
                frame = person_tracker.overlay_bodies(frame)

                # ---- 叠加 HUD 信息到原帧 ----
                frame = overlay_hud(frame)

                # ---- 编码主帧 ----
                _, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])

                # ---- 调试帧：仅有人观看时生成（懒加载） ----
                if debug_viewers > 0:
                    tracker_debug = person_tracker.generate_debug_frame(frame)
                    tracker_debug = door_detector.draw_rois(tracker_debug)
                    _, debug_jpeg = cv2.imencode(".jpg", tracker_debug, [cv2.IMWRITE_JPEG_QUALITY, 50])
                    with rtsp_frame_lock:
                        rtsp_frame = jpeg.tobytes()
                        rtsp_debug_frame = debug_jpeg.tobytes()
                else:
                    with rtsp_frame_lock:
                        rtsp_frame = jpeg.tobytes()

        except Exception as e:
            print(f"[RTSP] 异常: {e}，5秒后重试...")
        finally:
            rtsp_connected = False
            if rtsp_cap is not None:
                rtsp_cap.release()
                rtsp_cap = None
            time.sleep(5)


def overlay_hud(frame):
    """在视频帧上加 HUD 信息叠加层"""
    h, w = frame.shape[:2]
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 半透明顶部栏
    overlay = frame.copy()
    cv2.rectangle(overlay, (0, 0), (w, 40), (0, 0, 0), -1)
    frame = cv2.addWeighted(overlay, 0.5, frame, 0.5, 0)

    # 时间戳
    cv2.putText(frame, timestamp, (10, 25), cv2.FONT_HERSHEY_SIMPLEX,
                0.5, (0, 200, 255), 1, cv2.LINE_AA)

    # 摄像头标识
    cv2.putText(frame, f"CAM-01 | {CAMERA_CONFIG['ip']}", (200, 25),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 180, 255), 1, cv2.LINE_AA)

    # 视觉检测结果（放大显示）
    vis_detected = door_state.get("visual_detected", False)
    vis_conf = door_state.get("visual_confidence", 0)
    vis_color = (0, 255, 100) if vis_detected else (0, 150, 255)
    vis_status = "OPEN" if vis_detected else "CLOSED"
    # 视觉状态大字
    cv2.putText(frame, f"AI: {vis_status}", (w - 220, h - 80),
                cv2.FONT_HERSHEY_SIMPLEX, 0.9, vis_color, 2, cv2.LINE_AA)
    cv2.putText(frame, f"conf: {vis_conf:.0%}", (w - 220, h - 55),
                cv2.FONT_HERSHEY_SIMPLEX, 0.45, vis_color, 1, cv2.LINE_AA)

    # 今日开门次数
    today_opens = door_stats.get("today_total", 0)
    cv2.putText(frame, f"TODAY: {today_opens} opens", (10, h - 80),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 1, cv2.LINE_AA)

    # 当前在内人数
    try:
        inside_count = person_db.get_inside_count()
        cv2.putText(frame, f"INSIDE: {inside_count}", (10, h - 55),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 100), 1, cv2.LINE_AA)
    except Exception:
        pass

    # 门禁状态（统一使用视觉检测结果）
    vis_detected = door_state.get("visual_detected", False)
    status = "OPEN" if vis_detected else "CLOSED"
    color = (0, 255, 100) if vis_detected else (255, 50, 50)
    cv2.putText(frame, f"DOOR: {status}", (w - 180, 25),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1, cv2.LINE_AA)

    # 视觉检测结果小字（保留兼容）
    vis_text = f"CV: {'OPEN' if vis_detected else 'CLOSED'} {vis_conf:.0%}"
    cv2.putText(frame, vis_text, (w - 350, 50),
                cv2.FONT_HERSHEY_SIMPLEX, 0.45, vis_color, 1, cv2.LINE_AA)

    # REC 标识
    cv2.putText(frame, "REC", (10, h - 10), cv2.FONT_HERSHEY_SIMPLEX,
                0.45, (0, 0, 255), 1, cv2.LINE_AA)
    if int(time.time()) % 2 == 0:
        cv2.circle(frame, (45, h - 14), 4, (0, 0, 255), -1)
    cv2.putText(frame, "LIVE", (55, h - 10), cv2.FONT_HERSHEY_SIMPLEX,
                0.45, (0, 200, 255), 1, cv2.LINE_AA)

    # 底部型号
    cv2.putText(frame, "DS-2CD1345V2-LA", (w - 180, h - 10),
                cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 150, 255), 1, cv2.LINE_AA)

    return frame


def start_rtsp_capture():
    """启动 RTSP 捕获线程"""
    global rtsp_thread
    if rtsp_thread is None or not rtsp_thread.is_alive():
        rtsp_thread = threading.Thread(target=rtsp_capture_loop, daemon=True)
        rtsp_thread.start()
        print("[RTSP] 视频捕获线程已启动")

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
    """MJPEG 调试视频流 - 显示检测 ROI 和评分（懒加载：无人观看时不生成）"""
    global debug_viewers

    def generate():
        global debug_viewers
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
            "rtsp_url": CAMERA_CONFIG["rtsp_sub"],
            "visual_detection": {
                "enabled": True,
                "door_detected_open": door_state.get("visual_detected", False),
                "confidence": door_state.get("visual_confidence", 0),
            },
        },
        "message": "success",
    })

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
        return jsonify({"code": 1, "message": str(e)})


@app.route("/api/personnel/known", methods=["GET"])
def get_known_persons():
    """获取所有已知人员"""
    try:
        persons = person_db.get_all_known_persons()
        return jsonify({"code": 0, "data": persons, "message": "success"})
    except Exception as e:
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
        return jsonify({"code": 1, "message": str(e)})


@app.route("/api/personnel/known/<int:person_id>", methods=["DELETE"])
def delete_known_person(person_id):
    """删除已知人员"""
    try:
        person_db.delete_person(person_id)
        return jsonify({"code": 0, "message": "删除成功"})
    except Exception as e:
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
        return jsonify({"code": 1, "message": str(e)})


# ============================================================
# 设备端事件 API（DS-K1T341M ISAPI）
# ============================================================
@app.route("/api/device/events", methods=["GET"])
def get_device_events():
    """获取门禁设备事件列表"""
    limit = request.args.get("limit", 50, type=int)
    category = request.args.get("category", None, type=str)
    try:
        events = hik_event_reader.get_events(limit=limit, category=category)
        return jsonify({"code": 0, "data": events, "message": "success"})
    except Exception as e:
        return jsonify({"code": 1, "message": str(e)})


@app.route("/api/device/persons", methods=["GET"])
def get_device_persons():
    """获取设备端已注册人员"""
    try:
        persons = hik_event_reader.get_persons()
        return jsonify({"code": 0, "data": persons, "message": "success"})
    except Exception as e:
        return jsonify({"code": 1, "message": str(e)})


@app.route("/api/device/strangers", methods=["GET"])
def get_device_strangers():
    """获取设备端陌生人记录"""
    limit = request.args.get("limit", 50, type=int)
    try:
        strangers = hik_event_reader.get_strangers(limit=limit)
        return jsonify({"code": 0, "data": strangers, "message": "success"})
    except Exception as e:
        return jsonify({"code": 1, "message": str(e)})


@app.route("/api/device/refresh", methods=["POST"])
def refresh_device_data():
    """手动刷新设备人员列表"""
    try:
        hik_event_reader.refresh_persons()
        return jsonify({"code": 0, "message": "刷新成功"})
    except Exception as e:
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
        return jsonify({"code": 1, "message": str(e)})


@app.route("/api/personnel/person/<int:person_id>/stats", methods=["GET"])
def get_person_stats_api(person_id):
    """获取特定人员统计"""
    try:
        stats = person_db.get_person_today_stats(person_id)
        return jsonify({"code": 0, "data": stats, "message": "success"})
    except Exception as e:
        return jsonify({"code": 1, "message": str(e)})


@app.route("/api/personnel/tracked", methods=["GET"])
def get_tracked_persons_api():
    """获取当前追踪中的人员"""
    try:
        tracked = person_tracker.get_tracked_persons()
        return jsonify({"code": 0, "data": tracked, "message": "success"})
    except Exception as e:
        return jsonify({"code": 1, "message": str(e)})


@app.route("/api/personnel/events", methods=["GET"])
def get_person_events_api():
    """获取最近的人员进出事件"""
    with person_events_lock:
        events = list(person_events)
    return jsonify({"code": 0, "data": events, "message": "success"})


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
    print(f"  摄像头 RTSP: {CAMERA_CONFIG['rtsp_sub']}")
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

    # 启动设备事件轮询
    hik_event_reader.start()

    # 启动 MQTT 客户端
    start_mqtt()

    socketio.run(app, host="0.0.0.0", port=10110, debug=False, allow_unsafe_werkzeug=True)
