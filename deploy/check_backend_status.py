"""检查远端后端进程状态。"""

import paramiko

HOST = "192.168.0.77"
USER = "root"
PWD = "aaaAAA111"

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, username=USER, password=PWD, timeout=10)

print("=== Backend PIDs ===")
_, stdout, _ = client.exec_command("pgrep -f 'python.*app.py'")
pids = stdout.read().decode().strip()
print(pids or "No backend process found")

print("\n=== Recent log ===")
_, stdout, _ = client.exec_command("tail -20 /opt/hik_control/logs/backend.log")
print(stdout.read().decode())

print("\n=== Health check ===")
_, stdout, _ = client.exec_command("curl -s http://127.0.0.1:10110/api/health")
print(stdout.read().decode())

client.close()
