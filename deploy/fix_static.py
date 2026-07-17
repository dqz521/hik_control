"""修复远程静态文件路径"""
import paramiko
import time

host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# Fix FRONTEND_DIR to include browser subdir
print("=== 修复静态文件路径 ===")
stdin, stdout, stderr = c.exec_command(
    "cd /home/binye/hik_control/backend && "
    "sed -i 's|frontend/dist\\\"|frontend/dist/browser\\\"|g' app.py && "
    "grep 'FRONTEND_DIR' app.py"
)
print(stdout.read().decode())

# Restart
print("=== 重启 ===")
transport = c.get_transport()
chan = transport.open_session()
chan.exec_command(
    'pkill -9 -f "python.*app" 2>/dev/null; sleep 2; '
    'cd /home/binye/hik_control/backend && '
    '.venv/bin/python3 app.py > /home/binye/hik_control/logs/backend.log 2>&1 &'
)
chan.close()
time.sleep(6)

print("=== 验证 ===")
stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:10110/',timeout=5); print('Web:', r.status)\""
)
print(stdout.read().decode().strip())

c.close()
