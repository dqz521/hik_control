# -*- coding: utf-8 -*-
"""
DS-K1T341M 门禁事件订阅 + 验证↔跨越关联绑定

订阅门禁设备 ISAPI alertStream（刷卡/人脸验证通过事件），
与视觉门线跨越事件在时间窗内关联：
  验证通过 + 窗口内仅一人跨越 → 身份确定
  → 回写 access_records + 人脸 embedding 积累进 face_samples 多样本图库
"""
import re
import threading
import time
import xml.etree.ElementTree as ET
from collections import deque

import numpy as np
import requests
from requests.auth import HTTPDigestAuth

import person_db

# 关联窗口（秒）：验证事件前 WINDOW_BEFORE ~ 后 WINDOW_AFTER 内的跨越
WINDOW_BEFORE = 2.0
WINDOW_AFTER = 15.0
# 验证事件超过该时长未绑定则过期
PENDING_TTL = WINDOW_AFTER + 5.0
# face_samples 去重阈值：与已有样本相似度 ≥ 此值则不再积累
SAMPLE_DEDUP_SIM = 0.65
# 每人样本上限（超出按 det_score 最低淘汰）
MAX_SAMPLES_PER_PERSON = 20

_EVENT_RE = re.compile(rb"<EventNotificationAlert.*?</EventNotificationAlert>", re.S)


class DoorEventListener:
    """订阅 DS-K1T341M ISAPI alertStream 事件流"""

    def __init__(self, device_config):
        self._cfg = device_config
        self._auth = HTTPDigestAuth(
            device_config["username"], device_config["password"])
        self._url = (f"http://{device_config['ip']}"
                     f"/ISAPI/Event/notification/alertStream")
        self._running = False
        self._thread = None
        self._connected = False
        self._on_verification = None

    @property
    def connected(self):
        return self._connected

    def start(self, on_verification):
        self._on_verification = on_verification
        if self._thread and self._thread.is_alive():
            return
        self._running = True
        self._thread = threading.Thread(target=self._stream_loop, daemon=True)
        self._thread.start()
        print(f"[DoorEvt] 门禁事件订阅线程已启动 → {self._cfg['ip']}")

    def _stream_loop(self):
        while self._running:
            try:
                with requests.get(self._url, auth=self._auth, stream=True,
                                  timeout=(5, 70)) as r:
                    if r.status_code != 200:
                        print(f"[DoorEvt] alertStream HTTP {r.status_code}，10s后重试")
                        time.sleep(10)
                        continue
                    self._connected = True
                    print("[DoorEvt] 事件流已连接")
                    buf = b""
                    for chunk in r.iter_content(chunk_size=4096):
                        if not self._running:
                            break
                        buf += chunk
                        buf = self._drain_events(buf)
            except requests.exceptions.ReadTimeout:
                print("[DoorEvt] 事件流读超时，重连...")
            except Exception as e:
                print(f"[DoorEvt] 事件流异常: {e}，10s后重连")
            finally:
                self._connected = False
            if self._running:
                time.sleep(10)

    def _drain_events(self, buf):
        """从字节缓冲中提取完整事件块并解析"""
        while True:
            m = _EVENT_RE.search(buf)
            if not m:
                # 防无限增长，保留尾部可能不完整的一段
                return buf[-65536:] if len(buf) > 65536 else buf
            block = m.group(0)
            buf = buf[m.end():]
            try:
                v = _parse_event_xml(block)
            except Exception as e:
                print(f"[DoorEvt] 事件解析失败: {e}")
                continue
            if v and self._on_verification:
                self._on_verification(v)


def _parse_event_xml(block):
    """解析 EventNotificationAlert；仅含身份信息的 AccessControllerEvent 算验证通过"""
    text = block.decode("utf-8", errors="replace")
    text = re.sub(r'\sxmlns="[^"]*"', "", text, count=1)
    root = ET.fromstring(text)

    def ft(tag):
        el = root.find(f".//{tag}")
        return el.text.strip() if el is not None and el.text else ""

    if ft("eventType") != "AccessControllerEvent":
        return None
    employee_no = ft("employeeNoString")
    name = ft("name")
    if not employee_no and not name:
        return None  # 验证失败/匿名事件无身份信息
    v = {
        "time": time.time(),
        "device_time": ft("dateTime"),
        "employee_no": employee_no,
        "name": name,
        "verify_mode": ft("currentVerifyMode"),
        "attendance": ft("attendanceStatus"),
        "card_no": ft("cardNo"),
        "major": ft("majorEventType"),
        "minor": ft("minorEventType"),
    }
    print(f"[DoorEvt] 验证通过: {name or employee_no} "
          f"mode={v['verify_mode']} major={v['major']}/minor={v['minor']}")
    return v


class VerificationCorrelator:
    """门禁验证事件 ↔ 视觉跨越事件关联绑定（自举式身份标注）

    两路样本来源：
    - door_verify: 验证瞬间从门禁机正面抓拍的正脸（质量最高，2s内采样取最优）
    - door_bind:   跨越事件中监控机拍到的人脸（姿态多样性）
    """

    def __init__(self, person_tracker, door_capture=None, on_bind=None):
        self._tracker = person_tracker
        self._door_capture = door_capture
        self._on_bind = on_bind  # callback(dict) → WS 推送等
        self._pending = deque(maxlen=50)     # 未结案的验证事件
        self._crossings = deque(maxlen=50)   # 最近跨越事件
        self._bindings = deque(maxlen=100)   # 绑定结果（调试展示）
        self._lock = threading.Lock()

    # ---- 事件入口 ----
    def on_verification(self, v):
        with self._lock:
            v["status"] = "pending"
            v["_db_id"] = person_db.insert_door_verification(v)
            self._pending.append(v)
            self._resolve_locked()
        # 验证瞬间的门禁机正脸抓拍（异步采样取最优）
        self._harvest_doorcam_face(v)

    def on_crossings(self, events):
        now = time.time()
        with self._lock:
            for ev in events:
                ev["_ts"] = now
                ev["_bound"] = False
                self._crossings.append(ev)
            self._resolve_locked()

    # ---- 关联核心 ----
    def _resolve_locked(self):
        now = time.time()
        for v in self._pending:
            if v["status"] != "pending":
                continue
            if now - v["time"] > PENDING_TTL:
                v["status"] = "expired"
                self._finish_locked(v, None, "超时未匹配到跨越")
                continue

            cands = [c for c in self._crossings
                     if not c["_bound"]
                     and -WINDOW_BEFORE <= (c["_ts"] - v["time"]) <= WINDOW_AFTER]
            if not cands:
                continue

            # 设备提供考勤方向时按方向过滤候选
            if v.get("attendance") in ("checkIn", "checkOut"):
                pool = [c for c in cands if self._direction_ok(v, c)]
            else:
                pool = cands

            if len(pool) > 1:
                v["status"] = "ambiguous"
                self._finish_locked(
                    v, None,
                    f"窗口内{len(pool)}人跨越，无法确定身份（疑似尾随）")
                continue
            if not pool:
                continue  # 方向不符的候选不算数，继续等

            self._bind_locked(v, pool[0])

    @staticmethod
    def _direction_ok(v, c):
        att = v.get("attendance")
        if att == "checkIn":
            return c.get("direction") == "enter"
        if att == "checkOut":
            return c.get("direction") == "exit"
        return True

    def _bind_locked(self, v, c):
        person = (person_db.find_person_by_employee(v["employee_no"])
                  or person_db.find_person_by_name(v["name"]))
        if not person:
            v["status"] = "unknown_person"
            self._finish_locked(
                v, c,
                f"设备人员 {v['name'] or v['employee_no']} 未同步到人脸库")
            return
        pid, pname = person["id"], person["name"]

        # 冲突：视觉人脸已识别为他人 → 不覆盖，记录（疑似代刷/尾随）
        face_pid = c.get("person_id")
        conflict = bool(face_pid and face_pid != pid)

        harvested = False
        if not conflict:
            c["_bound"] = True
            c["person_id"] = pid
            c["person_name"] = pname
            c["is_stranger"] = False
            person_db.update_access_record_identity(c["id"], pid, pname)
            harvested = self._harvest_sample_locked(pid, c)

        v["status"] = "conflict" if conflict else "bound"
        if conflict:
            detail = f"视觉识别为他人(id={face_pid})，疑似代刷/尾随"
        else:
            detail = "绑定成功" + ("+样本入库" if harvested else "")
        self._finish_locked(v, c, detail, person_id=pid)

        if not conflict and self._on_bind:
            try:
                self._on_bind({
                    "person_id": pid,
                    "name": pname,
                    "direction": c.get("direction"),
                    "record_id": c["id"],
                    "verify_mode": v.get("verify_mode"),
                    "sample_added": harvested,
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                })
            except Exception as e:
                print(f"[Correlator] on_bind 回调异常: {e}")

    def _harvest_sample_locked(self, person_id, c):
        """跨越事件（监控机）人脸特征积累进 face_samples"""
        info = self._tracker.pop_event_embedding(c["id"])
        if not info:
            return False
        emb, det = info
        return self._store_sample(
            person_id, emb, det,
            photo_path=c.get("face_photo"), source="door_bind")

    def _harvest_doorcam_face(self, v):
        """验证瞬间从门禁机抓正脸：2s 内采样 5 次取最优，异步线程执行"""
        if not self._door_capture:
            return

        def worker():
            try:
                person = (person_db.find_person_by_employee(v["employee_no"])
                          or person_db.find_person_by_name(v["name"]))
                if not person:
                    return
                pid = person["id"]
                best = None  # (det, embedding, face_jpeg)
                for _ in range(5):
                    for emb, det, fjpeg in self._door_capture.detect_faces_now():
                        if det >= 0.45 and (best is None or det > best[0]):
                            best = (det, emb, fjpeg)
                    time.sleep(0.4)
                if not best:
                    return
                det, emb, fjpeg = best
                photo_path = None
                if fjpeg:
                    photo_path = person_db.save_face_photo(pid, fjpeg)
                if self._store_sample(pid, emb, det,
                                      photo_path=photo_path, source="door_verify"):
                    print(f"[Correlator] 门禁机正脸样本: {person['name']} det={det:.2f}")
            except Exception as e:
                print(f"[Correlator] 门禁机抓拍异常: {e}")

        threading.Thread(target=worker, daemon=True).start()

    def _store_sample(self, person_id, emb, det, photo_path=None, source="door_bind"):
        """人脸样本去重入库：与主特征及已有样本相似度≥阈值则跳过"""
        main = person_db.get_person_by_id(person_id)
        if main and main["face_embedding"]:
            ref = np.frombuffer(main["face_embedding"], dtype=np.float32)
            if ref.size == 512 and float(np.dot(emb, ref)) >= SAMPLE_DEDUP_SIM:
                return False
        for s in person_db.get_face_samples_for_person(person_id, "face"):
            old = np.frombuffer(s["embedding"], dtype=np.float32)
            if old.size == 512 and float(np.dot(emb, old)) >= SAMPLE_DEDUP_SIM:
                return False
        person_db.add_face_sample(
            person_id, emb.astype(np.float32).tobytes(),
            source=source, photo_path=photo_path,
            det_score=det, max_keep=MAX_SAMPLES_PER_PERSON)
        print(f"[Correlator] 样本入库({source}): person_id={person_id} det={det:.2f}")
        return True

    def _finish_locked(self, v, c, detail, person_id=None):
        v["detail"] = detail
        person_db.set_door_verification_result(
            v["_db_id"], v["status"],
            person_id=person_id,
            cross_record_id=c["id"] if c else None,
            detail=detail)
        self._bindings.append({
            "time": time.strftime("%H:%M:%S"),
            "name": v["name"] or v["employee_no"],
            "status": v["status"],
            "detail": detail,
        })
        print(f"[Correlator] {v['name'] or v['employee_no']}: "
              f"{v['status']} — {detail}")

    # ---- 调试查询 ----
    def get_recent_verifications(self, limit=20):
        with self._lock:
            out = []
            for v in list(self._pending)[-limit:]:
                out.append({k: x for k, x in v.items() if not k.startswith("_")})
            return out[::-1]

    def get_bindings(self, limit=20):
        with self._lock:
            return list(self._bindings)[-limit:][::-1]
