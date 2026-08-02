import base64, paramiko

script = '''
echo === RTSP ===
grep RTSP /opt/hik_control/logs/backend.log | tail -5
echo === STATS ===
grep STATS /opt/hik_control/logs/backend.log | tail -5
echo === reid_crops count ===
ls /opt/hik_control/backend/data/reid_crops/*.jpg 2>/dev/null | wc -l
echo === latest crops ===
ls -lt /opt/hik_control/backend/data/reid_crops/ 2>/dev/null | head -3
echo === body-crops API ===
curl -s http://127.0.0.1:10110/api/reid/body-crops?limit=2
'''

payload = base64.b64encode(script.encode()).decode()
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=10)
_, o, _ = c.exec_command(f"echo {payload} | base64 -d | bash")
print(o.read().decode())
c.close()
