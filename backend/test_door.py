"""
DS-K1T341M 门禁开关控制测试
设备: 海康威视 DS-K1T341M 人脸识别门禁终端
IP: 192.168.1.110  账号: admin  密码: asdASD321
"""
import time
import requests
from requests.auth import HTTPDigestAuth


# ============================================================
# 配置
# ============================================================
IP = "192.168.1.110"
USER = "admin"
PWD = "asdASD321"
AUTH = HTTPDigestAuth(USER, PWD)
TIMEOUT = 8
BASE = f"http://{IP}"


def get(endpoint, label=""):
    """HTTP GET 请求"""
    try:
        r = requests.get(f"{BASE}{endpoint}", auth=AUTH, timeout=TIMEOUT)
        print(f"  [{r.status_code}] GET {endpoint}")
        if r.status_code == 200 and r.text:
            print(f"       {r.text[:400]}")
        return r
    except Exception as e:
        print(f"  [ERR] GET {endpoint}: {str(e)[:60]}")
        return None


def put(endpoint, body, content_type="application/xml"):
    """HTTP PUT 请求"""
    try:
        r = requests.put(
            f"{BASE}{endpoint}", data=body,
            auth=AUTH, timeout=TIMEOUT,
            headers={"Content-Type": content_type}
        )
        print(f"  [{r.status_code}] PUT {endpoint}")
        if r.text:
            print(f"       {r.text[:300]}")
        return r
    except Exception as e:
        print(f"  [ERR] PUT {endpoint}: {str(e)[:60]}")
        return None


# ============================================================
# 1. 设备信息验证
# ============================================================
print("=" * 60)
print("1. 设备信息验证")
print("=" * 60)
r = get("/ISAPI/System/deviceInfo")
if r and r.status_code == 200:
    print("   ✅ 设备连接认证成功！")
else:
    print("   ❌ 设备认证失败，请检查账号密码和 IP")


# ============================================================
# 2. 查询门禁状态
# ============================================================
print("\n" + "=" * 60)
print("2. 查询门禁状态")
print("=" * 60)

# DS-K1T341M 门禁状态查询端点（多个可能路径）
status_endpoints = [
    "/ISAPI/AccessControl/RemoteControl/door/1",
    "/ISAPI/AccessControl/RemoteControl/door/1?format=json",
    "/ISAPI/AccessControl/Door/paramControl/1",
    "/ISAPI/AccessControl/Door/status/1",
    "/ISAPI/AccessControl/RemoteControl/doorStatus/1",
]

for ep in status_endpoints:
    get(ep)


# ============================================================
# 3. 开门测试
# ============================================================
print("\n" + "=" * 60)
print("3. 开门测试")
print("=" * 60)

# 门禁开门命令 XML 格式（多种变体）
open_xml_variants = [
    # 标准格式
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<RemoteControlDoor>'
    '<cmd>open</cmd>'
    '</RemoteControlDoor>',

    # 不带 XML 声明
    '<RemoteControlDoor>'
    '<cmd>open</cmd>'
    '</RemoteControlDoor>',

    # 带 doorIndex
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<RemoteControlDoor>'
    '<doorIndex>1</doorIndex>'
    '<cmd>open</cmd>'
    '</RemoteControlDoor>',

    # 带完整版本信息
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<RemoteControlDoor version="1.0" '
    'xmlns="http://www.hikvision.com/ver20/XMLSchema">'
    '<cmd>open</cmd>'
    '</RemoteControlDoor>',
]

# 开门 API 端点（多种可能路径）
open_endpoints = [
    "/ISAPI/AccessControl/RemoteControl/door/1",
    "/ISAPI/AccessControl/RemoteControl/door/1/open",
    "/ISAPI/AccessControl/RemoteControl/Door/1",
    "/ISAPI/AccessControl/Door/RemoteControl/1",
]

print(">>> 尝试开门...")
success = False
for ep in open_endpoints:
    for xml in open_xml_variants:
        r = put(ep, xml)
        if r and r.status_code == 200:
            print(f"  ✅ 开门成功！ 端点: {ep}")
            success = True
            break
    if success:
        break

if not success:
    print("  ⚠️ 以上端点均未返回 200，请确认门禁 API 路径")

# 等待一下再查询状态
time.sleep(1)


# ============================================================
# 4. 关门测试
# ============================================================
print("\n" + "=" * 60)
print("4. 关门测试")
print("=" * 60)

close_xml_variants = [
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<RemoteControlDoor>'
    '<cmd>close</cmd>'
    '</RemoteControlDoor>',

    '<RemoteControlDoor>'
    '<cmd>close</cmd>'
    '</RemoteControlDoor>',

    '<?xml version="1.0" encoding="UTF-8"?>'
    '<RemoteControlDoor version="1.0" '
    'xmlns="http://www.hikvision.com/ver20/XMLSchema">'
    '<cmd>close</cmd>'
    '</RemoteControlDoor>',
]

print(">>> 尝试关门...")
success = False
for ep in open_endpoints:
    for xml in close_xml_variants:
        r = put(ep, xml)
        if r and r.status_code == 200:
            print(f"  ✅ 关门成功！ 端点: {ep}")
            success = True
            break
    if success:
        break

if not success:
    print("  ⚠️ 以上端点均未返回 200")


# ============================================================
# 5. 再次查询门禁状态（确认开关效果）
# ============================================================
print("\n" + "=" * 60)
print("5. 操作后门禁状态确认")
print("=" * 60)
get("/ISAPI/AccessControl/RemoteControl/door/1")
get("/ISAPI/AccessControl/Door/paramControl/1")
get("/ISAPI/AccessControl/RemoteControl/door/1?format=json")


# ============================================================
# 6. 设备能力探测（了解支持的 API）
# ============================================================
print("\n" + "=" * 60)
print("6. 设备能力探测")
print("=" * 60)
capability_endpoints = [
    "/ISAPI/AccessControl/RemoteControl/capabilities",
    "/ISAPI/AccessControl/capabilities",
    "/ISAPI/",
]
for ep in capability_endpoints:
    get(ep)


print("\n" + "=" * 60)
print("测试完成！")
print("=" * 60)
print(f"""
设备信息:
  品牌: 海康威视 (Hikvision)
  型号: DS-K1T341M
  IP:   {IP}
  账号: {USER}

如果开门/关门返回非 200 状态码, 可能原因:
  1. DS-K1T341M 的远程开门 API 路径不同
  2. 设备权限不足（需在设备端开启"远程开门"功能）
  3. 需要先在设备上通过 ISAPI/Security/sessionLogin 建立会话
  4. 设备可能使用不同的认证方式（如 Digest + Session 双重认证）

建议:
  1. 登录设备 Web 管理页面确认 API 是否启用
  2. 查看设备的 ISAPI 文档
  3. 在设备后台 → 门禁配置 → 远程控制中开启相应权限
""")
