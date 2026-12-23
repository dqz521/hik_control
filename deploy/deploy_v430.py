# -*- coding: utf-8 -*-
"""v4.30 部署：上传 person_db.py + app.py 到 hik-gpu (192.168.0.95)，重启并验证"""
import os, time, sys
import paramiko
from scp import SCPClient

HOST = "192.168.0.95"
KEY = r"C:\Users\52dqz\.ssh\id_rsa"
FILES = ["app.py", "person_db.py"]

base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, username="root", timeout=10, key_filename=KEY)

def run(cmd, timeout=60):
    i, o, e = c.exec_command(cmd, timeout=timeout)
    o.channel.settimeout(timeout)
    return o.read().decode("utf-8", "ignore") + e.read().decode("utf-8", "ignore")

# 备份当前线上文件
ts = time.strftime("%Y%m%d_%H%M%S")
print(run(f"mkdir -p /opt/hik_control/backend/.bak_v430 && cp /opt/hik_control/backend/app.py "
          f"/opt/hik_control/backend/.bak_v430/app.py.{ts} && cp /opt/hik_control/backend/person_db.py "
          f"/opt/hik_control/backend/.bak_v430/person_db.py.{ts} && echo backup_ok"))

# 上传
scp = SCPClient(c.get_transport())
for f in FILES:
    scp.put(os.path.join(base, "backend", f), f"/opt/hik_control/backend/{f}")
    print("uploaded", f)
scp.close()

# 语法校验
print(run("/opt/hik_control/backend/.venv/bin/python3 -m py_compile "
          "/opt/hik_control/backend/app.py /opt/hik_control/backend/person_db.py && echo compile_ok"))

# 重启
print(run("systemctl restart hik_control"))
time.sleep(18)

print("=== health ===")
print(run("curl -s --max-time 8 http://127.0.0.1:10110/api/health"))
print("=== systemd ===")
print(run("systemctl is-active hik_control; systemctl show hik_control -p MainPID -p ActiveEnterTimestamp"))
print("=== GPU 模型加载 (new start lines) ===")
print(run("tail -n 400 /opt/hik_control/logs/backend.log | grep -aE 'CUDA ready|模型加载成功|加载成功|RTSP|warmup' | tail -12"))
c.close()
print("deploy done")