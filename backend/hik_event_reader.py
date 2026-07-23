# -*- coding: utf-8 -*-
"""
海康 DS-K1T341M 门禁事件读取模块
通过 ISAPI 轮询设备端门禁事件（刷卡/人脸/陌生人）
"""
import threading
import time
import re
from datetime import datetime, timedelta

import requests
from requests.auth import HTTPDigestAuth


def _parse_hik_json(text):
    """解析海康设备返回的非标准 JSON（可能含尾逗号）"""
    import json
    # 移除尾逗号: ,} 或 ,]
    cleaned = re.sub(r',\s*([}\]])', r'\1', text)
    return json.loads(cleaned)

# minor 事件码 → 描述
MINOR_EVENT_MAP = {
    1: "合法刷卡",
    6: "人脸识别",
    7: "指纹验证",
    8: "密码验证",
    9: "刷卡+密码",
    10: "刷卡+人脸",
    12: "多人验证",
    13: "门铃按下",
    14: "远程开门",
    15: "远程关门",
    16: "门磁打开",
    17: "门磁关闭",
    18: "门磁超时",
    19: "门磁短路",
    20: "门磁断路",
    21: "门打开",
    22: "门关闭",
    23: "门超时未关",
    24: "门被强制打开",
    25: "门被强制关闭",
    26: "门磁异常",
    27: "门磁恢复",
    28: "门磁报警",
    31: "胁迫报警",
    32: "胁迫解除",
    33: "防拆报警",
    34: "防拆恢复",
    35: "非法开门",
    36: "非法关门",
    37: "门铃响",
    38: "门铃取消",
    39: "门铃超时",
    49: "人脸比对失败",
    51: "人脸比对成功",
    75: "陌生人检测",
    76: "陌生人离开",
    104: "二维码验证",
    105: "二维码验证失败",
    112: "远程常开",
    151: "人脸抓拍",
    152: "人脸抓拍失败",
    153: "人脸注册",
    154: "人脸删除",
    155: "人脸更新",
}

# 人员通行相关的 minor 码
PERSON_PASS_MINORS = {1, 6, 7, 8, 9, 10, 12, 51, 104}
# 陌生人相关
STRANGER_MINORS = {49, 75, 76}
# 门操作相关
DOOR_OP_MINORS = {14, 15, 21, 22, 112}


class HikEventReader:
    """海康门禁设备事件读取器"""

    def __init__(self, config):
        """
        config: {"ip": str, "username": str, "password": str, "timeout": int}
        """
        self.ip = config["ip"]
        self.auth = HTTPDigestAuth(config["username"], config["password"])
        self.timeout = config.get("timeout", 8)
        self.base_url = f"http://{self.ip}"

        # 缓存
        self._events = []          # 最近事件列表
        self._persons = []         # 已注册人员
        self._person_map = {}      # employeeNo -> name
        self._lock = threading.Lock()
        self._last_serial = 0      # 上次读到的最大 serialNo
        self._connected = False

        # 轮询线程
        self._running = False
        self._thread = None
        self.poll_interval = 30    # 秒

    def start(self):
        """启动后台轮询线程"""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()
        print(f"[HikEvent] 事件轮询线程已启动 (间隔 {self.poll_interval}s)")

    def stop(self):
        self._running = False

    @property
    def connected(self):
        return self._connected

    def _poll_loop(self):
        """后台轮询循环"""
        # 首次加载人员列表
        self._load_persons()

        while self._running:
            try:
                self._poll_events()
            except Exception as e:
                print(f"[HikEvent] 轮询异常: {e}")
            time.sleep(self.poll_interval)

    def _load_persons(self):
        """加载设备端已注册人员"""
        try:
            all_persons = []
            position = 0
            while True:
                body = {
                    "UserInfoSearchCond": {
                        "searchID": f"load-{int(time.time())}",
                        "searchResultPosition": position,
                        "maxResults": 10,
                    }
                }
                r = requests.post(
                    f"{self.base_url}/ISAPI/AccessControl/UserInfo/Search?format=json",
                    json=body, auth=self.auth, timeout=self.timeout
                )
                if r.status_code != 200:
                    break
                try:
                    data = _parse_hik_json(r.text)
                except Exception:
                    print(f"[HikEvent] JSON 解析失败 (pos={position}), 跳过")
                    break
                search = data.get("UserInfoSearch", {})
                users = search.get("UserInfo", [])
                all_persons.extend(users)

                # 构建映射
                for u in users:
                    self._person_map[u.get("employeeNo", "")] = u.get("name", "未知")

                if search.get("responseStatusStrg") != "MORE":
                    break
                position += len(users)
                if position >= search.get("totalMatches", 0):
                    break

            with self._lock:
                self._persons = all_persons
            self._connected = True
            print(f"[HikEvent] 已加载 {len(all_persons)} 名注册人员")
        except Exception as e:
            print(f"[HikEvent] 加载人员失败: {e}")
            self._connected = False

    def _poll_events(self):
        """轮询最近事件"""
        now = datetime.now()
        # 查最近 2 小时的事件（首次）或增量
        start = (now - timedelta(hours=2)).strftime('%Y-%m-%dT%H:%M:%S+08:00')
        end = now.strftime('%Y-%m-%dT%H:%M:%S+08:00')

        all_events = []
        position = 0
        max_pages = 10  # 最多翻 10 页

        for _ in range(max_pages):
            body = {
                "AcsEventCond": {
                    "searchID": f"poll-{int(time.time())}",
                    "searchResultPosition": position,
                    "maxResults": 10,
                    "major": 5,
                    "minor": 0,
                    "startTime": start,
                    "endTime": end,
                    "timeReverseOrder": True,
                }
            }
            r = requests.post(
                f"{self.base_url}/ISAPI/AccessControl/AcsEvent?format=json",
                json=body, auth=self.auth, timeout=self.timeout
            )
            if r.status_code != 200:
                self._connected = False
                return

            self._connected = True
            try:
                data = _parse_hik_json(r.text)
            except Exception:
                break
            acs = data.get("AcsEvent", {})
            info_list = acs.get("InfoList", [])
            all_events.extend(info_list)

            if acs.get("responseStatusStrg") != "MORE":
                break
            position += len(info_list)

        # 解析并缓存
        parsed = [self._parse_event(e) for e in all_events]
        with self._lock:
            self._events = parsed[:200]

    def _parse_event(self, raw):
        """解析原始事件为前端友好格式"""
        minor = raw.get("minor", 0)
        employee_no = raw.get("employeeNoString", "0")
        name = self._person_map.get(employee_no, "")

        # 分类
        if minor in PERSON_PASS_MINORS:
            category = "pass"
            if not name:
                name = f"工号{employee_no}" if employee_no != "0" else "未知人员"
        elif minor in STRANGER_MINORS:
            category = "stranger"
            name = name or "陌生人"
        elif minor in DOOR_OP_MINORS:
            category = "door_op"
            name = name or "系统"
        else:
            category = "other"
            name = name or "系统"

        return {
            "serial_no": raw.get("serialNo", 0),
            "time": raw.get("time", ""),
            "minor": minor,
            "event_desc": MINOR_EVENT_MAP.get(minor, f"事件#{minor}"),
            "category": category,
            "name": name,
            "employee_no": employee_no,
            "card_no": raw.get("cardNo", ""),
            "door_no": raw.get("doorNo", 1),
            "user_type": raw.get("userType", ""),
        }

    # ================================================================
    # 公开查询接口
    # ================================================================
    def get_events(self, limit=50, category=None):
        """获取最近事件，可按类别过滤"""
        with self._lock:
            events = list(self._events)
        if category:
            events = [e for e in events if e["category"] == category]
        return events[:limit]

    def get_persons(self):
        """获取设备端已注册人员"""
        with self._lock:
            persons = list(self._persons)
        result = []
        for p in persons:
            result.append({
                "employee_no": p.get("employeeNo", ""),
                "name": p.get("name", ""),
                "user_type": p.get("userType", ""),
                "num_of_face": p.get("numOfFace", 0),
                "num_of_card": p.get("numOfCard", 0),
                "num_of_fp": p.get("numOfFP", 0),
                "valid": p.get("Valid", {}).get("enable", True),
                "door_right": p.get("doorRight", ""),
            })
        return result

    def get_strangers(self, limit=50):
        """获取陌生人事件"""
        return self.get_events(limit=limit, category="stranger")

    def get_pass_events(self, limit=50):
        """获取人员通行事件"""
        return self.get_events(limit=limit, category="pass")

    def refresh_persons(self):
        """手动刷新人员列表"""
        self._load_persons()
