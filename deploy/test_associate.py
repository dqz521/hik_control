import base64, paramiko

script = '''
# Test the associate endpoint
cd /opt/hik_control/backend
echo "=== File check ==="
ls -la data/reid_crops/door_20260731_155404_274512_0.jpg 2>/dev/null || echo "FILE NOT FOUND"

echo "=== Test associate ==="
.venv/bin/python3 -c "
import requests
r = requests.post('http://127.0.0.1:10110/api/reid/associate',
    json={'crop_id': 'door_20260731_155404_274512_0.jpg', 'person_id': 43})
print(r.status_code, r.text)
"
'''

payload = base64.b64encode(script.encode()).decode()
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=10)
_, o, _ = c.exec_command(f"echo {payload} | base64 -d | bash")
print(o.read().decode())
c.close()
