import base64, paramiko

script = """
echo "=== ffmpeg test ==="
timeout 15 ffmpeg -y -rtsp_transport tcp \
  -i 'rtsp://admin:asdASD321@192.168.0.29:554/Streaming/tracks/301?starttime=20260801T000000Z&endtime=20260801T000100Z' \
  -c:v copy -an -t 5 /tmp/test_dl.mp4 2>&1 | tail -5
echo "=== result ==="
ls -la /tmp/test_dl.mp4 2>/dev/null || echo "no file"
"""

payload = base64.b64encode(script.encode()).decode()
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=10)
_, o, _ = c.exec_command(f"echo {payload} | base64 -d > /tmp/test_ff.sh && bash /tmp/test_ff.sh", timeout=25)
print(o.read().decode())
c.close()
