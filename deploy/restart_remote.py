"""远程重启脚本 - 强杀旧进程并通过 nohup 重启服务"""
import paramiko
import time

host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# Kill all python app processes
print("=== Killing old processes ===")
c.exec_command("pkill -9 -f 'python3 app.py' 2>/dev/null; sleep 1")
c.exec_command("pkill -9 -f 'python app.py' 2>/dev/null; sleep 1")

# Verify fix was applied
print("=== Checking config ===")
stdin, stdout, stderr = c.exec_command("grep 'socketio.run' /home/binye/hik_control/backend/app.py")
print(stdout.read().decode())

# Start fresh
print("=== Starting fresh ===")
stdin, stdout, stderr = c.exec_command(
    "cd /home/binye/hik_control/backend && "
    "rm -f /home/binye/hik_control/logs/backend.log && "
    "nohup .venv/bin/python3 app.py > /home/binye/hik_control/logs/backend.log 2>&1 & "
    "echo 'STARTED PID:' $!"
)
print(stdout.read().decode())

time.sleep(6)

# Verify
print("=== Verifying ===")
stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; r=urllib.request.urlopen('http://localhost:110110/api/health'); print(r.read().decode()[:300])\""
)
result = stdout.read().decode()
if 'status' in result:
    print("SUCCESS:", result[:300])
else:
    print("FAILED. Checking logs:")
    stdin, stdout, stderr = c.exec_command("tail -10 /home/binye/hik_control/logs/backend.log")
    print(stdout.read().decode())

c.close()
