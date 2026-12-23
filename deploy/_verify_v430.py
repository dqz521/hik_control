# -*- coding: utf-8 -*-
"""检查重启后新快照里是否有人、门禁设备 health 是否已恢复"""
import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.95", username="root", timeout=10, key_filename=r"C:\Users\52dqz\.ssh\id_rsa")
def run(cmd, t=180):
    i,o,e=c.exec_command(cmd,timeout=t); o.channel.settimeout(t)
    return o.read().decode("utf-8","ignore")+e.read().decode("utf-8","ignore")

det = r'''/opt/hik_control/backend/.venv/bin/python3 - <<'EOF'
import sys, glob, os
sys.path.insert(0,'/opt/hik_control/backend'); os.chdir('/opt/hik_control/backend')
import cv2
from ultralytics import YOLO
m = YOLO('yolov8n.pt'); m.to('cuda:0')
fs = sorted(glob.glob('data/snapshots/open_*.jpg'))[-10:]
for f in fs:
    im = cv2.imread(f)
    r = m(im, verbose=False)[0]
    n = sum(1 for b in r.boxes if int(b.cls)==0)
    print(os.path.basename(f), 'person=', n, 'mean=%.1f'%im.mean())
EOF'''
print(run(det,180))
print("=== health ===")
print(run("curl -s http://127.0.0.1:10110/api/health"))
print("=== new captures ===")
print(run("ls -lt --time-style=+%H:%M:%S /opt/hik_control/backend/data/captures | head -6"))
print("=== log after 11:24:25 (non-warn) ===")
print(run("awk '/2026-12-23 11:24:2/ {f=1} f' /opt/hik_control/logs/backend.log 2>/dev/null | grep -avE 'FutureWarning|rcond|lstsq|pthread_setaffinity|insightface' | tail -30"))
c.close()