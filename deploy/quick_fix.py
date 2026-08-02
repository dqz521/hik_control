import paramiko, time, os
from scp import SCPClient

HOST = "192.168.0.77"
USER = "root"
PWD = "aaaAAA111"
REMOTE_DIR = "/opt/hik_control"
LOCAL = r"C:\crestron\coding\hik_control\backend\app.py"

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, username=USER, password=PWD, timeout=10)
scp = SCPClient(c.get_transport())

print("Uploading app.py...")
scp.put(LOCAL, f"{REMOTE_DIR}/backend/app.py")

print("Restarting...")
c.exec_command("pkill -9 -f 'python.*app.py' 2>/dev/null; sleep 2")
c.exec_command(f"cd {REMOTE_DIR}/backend && setsid .venv/bin/python3 app.py > /opt/hik_control/logs/backend.log 2>&1 &")
time.sleep(4)

_, o, _ = c.exec_command("pgrep -f 'python.*app.py'")
print("PID:", o.read().decode().strip())

_, o, _ = c.exec_command("curl -s http://127.0.0.1:10110/api/reid/body-crops?limit=3")
print("body-crops:", o.read().decode()[:300])

scp.close()
c.close()
print("Done")
