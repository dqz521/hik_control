import paramiko, time
from scp import SCPClient

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

scp = SCPClient(c.get_transport())
scp.put(r"C:\crestron\coding\hik_control\backend\app.py", "/opt/hik_control/backend/app.py")
scp.close()
print("uploaded")

c.exec_command("pkill -9 -f 'python.*app.py'")
time.sleep(2)
ch = c.get_transport().open_session()
ch.exec_command("cd /opt/hik_control/backend && setsid .venv/bin/python3 app.py > /opt/hik_control/logs/backend.log 2>&1 &")
ch.close()
print("restarting...")
time.sleep(12)

i, o, e = c.exec_command("curl -s http://127.0.0.1:10110/api/health", timeout=10)
o.channel.settimeout(10)
out = o.read().decode()
print("Health:", "OK" if "ok" in out else "FAIL")

i, o, e = c.exec_command("grep -E 'RTSP|resolution|connected' /opt/hik_control/logs/backend.log | tail -5", timeout=10)
o.channel.settimeout(10)
print(o.read().decode())

c.close()
