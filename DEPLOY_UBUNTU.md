# 海康威视门禁控制系统 — Ubuntu 部署手册

> **适用系统**: Ubuntu 20.04 / 22.04 / 24.04 LTS (x86_64)  
> **版本**: v2.0.0  
> **最后更新**: 2026-07-16

---

## 📋 目录

1. [环境要求](#1-环境要求)
2. [部署步骤](#2-部署步骤)
3. [配置说明](#3-配置说明)
4. [启动服务](#4-启动服务)
5. [开机自启动（systemd）](#5-开机自启动systemd)
6. [Nginx 反向代理（可选）](#6-nginx-反向代理可选)
7. [防火墙配置](#7-防火墙配置)
8. [验证部署](#8-验证部署)
9. [常用运维命令](#9-常用运维命令)
10. [常见问题](#10-常见问题)

---

## 1. 环境要求

### 硬件最低要求

| 组件 | 最低配置 | 推荐配置 |
|------|----------|----------|
| CPU | 双核 2.0 GHz | 四核 3.0 GHz+ |
| 内存 | 4 GB | 8 GB+ |
| 硬盘 | 2 GB 空闲 | 10 GB+ SSD |
| 网络 | 100 Mbps | 千兆网卡 |

### 软件依赖

```bash
# Ubuntu 20.04/22.04/24.04 均适用
Python 3.10+        # 后端运行环境
Node.js 18.x/20.x   # 前端构建（仅在构建机器上需要）
Nginx (可选)        # 反向代理 / 静态文件托管
```

### 网络连通性要求

部署服务器必须能访问以下设备：

| 设备 | IP | 端口 | 协议 | 用途 |
|------|-----|------|------|------|
| 海康摄像头 | 192.168.0.15 | 554 | RTSP | 视频流 |
| 海康门禁 | 192.168.1.110 | 80 | HTTP | ISAPI 控制 |

---

## 2. 部署步骤

### 2.1 系统基础准备

```bash
# 更新系统
sudo apt update && sudo apt upgrade -y

# 安装基础工具
sudo apt install -y curl wget git build-essential python3 python3-pip python3-venv

# 确认 Python 版本 (≥ 3.10)
python3 --version
```

### 2.2 创建项目目录

```bash
# 创建目录
sudo mkdir -p /opt/hik_control
sudo chown $USER:$USER /opt/hik_control

# 创建日志目录
mkdir -p /opt/hik_control/logs
```

### 2.3 上传项目文件

**方式一：scp 上传（从 Windows/Mac）**
```bash
# 在源机器执行（Windows PowerShell）
scp -r C:\crestron\coding\hik_control\* user@<Ubuntu_IP>:/opt/hik_control/
```

**方式二：从 Git 克隆**
```bash
cd /opt
git clone <仓库地址> hik_control
```

**方式三：rsync 同步**
```bash
rsync -avz --progress ./hik_control/ user@<Ubuntu_IP>:/opt/hik_control/
```

### 2.4 安装 Python 虚拟环境与依赖

```bash
cd /opt/hik_control/backend

# 创建虚拟环境
python3 -m venv .venv

# 激活虚拟环境
source .venv/bin/activate

# 升级 pip
pip install --upgrade pip

# 安装依赖
pip install flask flask-cors flask-socketio eventlet opencv-python requests

# 如果 opencv-python 安装失败（缺少系统库），先安装：
# sudo apt install -y libgl1-mesa-glx libglib2.0-0
# pip install opencv-python-headless  # 无 GUI 版本，服务器推荐

# 退出虚拟环境
deactivate
```

### 2.5 构建前端（可选，也可直接在 Ubuntu 上构建）

```bash
# 安装 Node.js 20.x LTS
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
sudo apt install -y nodejs

# 确认版本
node --version   # 应 ≥ 18.x
npm --version

# 构建前端
cd /opt/hik_control/frontend
npm install --force
npx ng build --configuration production

# 构建产物在 frontend/dist/ 目录
```

> 💡 如果前端已在其他机器上构建好，直接将 `frontend/dist/` 目录拷贝过来即可，Ubuntu 上无需安装 Node.js。

---

## 3. 配置说明

编辑 `/opt/hik_control/backend/app.py`：

```bash
nano /opt/hik_control/backend/app.py
# 或
vim /opt/hik_control/backend/app.py
```

### 3.1 摄像头配置

```python
CAMERA_CONFIG = {
    "ip": "192.168.0.15",           # ← 修改为实际摄像头 IP
    "port": 554,
    "username": "admin",            # ← 修改为实际账号
    "password": "asdASD321",        # ← 修改为实际密码
    "rtsp_main": "rtsp://admin:asdASD321@192.168.0.15:554/Streaming/Channels/101",
    "rtsp_sub": "rtsp://admin:asdASD321@192.168.0.15:554/Streaming/Channels/102",
}
```

### 3.2 门禁设备配置

```python
DOOR_DEVICE_CONFIG = {
    "ip": "192.168.1.110",          # ← 修改为实际门禁设备 IP
    "username": "admin",            # ← 修改为实际账号
    "password": "asdASD321",        # ← 修改为实际密码
    "model": "DS-K1T341M",
    "brand": "Hikvision",
    "timeout": 8,
}
```

### 3.3 视觉检测 ROI 配置（可选）

编辑 `/opt/hik_control/backend/door_detector.py`：

```python
self.roi_config = {
    "center_gap": {"x": 0.73, "y": 0.10, "w": 0.03, "h": 0.50, "angle": 10},
}
```

---

## 4. 启动服务

### 4.1 开发模式（前后端分离）

```bash
# 终端 1 — 后端
cd /opt/hik_control/backend
source .venv/bin/activate
python3 app.py
# → 运行在 http://0.0.0.0:5000

# 终端 2 — 前端（需要 Node.js）
cd /opt/hik_control/frontend
npx ng serve --host 0.0.0.0 --port 4200 --proxy-config proxy.conf.json
# → 运行在 http://0.0.0.0:4200
```

### 4.2 生产模式（仅后端，托管静态文件）

在后端 `app.py` 最底部添加静态文件托管（在 `socketio.run` 之前）：

```python
# ===== 托管前端静态文件 =====
from flask import send_from_directory
import os as _os

FRONTEND_DIR = _os.path.join(_os.path.dirname(__file__), '..', 'frontend', 'dist')

@app.route('/', defaults={'path': ''})
@app.route('/<path:path>')
def serve_frontend(path):
    if path and _os.path.exists(_os.path.join(FRONTEND_DIR, path)):
        return send_from_directory(FRONTEND_DIR, path)
    return send_from_directory(FRONTEND_DIR, 'index.html')
```

然后只启动后端：

```bash
cd /opt/hik_control/backend
source .venv/bin/activate
python3 app.py
```

浏览器直接访问 `http://<Ubuntu_IP>:5000`

---

## 5. 开机自启动（systemd）

### 5.1 创建 systemd 服务文件

```bash
sudo nano /etc/systemd/system/hikdoor.service
```

写入以下内容：

```ini
[Unit]
Description=Hikvision Door Control Backend Service
After=network.target network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=/opt/hik_control/backend
ExecStart=/opt/hik_control/backend/.venv/bin/python3 /opt/hik_control/backend/app.py
Restart=always
RestartSec=10
StandardOutput=append:/opt/hik_control/logs/backend.log
StandardError=append:/opt/hik_control/logs/backend_error.log

# 环境变量（如有需要）
Environment="PYTHONUNBUFFERED=1"

[Install]
WantedBy=multi-user.target
```

### 5.2 启用并启动服务

```bash
# 重载 systemd 配置
sudo systemctl daemon-reload

# 启动服务
sudo systemctl start hikdoor

# 设置开机自启
sudo systemctl enable hikdoor

# 查看状态
sudo systemctl status hikdoor

# 查看实时日志
sudo journalctl -u hikdoor -f
```

### 5.3 常用管理命令

```bash
sudo systemctl stop hikdoor       # 停止服务
sudo systemctl restart hikdoor    # 重启服务
sudo systemctl status hikdoor     # 查看状态
sudo journalctl -u hikdoor -n 50  # 最近 50 行日志
sudo journalctl -u hikdoor -f     # 实时日志
```

---

## 6. Nginx 反向代理（可选）

使用 Nginx 可以：① 去掉端口号 ② 托管前端静态文件 ③ HTTPS

### 6.1 安装 Nginx

```bash
sudo apt install -y nginx
```

### 6.2 创建站点配置

```bash
sudo nano /etc/nginx/sites-available/hikdoor
```

```nginx
server {
    listen 80;
    server_name _;  # 或你的域名/IP

    # 前端静态文件
    root /opt/hik_control/frontend/dist;
    index index.html;

    # API 反向代理到 Flask 后端
    location /api/ {
        proxy_pass http://127.0.0.1:5000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    # WebSocket 代理
    location /socket.io/ {
        proxy_pass http://127.0.0.1:5000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }

    # 前端路由回退（Angular SPA）
    location / {
        try_files $uri $uri/ /index.html;
    }
}
```

### 6.3 启用站点

```bash
# 创建软链接
sudo ln -s /etc/nginx/sites-available/hikdoor /etc/nginx/sites-enabled/

# 删除默认站点（可选）
sudo rm /etc/nginx/sites-enabled/default

# 测试配置
sudo nginx -t

# 重载 Nginx
sudo systemctl reload nginx
```

配置完成后，直接访问 `http://<Ubuntu_IP>` 即可（无需端口号）。

---

## 7. 防火墙配置

### 7.1 使用 ufw（Ubuntu 默认）

```bash
# 启用 ufw
sudo ufw enable

# 开放端口
sudo ufw allow 5000/tcp    # 后端直连
sudo ufw allow 4200/tcp    # 前端开发模式
sudo ufw allow 80/tcp      # Nginx HTTP
sudo ufw allow 443/tcp     # Nginx HTTPS（如配置了 SSL）
sudo ufw allow 22/tcp      # SSH（确保不锁自己）

# 查看规则
sudo ufw status verbose
```

### 7.2 使用 iptables（通用）

```bash
sudo iptables -A INPUT -p tcp --dport 5000 -j ACCEPT
sudo iptables -A INPUT -p tcp --dport 80 -j ACCEPT
sudo iptables-save | sudo tee /etc/iptables/rules.v4
```

### 7.3 验证设备连通性

```bash
# 测试摄像头 RTSP 端口
nc -zv 192.168.0.15 554

# 测试门禁设备 HTTP 端口
nc -zv 192.168.1.110 80

# 或使用项目自带测试脚本
cd /opt/hik_control/backend
source .venv/bin/activate
python3 test_door.py
```

---

## 8. 验证部署

### 8.1 健康检查

```bash
curl -s http://localhost:5000/api/health | python3 -m json.tool
```

期望输出：
```json
{
    "status": "ok",
    "rtsp_connected": true,
    "door_device": {
        "connected": true,
        "model": "DS-K1T341M",
        "ip": "192.168.1.110"
    }
}
```

### 8.2 测试开门

```bash
curl -s -X POST http://localhost:5000/api/door/open | python3 -m json.tool
```

期望 `"code": 0`，`"message": "open 命令已发送至 DS-K1T341M"`。

### 8.3 测试关门

```bash
curl -s -X POST http://localhost:5000/api/door/close | python3 -m json.tool
```

期望 `"code": 0`。

### 8.4 一键验证脚本

```bash
cat > /tmp/verify.sh << 'EOF'
#!/bin/bash
GREEN='\033[0;32m'
RED='\033[0;31m'
NC='\033[0m'
BASE="http://localhost:5000"

echo "========================================"
echo "  门禁控制系统 — 部署验证"
echo "========================================"

echo -n "1. 健康检查 ... "
R=$(curl -s $BASE/api/health)
if echo "$R" | grep -q '"status":"ok"'; then
    echo -e "${GREEN}✓${NC}"
else
    echo -e "${RED}✗${NC} $R"
fi

echo -n "2. 门禁状态 ... "
R=$(curl -s $BASE/api/door/status)
if echo "$R" | grep -q '"code":0'; then
    echo -e "${GREEN}✓${NC}"
else
    echo -e "${RED}✗${NC}"
fi

echo -n "3. 开门测试 ... "
R=$(curl -s -X POST $BASE/api/door/open)
if echo "$R" | grep -q '"code":0'; then
    echo -e "${GREEN}✓${NC}"
else
    echo -e "${RED}✗${NC} $R"
fi

echo -n "4. 关门测试 ... "
R=$(curl -s -X POST $BASE/api/door/close)
if echo "$R" | grep -q '"code":0'; then
    echo -e "${GREEN}✓${NC}"
else
    echo -e "${RED}✗${NC} $R"
fi

echo "========================================"
echo "  验证完成"
echo "========================================"
EOF

chmod +x /tmp/verify.sh
/tmp/verify.sh
```

---

## 9. 常用运维命令

```bash
# ===== 服务管理 =====
sudo systemctl start hikdoor          # 启动
sudo systemctl stop hikdoor           # 停止
sudo systemctl restart hikdoor        # 重启
sudo systemctl status hikdoor         # 状态
sudo systemctl enable hikdoor         # 开机自启
sudo systemctl disable hikdoor        # 取消自启

# ===== 日志查看 =====
sudo journalctl -u hikdoor -f         # 实时日志
sudo journalctl -u hikdoor -n 100     # 最近 100 行
sudo journalctl -u hikdoor --since today  # 今日日志
tail -f /opt/hik_control/logs/backend.log  # 文件日志

# ===== 进程管理 =====
ps aux | grep app.py                  # 查看进程
sudo lsof -i :5000                    # 查看 5000 端口占用
sudo kill -9 <PID>                    # 强制杀进程

# ===== 更新部署 =====
cd /opt/hik_control
git pull                              # 拉取最新代码
sudo systemctl restart hikdoor        # 重启服务

# ===== 磁盘/资源 =====
df -h                                 # 磁盘使用
free -h                               # 内存使用
htop                                  # 进程监控（需安装: sudo apt install htop）
```

---

## 10. 常见问题

### Q1: `opencv-python` 安装失败 `ImportError: libGL.so.1`

**原因**: 缺少 OpenCV 系统依赖。

**解决**:
```bash
sudo apt install -y libgl1-mesa-glx libglib2.0-0 libsm6 libxext6 libxrender-dev libgomp1

# 或使用 headless 版本（无 GUI，适合服务器）
pip install opencv-python-headless
```

### Q2: `ModuleNotFoundError: No module named 'flask_cors'`

**原因**: 未激活虚拟环境或依赖未装全。

**解决**:
```bash
cd /opt/hik_control/backend
source .venv/bin/activate
pip install flask flask-cors flask-socketio eventlet opencv-python requests
```

### Q3: RTSP 连接失败

```bash
# 安装 ffmpeg 测试 RTSP
sudo apt install -y ffmpeg
ffmpeg -i rtsp://admin:密码@192.168.0.15:554/Streaming/Channels/102 -f null -

# 或用 opencv-python-headless 代替 opencv-python
pip uninstall opencv-python
pip install opencv-python-headless
```

### Q4: 端口 5000 被占用

```bash
# 查看占用进程
sudo lsof -i :5000
# 或
sudo ss -tlnp | grep 5000

# 停止占用进程
sudo kill -9 <PID>

# 或修改 app.py 端口
# socketio.run(app, host="0.0.0.0", port=5001)
```

### Q5: systemd 服务启动失败

```bash
# 查看详细错误
sudo journalctl -u hikdoor -n 50 --no-pager

# 常见原因：
# 1. 路径不对 → 检查 ExecStart 中的 Python 路径
# 2. 权限问题 → 确保 /opt/hik_control 可读写
# 3. 端口占用 → 先停掉其他占用进程

# 修复权限
sudo chown -R root:root /opt/hik_control
sudo chmod -R 755 /opt/hik_control
```

### Q6: Nginx 502 Bad Gateway

**原因**: Nginx 无法连接到后端 5000 端口。

**排查**:
```bash
# 确认后端是否运行
sudo systemctl status hikdoor

# 测试后端端口
curl http://127.0.0.1:5000/api/health

# 查看 Nginx 错误日志
sudo tail -f /var/log/nginx/error.log
```

### Q7: 前端页面空白/JS 报错

**可能原因**:
1. 前端 `dist/` 未构建 → 运行 `npx ng build --configuration production`
2. Nginx 配置中 `try_files` 未正确设置 SPA 回退
3. API 代理路径不对

### Q8: `socketio.run()` 在 Ubuntu 上报错 `address already in use`

**解决**: 确保只启动了一个 app.py 实例。systemd 的 `Restart=always` 有时会导致重复启动：

```bash
sudo systemctl stop hikdoor
sleep 2
sudo systemctl start hikdoor
```

---

## 📞 快速部署脚本（一键）

将以下内容保存为 `install.sh`，在 Ubuntu 上执行：

```bash
#!/bin/bash
set -e

echo "========================================"
echo "  海康门禁控制系统 — Ubuntu 一键部署"
echo "========================================"

PROJECT_DIR="/opt/hik_control"
PYTHON_BIN="python3"
SERVICE_NAME="hikdoor"

# 1. 安装系统依赖
echo "[1/6] 安装系统依赖..."
sudo apt update
sudo apt install -y $PYTHON_BIN $PYTHON_BIN-venv $PYTHON_BIN-pip libgl1-mesa-glx libglib2.0-0

# 2. 创建目录
echo "[2/6] 创建项目目录..."
sudo mkdir -p $PROJECT_DIR/logs
sudo chown -R $USER:$USER $PROJECT_DIR

# 3. 安装 Python 依赖
echo "[3/6] 安装 Python 依赖..."
cd $PROJECT_DIR/backend
$PYTHON_BIN -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install flask flask-cors flask-socketio eventlet opencv-python-headless requests
deactivate

# 4. 配置 systemd 服务
echo "[4/6] 配置 systemd 服务..."
sudo tee /etc/systemd/system/$SERVICE_NAME.service > /dev/null << EOF
[Unit]
Description=Hikvision Door Control Backend
After=network.target network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=$PROJECT_DIR/backend
ExecStart=$PROJECT_DIR/backend/.venv/bin/python3 $PROJECT_DIR/backend/app.py
Restart=always
RestartSec=10
StandardOutput=append:$PROJECT_DIR/logs/backend.log
StandardError=append:$PROJECT_DIR/logs/backend_error.log
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

# 5. 启动服务
echo "[5/6] 启动服务..."
sudo systemctl daemon-reload
sudo systemctl enable $SERVICE_NAME
sudo systemctl start $SERVICE_NAME

# 6. 验证
echo "[6/6] 验证部署..."
sleep 3
if curl -s http://localhost:5000/api/health | grep -q '"status":"ok"'; then
    echo ""
    echo "========================================"
    echo "  ✅ 部署成功！"
    echo "========================================"
    echo "  访问地址: http://$(hostname -I | awk '{print $1}'):5000"
    echo "  服务管理: sudo systemctl [start|stop|restart|status] $SERVICE_NAME"
    echo "  查看日志: sudo journalctl -u $SERVICE_NAME -f"
    echo "========================================"
else
    echo "⚠️ 服务可能未正常启动，请检查日志："
    echo "  sudo journalctl -u $SERVICE_NAME -n 50"
fi
```

---

> 📝 **提示**: 部署前请先修改 `app.py` 中的摄像头和门禁设备 IP/密码配置，再执行一键脚本。
