"""
前端上传脚本 - 构建前端并上传到远程主机
通过 paramiko + SCP 将本地 Angular 构建产物上传到远程 Ubuntu，
并自动修改后端 app.py 添加静态文件托管路由。

使用方法: python upload_frontend.py
前提: 本地已执行 ng build
"""
import paramiko
from scp import SCPClient
import os

# ====== 远程主机配置 ======
host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# ====== 上传前端构建产物 ======
print("=== 上传前端文件 ===")
scp = SCPClient(c.get_transport())
local_dist = 'c:/crestron/coding/hik_control/frontend/dist'        # 本地构建目录
remote_dist = '/home/binye/hik_control/frontend/dist'               # 远程目标目录

# 递归上传所有文件
for root, dirs, files in os.walk(local_dist):
    for f in files:
        local_path = os.path.join(root, f)
        rel_path = os.path.relpath(local_path, local_dist).replace('\\', '/')
        remote_path = f"{remote_dist}/{rel_path}"
        # 确保远程目录存在
        remote_dir = '/'.join(remote_path.split('/')[:-1])
        c.exec_command(f"mkdir -p {remote_dir}")
        scp.put(local_path, remote_path)
        print(f"  {rel_path}")

scp.close()
print("上传完成")

# ====== 向 app.py 添加静态文件托管路由 ======
print("=== 添加静态文件托管 ===")
stdin, stdout, stderr = c.exec_command(
    "cd /home/binye/hik_control/backend && "
    "grep -q 'send_from_directory' app.py || "     # 检查是否已添加
    "sed -i '/^if __name__/i\\\n"
    "# ===== Static frontend serving =====\n"
    "from flask import send_from_directory\n"
    "import os as _os\n"
    "FRONTEND_DIR = _os.path.join(_os.path.dirname(__file__), \"..\", \"frontend\", \"dist\")\n\n"
    "@app.route(\"/\", defaults={\"path\": \"\"})\n"
    "@app.route(\"/<path:path>\")\n"
    "def serve_frontend(path):\n"
    "    if path and _os.path.exists(_os.path.join(FRONTEND_DIR, path)):\n"
    "        return send_from_directory(FRONTEND_DIR, path)\n"
    "    return send_from_directory(FRONTEND_DIR, \"index.html\")\n"
    "' app.py && echo '已添加' || echo '已存在'"
)
print(stdout.read().decode())

print("完成 - 需要重启后端服务")
