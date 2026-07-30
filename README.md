# 海康威视智能门禁控制系统 v4.4

**YOLO 人体 + InsightFace 人脸 + YOLO11 关节 — 三路并行识别 | GPU 加速 | RTX 4060 Ti**

基于 **Angular 17 + Python Flask + YOLOv8n + YOLO11n-pose + InsightFace**，集成 **玻璃门视觉检测、YOLO 人体追踪门线跨越（稳定侧状态机）、YOLO11 17关节人体骨骼姿态、InsightFace 人脸识别、DS-K1T341M 门禁取流与人员同步**。

> **v4.4 (2026-07-30):** [Bugfix+Feature] 跨越判定重写为**稳定侧状态机**——修复人经过 middle 迟滞带时 `prev_zone` 被覆盖导致跨越事件被吞的问题（zone 计数变但无事件）；支持同一轨迹反复跨越（进后再出正常记两条）；连续 2 帧确认 + 1s 冷却防抖。新增**今日人员统计卡**（`/api/personnel/daily-stats` + `personnel_update` WebSocket 即时刷新）。门线**上端缩短 40%**（起点 0.52w）且 `_point_zone` 增加 **x 范围检查**，线外区域返回 `off` 不参与判定——绘制与判定完全一致。middle 迟滞带 ±10% → **±5%**。
>
> v4.3: 修复跨越事件被 `visual_detected` 门状态拦截的问题，`_create_event` 不再检查门视觉状态。
>
> v4.2: GPU 加速全部模型（YOLO + 骨骼 + 人脸），主码流高分辨率推理，实时识别卡（人脸+姓名+姿态+进出推测），四画面可点击放大 Debug，门状态 1s 实时同步，注册下拉选人，候选人 4×4 网格，文字缩放 200%-400%。
>
> v4.1: 主码流，YOLO11n-pose 骨骼，四画面合一 Debug，实时识别卡，注册下拉选人，候选人 4×4。
>
> v4.0: YOLOv8n 替代 HOG，InsightFace 人脸识别，门禁取流自动抓拍，设备人员同步，人脸库管理。

---

## 🧬 多路识别架构

```
主码流 RTSP (Channel 101, 高分辨率)
        │
        ├──→ YOLOv8n (GPU: cuda) ──→ 人体包围框 + 质心追踪 → 稳定侧状态机 → 门线跨越 → 进出事件
        │
        ├──→ YOLO11n-pose (GPU: cuda) ──→ 17关键点骨骼 → 姿态描述(站立/行走/举手/蹲下)
        │
        └──→ InsightFace (GPU: CUDA) ──→ SCRFD人脸检测 → ArcFace 512维特征 → 余弦匹配
                                                                    │
                                                          ┌────────┴────────┐
                                                    匹配成功 (≥0.42)    匹配失败
                                                      已注册人员         陌生人
```

| 模型 | 任务 | 设备 | 尺寸 | 频率 | 显存 |
|------|------|------|------|------|------|
| YOLOv8n | 人体检测 | cuda:0 | 960×540 | **全帧率**（detect_interval=1） | ~278 MiB |
| YOLO11n-pose | 17关节骨骼 | cuda:0 | 960×540 | Debug/实时识别时 | 共享 |
| InsightFace SCRFD+ArcFace | 人脸检测+识别 | CUDAExecProvider | 320×320 | 跨越触发+实时识别 | ~550 MiB |
| GlassDoorDetector | 门视觉状态 | CPU (OpenCV) | 原图 | 每处理帧 | — |
| **合计** | | | | | **~824 MiB** |

三路并行融合 → 前端实时识别卡（人脸照片 + 姓名 + 姿态 + 进出推测）+ 四画面 Debug。

---

## 🏗️ 系统架构

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                    Angular 17 前端 (Flask 托管静态文件)                       │
│                                                                             │
│  ┌──────────────────┐  ┌──────────────────┐  ┌──────────────────────────┐  │
│  │ 监控面板 /        │  │ 门禁取流          │  │ 人脸管理 /faces          │  │
│  │ MJPEG + HUD×4.0  │  │ /door-stream     │  │ 人员卡片 + 上传/捕获     │  │
│  │ 门状态卡 + 识别卡 │  │ DS-K1T341M 实时流 │  │ 人脸注册 + 补提特征     │  │
│  │ 今日人员统计卡    │  │ 抓拍候选4×4网格   │  │ 设备同步 + 下拉选人     │  │
│  │ 四画面Debug(可点击)│  │ 注册下拉选人      │  │                          │  │
│  │ 开门按钮(内嵌状态卡)│  │                  │  │                          │  │
│  └────────┬─────────┘  └────────┬─────────┘  └────────────┬─────────────┘  │
│           │ HTTP + WebSocket     │ HTTP REST                │ HTTP REST      │
└───────────┼──────────────────────┼──────────────────────────┼───────────────┘
            ▼                      ▼                          ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                    Python Flask 后端 (:10110)                                │
│                                                                             │
│  RTSP 主循环 (主码流 Channels/101, 跳帧 1/2 → 12.5fps 处理):                │
│  ┌─ cap.read() 每帧解码 (H.264 主码流)                                     │
│  ├─ 每处理帧:                                                             │
│  │   ├─ GlassDoorDetector.detect() → 7项评分 + 门状态                      │
│  │   ├─ person_tracker.door_state 注入门状态                              │
│  │   ├─ PersonTracker (YOLOv8n GPU 960×540, 全帧率)                        │
│  │   │   ├─ YOLO 人体检测 (conf≥0.4)                                      │
│  │   │   ├─ 质心追踪 (dist<150px, timeout=2s)                              │
│  │   │   ├─ 稳定侧状态机跨越判定 (side/pending/cooldown)                   │
│  │   │   └─ 跨越触发 → InsightFace (GPU CUDA) → 身份确认 → DB + WS推送    │
│  │   ├─ 实时识别 (每15原始帧): 人脸+姿态+进出推测                          │
│  │   ├─ overlay_bodies() → 彩色人体框 + 渐隐轨迹                           │
│  │   ├─ overlay_hud() → 时间戳+HUD(×4.0)                                   │
│  │   └─ JPEG encode (q=70)                                                 │
│  ├─ 懒调试帧 (仅 debug_viewers>0): 四画面 2×2 可按需切换单面板             │
│  │   ├─ 左上: 门线着色 + ROI(门缝/门扇) + 轨迹 + 参数(×2.0文字)           │
│  │   ├─ 右上: InsightFace 人脸框 + 姓名 + 相似度(×2.0)                    │
│  │   ├─ 左下: 暗化画面 + YOLO框 + 彩色轨迹(×2.0)                          │
│  │   └─ 右下: YOLO11-pose 骨骼 + 门线内外计数 + 跨越事件(×2.0)            │
│  │                                                                          │
│  ├─ DoorCapture (DS-K1T341M RTSP 1280×720)                                 │
│  │   ├─ 每5s 自动人脸抓拍 (det_score≥0.45, 去重sim>0.55)                   │
│  │   └─ ISAPI 人员拉取 (分页10条/页)                                       │
│  │                                                                          │
│  ├─ FaceRecognizer (InsightFace buffalo_l, GPU CUDA)                        │
│  │   ├─ SCRFD 人脸检测 (320×320, thresh=0.3)                               │
│  │   ├─ ArcFace 特征提取 (512维)                                           │
│  │   └─ 余弦匹配 (threshold=0.42, 库30s刷新)                               │
│  │                                                                          │
│  ├─ MQTT 发布 (5s) → test.mosquitto.org                                    │
│  └─ SQLite (door_events.db + personnel.db)                                  │
└─────────────────────────────────────────────────────────────────────────────┘
              │                    │                    │
              ▼                    ▼                    ▼
┌──────────────────┐  ┌───────────────────┐  ┌──────────────────┐
│ 摄像头            │  │ 门禁 DS-K1T341M   │  │ MQTT Broker      │
│ DS-2CD1345V2     │  │ 192.168.1.110     │  │ test.mosquitto   │
│ 192.168.0.15     │  │ ISAPI Digest      │  │                  │
│ H.264 1440p      │  │ RTSP + 人员 + 控制 │  │ 状态 5s          │
└──────────────────┘  └───────────────────┘  └──────────────────┘
```

---

## 📂 项目结构

```
hik_control/
├── backend/
│   ├── app.py                 # Flask 主服务 (~1300行): RTSP主码流循环 + 46个API + 静态托管 + MQTT
│   ├── door_detector.py       # 玻璃门检测 (493行): 3旋转ROI, 7项评分, 白天/夜晚公式
│   ├── person_tracker.py      # YOLO追踪 (~900行): YOLOv8n人体 + 稳定侧状态机跨越 + YOLO11n-pose骨骼 + 质心追踪 + 彩色轨迹 + 四画面Debug + 实时识别
│   ├── face_recognizer.py     # InsightFace (180行): SCRFD检测 + ArcFace特征 + 余弦匹配
│   ├── door_capture.py        # 门禁取流 (325行): DS-K1T341M RTSP + 自动抓拍 + ISAPI人员拉取
│   ├── db.py                  # 门事件SQLite (235行): door_events + door_daily_stats
│   ├── person_db.py           # 人员SQLite (~430行): known_persons + access_records + daily_personnel + 人脸特征
│   └── requirements.txt
│
├── frontend/src/app/
│   ├── app.component.ts       # 导航: 监控面板 | 门禁取流 | 人脸管理
│   ├── app.module.ts          # 路由 (hash): / → /door-stream → /faces
│   ├── components/
│   │   ├── door-control/      # 视频+门控+实时识别卡+今日人员统计卡+四画面Debug
│   │   ├── door-stream/       # 门禁设备流+抓拍候选4×4网格+注册下拉选人+设备人员拉取同步
│   │   └── face-management/   # 人员卡片+上传/捕获人脸+补提特征+注册状态
│   └── services/
│       ├── door.service.ts    # 门禁REST + WebSocket + 实时识别API + 今日人员统计API
│       ├── door-stream.service.ts  # 门禁取流REST
│       └── face.service.ts    # 人脸管理REST
│
└── deploy/
    ├── deploy_ct202.py        # 一键部署到LXC容器202
    ├── sync_ct202.py          # 快速同步更新（后端py + 前端dist + 重启）
    ├── restart_ct202.py       # 重启服务并验证
    ├── check_dep.py           # 远程状态检查（health/CPU/GPU/人员统计/追踪/跨越）
    ├── setup_model.py         # InsightFace模型下载安装
    └── pve_cpu.py             # PVE VM CPU调整
```

---

## 🧠 视频处理流水线

```
RTSP H.264 主码流 (Channels/101, 2560×1440 25fps)
  │
  │  cap.read() ← 每帧解码
  │
  ├─ 帧 1: continue（跳帧 1/2，12.5fps 处理）
  │
  └─ 帧 2: 全量处理 ↓
       ├─ GlassDoorDetector.detect()
       │    3旋转ROI: center_gap(10°), left_door(31°), right_door(33°)
       │    7项: seam, panel, motion, diff, variance, edge, night
       │    白天: (1-seam)×.35 + panel×.25 + mot×.10 + diff×.10 + var×.05 + (1-edge)×.15
       │    夜晚: (1-seam)×.45 + (1-edge_n)×.40 + mot×.05 + diff×.05 + var×.05
       │    阈值: 0.45, 10帧平滑
       │
       ├─ PersonTracker.process_frame (960×540 高分辨率推理)
       │    YOLOv8n: classes=[0], conf≥0.4, 全帧率 (detect_interval=1)
       │    质心追踪: dist<150px, timeout=2s, path=60帧
       │    ┌──────────────── 稳定侧状态机跨越判定 ────────────────┐
       │    │ _point_zone: outside/inside/middle(±5%帧高)/off(线外)│
       │    │ middle/off: 不改变稳定侧，仅过渡                    │
       │    │ 首次到稳定侧: 记基线 side，不产生事件               │
       │    │ 同侧移动: 清除待确认状态                            │
       │    │ 到达对侧: 连续2帧确认 → 冷却1s检查 → 记跨越         │
       │    │ 方向: →inside=enter, →outside=exit                  │
       │    │ 同一轨迹可反复跨越（无锁存）                        │
       │    └─────────────────────────────────────────────────────┘
       │    跨越时: 人体框上部35% → InsightFace识别 → 身份确认
       │           → access_records + daily_personnel → WS推送
       │
       ├─ 实时识别 (每15原始帧, run_live_detection)
       │    InsightFace 人脸 → 姓名+相似度+人脸裁剪
       │    YOLO11n-pose → 17关键点 → 姿态描述(站立/行走/举手/蹲下)
       │    最活跃轨迹 → 进出推测(enter/exit/门外/门内/穿越中)
       │
       ├─ overlay_bodies() → 彩色人体框 + 渐隐轨迹 + 质心 + 方向箭头
       ├─ overlay_hud() → 时间戳 + AI状态 + 开门次数 + 在内人数
       ├─ JPEG encode (q=70) → rtsp_frame
       │
       └─ [if debug_viewers > 0]: 四画面合一 2×2 (generate_combined_debug_frame)
            ├─ 左上: 门线区域着色 + ROI旋转框 + 轨迹 + 参数面板
            ├─ 右上: InsightFace人脸框 + 身份标签 + 相似度 + 模型状态
            ├─ 左下: 暗化实际画面 + YOLO框 + 彩色渐隐轨迹 + 质心光环
            └─ 右下: YOLO11-pose 骨骼 + 门线内外计数 + 最近3条跨越事件
```

---

## 🔑 关键变量与配置

### app.py 全局配置

```python
CAMERA_CONFIG = {
    "ip": "192.168.0.15",          # 摄像头 IP
    "rtsp_main": "rtsp://...@192.168.0.15:554/Streaming/Channels/101",  # 主码流（高码率推理）
    "rtsp_sub": "rtsp://...@192.168.0.15:554/Streaming/Channels/102",   # 子码流（备用）
}

DOOR_DEVICE_CONFIG = {
    "ip": "192.168.1.110",         # 门禁设备 IP
    "username": "admin",
    "password": "asdASD321",
    "model": "DS-K1T341M",
}

MQTT_CONFIG = {
    "broker": "test.mosquitto.org",
    "publish_interval": 5,         # 秒
}
```

### 核心全局对象

| 对象 | 类型 | 说明 |
|------|------|------|
| `door_detector` | `GlassDoorDetector` | 玻璃门视觉检测器 |
| `person_tracker` | `PersonTracker` | YOLO人体追踪 + 稳定侧状态机跨越判定 |
| `face_recognizer` | `FaceRecognizer` | InsightFace 人脸识别（注入到 tracker） |
| `door_capture` | `DoorCapture` | 门禁设备取流 + 自动抓拍 |
| `door_state` | `dict` | 门状态 + 7项评分（同时注入 person_tracker.door_state） |
| `rtsp_frame` | `bytes` | 最新主帧 JPEG |
| `rtsp_debug_frame` | `bytes` | 四画面合一调试帧 |
| `debug_viewers` | `int` | 调试流活跃观众数（0时不生成调试帧） |

### PersonTracker 关键参数

| 参数 | 值 | 说明 |
|------|-----|------|
| YOLO model | `yolov8n.pt` | 6.2MB, GPU 推理 |
| YOLO conf | `0.4` | 检测置信度阈值 |
| YOLO classes | `[0]` | 仅检测 person |
| detect_interval | `1` | **全帧率检测**（GPU 负载有余量） |
| door_line_ratio | `0.234` | 门线Y位置（帧高度比例） |
| door_line_angle | `45°` | 门线旋转角度 |
| _line_start_x_ratio | `0.52` | 门线起点（**上端缩短40% Y跨度**：0.20w + 0.4×0.80w） |
| cross_zone_margin | `0.05` | middle 迟滞带半宽（帧高比例，±5%） |
| cross_confirm_frames | `2` | 跨越确认：新侧需连续出现的帧数 |
| cross_cooldown | `1.0s` | 同一轨迹两次跨越事件的最小间隔 |
| track_timeout | `2.0s` | 轨迹超时 |
| max_dist | `150px` | 质心匹配距离 |
| palette | 10色 | 橙/绿/蓝/黄/品红/青/浅橙/紫/薄荷/天蓝 |

### 门线几何与区域判定（_point_zone）

```
x < 0.52w ────────────→ off（线外区域，不参与跨越判定）
x ≥ 0.52w:
  cy < line_y - 5%h  ──→ outside（门外）
  |cy - line_y| ≤ 5%h ──→ middle（迟滞带，过渡区）
  cy > line_y + 5%h  ──→ inside（门内）
```

**绘制与判定完全一致**：黄线画到哪，跨越判定就管到哪。

### 跨越状态机（track 字段）

| 字段 | 说明 |
|------|------|
| `zone` | 当前帧区域：outside/inside/middle/off（每帧更新，供显示） |
| `side` | 稳定侧：仅 outside/inside，middle/off 不覆盖（跨越判定基准） |
| `pending_side` / `pending_count` | 待确认的新侧 + 已连续帧数（≥2 帧才确认） |
| `last_event_ts` | 上次跨越事件时间（1s 冷却防抖，冷却中也更新 side 防卡死） |
| `direction` | 最近跨越方向：enter/exit |
| `path` | 质心轨迹（deque, maxlen=60） |

> v4.4 起废弃 `crossed` 一次性锁存与 `prev_zone` 直接跳变判定（人经过 middle 带时 prev_zone 被覆盖导致事件被吞）。

### YOLO11n-pose 骨骼参数

| 参数 | 值 | 说明 |
|------|-----|------|
| model | `yolo11n-pose.pt` | ~6MB, 17个COCO关键点 |
| pose conf | `0.4` | 检测置信度阈值 |
| 关键点阈值 | `0.3` | 单个关键点可见判定 |
| 骨骼分组 | 头/臂/躯干/腿 | 橙/绿/蓝/品红 四色连线 |
| 姿态描述 | 站立/行走/举手/蹲下/部分可见 | 基于关键点几何推断 |
| 触发时机 | Debug面板 + 实时识别 | run_live_detection 每15原始帧 |

### 实时识别 (_live_detection) 字段

| 字段 | 说明 |
|------|------|
| face_jpeg / face_bbox | 人脸裁剪图 + 位置 |
| name / person_id / similarity | 识别身份 + 相似度 |
| pose_kp_count / pose_desc | 关键点数 + 姿态描述 |
| direction / zone / track_id | 进出方向 + 区域 + 轨迹ID |

### FaceRecognizer 关键参数

| 参数 | 值 | 说明 |
|------|-----|------|
| model | `buffalo_l` | SCRFD + ArcFace |
| det_size | `320×320` | 检测输入尺寸 |
| det_thresh | `0.3` | 检测置信度阈值 |
| MATCH_THRESHOLD | `0.42` | 余弦相似度匹配阈值 |
| gallery_ttl | `30s` | 人脸库刷新间隔 |
| embedding | `512维 float32` | ArcFace 特征向量 |

### DoorCapture 关键参数

| 参数 | 值 | 说明 |
|------|-----|------|
| capture_interval | `5s` | 自动抓拍间隔 |
| det_score 阈值 | `0.45` | 抓拍最低置信度 |
| 去重阈值 | `0.55` | 余弦相似度去重 |
| ISAPI page_size | `10` | 人员拉取分页大小 |
| candidates 上限 | `100` | 候选人列表上限 |

---

## 📡 API 端点

### 门禁控制
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/door/status` | 门状态 + 7项评分 |
| POST | `/api/door/open` | ISAPI 开门 |
| POST | `/api/door/close` | ISAPI 关门 |
| POST | `/api/door/toggle` | 切换门状态 |
| GET | `/api/door/stats` | 统计 (今日/周/累计) |
| GET | `/api/door/recent-opens` | 最近开门+截图 |
| POST | `/api/door/detector/reset` | 重置视觉检测校准 |

### 摄像头
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/camera/live` | 单帧 JPEG |
| GET | `/api/camera/stream` | MJPEG 主流（主码流） |
| GET | `/api/camera/debug/stream` | 四画面合一调试流（门线\|人脸\|人体\|骨骼） |
| GET | `/api/camera/status` | RTSP 状态 |

### 实时识别
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/detection/live` | 实时识别数据（人脸+姓名+姿态+进出推测+门状态） |
| GET | `/api/detection/face.jpg` | 最新检测到的人脸裁剪图 |

### 人员追踪 (视觉)
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/personnel/stats` | 今日进出统计（daily_personnel + 实时inside） |
| GET | `/api/personnel/daily-stats` | **今日人员统计卡**（total_enter/total_exit/current_inside/peak_inside） |
| GET | `/api/personnel/tracked` | 实时追踪列表 |
| GET | `/api/personnel/events` | 跨越事件 |
| GET | `/api/personnel/inside` | 当前在内人员 |
| GET | `/api/personnel/records` | 进出记录 |

### 人脸管理
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/faces` | 人员列表 (含人脸/特征状态) |
| POST | `/api/faces/register` | 上传照片注册人脸 |
| POST | `/api/faces/capture/<id>` | 从摄像头捕获注册 |
| DELETE | `/api/faces/<id>` | 删除人脸特征 |
| GET | `/api/faces/photo/<id>` | 获取人脸照片 |
| POST | `/api/faces/re-extract` | 为有照片无特征的人员补提人脸特征 |

### 门禁取流 (DS-K1T341M)
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/door-capture/stream` | 门禁设备 MJPEG 流 |
| GET | `/api/door-capture/status` | 连接状态 |
| GET | `/api/door-capture/candidates` | 抓拍候选人 |
| POST | `/api/door-capture/enroll` | 注册候选人 |
| DELETE | `/api/door-capture/candidates/<id>` | 删除候选人 |
| POST | `/api/door-capture/pull-persons` | ISAPI 拉取设备人员 |
| POST | `/api/door-capture/sync-to-facedb` | 同步到人脸库 |

### 人员管理 (CRUD)
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/personnel/known` | 已知人员列表 |
| POST | `/api/personnel/known` | 添加人员 |
| PUT | `/api/personnel/known/<id>` | 更新姓名 |
| DELETE | `/api/personnel/known/<id>` | 删除人员 |

### 其他
| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/health` | 健康检查 |
| GET | `/api/logs` | 操作日志 |
| GET | `/api/door/snapshot/<id>` | 开门截图 |

### WebSocket 事件
| 事件 | 方向 | 说明 |
|------|------|------|
| `door_state_changed` | 推送 | 门状态变化 |
| `door_stats_changed` | 推送 | 开门统计变化 |
| `person_events` | 推送 | 跨越事件（含人脸/姓名/方向） |
| `personnel_update` | 推送 | 在内人数变化 → 前端统计卡即时刷新 |

---

## 🗄️ 数据库

### door_events.db

| 表 | 字段 | 说明 |
|----|------|------|
| `door_events` | id, event_type, timestamp, confidence, snapshot_path | 开关门事件 + 截图 |
| `door_daily_stats` | date(PK), open_count, close_count | 每日统计 |

### personnel.db

| 表 | 字段 | 说明 |
|----|------|------|
| `known_persons` | id, name, department, phone, **face_embedding**(BLOB 512×f32), face_photo_path, is_active | 已知人员 + 人脸特征 |
| `access_records` | id, person_id(FK), person_name, direction, confidence, face_photo_path, is_stranger | 进出记录（跨越事件写入） |
| `stranger_records` | id, face_embedding, face_photo_path, first_seen, last_seen, seen_count | 陌生人记录 |
| `daily_personnel` | date(UNIQUE), total_enter, total_exit, peak_inside, current_inside | 每日人员统计（跨越时 upsert） |

---

## 🖥️ 前端页面

### 第一页：监控面板 (`/`)
- **左**：MJPEG 实时流（主码流，HUD 叠加 ×4.0）/ 快照切换 / **DEBUG 四画面**（门线|人脸|人体|骨骼可点击放大单面板）
- **右上**：门禁状态卡 + **开门按钮内嵌**（门扇动画/文字/最近操作/开门按钮构成一个完整卡片）
- **门状态同步**：每秒轮询 GlassDoorDetector 视觉检测 → 门状态卡实时同步
- **实时识别卡**：人脸照片 + 姓名（已注册绿/陌生橙）+ 相似度 + 姿态 + 进出推测 + 紧凑评分条（2秒轮询，无人脸时保留上一个识别到的人）
- **今日人员统计卡**：累计进入/离开/当前在内/峰值（3s 轮询 `/api/personnel/daily-stats` + `personnel_update` WebSocket 即时刷新）
- **右下**：开门统计折线图 + 最近开门记录 + 截图弹窗

### 第二页：门禁取流 (`/door-stream`)
- **左**：DS-K1T341M 实时 MJPEG 流（1280×720）+ 自动抓拍状态
- **右上**：设备人员拉取（ISAPI）+ **同步到人脸库**按钮
- **右下**：抓拍候选人 **4×4 网格**（一屏16人，固定4列，照片+时间+分数）→ 注册/删除
- **注册弹窗**：姓名栏**下拉选择未注册人脸的人员**（自动带出部门），也可手动输入

### 第三页：人脸管理 (`/faces`)
- 人员卡片网格：照片 + 姓名 + 部门 + 注册状态徽章
- 操作：上传 / 摄像头捕获 / 删除人脸 / 删除人员
- **补提特征**按钮（为有照片无特征者重新提取）
- 状态徽章：**已注册**（有特征）/ **待特征**（有照片无特征）/ **无人脸**

---

## 📊 前端主要状态变量 (door-control.component.ts)

| 变量 | 类型 | 来源 | 刷新频率 | 用途 |
|------|------|------|---------|------|
| `visualDetected` | `boolean` | GlassDoorDetector → `/api/door/status` | **1s** | 门状态卡动画+文字 |
| `visualConfidence` | `number` | GlassDoorDetector | 1s | 置信度评分条 |
| `scores[7]` | `dict` | 7项子评分 (seam/motion/diff等) | 1s | 紧凑评分横条 |
| `liveDetection` | `LiveDetection` | 实时识别 `/api/detection/live` | **2s** | 识别卡：人脸+姓名+姿态+进出 |
| `liveFaceUrl` | `string` | `/api/detection/face.jpg?t=` | 识别到新人时 | 人脸照片（不变不刷新） |
| `dailyPeopleStats` | `DailyPeopleStats` | `/api/personnel/daily-stats` | **3s + WS** | 今日人员统计卡 |
| `showDebug` | `boolean` | 用户点击 DEBUG 按钮 | 手动 | 是否显示调试画面 |
| `debugView` | `string` | 用户点击象限或返回按钮 | 手动 | combined/door/face/body/pose |
| `doorStatus` | `DoorStatus` | ISAPI + WebSocket | WS推送 | 门设备信息+最近操作 |
| `doorStats / todayOpens` | `obj / number` | `/api/door/stats` + WebSocket | WS推送 | 开门统计图表 |
| `streamMode` | `string` | 用户切换 | 手动 | mjpeg/snapshot |
| `loading` | `boolean` | 开门请求中 | — | 按钮禁用态 |

> 关键：`visualDetected` 每秒更新一次（`pollScores()` 挂 1s 定时器），确保门状态卡与 GlassDoorDetector 实时同步。`dailyPeopleStats` 除 3s 轮询外还监听 `personnel_update` WebSocket 实现跨越即时刷新。

---

## 🔧 主函数一览

### app.py — 后端入口

| 函数 | 职责 |
|------|------|
| `rtsp_capture_loop()` | 后台线程：RTSP 主码流解码 → 门检测 → 追踪+跨越 → 实时识别 → 编码 → 调试帧（主循环） |
| `overlay_hud(frame)` | 主画面 HUD 叠加（时间戳/门状态/统计/×4.0 文字/右对齐防溢出） |
| `hik_door_control(cmd)` | ISAPI PUT 远程开门/关门（DS-K1T341M） |
| `start_rtsp_capture()` / `start_mqtt()` | 启动后台线程 |
| `daily_people_stats()` | 今日人员统计 API（daily_personnel 表读取） |
| `door_capture_stream()` 等 46 个 | Flask REST API + WebSocket |

### person_tracker.py — 人体追踪 + 跨越状态机 + 骨骼 + 实时识别

| 方法 | 职责 |
|------|------|
| `process_frame(frame, original)` | YOLO 检测 → 质心追踪 → 跨越判定 → 人脸识别（主入口） |
| `_point_zone(cx, cy, w, h)` | 区域判定：outside/inside/middle/**off**（x<0.52w 线外） |
| `_check_crossings(h, w, original)` | **稳定侧状态机**：side 翻转 + 2帧确认 + 1s冷却 → 跨越事件 |
| `_create_event(tid, track, direction, frame)` | 跨越事件：人脸识别 → access_records + daily_personnel 写库 |
| `_update_tracks(detections)` | 质心最近邻匹配（dist<150px），初始化 track 状态机字段 |
| `_cleanup_tracks()` | 清理超时轨迹（timeout=2s） |
| `run_live_detection(frame)` | 实时人脸+姿态+进出推测，存储到 `_live_detection` |
| `generate_combined_debug_frame(frame, door_detector)` | 四画面合成（门 ROI 画在门面板内） |
| `generate_debug_panel(frame, panel, door_detector)` | 单面板生成（door/face/body/pose） |
| `generate_pose_debug_frame(frame)` | 骨骼面板 + 门线内外计数 + 最近3条跨越事件 |
| `overlay_bodies(frame)` | 主帧人体框+彩色渐隐轨迹+方向箭头 |
| `get_live_detection()` | 返回实时识别数据（含 `face_live`/`face_last_seen`） |
| `get_tracked_persons()` / `get_recent_events()` | 追踪列表 / 跨越事件 API 数据源 |
| `_pick_device()` | GPU(cuda)→CPU 自动回退 |

### face_recognizer.py — 人脸识别

| 方法 | 职责 |
|------|------|
| `detect_and_embed(frame)` | SCRFD 检测 + ArcFace 512 维特征提取 |
| `match(embedding)` | 余弦相似度匹配（阈值 0.42，库 30s 刷新） |
| `recognize(frame)` | detect→embed→match 完整流程 |
| `register_face(person_id, frame)` | 检测人脸→存特征→存照片 |
| `_pick_providers()` | CUDAExecutionProvider→CPU 自动回退 |

### person_db.py — 人员数据库

| 函数 | 职责 |
|------|------|
| `insert_access_record(...)` | 跨越事件写入（enter/exit + 人脸 + 置信度） |
| `upsert_daily_personnel()` / `upsert_daily_personnel_exit()` | 每日人员统计累加（enter/exit 分别调用） |
| `get_daily_stats_for_frontend()` | 今日统计卡数据（total_enter/total_exit/current_inside/peak_inside） |
| `get_currently_inside()` / `get_inside_count()` | 当前在内人员（最新记录为 enter 且无后续 exit） |

### door_capture.py — 门禁取流

| 方法 | 职责 |
|------|------|
| `_capture_loop()` | DS-K1T341M RTSP 取流，每 5s 自动人脸抓拍 |
| `pull_device_persons()` | ISAPI 人员拉取（分页 10 条/页） |

### door_detector.py — 门视觉检测

| 方法 | 职责 |
|------|------|
| `detect(frame)` | 3 旋转 ROI → 7 项评分 → 白天/夜晚双公式 → 门开/关判定 |
| `draw_rois(frame)` | 绘制门缝(center_gap)和门扇(left/right_door) ROI 框 |

---

## 📊 数据流

```
                          ┌─────────────────────────────────────────┐
                          │           DS-K1T341M 门禁设备            │
                          │  192.168.1.110                          │
                          │  ┌─────────┐  ┌──────────────────────┐ │
                          │  │ RTSP摄像头│  │ ISAPI 人员库 (32人)  │ │
                          │  │ 1280×720 │  │ UserInfo/Search      │ │
                          │  └────┬─────┘  └──────────┬───────────┘ │
                          └───────┼───────────────────┼─────────────┘
                                  │                   │
                    ┌─────────────▼──────┐  ┌────────▼────────────┐
                    │ DoorCapture 取流    │  │ pull_device_persons │
                    │ 每5s自动抓拍人脸    │  │ 拉取姓名+工号       │
                    │ det_score≥0.45     │  │ 分页10条/页         │
                    │ 去重sim>0.55       │  └────────┬────────────┘
                    └────────┬───────────┘           │
                             │                       │ sync-to-facedb
                    ┌────────▼───────────┐  ┌────────▼────────────┐
                    │ 候选人列表          │  │ known_persons 表    │
                    │ data/captures/     │  │ (姓名+工号入库)     │
                    │ 用户确认→注册       │  └────────┬────────────┘
                    └────────┬───────────┘           │
                             │ enroll                │ 上传照片
                    ┌────────▼───────────────────────▼────────────┐
                    │           FaceRecognizer                     │
                    │  InsightFace buffalo_l (GPU CUDA)            │
                    │  SCRFD检测 → ArcFace特征(512维) → 余弦匹配   │
                    │  threshold=0.42, 库30s刷新                   │
                    └────────┬────────────────────────────────────┘
                             │
              ┌──────────────▼──────────────────┐
              │     PersonTracker (YOLOv8n)      │
              │  人体检测 → 质心追踪             │
              │  稳定侧状态机: side翻转+2帧确认   │
              │  +1s冷却 → 跨越事件              │
              │  跨越时: 人体框上部35% → 人脸识别 │
              │  → access_records + daily_personnel│
              │  → WS推送 personnel_update        │
              └──────────────┬──────────────────┘
                             │
              ┌──────────────▼──────────────────┐
              │     GlassDoorDetector            │
              │  3旋转ROI → 7项评分 → 门状态     │
              │  开门事件 → door_events + 截图    │
              └─────────────────────────────────┘
```

---

## ⚡ GPU / CPU 配置

**GPU**: NVIDIA GeForce RTX 4060 Ti 8GB (LXC 容器 202 直通)

| 参数 | 值 | 说明 |
|------|-----|------|
| 编码 | H.264 主码流 1440p | ISAPI 设 H.264 后需重启摄像头 |
| YOLOv8n | **GPU (cuda:0)** | 全帧率检测（`detect_interval=1`），~278 MiB |
| YOLO11n-pose | **GPU (cuda:0)** | 骨骼检测，与 YOLO 共享显存 |
| InsightFace | **GPU (CUDAExecProvider)** | 人脸检测+识别，~550 MiB |
| 跳帧 | 1/2 | 12.5fps 处理，解码每帧运行 |
| JPEG quality | 70/65 | 主帧/调试帧（1440p q=85 时编码占 ~50% CPU） |
| 门检测 | 每处理帧 | 12.5fps |

**实测稳态**: GPU ~1043 MiB (12%)，CPU 主线程 ~33%（核心处理）+ 解码线程低负载。

> ⚠️ 部署必须用 `start.sh` 启动（设 `LD_LIBRARY_PATH` 指向 cu12 库），直接 `python app.py` 会导致 InsightFace 静默回退 CPU。

---

## 🌋 遇到的坑（Pitfalls）

| 问题 | 现象 | 根因 | 解决 |
|------|------|------|------|
| **跨越事件被 middle 带吞掉** | zone 计数变化但无跨越事件（v4.4 修复） | 旧逻辑要求 outside→inside 一帧直接跳变，人经过 middle 迟滞带时 `prev_zone` 被覆盖，到对侧后不匹配任何条件 | 重写为稳定侧状态机：side 只记 outside/inside，middle/off 不覆盖，翻转+2帧确认+1s冷却 |
| **远端跑旧代码** | 前端统计卡不更新，debug 内存计数正常 | 本地改动未提交未部署，远端没有 `/api/personnel/daily-stats` 接口 | sync_ct202.py 同步 + 重启；部署后验证接口存在 |
| **CUDA 版本错配** | InsightFace 静默回退 CPU，GPU 利用率 0% | torch=cu13 (`.so.13`)，onnxruntime-gpu 需要 cu12 (`.so.12`)，加载失败无声降级 | 装 `nvidia-*-cu12` 并存（不同 soname），`start.sh` 设 `LD_LIBRARY_PATH` |
| **ISAPI 响应截断** | 拉取设备人员返回 0 人 | DS-K1T341M 的 `maxResults=50` 时 JSON 被截断 | 改为 `maxResults=10` 分页 |
| **门 ROI 错位** | 门扇/门缝框出现在右上画面 | `draw_rois` 画在合图全尺寸坐标上，落到右上格 | 移到门面板单帧内绘制 |
| **InsightFace 模型下载超时** | 280MB 模型 GitHub 30KB/s | GFW 限速 | ghfast.top 镜像 + Python zipfile 解压（容器无 unzip） |
| **门状态卡滞后 30s** | 卡片与视觉检测不同步 | `pollScores()` 定义了但从未挂定时器 | 加 `setInterval(pollScores, 1000)` |
| **pip 缓存占满磁盘** | 磁盘 94%，无法安装新包 | 7.1G 缓存未清理 | `rm -rf /root/.cache/pip` |
| **onnxruntime 无 print 缓冲** | 模型加载成功但不显示日志 | Python print 写文件缓冲 | 改用 `nvidia-smi` 查 GPU 显存确认加载 |
| **HEVC→H.264 节省 66% CPU** | H.264 1440p 全帧率 CPU 99.9%→HEVC 软解比 H.264 贵 2-4× | 摄像头主码流默认 HEVC，ISAPI 改 H.264 后需 **重启摄像头** 才生效（`PUT /ISAPI/System/reboot`） |
| **JPEG 编码吃满 CPU** | 1440p q=85 时编码占 ~50% CPU | q=70 肉眼几乎无差，CPU 降 60 个百分点 |

---

## 🚀 部署

### 本地开发

```bash
# 后端
cd backend
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt
python app.py                    # :10110

# 前端
cd frontend
npm install
npx ng serve                     # :4200 (代理到 :5000)
```

### LXC 容器 202 部署

```bash
# 前端改动后先构建
cd frontend && npx ng build && cd ..

# 一键部署（从 Windows）
python deploy/deploy_ct202.py

# 快速同步更新（后端py + 前端dist + 重启 + 健康检查）
python deploy/sync_ct202.py

# 重启服务
python deploy/restart_ct202.py

# 远程状态检查（health/CPU/GPU/人员统计/追踪/跨越）
python deploy/check_dep.py
```

**远程**: PVE 192.168.1.3 → LXC 202 → 192.168.0.77
**路径**: `/opt/hik_control/`
**启动**: `bash /opt/hik_control/start.sh`（设 LD_LIBRARY_PATH，GPU 模式）
**端口**: 10110

> ⚠️ 前端源码改动后必须先 `npx ng build` 再 sync，否则上传的是旧 dist。

### InsightFace 模型安装

```bash
# 容器内下载（使用 ghfast.top 镜像加速）
mkdir -p /root/.insightface/models
curl -L -o /tmp/buffalo_l.zip \
  'https://ghfast.top/https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip'
python3 -c "import zipfile; zipfile.ZipFile('/tmp/buffalo_l.zip').extractall('/root/.insightface/models/buffalo_l')"
rm /tmp/buffalo_l.zip
```

模型文件 (~340MB):
- `det_10g.onnx` (17MB) — SCRFD 人脸检测
- `w600k_r50.onnx` (174MB) — ArcFace 人脸识别
- `genderage.onnx` (1.3MB)
- `2d106det.onnx` (5MB)
- `1k3d68.onnx` (144MB)

### YOLO 模型

首次运行自动下载，GFW 环境可能较慢，可手动下载放到 `backend/` 目录：
- `yolov8n.pt` (6.2MB) — 人体检测（主循环，全帧率）
- `yolo11n-pose.pt` (~6MB) — 人体骨骼姿态（Debug 四画面 + 实时识别卡）

---

## 🔧 使用说明

### 人脸库建设流程

```
方式一：设备同步 + 抓拍注册（推荐）
  1. 门禁取流页 → [拉取人员] → 显示设备32人
  2. [→ 同步到人脸库] → 姓名+工号批量入库
  3. 人站在门禁设备前 → 5s后自动抓拍 → 候选人出现（4×4网格）
  4. 候选人 → [注册] → 下拉选择未注册人员姓名 → 人脸特征入库

方式二：手动上传
  1. 人脸管理页 → [添加人员] → 输入姓名
  2. 人员卡片 → [📷 上传] → 选择人脸照片
  3. 照片保存 → InsightFace提取特征 → 徽章变"已注册"

方式三：摄像头捕获
  1. 人脸管理页 → 人员卡片 → [🎯 捕获]
  2. 从当前监控画面检测人脸 → 自动注册
```

### Debug 四画面（可点击放大）

监控面板右下角 DEBUG 按钮开关。四画面 2×2，**每个象限可点击放大为全屏单面板**（`/api/camera/debug/panel/<name>`），左上角"← 返回四画面"还原。单面板模式下后端只生成对应的一路，不浪费 CPU。

| 位置 | 内容 | 点击面板 |
|------|------|---------|
| 左上 | 门线区域着色 + ROI框(门缝/门扇) + 轨迹 + 参数面板 | door |
| 右上 | InsightFace 人脸框 + 姓名标签 + 相似度 + 检测分 | face |
| 左下 | 暗化画面 + YOLO框 + 彩色渐隐轨迹 + 质心光环 | body |
| 右下 | YOLO11-pose 骨骼 + **门线内外计数** + **最近3条跨越事件** | pose |

四画面文字 ×2.0（`DEBUG_FONT_SCALE`），主画面 HUD 文字 ×4.0（`HUD_FONT_SCALE`，右对齐防溢出）。

关闭 DEBUG 时显示正常画面（人体框 + 彩色轨迹 + HUD×4.0）。

### 门禁设备注意

- DS-K1T341M **不支持** ISAPI 下载人脸图片（返回 notSupport）
- 人员拉取使用 `maxResults=10` 分页（设备响应大小有限，maxResults=50 会截断）
- 人脸图片通过门禁取流摄像头抓拍获取
- 注册弹窗姓名栏可下拉选择"未注册人脸的人员"（来自设备同步），避免手动输错
