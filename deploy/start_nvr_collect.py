import base64, paramiko

script = '''
echo "=== 启动 NVR 采集 ==="
cd /opt/hik_control/backend
nohup .venv/bin/python3 ../deploy/collect_nvr_training_data.py > /tmp/nvr_collect.log 2>&1 &
PID=$!
echo "PID: $PID"
sleep 3
echo "=== 初始日志 ==="
head -20 /tmp/nvr_collect.log
'''

payload = base64.b64encode(script.encode()).decode()
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=10)
_, o, _ = c.exec_command(f"echo {payload} | base64 -d | bash", timeout=15)
print(o.read().decode())
c.close()
