"""端口修正脚本 - 将无效端口修正为 10110，开放防火墙并重启"""
import paramiko
import time

host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# Kill old process
c.exec_command("pkill -9 -f 'python.*app.py' 2>/dev/null")
time.sleep(1)

# Fix port to 10110 (valid TCP port, max is 65535)
stdin, stdout, stderr = c.exec_command(
    "cd /home/binye/hik_control/backend && "
    "sed -i 's/port=110110/port=10110/g' app.py && "
    "grep 'socketio.run' app.py"
)
print("Config:", stdout.read().decode())

# Start
stdin, stdout, stderr = c.exec_command(
    "cd /home/binye/hik_control/backend && "
    "rm -f /home/binye/hik_control/logs/backend.log && "
    "nohup .venv/bin/python3 app.py > /home/binye/hik_control/logs/backend.log 2>&1 & "
    "echo STARTED"
)
print(stdout.read().decode())

time.sleep(6)

# Verify locally on remote
stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; r=urllib.request.urlopen('http://localhost:10110/api/health'); print(r.read().decode()[:300])\""
)
result = stdout.read().decode()
print("Local test:", result[:300] if result.strip() else "EMPTY")

# Check port
stdin, stdout, stderr = c.exec_command("ss -tlnp | grep 10110")
print("Port:", stdout.read().decode())

c.close()
