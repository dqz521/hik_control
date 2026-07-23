# -*- coding: utf-8 -*-
"""
DS-K1T341M ISAPI 事件端点探测脚本
测试设备支持哪些门禁事件读取接口
"""
import json
import requests
from requests.auth import HTTPDigestAuth
from datetime import datetime, timedelta

DEVICE = {
    "ip": "192.168.1.110",
    "username": "admin",
    "password": "asdASD321",
    "timeout": 8,
}

auth = HTTPDigestAuth(DEVICE["username"], DEVICE["password"])
base = f"http://{DEVICE['ip']}"


def test_get(path, label=""):
    url = f"{base}{path}"
    print(f"\n{'='*60}")
    print(f"[GET] {label or path}")
    print(f"  URL: {url}")
    try:
        r = requests.get(url, auth=auth, timeout=DEVICE["timeout"])
        print(f"  Status: {r.status_code}")
        if r.status_code == 200:
            text = r.text[:2000]
            print(f"  Response:\n{text}")
        else:
            print(f"  Body: {r.text[:500]}")
        return r.status_code
    except Exception as e:
        print(f"  ERROR: {e}")
        return -1


def test_post(path, body, label="", content_type="application/json"):
    url = f"{base}{path}"
    print(f"\n{'='*60}")
    print(f"[POST] {label or path}")
    print(f"  URL: {url}")
    print(f"  Body: {json.dumps(body, ensure_ascii=False)[:500]}")
    try:
        r = requests.post(url, json=body if content_type == "application/json" else None,
                         data=json.dumps(body) if content_type != "application/json" else None,
                         auth=auth, timeout=DEVICE["timeout"],
                         headers={"Content-Type": content_type})
        print(f"  Status: {r.status_code}")
        if r.status_code == 200:
            text = r.text[:2000]
            print(f"  Response:\n{text}")
        else:
            print(f"  Body: {r.text[:500]}")
        return r.status_code
    except Exception as e:
        print(f"  ERROR: {e}")
        return -1


def test_post_xml(path, xml_body, label=""):
    url = f"{base}{path}"
    print(f"\n{'='*60}")
    print(f"[POST-XML] {label or path}")
    print(f"  URL: {url}")
    try:
        r = requests.post(url, data=xml_body.encode(), auth=auth,
                         timeout=DEVICE["timeout"],
                         headers={"Content-Type": "application/xml"})
        print(f"  Status: {r.status_code}")
        if r.status_code == 200:
            print(f"  Response:\n{r.text[:2000]}")
        else:
            print(f"  Body: {r.text[:500]}")
        return r.status_code
    except Exception as e:
        print(f"  ERROR: {e}")
        return -1


if __name__ == "__main__":
    print("=" * 60)
    print("  DS-K1T341M ISAPI 事件端点探测")
    print(f"  目标: {base}")
    print(f"  时间: {datetime.now()}")
    print("=" * 60)

    # 1. 基本连接测试
    test_get("/ISAPI/System/deviceInfo", "设备信息")

    # 2. 门禁能力集
    test_get("/ISAPI/AccessControl/capabilities", "门禁能力集")

    # 3. 事件搜索 - JSON 格式（最常用）
    now = datetime.now()
    start = (now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%S%z")
    end = now.strftime("%Y-%m-%dT%H:%M:%S%z")

    # 3a. AcsEvent JSON 搜索
    test_post("/ISAPI/AccessControl/AcsEvent?format=json", {
        "AcsEventCond": {
            "searchID": "probe-001",
            "searchResultPosition": 0,
            "maxResults": 10,
            "major": 5,
            "minor": 0,
            "startTime": start,
            "endTime": end,
        }
    }, "AcsEvent JSON (major=5 全部)")

    # 3b. 不带 major 过滤
    test_post("/ISAPI/AccessControl/AcsEvent?format=json", {
        "AcsEventCond": {
            "searchID": "probe-002",
            "searchResultPosition": 0,
            "maxResults": 10,
        }
    }, "AcsEvent JSON (无过滤)")

    # 3c. XML 格式
    xml_search = f"""<?xml version="1.0" encoding="UTF-8"?>
<AcsEventCond>
  <searchID>probe-003</searchID>
  <searchResultPosition>0</searchResultPosition>
  <maxResults>10</maxResults>
</AcsEventCond>"""
    test_post_xml("/ISAPI/AccessControl/AcsEvent", xml_search, "AcsEvent XML")

    # 4. 事件能力集
    test_get("/ISAPI/AccessControl/AcsEvent/capabilities", "AcsEvent 能力集")

    # 5. 门状态
    test_get("/ISAPI/AccessControl/Door/status/1", "门状态")
    test_get("/ISAPI/AccessControl/Door/status/1?format=json", "门状态 JSON")

    # 6. 事件触发器
    test_get("/ISAPI/Event/triggers", "事件触发器列表")

    # 7. 人员信息（设备端已注册）
    test_get("/ISAPI/AccessControl/UserInfo/Search?format=json", "UserInfo Search GET")
    test_post("/ISAPI/AccessControl/UserInfo/Search?format=json", {
        "UserInfoSearchCond": {
            "searchID": "probe-004",
            "searchResultPosition": 0,
            "maxResults": 20,
        }
    }, "UserInfo Search POST")

    # 8. 卡信息
    test_post("/ISAPI/AccessControl/CardInfo/Search?format=json", {
        "CardInfoSearchCond": {
            "searchID": "probe-005",
            "searchResultPosition": 0,
            "maxResults": 20,
        }
    }, "CardInfo Search")

    # 9. 人脸信息（设备端）
    test_post("/ISAPI/Intelligent/FDLib?format=json", {
        "FDLibCond": {
            "searchID": "probe-006",
            "searchResultPosition": 0,
            "maxResults": 10,
        }
    }, "FDLib 人脸库")

    # 10. 远程开门能力（已知可用，确认格式）
    test_get("/ISAPI/AccessControl/RemoteControl/capabilities", "RemoteControl 能力集")

    print("\n" + "=" * 60)
    print("  探测完成。根据 Status=200 的端点确定可用接口。")
    print("=" * 60)
