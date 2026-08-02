import base64, paramiko

script = """
echo "PID:"
pgrep -af download || echo none
pgrep -af ffmpeg || echo none
echo "LOG:"
cat /tmp/nvr_download.log 2>/dev/null | tail -20
echo "FILES:"
ls -lh /opt/hik_control/finetune_data/videos/ 2>/dev/null
"""

payload = base64.b64encode(script.encode()).decode()
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=10)
_, o, _ = c.exec_command(f"echo {payload} | base64 -d | bash", timeout=10)
print(o.read().decode())
c.close()
