"""同步 person_tracker.py 到远端并重启后端服务。

使用 deploy/deploy_ct202.py 中的配置。
"""

import paramiko
from scp import SCPClient
import time

HOST = "192.168.0.77"
USER = "root"
PWD = "aaaAAA111"
REMOTE_DIR = "/opt/hik_control"
LOCAL_FILE = r"C:\crestron\coding\hik_control\backend\person_tracker.py"
REMOTE_FILE = f"{REMOTE_DIR}/backend/person_tracker.py"

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, username=USER, password=PWD, timeout=10)

# 上传文件
with SCPClient(client.get_transport()) as scp:
    print("Uploading person_tracker.py...")
    scp.put(LOCAL_FILE, REMOTE_FILE)

# 重启服务
cmd = (
    f"cd {REMOTE_DIR}/backend && "
    "pkill -9 -f 'python.*app.py' 2>/dev/null; sleep 1; "
    "setsid .venv/bin/python3 app.py > /opt/hik_control/logs/backend.log 2>&1 &"
)
print("Restarting backend...")
client.exec_command(cmd, timeout=10)
time.sleep(2)

# 检查进程
_, stdout, _ = client.exec_command("pgrep -f 'python.*app.py'")
pids = stdout.read().decode().strip()
if pids:
    print(f"Backend restarted, PID: {pids}")
else:
    print("WARNING: backend process not found")

client.close()
