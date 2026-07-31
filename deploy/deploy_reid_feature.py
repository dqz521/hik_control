"""部署 ReID 上传功能到远端服务器。

上传内容：
1. backend/reid_recognizer.py — 新版，支持多模型
2. backend/app.py — 新增 /api/faces/register-reid 接口
3. frontend/dist/ — 新构建的前端（含 ReID 按钮）
"""

import paramiko
from scp import SCPClient
import time
import os

HOST = "192.168.0.77"
USER = "root"
PWD = "aaaAAA111"
REMOTE_DIR = "/opt/hik_control"
PROJECT_DIR = r"C:\crestron\coding\hik_control"

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, username=USER, password=PWD, timeout=10)
scp = SCPClient(client.get_transport())

# 1. 上传后端文件
print("1/4 上传 reid_recognizer.py...")
scp.put(
    os.path.join(PROJECT_DIR, "backend", "reid_recognizer.py"),
    f"{REMOTE_DIR}/backend/reid_recognizer.py",
)
print("2/4 上传 app.py...")
scp.put(
    os.path.join(PROJECT_DIR, "backend", "app.py"),
    f"{REMOTE_DIR}/backend/app.py",
)

# 2. 上传前端
print("3/4 上传前端...")
local_dist = os.path.join(PROJECT_DIR, "frontend", "dist")
# scp 上传整个目录
for root, dirs, files in os.walk(local_dist):
    for f in files:
        local_path = os.path.join(root, f)
        rel = os.path.relpath(local_path, local_dist).replace("\\", "/")
        remote_path = f"{REMOTE_DIR}/frontend/dist/{rel}"
        remote_dir = os.path.dirname(remote_path)
        client.exec_command(f"mkdir -p {remote_dir}")
        scp.put(local_path, remote_path)
print("   前端上传完成")

# 3. 重启后端
print("4/4 重启后端...")
client.exec_command("pkill -9 -f 'python.*app.py' 2>/dev/null; sleep 1")
cmd = (
    f"cd {REMOTE_DIR}/backend && "
    "setsid .venv/bin/python3 app.py > /opt/hik_control/logs/backend.log 2>&1 &"
)
client.exec_command(cmd, timeout=10)
time.sleep(3)

# 4. 检查
_, stdout, _ = client.exec_command("pgrep -f 'python.*app.py'")
pids = stdout.read().decode().strip()
if pids:
    print(f"   后端已启动 PID: {pids}")
else:
    # 再等3秒
    time.sleep(3)
    _, stdout, _ = client.exec_command("pgrep -f 'python.*app.py'")
    pids = stdout.read().decode().strip()
    print(f"   后端 PID: {pids or '未找到（检查日志）'}")

_, stdout, _ = client.exec_command("curl -s http://127.0.0.1:10110/api/health")
health = stdout.read().decode()[:200]
print(f"   健康检查: {health}")

# 5. 检查日志
print("\n=== 启动日志 ===")
_, stdout, _ = client.exec_command("grep -E 'ReID|register-reid' /opt/hik_control/logs/backend.log | tail -5")
print(stdout.read().decode() or "暂无相关日志")

scp.close()
client.close()
print("\n部署完成")
