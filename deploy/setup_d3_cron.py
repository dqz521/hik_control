import base64, paramiko

script = """
# 设置 cron: 工作日 8:30-9:00 和 17:25-17:35 自动采集
cat > /tmp/d3_cron << 'EOF'
# D3 人体框采集 — 工作日早上上班
30 8 * * 1-5 cd /opt/hik_control/backend && .venv/bin/python3 ../deploy/collect_nvr_training_data.py --duration 1800 >> /tmp/d3_cron.log 2>&1

# D3 人体框采集 — 工作日下午下班
25 17 * * 1-5 cd /opt/hik_control/backend && .venv/bin/python3 ../deploy/collect_nvr_training_data.py --duration 600 >> /tmp/d3_cron.log 2>&1
EOF

crontab /tmp/d3_cron 2>/dev/null
echo "Cron set:"
crontab -l
echo ""
echo "=== 手动测试一次(10秒) ==="
cd /opt/hik_control/backend
timeout 12 .venv/bin/python3 ../deploy/collect_nvr_training_data.py --duration 8 2>&1 | tail -3
"""

payload = base64.b64encode(script.encode()).decode()
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=15)
_, o, _ = c.exec_command(f"echo {payload} | base64 -d > /tmp/set_cron.sh && bash /tmp/set_cron.sh", timeout=25)
print(o.read().decode())
c.close()
