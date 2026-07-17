"""
远程依赖安装脚本 - 安装 Python 环境和项目依赖
通过 paramiko SSH 连接到远程 Ubuntu 主机，安装 python3.13-venv，
创建虚拟环境并安装所有 Python 依赖包。

使用方法: python deploy_remote.py
"""
import paramiko

# ====== 远程主机配置 ======
host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# ====== 步骤1: 安装 python3.13-venv（sudo 需要密码）======
print("=== 安装 python3.13-venv ===")
stdin, stdout, stderr = c.exec_command(
    "echo 'aaaAAA111' | sudo -S apt install -y -qq python3.13-venv 2>&1 | tail -3; echo VENV_DONE"
)
print(stdout.read().decode())

# ====== 步骤2: 创建虚拟环境并安装依赖 ======
print("=== 创建虚拟环境并安装依赖 ===")
stdin, stdout, stderr = c.exec_command(
    "cd /home/binye/hik_control/backend && "
    "rm -rf .venv && "                          # 清理旧环境
    "python3 -m venv .venv && "                  # 创建虚拟环境
    ".venv/bin/pip install --upgrade pip -q && " # 升级 pip
    ".venv/bin/pip install -q flask flask-cors flask-socketio eventlet requests paho-mqtt opencv-python-headless && "
    "echo ALL_DEPS_OK"
)
print(stdout.read().decode())
err = stderr.read().decode()
if err:
    print("错误:", err[-500:])

# ====== 步骤3: 验证所有依赖导入 ======
print("=== 验证导入 ===")
stdin, stdout, stderr = c.exec_command(
    "cd /home/binye/hik_control/backend && "
    ".venv/bin/python3 -c 'import flask, cv2, requests, paho.mqtt.client; print(\"所有依赖导入成功\")'"
)
print(stdout.read().decode())

c.close()
print("部署完成")
