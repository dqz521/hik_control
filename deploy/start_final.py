"""最终启动脚本 - 独立会话通道启动，避免 exec_command 阻塞"""
import paramiko
import time

host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# Start via open_session (doesn't wait)
transport = c.get_transport()
chan = transport.open_session()
chan.exec_command(
    'cd /home/binye/hik_control/backend && '
    'rm -f logs/backend.log && '
    '.venv/bin/python3 app.py > logs/backend.log 2>&1 &'
)
chan.close()
print("Started, waiting 8s...")
time.sleep(8)

# Verify
stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:10110/api/health', timeout=3).read().decode()[:300])\""
)
result = stdout.read().decode()
print("Health:", result[:300] if result.strip() else "NO RESPONSE")

stdin, stdout, stderr = c.exec_command("ss -tlnp | grep 10110")
print("Port:", stdout.read().decode())

stdin, stdout, stderr = c.exec_command("tail -5 /home/binye/hik_control/logs/backend.log")
print("Logs:", stdout.read().decode())

c.close()
