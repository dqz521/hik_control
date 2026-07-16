# 海康威视门禁控制系统 / HIKVISION Access Control System

基于 **Angular + Python Flask + OpenCV** 的智能门禁监控与控制系统，支持海康威视摄像头 RTSP 视频流实时分析及门禁设备 ISAPI 远程控制。

---

## 📂 项目结构

```
hik_control/
├── backend/                              # Python 后端
│   ├── app.py                            # Flask 主服务（API + RTSP流 + HUD）
│   ├── door_detector.py                  # 玻璃门视觉检测器（CV）
│   ├── requirements.txt                  # Python 依赖
│   ├── test_door.py ~ test_door4.py      # 门禁设备调试脚本
│   └── __pycache__/
│
├── frontend/                             # Angular 前端
│   ├── package.json                      # 前端依赖
│   ├── angular.json                      # Angular 构建配置
│   ├── tsconfig.json                     # TypeScript 配置
│   ├── proxy.conf.json                   # 开发代理（API→后端）
│   └── src/
│       ├── index.html                    # 入口 HTML
│       ├── main.ts                       # Angular 启动入口
│       ├── styles.css                    # 蓝色科技风全局样式
│       └── app/
│           ├── app.module.ts             # Angular 根模块
│           ├── app.component.ts          # 根组件（顶栏/底栏/时钟）
│           ├── services/
│           │   └── door.service.ts       # 门禁 API + WebSocket 服务
│           └── components/
│               └── door-control/
│                   ├── door-control.component.ts    # 门禁控制逻辑
│                   ├── door-control.component.html  # 控制面板 UI
│                   └── door-control.component.css   # 科技风格样式
│
└── README.md                             # 本文件
```

---

## 🏗️ 系统架构

```
┌──────────────────────────────────────────────────────────────────┐
│                        Angular 前端 (:4200)                       │
│  ┌─────────────┐  ┌──────────────────┐  ┌─────────────────────┐ │
│  │ MJPEG 视频流 │  │ 门禁控制面板      │  │ 视觉检测评分面板     │ │
│  │ <img> 标签   │  │ 开门按钮（脉冲触发）│  │ 6项子评分实时条      │ │
│  │             │  │ → DS-K1T341M ISAPI│  │                     │ │
│  └──────┬──────┘  └────────┬─────────┘  └──────────┬──────────┘ │
│         │                  │                        │            │
│         │    HTTP REST     │       WebSocket        │ 1秒轮询    │
└─────────┼──────────────────┼────────────────────────┼────────────┘
          │                  │                        │
          ▼                  ▼                        ▼
┌──────────────────────────────────────────────────────────────────┐
│                     Python Flask 后端 (:5000)                     │
│                                                                    │
│  ┌─────────────────┐  ┌──────────────────┐  ┌─────────────────┐  │
│  │ RTSP 捕获线程    │  │ REST API 层      │  │ WebSocket 推送   │  │
│  │ cv2.VideoCapture │  │ /api/door/*      │  │ SocketIO         │  │
│  │ → MJPEG 编码     │  │ /api/camera/*    │  │ 门状态变化通知    │  │
│  └────────┬────────┘  └────────┬─────────┘  └────────┬────────┘  │
│           │                    │                      │           │
│           ▼                    │                      │           │
│  ┌─────────────────┐          │                      │           │
│  │ GlassDoorDetector│←────────┘                      │           │
│  │ 门状态视觉检测    │                                 │           │
│  │ 5项算法加权评分   │                                 │           │
│  └─────────────────┘                                 │           │
│                                                                    │
│  ┌──────────────────────────────────────────────────────────────┐ │
│  │ ISAPI 门禁控制层 (hik_door_control)                            │ │
│  │ HTTP Digest Auth → PUT /ISAPI/AccessControl/RemoteControl/door/1│ │
│  │ <RemoteControlDoor><cmd>open|close</cmd></RemoteControlDoor>  │ │
│  └──────────────────────────────────────────────────────────────┘ │
│                                                                    │
│  ┌──────────────────────────────────────────────────────────────┐ │
│  │ MQTT 客户端 (mqtt_thread_loop)                                │ │
│  │ 每5秒发布 hikvision/door/status | 响应 hikvision/door/query   │ │
│  │ → test.mosquitto.org:1883                                    │ │
│  └──────────────────────────────────────────────────────────────┘ │
│                                                                    │
│  ┌──────────────────────────────────────────────────────────────┐ │
│  │ HUD 叠加层 (overlay_hud)                                      │ │
│  │ 时间戳 | CAM-01 | DOOR状态 | AI:OPEN/CLOSE | TODAY:N opens    │ │
│  └──────────────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────────────┘
          │                           │              │
          │ RTSP (子码流)              │ ISAPI        │ MQTT
          ▼                           ▼              ▼
┌──────────────────────────┐  ┌──────────────────┐  ┌─────────────┐
│ 摄像头 DS-2CD1345V2-LA   │  │ 门禁 DS-K1T341M  │  │ MQTT Broker │
│ 192.168.0.15             │  │ 192.168.1.110    │  │ test.mosquitto│
│ rtsp://.../Channels/102  │  │ admin/asdASD321  │  │ .org:1883    │
└──────────────────────────┘  └──────────────────┘  └─────────────┘
```

---

## 🚀 快速启动

### 1. 安装依赖

```bash
# Python 后端
cd backend
pip install flask flask-cors flask-socketio eventlet opencv-python requests paho-mqtt

# Angular 前端
cd frontend
npm install --force
```

### 2. 配置

编辑 `backend/app.py` 中的摄像头配置：

```python
CAMERA_CONFIG = {
    "ip": "192.168.0.15",
    "port": 554,
    "username": "admin",
    "password": "your_password",
    "rtsp_sub": "rtsp://admin:password@192.168.0.15:554/Streaming/Channels/102",
}
```

编辑 `backend/app.py` 中的门禁设备配置：

```python
DOOR_DEVICE_CONFIG = {
    "ip": "192.168.1.110",
    "username": "admin",
    "password": "asdASD321",
    "model": "DS-K1T341M",
    "brand": "Hikvision",
    "timeout": 8,
}
```

编辑 `backend/door_detector.py` 中的 ROI 区域配置：

```python
self.roi_config = {
    "center_gap": {"x": 0.73, "y": 0.10, "w": 0.03, "h": 0.50, "angle": 10},
    "left_door":  {"x": 0.66, "y": 0.19, "w": 0.08, "h": 0.05, "angle": 31},
    "right_door": {"x": 0.76, "y": 0.35, "w": 0.13, "h": 0.05, "angle": 33},
}
```

### 3. 启动

```bash
# 终端1：启动后端
cd backend && python app.py

# 终端2：启动前端
cd frontend && npx ng serve --port 4200 --proxy-config proxy.conf.json
```

浏览器打开 `http://localhost:4200`

---

## 📡 REST API 文档

### 门禁控制

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/api/door/status` | 获取门禁状态（含视觉检测结果+6项子评分） |
| `POST` | `/api/door/open` | 远程开门（脉冲触发，允许重复发送） |
| `POST` | `/api/door/close` | 远程关门（保留接口，前端未展示） |
| `POST` | `/api/door/toggle` | 切换门状态 |
| `GET` | `/api/door/stats` | 📊 获取开关门统计（今日+近7天） |

### 摄像头

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/api/camera/live` | 单帧 JPEG 快照（200ms 轮询用） |
| `GET` | `/api/camera/stream` | **MJPEG 实时视频流**（浏览器原生 `<img>` 播放） |
| `GET` | `/api/camera/debug/stream` | 调试视频流（含 ROI 框+评分条） |
| `GET` | `/api/camera/status` | 摄像头和视觉检测状态 |

### 系统

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/api/health` | 健康检查（含门禁设备和摄像头连接状态） |
| `POST` | `/api/door/detector/reset` | 重置视觉检测器（重新校准参考帧） |
| `GET` | `/api/logs` | 操作日志 |

### MQTT 协议

| 主题 | 方向 | 说明 |
|------|------|------|
| `hikvision/door/status` | 发布 | 每5秒发布门状态+今日开门次数+评分 |
| `hikvision/door/query` | 订阅 | 接收查询请求（任意 JSON） |
| `hikvision/door/response` | 发布 | 响应查询：门状态+今日开门次数 |

**MQTT Broker**: `test.mosquitto.org:1883`（可在 `app.py` 的 `MQTT_CONFIG` 中修改）

---

## 🧠 视觉门状态检测算法

### 核心类：`GlassDoorDetector` (`door_detector.py`)

#### 主函数：`detect(frame)` → `(is_open, confidence, debug_frame, scores)`

```mermaid
flowchart TD
    A[RTSP 帧输入] --> B[提取3个旋转ROI区域]
    B --> C[方法1: 边缘密度检测]
    B --> D[方法2: 像素方差检测]
    B --> E[方法3: 参考帧差异检测]
    B --> F[方法4: 门缝黑线检测]
    B --> G[方法5: 运动检测]
    B --> G2[方法6: 门扇白色块消失检测]
    C --> H[6项加权综合评分]
    D --> H
    E --> H
    F --> H
    G --> H
    G2 --> H
    H --> I[10帧历史平滑]
    I --> J{raw_score > 0.45?}
    J -->|是| K[判定: 门已开]
    J -->|否| L[判定: 门已关]
    K --> M[输出 is_open + confidence + debug_frame + scores]
    L --> M
```

### 六项检测方法详解

| # | 方法 | 函数 | 权重 | 原理 | 关门时 | 开门时 |
|---|------|------|------|------|--------|--------|
| 1 | **边缘密度** | `_edge_density_score()` | 15% | Canny边缘 → 门缝处垂直边缘密度 | 高（边缘密集） | 低（边缘分散） |
| 2 | **像素方差** | `_variance_score()` | 5% | 灰度标准差 → 玻璃面均匀 vs 背景复杂 | 低（均匀玻璃） | 高（背景杂乱） |
| 3 | **参考帧差异** | `_diff_score()` | 10% | 与关门基准帧 MSE 对比 | 低（与基准一致） | 高（与基准不同） |
| 4 | **门缝黑线** ⭐ | `_dark_seam_score()` | **35%** | 双开门中间竖暗线对比度 | **70+分** | **8分** |
| 5 | **运动检测** | `_motion_score()` | 10% | 连续帧差 → 有人通过 | 0（无运动） | 高（有人通过） |
| 6 | **门扇白块** ⭐🆕 | `_door_panel_disappear_score()` | **25%** | 左/右门扇 ROI 白色像素直接检测 → 白色块多=关门 | **低（白块多）** | **高（白块消失）** |

> ⭐ 方法4（门缝黑线）和 方法6（门扇白块检测）是最可靠的两项指标，合计占权重 60%。  
> 🆕 方法6 直接检测左/右门扇 ROI 中亮度>160 的白色像素比例：白色块占比高=门扇在位=关门，白色块消失=门扇移开=开门。**不依赖参考帧**，实时生效。

### 分支函数

| 函数 | 功能 |
|------|------|
| `_get_rois(w, h)` | 根据画面尺寸将比例坐标转为像素坐标（支持旋转角度） |
| `_extract_rotated_roi(frame, cx, cy, rw, rh, angle)` | 从画面中提取旋转后的 ROI 子图 |
| `_collect_reference(full_frame)` | 启动时采集30帧关门参考画面 |
| `reset_calibration()` | 重置参考帧和运动检测历史 |

---

## 🎨 前端界面

### 组件树

```
AppComponent（根组件）
├── 顶部栏（Logo + 标题 + 系统状态 + 时钟）
├── DoorControlComponent（核心控制面板）
│   ├── 左侧：实时监控画面
│   │   ├── MJPEG 视频流
│   │   ├── DEBUG 模式切换（ROI 标注+评分可视化）
│   │   └── 流模式切换（MJPEG / 快照轮询）
│   └── 右侧：控制面板
│       ├── 门禁状态卡片（门动画 + 开关状态）
│       ├── 视觉检测面板
│       │   ├── 检测结果（开门/关门 + 置信度）
│       │   ├── 6项子评分条（黑线/门扇/运动/差异/方差/边缘）
│       │   └── 重置校准按钮
│       ├── 开门按钮（脉冲触发，支持连续点击）
│       ├── 📊 开门统计面板
│       │   ├── 今日开门次数
│       │   └── 近7天折线图 (Chart.js)
│       └── 操作日志
└── 底部状态栏（版权 + 网络状态）
```

### 数据流

```
后端 RTSP 帧 → detect() → scores → door_state
                                    ↓
                    WebSocket 推送 ──→ 前端实时更新
                    1秒 HTTP 轮询 ──→ 前端评分条刷新
```

---

## 🔧 DS-K1T341M 门禁设备 API

### 设备信息

| 项目 | 值 |
|------|-----|
| 品牌 | 海康威视 (Hikvision) |
| 型号 | DS-K1T341M |
| 固件 | V2.2.5 build 200615 |
| IP | 192.168.1.110 |
| 认证 | HTTP Digest (admin / asdASD321) |
| 序列号 | E64031191 |

### ISAPI 远程开门/关门

```http
PUT http://192.168.1.110/ISAPI/AccessControl/RemoteControl/door/1
Authorization: Digest (admin / asdASD321)
Content-Type: application/xml

<?xml version="1.0" encoding="UTF-8"?>
<RemoteControlDoor>
    <cmd>open</cmd>
</RemoteControlDoor>
```

### 命令说明

| cmd | 说明 | 测试结果 |
|-----|------|----------|
| `open` | 开门 | ✅ HTTP 200 OK |
| `close` | 关门 | ✅ HTTP 200 OK |
| `alwaysOpen` | 常开 | 待测试 |
| `alwaysClose` | 常关 | 待测试 |

### 后端实现

`app.py` 中的 `hik_door_control(cmd)` 函数封装了 ISAPI 调用：

```python
def hik_door_control(cmd):
    """通过 ISAPI 协议控制海康门禁设备"""
    auth = HTTPDigestAuth(DOOR_DEVICE_CONFIG['username'], DOOR_DEVICE_CONFIG['password'])
    xml_body = f'<RemoteControlDoor><cmd>{cmd}</cmd></RemoteControlDoor>'
    r = requests.put(
        f"http://{DOOR_DEVICE_CONFIG['ip']}/ISAPI/AccessControl/RemoteControl/door/1",
        data=xml_body, auth=auth, timeout=8,
        headers={"Content-Type": "application/xml"}
    )
    return r.status_code == 200
```

### 端到端测试流程

```
前端开门按钮 → POST /api/door/open → hik_door_control("open")
                                      → PUT /ISAPI/AccessControl/RemoteControl/door/1
                                      → DS-K1T341M 设备执行开门
                                      → HTTP 200 OK
                                      → 更新 door_state
                                      → WebSocket 推送 → 前端状态刷新
```

---

## 🖥️ 视频流 HUD 叠加

视频流左上角实时叠加以下信息：

| 位置 | 内容 | 示例 |
|------|------|------|
| 左下角 | 今日开门次数 | `TODAY: 15 opens` |
| 右下角 | AI视觉判定（大字） | `AI: OPEN` / `AI: CLOSED` |
| 右下角 | 置信度 | `conf: 85%` |

## 📊 开关门次数统计

### 统计逻辑

- 基于**视觉检测**状态变化：`closed → open` 跳变计为 1 次开门
- 按天聚合、按小时细分
- 通过 WebSocket 实时推送到前端

### 前端展示

- **今日开门次数**：大字显示
- **近 7 天折线图**：Chart.js 渲染，自动更新

### API

```http
GET /api/door/stats
```

响应：
```json
{
  "today_total": 15,
  "today": 15,
  "hourly_today": {"09": 3, "10": 5, "11": 7},
  "week": {
    "2026-07-10": 8, "2026-07-11": 12, "2026-07-12": 5,
    "2026-07-13": 18, "2026-07-14": 22, "2026-07-15": 10, "2026-07-16": 15
  }
}
```

---

## 📊 评分可靠性分析

### 实测数据

| 状态 | seam（黑线） | panel（门扇） | motion（运动） | diff（差异） | var（方差） | edge（边缘） | 综合判定 |
|------|:-----------:|:------------:|:-------------:|:-----------:|:----------:|:-----------:|:--------:|
| **关门** | 70+ | 低（白块存在） | 0 | ~0 | ~38 | ~100 | CLOSED ✅ |
| **开门** | 8 | 高（白块消失） | 变化中 | 升高 | 升高 | 下降 | OPEN ✅ |

### 可靠性评估

**当前可靠性：★★★★★（极高）**

1. **黑线检测（seam）**：开门 8 分 vs 关门 70+ 分，区分度 ~9 倍，权重 35%
2. **门扇白块（panel）** 🆕：关门时白色反光块多(~0.06)，开门后白块消失(~0.80)，差值 0.74，不依赖参考帧，权重 25%
3. **10帧平滑**：防止单帧误判

### 进一步提升分数的方法

| 方法 | 预期提升 | 实现难度 |
|------|:------:|:------:|
| **扩大门缝 ROI 高度** | +5~10分 | ⭐ 低 — 修改 `roi_config` 中 `h` 值 |
| **降低运动检测阈值** | +灵敏度 | ⭐ 低 — 修改 `_motion_score` 中阈值30→20 |
| **增加左/右门 ROI 分析** | +辅助验证 | ⭐⭐ 中 — 左右门各自检测黑线 |
| **门把手消失检测** | +10分 | ⭐⭐ 中 — 开门后门把手移到框外 |
| **光照自适应** | +稳定性 | ⭐⭐⭐ 高 — 根据环境光动态调整阈值 |
| **深度学习目标检测** | +20分+ | ⭐⭐⭐⭐ 高 — YOLO检测"门开/关/人" |
| **双摄交叉验证** | +可靠性 | ⭐⭐⭐⭐⭐ 很高 — 需第二路摄像头 |

**最快速提升方案**：将门缝 ROI 宽度 `w` 从 `0.03` 缩小到 `0.02`，让检测更聚焦在真正的黑线上，减少邻域干扰。
