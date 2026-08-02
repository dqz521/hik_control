"""快速同步更新到容器202"""
import paramiko
from scp import SCPClient
import os, time

HOST = "192.168.0.77"
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, username="root", password="aaaAAA111", timeout=10)
scp = SCPClient(c.get_transport())
base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 上传更新的后端文件
backend_files = ["app.py", "door_capture.py", "person_tracker.py", "person_db.py",
                 "face_recognizer.py", "reid_recognizer.py", "gait_recognizer.py",
                 "skeleton_gait.py", "supervised_training.py", "door_detector.py", "db.py",
                 "door_event_listener.py", "requirements.txt"]
for f in backend_files:
    scp.put(os.path.join(base, "backend", f), f"/opt/hik_control/backend/{f}")
    print(f"  [OK] {f}")

# 上传 OpenGait 模型代码
opengait_files = ["utils.py", "base_model.py", "modules.py", "deepgaitv2.py",
                  "basic_blocks.py", "common.py", "__init__.py"]
for f in opengait_files:
    local_path = os.path.join(base, "backend", "models", "opengait", f)
    if os.path.isfile(local_path):
        scp.put(local_path, f"/opt/hik_control/backend/models/opengait/{f}")
        print(f"  [OK] models/opengait/{f}")

# 上传前端
dist = os.path.join(base, "frontend", "dist", "browser")
for f in os.listdir(dist):
    fp = os.path.join(dist, f)
    if os.path.isfile(fp):
        scp.put(fp, f"/opt/hik_control/frontend/dist/browser/{f}")
        print(f"  [OK] {f}")
scp.close()

# 安装/更新依赖（einops 等为 SkeletonGait 新增依赖）
print("安装依赖...")
i, o, e = c.exec_command(
    "cd /opt/hik_control/backend && .venv/bin/pip install -r requirements.txt 2>&1 | tail -10",
    timeout=120)
o.channel.settimeout(120)
print(o.read().decode())
err = e.read().decode()
if err:
    print("pip stderr:", err[:500])

# 重启（使用 start.sh 以启用 GPU 的 LD_LIBRARY_PATH）
c.exec_command("pkill -9 -f 'python.*app.py' 2>/dev/null")
time.sleep(2)
ch = c.get_transport().open_session()
ch.exec_command("bash /opt/hik_control/start.sh")
ch.close()
print("重启中（GPU 模式）...")
time.sleep(12)

i, o, e = c.exec_command("curl -s http://127.0.0.1:10110/api/health", timeout=10)
o.channel.settimeout(10)
out = o.read().decode()
print("Health:", "OK" if "ok" in out else "FAIL")

# 测试拉取
i, o, e = c.exec_command("curl -s -X POST http://127.0.0.1:10110/api/door-capture/pull-persons", timeout=20)
o.channel.settimeout(20)
print("Pull:", o.read().decode()[:200])
c.close()
