import base64, paramiko

script = r'''
echo "=== YOLO 模型 ==="
ls -la /opt/hik_control/backend/yolov8n.pt 2>/dev/null
echo "=== 最近门事件 ==="
cd /opt/hik_control/backend
.venv/bin/python3 -c "
import sqlite3
c=sqlite3.connect('data/door_events.db')
rows=c.execute('SELECT id,ts,event_type FROM door_events ORDER BY id DESC LIMIT 5').fetchall()
for r in rows: print(r)
c.close()
"
echo "=== reid_crops ==="
ls /opt/hik_control/backend/data/reid_crops/ 2>/dev/null || echo "(空)"
echo "=== YOLO 加载日志 ==="
grep -c "YOLO" /opt/hik_control/logs/backend.log 2>/dev/null
echo "=== 视觉检测日志 ==="
grep -c "STATS" /opt/hik_control/logs/backend.log 2>/dev/null
grep -c "visual_detected" /opt/hik_control/logs/backend.log 2>/dev/null
'''

payload = base64.b64encode(script.encode()).decode()
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=10)
_, o, _ = c.exec_command(f"echo {payload} | base64 -d | bash")
print(o.read().decode())
c.close()
