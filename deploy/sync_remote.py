"""远程同步脚本 - 上传代码+前端并重启服务"""
import paramiko
from scp import SCPClient
import os
import time

host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# ====== 1. 上传后端文件 ======
print("=== 上传后端文件 ===")
scp = SCPClient(c.get_transport())
scp.put('c:/crestron/coding/hik_control/backend/app.py',
        '/home/binye/hik_control/backend/app.py')
scp.put('c:/crestron/coding/hik_control/backend/door_detector.py',
        '/home/binye/hik_control/backend/door_detector.py')
scp.put('c:/crestron/coding/hik_control/backend/db.py',
        '/home/binye/hik_control/backend/db.py')
print("app.py, door_detector.py, db.py 已上传")

# ====== 2. 上传前端文件 ======
print("=== 上传前端文件 ===")
local_dist = 'c:/crestron/coding/hik_control/frontend/dist/browser'
remote_dist = '/home/binye/hik_control/frontend/dist/browser'
for f in os.listdir(local_dist):
    local_path = os.path.join(local_dist, f)
    if os.path.isfile(local_path):
        remote_path = f"{remote_dist}/{f}"
        c.exec_command(f"mkdir -p {remote_dist}")
        scp.put(local_path, remote_path)
        print(f"  {f}")
scp.close()

# ====== 3. 重启服务 ======
print("=== 重启服务 ===")
c.exec_command("pkill -9 -f 'python.*app' 2>/dev/null")
time.sleep(2)
transport = c.get_transport()
chan = transport.open_session()
chan.exec_command(
    'cd /home/binye/hik_control/backend && '
    '.venv/bin/python3 app.py > /home/binye/hik_control/logs/backend.log 2>&1 &'
)
chan.close()
time.sleep(6)

# ====== 4. 验证 ======
print("=== 验证 ===")
stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:10110/api/health',timeout=5); print(r.read().decode()[:200])\""
)
result = stdout.read().decode()
print("API:", "OK" if 'ok' in result else "FAIL")

stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:10110/',timeout=5); print('Web HTTP', r.status)\""
)
print(stdout.read().decode().strip())

c.close()
print("同步完成!")
