import base64, paramiko, time

# 后台启动采集
script = """
cd /opt/hik_control/backend
nohup .venv/bin/python3 ../deploy/collect_nvr_training_data.py --duration 30 > /tmp/d3_collect.log 2>&1 &
echo "PID=$!"
"""

payload = base64.b64encode(script.encode()).decode()
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=10)
_, o, _ = c.exec_command(f"echo {payload} | base64 -d > /tmp/start_d3.sh && bash /tmp/start_d3.sh", timeout=15)
print("Start:", o.read().decode().strip())

time.sleep(5)
_, o, _ = c.exec_command("head -20 /tmp/d3_collect.log")
print("Log:", o.read().decode().strip()[:500])

c.close()
