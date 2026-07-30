# -*- coding: utf-8 -*-
"""
门禁设备取流模块 - DS-K1T341M RTSP 取流 + 自动人脸抓拍 + ISAPI 人员拉取
"""
import json
import os
import re
import threading
import time
from datetime import datetime

import cv2
import numpy as np
import requests
from requests.auth import HTTPDigestAuth

import person_db

CAPTURE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "captures")


class DoorCapture:
    """DS-K1T341M 门禁设备取流 + 自动人脸抓拍"""

    def __init__(self, device_config, face_recognizer=None):
        self._cfg = device_config
        self._face_rec = face_recognizer

        # RTSP 状态
        self._frame = None
        self._frame_lock = threading.Lock()
        self._connected = False
        self._thread = None
        self._running = False

        # 自动抓拍
        self._auto_capture = True
        self._capture_interval = 5
        self._last_capture_time = 0
        self._candidates = []
        self._candidates_lock = threading.Lock()

        # ISAPI
        self._base_url = f"http://{device_config['ip']}"
        self._auth = HTTPDigestAuth(device_config["username"], device_config["password"])
        self._timeout = device_config.get("timeout", 8)

        os.makedirs(CAPTURE_DIR, exist_ok=True)

    # ============================================================
    # RTSP 取流
    # ============================================================
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._running = True
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()
        print(f"[DoorCap] 门禁取流线程已启动 → {self._cfg['ip']}")

    def stop(self):
        self._running = False

    def _capture_loop(self):
        rtsp_url = (
            f"rtsp://{self._cfg['username']}:{self._cfg['password']}"
            f"@{self._cfg['ip']}:554/Streaming/Channels/102"
        )
        while self._running:
            try:
                print(f"[DoorCap] 连接门禁设备 {self._cfg['ip']}...")
                cap = cv2.VideoCapture(rtsp_url, cv2.CAP_FFMPEG)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 2)

                if not cap.isOpened():
                    print("[DoorCap] 连接失败，10秒后重试...")
                    time.sleep(10)
                    continue

                self._connected = True
                w = cap.get(cv2.CAP_PROP_FRAME_WIDTH)
                h = cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
                print(f"[DoorCap] 门禁设备连接成功！{int(w)}x{int(h)}")
                frame_count = 0

                while self._running:
                    ret, frame = cap.read()
                    if not ret:
                        print("[DoorCap] 读取失败，重连...")
                        break

                    frame_count += 1
                    # 每2帧存1帧（门禁设备帧率不高）
                    if frame_count % 2 != 0:
                        continue

                    _, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
                    with self._frame_lock:
                        self._frame = jpeg.tobytes()

                    # 自动抓拍人脸
                    if (self._auto_capture and self._face_rec
                            and time.time() - self._last_capture_time > self._capture_interval):
                        self._last_capture_time = time.time()
                        self._try_capture(frame)

                cap.release()
            except Exception as e:
                print(f"[DoorCap] 异常: {e}")
            finally:
                self._connected = False
            if self._running:
                time.sleep(10)

    def _try_capture(self, frame):
        """尝试从帧中抓拍人脸"""
        if not self._face_rec:
            return
        try:
            faces = self._face_rec.detect_and_embed(frame)
            for bbox, embedding, det_score in faces:
                if det_score < 0.45:
                    continue
                # 检查是否与已有候选人重复
                if self._is_duplicate(embedding):
                    continue
                # 保存抓拍
                face_jpeg = self._face_rec.crop_face(frame, bbox, expand=0.4)
                if not face_jpeg:
                    continue
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                fname = f"cap_{ts}_{int(det_score * 100)}.jpg"
                fpath = os.path.join(CAPTURE_DIR, fname)
                with open(fpath, "wb") as f:
                    f.write(face_jpeg)

                candidate = {
                    "id": len(self._candidates) + 1,
                    "photo_path": f"data/captures/{fname}",
                    "det_score": round(det_score, 3),
                    "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "embedding": embedding,
                    "enrolled": False,
                    "enrolled_as": None,
                }
                with self._candidates_lock:
                    self._candidates.append(candidate)
                    if len(self._candidates) > 100:
                        self._candidates = self._candidates[-100:]
                print(f"[DoorCap] 抓拍人脸 score={det_score:.2f} → {fname}")
        except Exception as e:
            print(f"[DoorCap] 抓拍异常: {e}")

    def _is_duplicate(self, embedding, threshold=0.55):
        """检查是否与已有候选人重复"""
        with self._candidates_lock:
            for c in self._candidates:
                if c.get("embedding") is not None:
                    sim = float(np.dot(embedding, c["embedding"]))
                    if sim > threshold:
                        return True
        return False

    def get_frame(self):
        with self._frame_lock:
            return self._frame

    def detect_faces_now(self):
        """从当前门禁画面检测人脸，返回 [(embedding, det_score, face_jpeg), ...]

        门禁机为正面平视机位，验证瞬间拍到的是高质量正脸。
        """
        if not self._face_rec:
            return []
        jpeg = self.get_frame()
        if not jpeg:
            return []
        arr = np.frombuffer(jpeg, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None:
            return []
        results = []
        try:
            for bbox, embedding, det_score in self._face_rec.detect_and_embed(frame):
                face_jpeg = self._face_rec.crop_face(frame, bbox, expand=0.4)
                results.append((embedding, det_score, face_jpeg))
        except Exception as e:
            print(f"[DoorCap] 即时人脸检测异常: {e}")
        return results

    @property
    def connected(self):
        return self._connected

    def get_candidates(self):
        """获取抓拍候选人列表（不含 embedding）"""
        with self._candidates_lock:
            return [
                {
                    "id": c["id"],
                    "photo_path": c["photo_path"],
                    "det_score": c["det_score"],
                    "time": c["time"],
                    "enrolled": c["enrolled"],
                    "enrolled_as": c["enrolled_as"],
                }
                for c in reversed(self._candidates)
            ]

    def enroll_candidate(self, candidate_id, name, department=""):
        """将候选人注册为已知人员"""
        with self._candidates_lock:
            target = None
            for c in self._candidates:
                if c["id"] == candidate_id:
                    target = c
                    break
            if not target:
                return False, "候选人不存在"
            if target["enrolled"]:
                return False, f"已注册为 {target['enrolled_as']}"

            embedding = target.get("embedding")
            if embedding is None:
                return False, "无特征向量"

            # 创建人员
            pid = person_db.add_known_person(
                name=name, department=department,
                face_photo_path=target["photo_path"]
            )
            # 写入特征
            emb_bytes = embedding.astype(np.float32).tobytes()
            person_db.update_face_embedding(pid, emb_bytes, target["photo_path"])

            target["enrolled"] = True
            target["enrolled_as"] = name
            print(f"[DoorCap] 候选人 #{candidate_id} → 注册为 {name} (id={pid})")
            return True, f"已注册为 {name}"

    def delete_candidate(self, candidate_id):
        with self._candidates_lock:
            self._candidates = [c for c in self._candidates if c["id"] != candidate_id]

    # ============================================================
    # ISAPI 人员拉取
    # ============================================================
    def pull_device_persons(self):
        """从 DS-K1T341M 拉取已注册人员列表"""
        url = f"{self._base_url}/ISAPI/AccessControl/UserInfo/Search?format=json"
        all_persons = []
        page_size = 10
        page = 1

        while page <= 50:
            body = json.dumps({
                "UserInfoSearchCond": {
                    "searchID": "pull-001",
                    "maxResults": page_size,
                    "searchResultPosition": (page - 1) * page_size,
                }
            })
            try:
                r = requests.post(
                    url, data=body, auth=self._auth,
                    timeout=self._timeout,
                    headers={"Content-Type": "application/json"},
                )
                if r.status_code != 200:
                    print(f"[DoorCap] ISAPI UserInfo HTTP {r.status_code}")
                    break

                text = _strip_trailing_commas(r.text)
                data = json.loads(text)
                info_list = (data.get("UserInfoSearch") or {}).get("UserInfo", [])
                if not info_list:
                    break

                for u in info_list:
                    all_persons.append({
                        "employee_no": u.get("employeeNo", ""),
                        "name": u.get("name", ""),
                        "user_type": u.get("userType", ""),
                        "face_count": u.get("numOfFace", 0),
                        "card_count": u.get("numOfCard", 0),
                        "fp_count": u.get("numOfFP", 0),
                        "valid": u.get("Valid", {}).get("enable", True)
                            if isinstance(u.get("Valid"), dict) else True,
                    })

                total = (data.get("UserInfoSearch") or {}).get("totalMatches", 0)
                if page * page_size >= total:
                    break
                page += 1
            except Exception as e:
                print(f"[DoorCap] ISAPI 拉取异常: {e}")
                break

        print(f"[DoorCap] 从设备拉取到 {len(all_persons)} 名人员")
        return all_persons

    def pull_device_faces(self):
        """从 DS-K1T341M 人脸库拉取人脸图片（FDLib）"""
        url = f"{self._base_url}/ISAPI/Intelligent/FDLib/FDSetUp"
        faces = []
        try:
            # 先获取人脸库信息
            body = json.dumps({
                "FDLibSearchCond": {
                    "searchID": "face-pull",
                    "maxResults": 50,
                    "searchResultPosition": 0,
                }
            })
            r = requests.post(
                url, data=body, auth=self._auth,
                timeout=self._timeout,
                headers={"Content-Type": "application/json"},
            )
            if r.status_code == 200:
                text = _strip_trailing_commas(r.text)
                data = json.loads(text)
                fd_list = (data.get("FDLibSearch") or {}).get("FDLib", [])
                for fd in fd_list:
                    faces.append({
                        "fd_id": fd.get("FDID", ""),
                        "name": fd.get("name", ""),
                        "face_count": fd.get("faceNum", 0),
                    })
        except Exception as e:
            print(f"[DoorCap] FDLib 拉取异常: {e}")
        return faces

    def check_connection(self):
        """检查设备连接"""
        try:
            r = requests.get(
                f"{self._base_url}/ISAPI/System/deviceInfo",
                auth=self._auth, timeout=5,
            )
            return r.status_code == 200
        except Exception:
            return False


def _strip_trailing_commas(text):
    """修复海康非标准 JSON（尾随逗号）"""
    return re.sub(r',\s*([}\]])', r'\1', text)
