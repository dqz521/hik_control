"""配置 systemd 开机自启动并启动服务"""
import paramiko
import time

host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# ====== 创建 systemd 服务文件 ======
print("=== 创建 systemd 服务 ===")
service_content = """[Unit]
Description=Hikvision Door Control Backend
After=network.target network-online.target
Wants=network-online.target

[Service]
Type=simple
User=binye
WorkingDirectory=/home/binye/hik_control/backend
ExecStart=/home/binye/hik_control/backend/.venv/bin/python3 /home/binye/hik_control/backend/app.py
Restart=always
RestartSec=10
StandardOutput=append:/home/binye/hik_control/logs/backend.log
StandardError=append:/home/binye/hik_control/logs/backend_error.log
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
"""

# Write service file via sudo
stdin, stdout, stderr = c.exec_command(
    "echo 'aaaAAA111' | sudo -S tee /etc/systemd/system/hikdoor.service > /dev/null && "
    "echo 'aaaAAA111' | sudo -S chmod 644 /etc/systemd/system/hikdoor.service && "
    "echo 'SERVICE_FILE_CREATED'"
)
# Write the content via a heredoc
c.exec_command(f"cat > /tmp/hikdoor.service << 'ENDOFSERVICE'\n{service_content}\nENDOFSERVICE")
stdin, stdout, stderr = c.exec_command(
    "echo 'aaaAAA111' | sudo -S cp /tmp/hikdoor.service /etc/systemd/system/hikdoor.service && "
    "echo 'aaaAAA111' | sudo -S chmod 644 /etc/systemd/system/hikdoor.service && "
    "echo 'CREATED'"
)
print(stdout.read().decode())

# ====== 启用并启动服务 ======
print("=== 启用开机自启动 ===")
stdin, stdout, stderr = c.exec_command(
    "echo 'aaaAAA111' | sudo -S systemctl daemon-reload && "
    "echo 'aaaAAA111' | sudo -S systemctl enable hikdoor && "
    "echo 'aaaAAA111' | sudo -S systemctl restart hikdoor && "
    "echo 'ENABLED'"
)
print(stdout.read().decode())
err = stderr.read().decode()
if err:
    print("ERR:", err[-500:])

time.sleep(5)

# ====== 验证 ======
print("=== 验证 ===")
stdin, stdout, stderr = c.exec_command("echo 'aaaAAA111' | sudo -S systemctl status hikdoor --no-pager | head -15")
print(stdout.read().decode())

stdin, stdout, stderr = c.exec_command("ss -tlnp | grep 10110")
print("Port:", stdout.read().decode() or "NOT LISTENING")

stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:10110/api/health',timeout=5); print('API:', r.read().decode()[:100])\""
)
print("API:", stdout.read().decode().strip()[:100])

c.close()
print("\n完成！服务已配置为开机自启动")
