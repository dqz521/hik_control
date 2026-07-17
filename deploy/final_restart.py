"""最终重启脚本 - 通过 start.sh 脚本后台重启服务"""
import paramiko
import time

host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# Check if running
stdin, stdout, stderr = c.exec_command("ps aux | grep 'python.*app' | grep -v grep")
proc = stdout.read().decode()
print("Process:", "RUNNING" if proc.strip() else "DEAD")

if not proc.strip():
    # Start fresh - use bash -c with disown
    print("Starting...")
    # Write a start script then run it
    c.exec_command("echo 'cd /home/binye/hik_control/backend && .venv/bin/python3 app.py > logs/backend.log 2>&1' > /home/binye/hik_control/start.sh")
    c.exec_command("chmod +x /home/binye/hik_control/start.sh")
    c.exec_command("nohup bash /home/binye/hik_control/start.sh & disown; sleep 1; echo LAUNCHED")
    time.sleep(8)

# Verify
print("=== Verify ===")
stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:10110/api/health',timeout=5); print(r.read().decode()[:200])\" 2>&1"
)
result = stdout.read().decode()
if 'ok' in result:
    print("API: OK")
else:
    print("API FAIL:", result[:200])
    stdin, stdout, stderr = c.exec_command("tail -10 /home/binye/hik_control/logs/backend.log 2>/dev/null")
    print("Logs:", stdout.read().decode())

# Test frontend
stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:10110/',timeout=5); print('HTML status:', r.status, 'type:', r.headers.get('Content-Type','?')[:50])\" 2>&1"
)
print("Frontend:", stdout.read().decode().strip())

c.close()
