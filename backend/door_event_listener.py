# -*- coding: utf-8 -*-
"""
DS-K1T341M 门禁验证事件轮询 + 验证↔跨越关联绑定

原方案用 ISAPI alertStream 长连接订阅事件，但 DS-K1T341M 有并发限制
(deployExceedMax) 导致新订阅被拒绝。改用 AcsEvent 轮询：
  每 2s 查询最近验证记录 → 解析 major=5/minor=75(验证通过) →
  查工号对应姓名 → 推送给 Correlator 与跨越事件关联绑定

两路样本来源：
- door_verify: 验证瞬间从门禁机正面抓拍的正脸（质量最高，2s内采样取最优）
- door_bind:   跨越事件中监控机拍到的人脸（姿态多样性）
"""
import json
import re
import threading
import time
from collections import deque

import numpy as np
import requests
from requests.auth import HTTPDigestAuth

import person_db

# 关联窗口（秒）：验证事件前 5 秒 ~ 后 20 秒内的跨越
WINDOW_BEFORE = 5.0
WINDOW_AFTER = 20.0
# 验证事件超过该时长未绑定则过期
PENDING_TTL = WINDOW_AFTER + 5.0
# face_samples 去重阈值
SAMPLE_DEDUP_SIM = 0.65
# 每人样本上限
MAX_SAMPLES_PER_PERSON = 20


def _strip_trailing_commas(text):
    return re.sub(r',\s*([}\]])', r'\1', text)


class DoorEventPoller:
    """轮询 DS-K1T341M AcsEvent 验证记录，替代 alertStream 长连接"""

    def __init__(self, device_config):
        self._cfg = device_config
        self._auth = HTTPDigestAuth(
            device_config["username"], device_config["password"])
        self._url = (f"http://{device_config['ip']}"
                     f"/ISAPI/AccessControl/AcsEvent?format=json")
        self._timeout = device_config.get("timeout", 8)
        self._running = False
        self._thread = None
        self._connected = False
        self._on_verification = None
        self._last_serial = 0  # 上次处理的最大 serialNo，防重复

    @property
    def connected(self):
        return self._connected

    def start(self, on_verification):
        self._on_verification = on_verification
        if self._thread and self._thread.is_alive():
            return
        self._running = True
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()
        print(f"[DoorEvt] 门禁验证轮询已启动 → {self._cfg['ip']}")

    def _poll_loop(self):
        while self._running:
            try:
                events = self._fetch_recent_events()
                if events is not None:
                    self._connected = True
                    for ev in events:
                        if self._on_verification:
                            self._on_verification(ev)
                else:
                    self._connected = False
            except Exception as e:
                print(f"[DoorEvt] 轮询异常: {e}")
                self._connected = False
            time.sleep(2.0)

    def _fetch_recent_events(self):
        """查询最近验证记录，返回解析后的验证事件列表

        DS-K1T341M 的 Digest 认证与 requests.HTTPDigestAuth 不兼容，
        改用 curl 子进程调用（已验证可用）。maxResults=5 防 JSON 截断。
        
        AcsEvent 按 serialNo 正序返回（最早的在前），需先查 totalMatches
        计算偏移跳到最新记录附近。
        """
        try:
            import subprocess
            # 先查 totalMatches
            body_total = json.dumps({
                "AcsEventCond": {
                    "searchID": "door-poller-total",
                    "searchResultPosition": 0,
                    "maxResults": 1,
                    "major": 5,
                    "minor": 0,
                }
            })
            cmd_total = [
                "curl", "-s", "-u", f"{self._cfg['username']}:{self._cfg['password']}",
                "--digest", "--max-time", str(self._timeout),
                "-H", "Content-Type: application/json",
                "-d", body_total,
                self._url,
            ]
            result_total = subprocess.run(cmd_total, capture_output=True, text=True, timeout=self._timeout + 2)
            if result_total.returncode != 0:
                return None
            text_total = _strip_trailing_commas(result_total.stdout)
            if not text_total or text_total.startswith("<?xml"):
                return None
            data_total = json.loads(text_total)
            total_matches = (data_total.get("AcsEvent") or {}).get("totalMatches", 0)
            if total_matches == 0:
                return []

            # 计算偏移：查最后 maxResults 条（最新的）
            max_results = 10
            position = max(0, total_matches - max_results)
            body = json.dumps({
                "AcsEventCond": {
                    "searchID": "door-poller",
                    "searchResultPosition": position,
                    "maxResults": max_results,
                    "major": 5,
                    "minor": 0,
                }
            })
            cmd = [
                "curl", "-s", "-u", f"{self._cfg['username']}:{self._cfg['password']}",
                "--digest", "--max-time", str(self._timeout),
                "-H", "Content-Type: application/json",
                "-d", body,
                self._url,
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=self._timeout + 2)
            if result.returncode != 0:
                print(f"[DoorEvt] curl 失败: {result.stderr[:200]}")
                return None
            text = _strip_trailing_commas(result.stdout)
            if not text or text.startswith("<?xml"):
                print(f"[DoorEvt] AcsEvent 返回错误: {text[:200]}")
                return None
            data = json.loads(text)
            info_list = (data.get("AcsEvent") or {}).get("InfoList", [])
            if not info_list:
                return []

            new_events = []
            max_serial = self._last_serial
            for info in info_list:
                serial = info.get("serialNo", 0)
                if serial <= self._last_serial:
                    continue
                max_serial = max(max_serial, serial)
                minor = info.get("minor", 0)
                if minor not in (75, 38):
                    continue
                emp = info.get("employeeNoString", "")
                if not emp or emp == "0":
                    continue
                ev = {
                    "time": time.time(),
                    "device_time": info.get("time", ""),
                    "employee_no": emp,
                    "name": "",
                    "verify_mode": "card" if minor == 75 else "face",
                    "attendance": info.get("attendanceStatus", "undefined"),
                    "card_no": info.get("cardNo", ""),
                    "major": info.get("major", 5),
                    "minor": minor,
                    "serial_no": serial,
                }
                person = person_db.find_person_by_employee(emp)
                if person:
                    ev["name"] = person["name"]
                new_events.append(ev)
                print(f"[DoorEvt] 验证通过: {ev['name'] or ev['employee_no']} "
                      f"mode={ev['verify_mode']} serial={serial}")
                import sys
                sys.stdout.flush()
            self._last_serial = max_serial
            return new_events
        except subprocess.TimeoutExpired:
            print("[DoorEvt] curl 超时")
            return None
        except Exception as e:
            print(f"[DoorEvt] AcsEvent 解析异常: {e}")
            return None


class VerificationCorrelator:
    """门禁验证事件 ↔ 视觉跨越事件关联绑定（自举式身份标注）"""

    def __init__(self, person_tracker, door_capture=None, reid_recognizer=None, on_bind=None):
        self._tracker = person_tracker
        self._door_capture = door_capture
        self._reid_recognizer = reid_recognizer
        self._on_bind = on_bind
        self._pending = deque(maxlen=50)
        self._crossings = deque(maxlen=50)
        self._bindings = deque(maxlen=100)
        self._session_samples = {}  # verification db_id -> {track_id: [embedding, ...]}
        self._lock = threading.Lock()

    # ---- 事件入口 ----
    def on_verification(self, v):
        with self._lock:
            v["status"] = "pending"
            v["_db_id"] = person_db.insert_door_verification(v)
            self._pending.append(v)
            self._resolve_locked()
        self._harvest_doorcam_face(v)

    def tick(self):
        """由视频主循环周期调用，推进25秒会话到期确认。"""
        with self._lock:
            self._resolve_locked()

    def collect_reid_samples(self, samples):
        """把当前帧各轨迹的 Re-ID embedding 放入所有活动验证会话。"""
        if not samples:
            return
        now = time.time()
        with self._lock:
            for v in self._pending:
                if v["status"] != "pending":
                    continue
                if now - v["time"] < -WINDOW_BEFORE or now - v["time"] > WINDOW_AFTER:
                    continue
                session = self._session_samples.setdefault(v["_db_id"], {})
                for item in samples:
                    tid = item.get("track_id")
                    emb = item.get("embedding")
                    if emb is None or not np.all(np.isfinite(emb)):
                        continue
                    track_state = session.setdefault(tid, {
                        "samples": [], "zones": [], "sides": [],
                        "first_ts": item.get("timestamp", now),
                        "last_ts": item.get("timestamp", now),
                    })
                    track_samples = track_state["samples"]
                    if track_samples and float(np.dot(track_samples[-1], emb)) >= 0.995:
                        continue
                    track_samples.append(emb)
                    track_state["zones"].append(item.get("zone"))
                    track_state["sides"].append(item.get("side"))
                    track_state["last_ts"] = item.get("timestamp", now)
                    if len(track_samples) > 80:
                        del track_samples[:-80]
                        del track_state["zones"][:-80]
                        del track_state["sides"][:-80]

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
            if now - v["time"] > WINDOW_AFTER:
                # 窗口结束后才确认：窗口内必须恰好一个跨越者
                cands = [c for c in self._crossings
                         if not c.get("_bound")
                         and -WINDOW_BEFORE <= (c["_ts"] - v["time"]) <= WINDOW_AFTER]
                session_cands = self._session_candidates(v)
                if len(cands) == 0 and len(session_cands) == 1:
                    cands = [session_cands[0]]
                if len(cands) == 1:
                    self._bind_locked(v, cands[0])
                elif len(cands) > 1 or len(session_cands) > 1:
                    v["status"] = "ambiguous"
                    self._finish_locked(v, None, f"窗口内{max(len(cands), len(session_cands))}人跨越，无法确定身份（疑似尾随）")
                else:
                    v["status"] = "expired"
                    self._finish_locked(v, None, "25秒窗口内未发现有效跨越轨迹")
                continue


    def _session_candidates(self, v):
        session = self._session_samples.get(v["_db_id"], {})
        candidates = []
        for tid, state in session.items():
            zones = [z for z in state["zones"] if z in ("outside", "inside")]
            sides = [s for s in state["sides"] if s in ("outside", "inside")]
            if not zones and not sides:
                continue
            first = sides[0] if sides else zones[0]
            last = sides[-1] if sides else zones[-1]
            crossed = first != last and {first, last} == {"outside", "inside"}
            if crossed:
                candidates.append({
                    "id": None,
                    "track_id": tid,
                    "direction": "enter" if last == "inside" else "exit",
                    "person_id": None,
                    "person_name": f"Track#{tid}",
                    "is_stranger": True,
                    "_session_only": True,
                })
        return candidates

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

        face_pid = c.get("person_id")
        face_score = float(c.get("confidence", 0.0) or 0.0) if face_pid else 0.0
        reid_score = self._track_reid_score(c, pid)
        # 门禁验证是身份真值；人脸/Re-ID用于一致性与冲突判定
        fusion_score = 1.0 * 0.55 + min(face_score / 1.0, 1.0) * 0.30 + max(reid_score, 0.0) * 0.15
        conflict = bool(face_pid and face_pid != pid)

        harvested = False
        if not conflict:
            c["_bound"] = True
            c["person_id"] = pid
            c["person_name"] = pname
            c["is_stranger"] = False
            if c.get("id") is not None:
                person_db.update_access_record_identity(c["id"], pid, pname)
            harvested = self._harvest_sample_locked(pid, c) if c.get("id") is not None else False
            reid_count = self._harvest_reid_session(pid, v, c)

        v["status"] = "conflict" if conflict else "bound"
        if conflict:
            detail = f"视觉识别为他人(id={face_pid})，疑似代刷/尾随"
        else:
            detail = "绑定成功" + ("+人脸样本" if harvested else "") + (f"+ReID样本{reid_count}" if reid_count else "")
        v["fusion"] = {
            "door": 1.0,
            "face": round(face_score, 3),
            "reid": round(reid_score, 3),
            "score": round(fusion_score, 3),
            "source": "door+face+reid",
        }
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

    def _track_reid_score(self, c, person_id):
        if not self._reid_recognizer or c.get("track_id") is None:
            return 0.0
        samples = self._tracker.get_reid_samples(c["track_id"])
        if not samples:
            return 0.0
        scores = []
        for emb in samples[-10:]:
            match = self._reid_recognizer.match(emb)
            if match and match[0] == person_id:
                scores.append(float(match[2]))
        return max(scores) if scores else 0.0

    def _harvest_sample_locked(self, person_id, c):
        if c.get("id") is None:
            return False
        info = self._tracker.pop_event_embedding(c["id"])
        if not info:
            return False
        emb, det = info
        return self._store_sample(
            person_id, emb, det,
            photo_path=c.get("face_photo"), source="door_bind")

    def _harvest_reid_session(self, person_id, v, c):
        """窗口结束后把唯一跨越轨迹的逐帧 Re-ID 样本入库。"""
        track_id = c.get("track_id")
        session = self._session_samples.pop(v["_db_id"], {})
        samples = session.get(track_id, [])
        if not samples:
            return 0
        added = 0
        for emb in samples:
            if self._store_sample(person_id, emb, 0.0, source="door_bind", sample_type="reid"):
                added += 1
            if added >= MAX_SAMPLES_PER_PERSON:
                break
        return added

    def _harvest_doorcam_face(self, v):
        if not self._door_capture:
            return

        def worker():
            try:
                person = (person_db.find_person_by_employee(v["employee_no"])
                          or person_db.find_person_by_name(v["name"]))
                if not person:
                    return
                pid = person["id"]
                best = None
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

    def _store_sample(self, person_id, emb, det, photo_path=None, source="door_bind", sample_type="face"):
        main = person_db.get_person_by_id(person_id)
        if sample_type == "face" and main and main["face_embedding"]:
            ref = np.frombuffer(main["face_embedding"], dtype=np.float32)
            if ref.size == emb.size and float(np.dot(emb, ref)) >= SAMPLE_DEDUP_SIM:
                return False
        for s in person_db.get_face_samples_for_person(person_id, sample_type):
            old = np.frombuffer(s["embedding"], dtype=np.float32)
            if old.size == emb.size and float(np.dot(emb, old)) >= SAMPLE_DEDUP_SIM:
                return False
        person_db.add_face_sample(
            person_id, emb.astype(np.float32).tobytes(),
            source=source, photo_path=photo_path,
            det_score=det, sample_type=sample_type, max_keep=MAX_SAMPLES_PER_PERSON)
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
