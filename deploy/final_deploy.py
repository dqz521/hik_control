"""最终部署脚本 - 杀旧进程→开防火墙→验证配置→启动→测试"""
import paramiko

host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# Kill all python app processes
print("=== Kill old ===")
c.exec_command("pkill -9 -f 'python.*app' 2>/dev/null; sleep 2; echo KILLED")

# Open firewall port
print("=== Open firewall ===")
stdin, stdout, stderr = c.exec_command(
    "echo 'aaaAAA111' | sudo -S ufw allow 10110/tcp 2>&1; "
    "echo 'aaaAAA111' | sudo -S ufw allow 44574/tcp 2>&1; "
    "sudo ufw status | grep -E '10110|44574|Status'; "
    "echo FW_DONE"
)
print(stdout.read().decode())

# Verify port is correct
print("=== Verify config ===")
stdin, stdout, stderr = c.exec_command("grep 'socketio.run' /home/binye/hik_control/backend/app.py")
print(stdout.read().decode())

# Start fresh with setsid to avoid nohup issues
print("=== Start service ===")
stdin, stdout, stderr = c.exec_command(
    "cd /home/binye/hik_control/backend && "
    "rm -f /home/binye/hik_control/logs/backend.log && "
    "setsid .venv/bin/python3 app.py > /home/binye/hik_control/logs/backend.log 2>&1 < /dev/null & "
    "sleep 5 && echo 'STARTED' && ps aux | grep 'python.*app' | grep -v grep"
)
print(stdout.read().decode())

# Test locally on remote
print("=== Local test ===")
stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:10110/api/health', timeout=3); print(r.read().decode()[:200])\""
)
result = stdout.read().decode()
print("Result:", result[:300])

# Check port listening
stdin, stdout, stderr = c.exec_command("ss -tlnp | grep 10110")
print("Port:", stdout.read().decode())

c.close()
