# 海康威视智能门禁控制系统 v3.1

基于 **Angular + Python Flask + OpenCV HOG**，集成 **玻璃门视觉检测、人体追踪门线跨越、DS-K1T341M 门禁事件读取**。

> v3.1: CPU 优化（H.264+跳帧+懒调试帧+HOG高阈值），4vCPU 稳态 25% 负载，门线上端缩短。

---

## 🏗️ 系统架构

```
┌─────────────────────────────────────────────────────────────────────────┐
│                      Angular 前端 (Flask 托管静态文件)                    │
│  ┌──────────────────────────────┐  ┌──────────────────────────────────┐ │
│  │ 监控面板 /                    │  │ 门禁识别管理 /personnel            │ │
│  │ MJPEG视频 + HUD + 人体框     │  │ 3标签页: 通行记录|注册人员|陌生人  │ │
│  │ 门禁状态 + 评分卡片(并排)     │  │ 数据源: DS-K1T341M ISAPI 轮询     │ │
│  │ 开门统计 + 门禁通行日志       │  │                                   │ │
│  └──────────┬───────────────────┘  └────────────────┬─────────────────┘ │
│             │ HTTP REST + WebSocket                   │ HTTP REST        │
└─────────────┼─────────────────────────────────────────┼─────────────────┘
              ▼                                         ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                    Python Flask 后端 (:10110)                            │
│                                                                          │
│  RTSP 循环 (跳帧 1/3):                                                   │
│  ┌─ cap.read() 每帧解码 (H.264 软解 ~1核)                                │
│  ├─ 每3帧处理:                                                           │
│  │   ├─ GlassDoorDetector.detect() → 7项评分 + 门状态                   │
│  │   ├─ PersonTracker (HOG 480×270, 每10帧检测)                          │
│  │   │   └─ 旋转门线跨越 (45°, ratio=0.234, 上端缩短20%)                 │
│  │   ├─ overlay_bodies() → 人体框 + 方向箭头                            │
│  │   ├─ overlay_hud() → 时间戳 + 状态                                   │
│  │   └─ JPEG encode (quality=75)                                         │
│  ├─ 懒调试帧 (仅 debug_viewers>0):                                       │
│  │   └─ generate_debug_frame() + draw_rois() → JPEG(quality=50)          │
│  │                                                                       │
│  ├─ HikEventReader (30s轮询) → ISAPI AcsEvent + UserInfo                │
│  ├─ MQTT 发布 (5s) → test.mosquitto.org                                  │
│  └─ SQLite (door_events.db + personnel.db)                               │
└─────────────────────────────────────────────────────────────────────────┘
              │                    │                    │
              ▼                    ▼                    ▼
┌──────────────────┐  ┌───────────────────┐  ┌──────────────────┐
│ 摄像头            │  │ 门禁 DS-K1T341M   │  │ MQTT Broker      │
│ DS-2CD1345V2     │  │ 192.168.1.110     │  │ test.mosquitto   │
│ 192.168.0.15     │  │ ISAPI Digest      │  │                  │
│ H.264 640×360    │  │ 事件+人员+陌生人   │  │ 状态 5s          │
└──────────────────┘  └───────────────────┘  └──────────────────┘
```

---

## 📂 项目结构

```
hik_control/
├── backend/
│   ├── app.py                 # Flask 主服务 (RTSP循环+API+静态托管+MQTT)
│   ├── db.py                  # 门事件 SQLite
│   ├── person_db.py           # 人员/进出记录 SQLite
│   ├── door_detector.py       # 玻璃门检测 (3旋转ROI, 7项评分, 白天/夜晚公式)
│   ├── person_tracker.py      # HOG追踪 + 旋转门线跨越 + 调试帧生成
│   ├── hik_event_reader.py    # DS-K1T341M ISAPI 事件轮询 (30s)
│   ├── probe_acs_event.py     # ISAPI 端点探测工具
│   └── requirements.txt
│
├── frontend/src/app/
│   ├── app.component.ts       # 导航: 监控面板 | 门禁识别管理
│   ├── components/
│   │   ├── door-control/      # 视频+门控+评分卡片+统计+通行日志
│   │   └── personnel/         # 通行记录|注册人员|陌生人 (设备数据)
│   └── services/
│       ├── door.service.ts    # 门禁REST + WebSocket
│       └── person.service.ts  # 设备事件REST + 统计REST
│
└── deploy/
    ├── deploy_e2e_test.py     # 一键部署+API测试+CPU监控
    └── pve_cpu.py             # PVE VM CPU 调整
```

---

## 🧠 视频处理流水线（跳帧 1/3）

```
RTSP H.264 子码流 640×360 25fps
  │
  │  cap.read() ← 每帧解码（不可跳过，CPU底线 ~1核）
  │
  ├─ 帧 1,2: continue（跳过处理，复用上次JPEG）
  │
  └─ 帧 3: 全量处理 ↓
       ├─ GlassDoorDetector.detect()
       │    3旋转ROI: center_gap(10°), left_door(31°), right_door(33°)
       │    7项: seam, panel, motion, diff, variance, edge, night
       │    白天: (1-seam)×.35 + panel×.25 + mot×.10 + diff×.10 + var×.05 + (1-edge)×.15
       │    夜晚: (1-seam)×.45 + (1-edge_n)×.40 + mot×.05 + diff×.05 + var×.05
       │
       ├─ PersonTracker (480×270)
       │    HOG: winStride=8, hitThreshold=1.5, minSize=40×80
       │    背景减除: area>4000, minSize=40×80
       │    质心追踪: dist<150px, timeout=2s
       │    门线: 45°顺时针, ratio=0.234, 上端从20%开始
       │    跨越: outside→inside=enter, inside→outside=exit
       │
       ├─ overlay_bodies() → 主帧叠加
       ├─ overlay_hud() → 主帧叠加
       ├─ JPEG encode (q=75) → rtsp_frame
       │
       └─ [if debug_viewers > 0]:
            generate_debug_frame() → 区域着色+门线+轨迹+参数
            draw_rois() → 3个ROI旋转框
            JPEG encode (q=50) → rtsp_debug_frame
```

---

## 📡 API 端点

### 门禁控制
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/door/status` | 门状态 + 7项评分 |
| POST | `/api/door/open` | ISAPI 开门 |
| POST | `/api/door/close` | ISAPI 关门 |
| GET | `/api/door/stats` | 统计 (今日/周/累计) |
| GET | `/api/door/recent-opens` | 最近开门+截图 |

### 摄像头
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/camera/live` | 单帧 JPEG |
| GET | `/api/camera/stream` | MJPEG 主流 |
| GET | `/api/camera/debug/stream` | MJPEG 调试流 (懒加载) |
| GET | `/api/camera/status` | RTSP 状态 |

### 设备事件 (DS-K1T341M)
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/device/events?limit=&category=` | 事件列表 |
| GET | `/api/device/persons` | 注册人员 |
| GET | `/api/device/strangers` | 陌生人事件 |
| POST | `/api/device/refresh` | 刷新人员 |

### 人员统计 (视觉追踪)
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/personnel/stats` | 今日进出 |
| GET | `/api/personnel/tracked` | 实时追踪 |
| GET | `/api/personnel/events` | 跨越事件 |

---

## 🖥️ 前端页面

### 第一页：监控面板 (`/`)
- **左**：MJPEG 实时流 / 快照切换 / DEBUG 调试流按钮
- **右上**：门禁状态 + 评分卡片（并排 flex 布局，4×2 数字网格）
- **右中**：开门按钮
- **右下**：开门统计折线图 + 最近开门记录 + 门禁通行日志（设备事件）

### 第二页：门禁识别管理 (`/personnel`)
- 统计栏：注册人数 / 今日进入 / 今日离开 / 陌生人 / 时间
- 标签页：通行记录（设备事件表）| 已注册人员（卡片）| 陌生人（表）
- 刷新按钮：手动同步设备人员列表
- 数据源：全部来自 DS-K1T341M ISAPI，10s 自动刷新

---

## ⚡ CPU 优化配置

| 参数 | 值 | 说明 |
|------|-----|------|
| 编码 | H.264 | ISAPI PUT 修改，解码比 H.265 快 2-3× |
| 跳帧 | 1/3 | 每3帧处理1帧，其余 continue |
| 调试帧 | 懒加载 | debug_viewers=0 时不生成 |
| HOG hitThreshold | 1.5 | 减少误检 |
| HOG winStride | 8 | 降低扫描密度 |
| HOG minSize | 40×80 | 过滤小目标 |
| BG area | 4000 | 过滤小运动 |
| JPEG quality | 75/50 | 主帧/调试帧 |
| VM vCPU | 4 | 2核×2插槽 |

**稳态**：~100% CPU = 1核/4核 = **25%**，3核余量防白屏。

---

## 🚀 部署

```bash
# 一键部署+测试
python deploy/deploy_e2e_test.py

# PVE CPU 调整
python deploy/pve_cpu.py

# 本地开发
cd backend && python app.py          # :10110
cd frontend && npx ng serve          # :4200
```

**远程**: PVE 192.168.1.3 → VM 102 → 192.168.0.179
**路径**: `/home/binye/hik_control/`
**启动**: `setsid .venv/bin/python3 app.py > logs/backend.log 2>&1 &`
