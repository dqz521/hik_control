"""启动远端后端服务。"""

import paramiko

HOST = "192.168.0.77"
USER = "root"
PWD = "aaaAAA111"

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, username=USER, password=PWD, timeout=10)

# 先确认进程不存在
print("Killing old process...")
client.exec_command("pkill -9 -f 'python.*app.py' 2>/dev/null; sleep 1")

# 启动新进程
print("Starting backend...")
cmd = (
    "cd /opt/hik_control/backend && "
    "setsid .venv/bin/python3 app.py > /opt/hik_control/logs/backend.log 2>&1 &"
)
client.exec_command(cmd, timeout=10)

# 等待启动
import time
time.sleep(3)

# 检查进程
_, stdout, _ = client.exec_command("pgrep -f 'python.*app.py'")
pids = stdout.read().decode().strip()
if pids:
    print(f"Backend started, PID: {pids}")
else:
    print("WARNING: backend process not found")

# 健康检查
_, stdout, _ = client.exec_command("curl -s http://127.0.0.1:10110/api/health")
print("Health:", stdout.read().decode()[:200])

client.close()
