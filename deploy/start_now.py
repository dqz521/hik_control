"""
远程启动脚本 - 直接启动 Flask 服务并验证
通过 paramiko SSH 连接到远程 Ubuntu 主机，启动 hik_control 后端服务，
然后验证 API 和网页是否正常响应。

使用方法: python start_now.py
前提: 远程主机已部署项目文件，.venv 已创建
"""
import paramiko
import time

# ====== 远程主机配置 ======
host = '192.168.0.179'   # 远程主机 IP
user = 'binye'            # SSH 用户名
pwd = 'aaaAAA111'         # SSH 密码

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# ====== 启动服务（通过独立会话通道，不阻塞）======
print("正在启动远程服务...")
transport = c.get_transport()
chan = transport.open_session()
chan.exec_command(
    'cd /home/binye/hik_control/backend && '
    '.venv/bin/python3 app.py > /home/binye/hik_control/logs/backend.log 2>&1 &'
)
chan.close()
time.sleep(6)  # 等待服务启动

# ====== 验证 API 是否正常 ======
print("=== 验证 API ===")
stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:10110/api/health',timeout=5); print(r.read().decode()[:200])\""
)
result = stdout.read().decode()
print("API 状态:", "OK" if 'ok' in result else "FAIL: " + result[:200])

# ====== 验证网页是否可访问 ======
print("=== 验证网页 ===")
stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:10110/',timeout=5); print('HTTP',r.status,r.headers.get('Content-Type','?')[:40])\""
)
print(stdout.read().decode().strip())

c.close()
