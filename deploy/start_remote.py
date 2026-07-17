"""远程启动脚本 - 用 sed 修改端口后 nohup 后台启动"""
import paramiko

host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# Step 1: Modify port to 110110
print("=== Modifying port to 110110 ===")
stdin, stdout, stderr = c.exec_command(
    "cd /home/binye/hik_control/backend && "
    "sed -i \"s/port=5000/port=110110/g\" app.py && "
    "grep -n 'port=' app.py"
)
print(stdout.read().decode())

# Step 2: Start backend in background
print("=== Starting backend ===")
stdin, stdout, stderr = c.exec_command(
    "cd /home/binye/hik_control/backend && "
    "nohup .venv/bin/python3 app.py > /home/binye/hik_control/logs/backend.log 2>&1 & "
    "sleep 4 && echo 'PID:' && pgrep -f 'python3 app.py'"
)
print(stdout.read().decode())
err = stderr.read().decode()
if err:
    print("STDERR:", err[-300:])

# Step 3: Check if running
print("=== Checking service ===")
stdin, stdout, stderr = c.exec_command(
    "sleep 2 && curl -s http://localhost:110110/api/health"
)
print(stdout.read().decode())

c.close()
print("DONE")
