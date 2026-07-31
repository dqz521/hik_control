"""部署 ReID 关联功能 + YOLO 自动裁剪到远端"""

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

# 1. 后端文件
print("1/5 上传后端文件...")
for fname in ["app.py", "person_tracker.py"]:
    scp.put(
        os.path.join(PROJECT_DIR, "backend", fname),
        f"{REMOTE_DIR}/backend/{fname}",
    )
    print(f"   {fname} ✓")

# 2. 前端
print("2/5 上传前端...")
local_dist = os.path.join(PROJECT_DIR, "frontend", "dist", "browser")
for fname in os.listdir(local_dist):
    local_path = os.path.join(local_dist, fname)
    remote_path = f"{REMOTE_DIR}/frontend/dist/browser/{fname}"
    if os.path.isfile(local_path):
        scp.put(local_path, remote_path)
print("   前端 ✓")

# 3. 创建 reid_crops 目录
print("3/5 创建数据目录...")
client.exec_command(f"mkdir -p {REMOTE_DIR}/backend/data/reid_crops")
print("   ✓")

# 4. 重启
print("4/5 重启后端...")
client.exec_command("pkill -9 -f 'python.*app.py' 2>/dev/null; sleep 2")
cmd = (
    f"cd {REMOTE_DIR}/backend && "
    "setsid .venv/bin/python3 app.py > /opt/hik_control/logs/backend.log 2>&1 &"
)
client.exec_command(cmd, timeout=10)
time.sleep(5)

# 5. 验证
print("5/5 验证...")
_, stdout, _ = client.exec_command("pgrep -f 'python.*app.py'")
print(f"   PID: {stdout.read().decode().strip()}")
_, stdout, _ = client.exec_command("curl -s http://127.0.0.1:10110/api/health | head -c 100")
print(f"   Health: {stdout.read().decode()}")
_, stdout, _ = client.exec_command("curl -s http://127.0.0.1:10110/api/reid/body-crops?limit=1")
print(f"   body-crops: {stdout.read().decode()[:100]}")

scp.close()
client.close()
print("\n✅ 部署完成")
