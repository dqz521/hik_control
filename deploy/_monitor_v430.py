# -*- coding: utf-8 -*-
"""部署后监控：帧率/GPU/线程/新开门事件"""
import paramiko, time

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.95", username="root", timeout=10, key_filename=r"C:\Users\52dqz\.ssh\id_rsa")

def run(cmd, t=60):
    i,o,e=c.exec_command(cmd,timeout=t); o.channel.settimeout(t)
    return o.read().decode("utf-8","ignore")+e.read().decode("utf-8","ignore")

print(run('''python3 - <<'EOF'
import urllib.request, time, hashlib, json
t0=time.time(); updates=0; last=None
while time.time()-t0 < 20:
    d=urllib.request.urlopen('http://127.0.0.1:10110/api/camera/live', timeout=5).read()
    h=hashlib.md5(d).hexdigest()
    if h!=last: updates+=1; last=h
    time.sleep(0.04)
print("camera/live updates in 20s:", updates-1)
EOF''', 60))

print(run('nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader'))
print(run("uptime"))
print(run('curl -s --max-time 8 "http://127.0.0.1:10110/api/door/recent-opens?limit=6"'))
print()
print(run("find /opt/hik_control/backend/data/snapshots -newermt '2026-12-23 11:24' -name '*.jpg' -printf '%f %s %TH:%TM:%TS\\n' | tail -10"))
c.close()