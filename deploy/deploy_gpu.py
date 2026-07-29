import paramiko, time
from scp import SCPClient

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

scp = SCPClient(c.get_transport())
for f in ["person_tracker.py", "face_recognizer.py"]:
    scp.put(rf"C:\crestron\coding\hik_control\backend\{f}", f"/opt/hik_control/backend/{f}")
    print(f"  ✓ {f}")
scp.close()

c.exec_command("pkill -9 -f 'python.*app.py'")
time.sleep(2)
ch = c.get_transport().open_session()
ch.exec_command("cd /opt/hik_control/backend && setsid .venv/bin/python3 app.py > /opt/hik_control/logs/backend.log 2>&1 &")
ch.close()
print("重启中...")
time.sleep(15)

def run(cmd, t=30):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        return o.read().decode()
    except Exception as ex:
        return f"[timeout] {ex}"

print("Health:", "OK" if "ok" in run("curl -s http://127.0.0.1:10110/api/health") else "FAIL")
print("\n=== Tracker/FaceRec 加载日志 ===")
print(run("grep -E 'Tracker|FaceRec' /opt/hik_control/logs/backend.log | head -10"))
c.close()
