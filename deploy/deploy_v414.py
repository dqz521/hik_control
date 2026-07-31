import paramiko, time, os
from scp import SCPClient

HOST = "192.168.0.77"
USER = "root"
PWD = "aaaAAA111"
REMOTE = "/opt/hik_control"
BASE = r"C:\crestron\coding\hik_control"

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, username=USER, password=PWD, timeout=10)
scp = SCPClient(c.get_transport())

print("1/3 Upload app.py...")
scp.put(os.path.join(BASE, "backend", "app.py"), f"{REMOTE}/backend/app.py")

print("2/3 Upload frontend...")
dist = os.path.join(BASE, "frontend", "dist", "browser")
for f in os.listdir(dist):
    lp = os.path.join(dist, f)
    if os.path.isfile(lp):
        scp.put(lp, f"{REMOTE}/frontend/dist/browser/{f}")
print("   done")

print("3/3 Restart...")
c.exec_command("pkill -9 -f 'python.*app.py' 2>/dev/null; sleep 2")
c.exec_command(f"cd {REMOTE}/backend && setsid .venv/bin/python3 app.py > /opt/hik_control/logs/backend.log 2>&1 &")
time.sleep(4)
_, o, _ = c.exec_command("pgrep -f 'python.*app.py'")
print("PID:", o.read().decode().strip())
c.close()
print("Done")
