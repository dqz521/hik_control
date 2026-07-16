# 海康威视门禁控制系统 — Windows 部署手册

> **适用系统**: Windows 10 / Windows 11 / Windows Server 2016+  
> **版本**: v2.0.0  
> **最后更新**: 2026-07-16

---

## 📋 目录

1. [环境要求](#1-环境要求)
2. [项目文件清单](#2-项目文件清单)
3. [部署步骤](#3-部署步骤)
4. [配置说明](#4-配置说明)
5. [启动服务](#5-启动服务)
6. [开机自启动（Windows 服务）](#6-开机自启动windows-服务)
7. [防火墙与网络配置](#7-防火墙与网络配置)
8. [验证部署](#8-验证部署)
9. [常见问题](#9-常见问题)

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

| 软件 | 版本要求 | 下载地址 |
|------|----------|----------|
| **Python** | 3.10 ~ 3.13 | https://www.python.org/downloads/ |
| **Node.js** | 18.x 或 20.x LTS | https://nodejs.org/ |
| **Git** (可选) | 任意版本 | https://git-scm.com/download/win |

> ⚠️ **重要**: 安装 Python 时请勾选 **"Add Python to PATH"**  
> ⚠️ Node.js 安装时自带 npm，无需额外安装

### 网络连通性要求

部署服务器必须能访问以下设备：

| 设备 | IP | 端口 | 协议 | 用途 |
|------|-----|------|------|------|
| 海康摄像头 | 192.168.0.15 | 554 | RTSP | 视频流 |
| 海康门禁 | 192.168.1.110 | 80 | HTTP | ISAPI 控制 |

---

## 2. 项目文件清单

```
hik_control/
├── backend/
│   ├── app.py                 # Flask 后端主程序 ⭐
│   ├── door_detector.py       # 视觉门检测器
│   ├── requirements.txt       # Python 依赖清单
│   ├── test_door.py           # 门禁设备调试脚本
│   ├── test_door2.py
│   ├── test_door3.py
│   └── test_door4.py
├── frontend/
│   ├── package.json           # 前端依赖清单
│   ├── angular.json           # Angular 构建配置
│   ├── tsconfig.json
│   ├── proxy.conf.json        # 开发代理配置
│   └── src/                   # Angular 源码
├── README.md                  # 项目说明
└── DEPLOY.md                  # 本部署手册
```

### 部署所需最小文件集

如果只部署运行环境（不开发），只需要：

```
hik_control/
├── backend/
│   ├── app.py
│   ├── door_detector.py
│   └── requirements.txt
└── frontend/
    └── dist/                  # 构建产物（见步骤 3.3）
```

---

## 3. 部署步骤

### 3.1 安装 Python 依赖

```powershell
# 进入后端目录
cd C:\hik_control\backend

# 创建虚拟环境（推荐）
python -m venv .venv

# 激活虚拟环境
.venv\Scripts\activate

# 安装依赖
pip install flask flask-cors flask-socketio eventlet opencv-python requests
```

或者直接使用 requirements.txt：

```powershell
pip install -r requirements.txt
```

### 3.2 安装 Node.js 依赖（开发/构建前端）

```powershell
# 进入前端目录
cd C:\hik_control\frontend

# 安装依赖
npm install --force
```

### 3.3 构建前端（生产部署）

```powershell
cd C:\hik_control\frontend

# 生产构建
npx ng build --configuration production
```

构建产物在 `frontend/dist/` 目录下。

> 💡 生产环境建议让后端直接托管前端静态文件（见 4.2），无需单独启动前端。

### 3.4 拷贝项目到目标服务器

**方式一：U盘/共享文件夹**
```
直接拷贝整个 hik_control 文件夹到目标服务器的 C:\hik_control\
```

**方式二：Git 克隆（如已推送到 Git）**
```powershell
git clone <仓库地址> C:\hik_control
```

**方式三：压缩包**
```powershell
# 在源机器打包
Compress-Archive -Path C:\hik_control\* -DestinationPath C:\hik_control.zip

# 在目标机器解压
Expand-Archive -Path C:\hik_control.zip -DestinationPath C:\hik_control
```

---

## 4. 配置说明

打开 `C:\hik_control\backend\app.py`，修改以下配置：

### 4.1 摄像头配置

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

### 4.2 门禁设备配置

```python
DOOR_DEVICE_CONFIG = {
    "ip": "192.168.1.110",          # ← 修改为实际门禁设备 IP
    "username": "admin",            # ← 修改为实际账号
    "password": "asdASD321",        # ← 修改为实际密码
    "model": "DS-K1T341M",          # ← 修改为实际型号
    "brand": "Hikvision",
    "timeout": 8,
}
```

### 4.3 视觉检测 ROI 配置（可选）

编辑 `backend/door_detector.py` 中的 `roi_config`，调整检测区域以适配你的摄像头视角：

```python
self.roi_config = {
    "center_gap": {"x": 0.73, "y": 0.10, "w": 0.03, "h": 0.50, "angle": 10},
}
```

| 参数 | 含义 | 取值范围 |
|------|------|----------|
| x, y | ROI 左上角位置（画面比例） | 0.0 ~ 1.0 |
| w, h | ROI 宽高（画面比例） | 0.0 ~ 1.0 |
| angle | 顺时针旋转角度（度） | -45 ~ 45 |

> 💡 使用前端 DEBUG 模式可以看到 ROI 框位置，便于调参。

---

## 5. 启动服务

### 5.1 开发模式（两台终端）

**终端 1 — 启动后端：**
```powershell
cd C:\hik_control\backend
.venv\Scripts\python.exe app.py
```

**终端 2 — 启动前端：**
```powershell
cd C:\hik_control\frontend
npx ng serve --port 4200 --proxy-config proxy.conf.json --host 0.0.0.0
```

浏览器打开 `http://<服务器IP>:4200`

### 5.2 生产模式（仅后端 + 静态文件）

如需后端直接托管前端静态文件，在 `app.py` 中添加：

```python
from flask import send_from_directory

@app.route('/', defaults={'path': ''})
@app.route('/<path:path>')
def serve_frontend(path):
    if path and os.path.exists(f'../frontend/dist/{path}'):
        return send_from_directory('../frontend/dist', path)
    return send_from_directory('../frontend/dist', 'index.html')
```

然后只需启动后端：
```powershell
cd C:\hik_control\backend
.venv\Scripts\python.exe app.py
```

浏览器打开 `http://<服务器IP>:5000`

---

## 6. 开机自启动（Windows 服务）

### 方案一：NSSM（推荐，最简单）

**步骤 1 — 下载 NSSM**
```powershell
# 下载 nssm.exe (https://nssm.cc/download)
# 放到 C:\Windows\System32\ 或项目目录
```

**步骤 2 — 创建后端服务**
```powershell
# 以管理员身份运行 PowerShell
nssm install HikDoorBackend
```

在弹出的 GUI 中设置：
| 字段 | 值 |
|------|-----|
| Application Path | `C:\hik_control\backend\.venv\Scripts\python.exe` |
| Startup Directory | `C:\hik_control\backend` |
| Arguments | `app.py` |

**步骤 3 — 启动服务**
```powershell
nssm start HikDoorBackend
# 设为自动启动
nssm set HikDoorBackend Start SERVICE_AUTO_START
```

### 方案二：Windows 任务计划程序

**步骤 1 — 创建启动脚本 `C:\hik_control\start_backend.bat`：**
```batch
@echo off
cd /d C:\hik_control\backend
call .venv\Scripts\python.exe app.py
```

**步骤 2 — 创建计划任务**
```powershell
$Action = New-ScheduledTaskAction -Execute "C:\hik_control\start_backend.bat"
$Trigger = New-ScheduledTaskTrigger -AtStartup
$Principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount
Register-ScheduledTask -TaskName "HikDoorBackend" -Action $Action -Trigger $Trigger -Principal $Principal
```

### 方案三：Startup 文件夹（最简单但不推荐）

将 `start_backend.bat` 快捷方式放到：
```
C:\Users\<用户名>\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup\
```

> ⚠️ 此方式需要用户登录后才启动，服务器重启后需手动登录。

---

## 7. 防火墙与网络配置

### 7.1 开放端口

```powershell
# 以管理员身份运行 PowerShell

# 后端端口 5000
New-NetFirewallRule -DisplayName "HikDoor Backend 5000" -Direction Inbound -Protocol TCP -LocalPort 5000 -Action Allow

# 前端端口 4200（开发模式）
New-NetFirewallRule -DisplayName "HikDoor Frontend 4200" -Direction Inbound -Protocol TCP -LocalPort 4200 -Action Allow
```

### 7.2 确认设备连通性

```powershell
# 测试摄像头
Test-NetConnection -ComputerName 192.168.0.15 -Port 554

# 测试门禁设备
Test-NetConnection -ComputerName 192.168.1.110 -Port 80
```

或使用项目自带测试脚本：
```powershell
cd C:\hik_control\backend
.venv\Scripts\python.exe test_door.py
```

---

## 8. 验证部署

### 8.1 健康检查

```powershell
# PowerShell
Invoke-RestMethod -Uri http://localhost:5000/api/health | ConvertTo-Json
```

期望输出：
```json
{
  "status": "ok",
  "rtsp_connected": true,
  "door_device": {
    "connected": true,
    "model": "DS-K1T341M"
  }
}
```

### 8.2 测试开门

```powershell
Invoke-RestMethod -Uri http://localhost:5000/api/door/open -Method POST | ConvertTo-Json
```

期望输出 `"code": 0`。

### 8.3 测试关门

```powershell
Invoke-RestMethod -Uri http://localhost:5000/api/door/close -Method POST | ConvertTo-Json
```

期望输出 `"code": 0`。

### 8.4 浏览器验证

从局域网其他电脑访问 `http://<服务器IP>:5000`（或 4200 开发模式），确认：
- ✅ 监控画面正常显示
- ✅ 门禁状态正确
- ✅ 开门/关门按钮可用
- ✅ 视觉检测评分条有数据

---

## 9. 常见问题

### Q1: `python` 命令找不到

**原因**: Python 未安装或未添加到 PATH。

**解决**:
1. 重新安装 Python，勾选 "Add Python to PATH"
2. 或使用完整路径：`C:\Python313\python.exe` 代替 `python`

### Q2: `pip install` 报错 `error: Microsoft Visual C++ 14.0 is required`

**原因**: opencv-python 需要 C++ 编译工具。

**解决**:
```powershell
# 安装预编译版本（推荐）
pip install opencv-python --only-binary :all:
```

### Q3: RTSP 连接失败，显示 "RTSP 连接中..."

**原因**: 摄像头 IP/密码不对或网络不通。

**排查**:
```powershell
# 用 VLC 测试 RTSP 地址是否能播放
# 打开 VLC → 媒体 → 打开网络串流 → 输入 rtsp://admin:密码@IP:554/Streaming/Channels/102
```

### Q4: 门禁设备连接失败

**排查**:
```powershell
cd C:\hik_control\backend
.venv\Scripts\python.exe test_door.py
```

查看输出，确认：
- 设备 IP 是否正确
- 账号密码是否正确
- 设备 Web 管理页面是否能打开 `http://192.168.1.110`

### Q5: 端口 5000 被占用

**解决**:
```powershell
# 查看占用 5000 端口的进程
netstat -ano | findstr :5000

# 杀掉进程（替换 PID）
taskkill /PID <PID> /F

# 或者修改 app.py 中最后一行端口号
socketio.run(app, host="0.0.0.0", port=5001)  # 改为其他端口
```

> ⚠️ 改端口后需同步修改 `frontend/proxy.conf.json` 中的 target 端口。

### Q6: Angular 构建失败 `JavaScript heap out of memory`

**解决**:
```powershell
set NODE_OPTIONS=--max_old_space_size=4096
npx ng build --configuration production
```

### Q7: 前端请求后端 API 报 CORS 错误

**原因**: 跨域访问问题。

**解决**: 后端已配置 `CORS(app, resources={r"/*": {"origins": "*"}})`，确保不要删除此配置行。

### Q8: 如何远程查看日志

后端启动后所有日志输出到控制台。如需持久化日志：

```powershell
# 将输出重定向到文件
.venv\Scripts\python.exe app.py > C:\hik_control\logs\backend.log 2>&1
```

---

## 📞 快速参考卡片

```powershell
# ===== 首次部署 =====
cd C:\hik_control\backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

# ===== 启动服务 =====
cd C:\hik_control\backend
.venv\Scripts\python.exe app.py

# ===== 验证 =====
curl http://localhost:5000/api/health

# ===== 开机自启 (NSSM) =====
nssm install HikDoorBackend
# Application: C:\hik_control\backend\.venv\Scripts\python.exe
# Directory:   C:\hik_control\backend
# Arguments:   app.py
nssm start HikDoorBackend

# ===== 查看日志 =====
Get-Content C:\hik_control\logs\backend.log -Tail 50 -Wait
```

---

> 📝 **技术支持**: 如有问题请参考 `README.md` 中的架构说明和 API 文档。
