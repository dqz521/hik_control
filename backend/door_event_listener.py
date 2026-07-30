# -*- coding: utf-8 -*-
"""
DS-K1T341M 门禁验证事件轮询（降级版：仅记录 + 即时正脸采样）

原方案用 ISAPI alertStream 长连接订阅事件，但 DS-K1T341M 有并发限制
(deployExceedMax) 导致新订阅被拒绝。改用 AcsEvent 轮询：
  每 2s 查询最近验证记录 → 解析 major=5/minor=75(验证通过) → 查工号对应姓名

v4.5 起取消 20 秒窗口的验证↔跨越关联绑定（实时性差，身份确认延迟约 25s），
验证事件只做两件事：
  1. 记录到 door_verifications（status='recorded'，考勤日志用途）
  2. 立即触发门禁机正脸采样（验证瞬间正脸质量最高，2s 内 5 次取最优）
样本自举主链路已转移到 person_tracker（跨越高分自举）和 door_capture（正脸/ReID 反哺）。
"""
import json
import re
import threading
import time
from collections import deque

import person_db


def _strip_trailing_commas(text):
    return re.sub(r',\s*([}\]])', r'\1', text)


class DoorEventPoller:
    """轮询 DS-K1T341M AcsEvent 验证记录，替代 alertStream 长连接"""

    def __init__(self, device_config):
        self._cfg = device_config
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
    """降级版：门禁验证只作记录 + 即时正脸采样，不再做 20s 窗口跨越绑定

    原绑定逻辑（窗口关联/身份回写/冲突判定）已删除：
    - 实时性差：身份确认要等 20s 窗口结束，延迟约 25s
    - 样本自举已由 person_tracker（跨越高分自举）+ door_capture（正脸/ReID 反哺）接管
    保留此类仅为维持 DoorEventPoller 回调与 /api/door/verifications 调试接口。
    """

    def __init__(self, door_capture=None, face_recognizer=None):
        self._door_capture = door_capture
        self._face_rec = face_recognizer
        self._records = deque(maxlen=50)
        self._lock = threading.Lock()

    def on_verification(self, v):
        """验证事件入口：记录 + 立即触发门禁机正脸采样"""
        with self._lock:
            vid = person_db.insert_door_verification(v)
            person_db.set_door_verification_result(
                vid, "recorded", detail="仅记录+即时采样（跨越绑定已停用）")
            v["_db_id"] = vid
            v["status"] = "recorded"
            self._records.append(v)
        self._harvest_doorcam_face(v)

    def _harvest_doorcam_face(self, v):
        """验证瞬间从门禁机正面抓拍正脸（质量最高，2s 内 5 次采样取最优）"""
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
                if person_db.store_sample_dedup(
                        pid, emb, det_score=det,
                        photo_path=photo_path, source="door_verify",
                        sample_type="face"):
                    if self._face_rec:
                        self._face_rec.invalidate_gallery()
                    print(f"[DoorEvt] 门禁机正脸样本: {person['name']} det={det:.2f}")
            except Exception as e:
                print(f"[DoorEvt] 门禁机抓拍异常: {e}")

        threading.Thread(target=worker, daemon=True).start()

    # ---- 调试查询（/api/door/verifications） ----
    def get_recent_verifications(self, limit=20):
        with self._lock:
            out = []
            for v in list(self._records)[-limit:]:
                out.append({k: x for k, x in v.items() if not k.startswith("_")})
            return out[::-1]

    def get_bindings(self, limit=20):
        """绑定功能已停用，保留空实现兼容调试接口"""
        return []
