# 海康威视智能门禁控制系统 (hik_control)

## 1. 项目概览

`hik_control` 是面向单入口门禁的视觉识别与门禁控制系统。系统用摄像头主码流做玻璃门状态检测、人体追踪、门线跨越判定、人脸/ReID 识别，同时轮询海康 DS-K1T341M 门禁设备的验证事件，把**门禁身份**与**视觉跨越轨迹**关联绑定，实现自举式身份标注。

- **后端**：Python / Flask / Flask-SocketIO / OpenCV / SQLite，端口 **10110**
- **前端**：Angular 17 / TypeScript / RxJS / socket.io-client，Hash 路由
- **人体检测**：YOLOv8n（仅 person 类）
- **姿态检测**：YOLO11n-pose（COCO 17 关键点）
- **人脸识别**：InsightFace `buffalo_l`（SCRFD + ArcFace，512 维特征）
- **行人 ReID**：FastReID SBS R50-IBN ONNX（2048 维特征, Market1501 mAP 89.3）
- **步态识别**：SkeletonGait GREW 权重（待集成）
- **设备**：摄像头 DS-2CD1345V2（RTSP）、门禁 DS-K1T341M（RTSP + ISAPI）、NVR DS-7908N-R4（192.168.0.29）
- **数据库**：`backend/data/door_events.db`、`backend/data/personnel.db`
- **GPU**：NVIDIA RTX 4060 Ti 8GB

> 安全提示：设备 IP/账号/密码目前硬编码在 `backend/app.py` 的配置字典中，生产部署前应改为环境变量。

---

## 2. 系统架构

```text
摄像头 DS-2CD1345V2 (RTSP 主码流)
        │
        ▼
app.py / rtsp_capture_loop()          ← 主视频循环线程
  ├─ GlassDoorDetector.detect()        门状态 3 ROI + 七项评分
  ├─ PersonTracker.process_frame()     YOLO 检测→质心追踪→门线状态机→跨越事件
  ├─ PersonTracker.collect_reid_samples()  逐帧采集 OSNet 外观特征
  ├─ correlator.collect_reid_samples() + tick()  推进验证会话
  ├─ person_tracker.run_live_detection()     实时人脸+姿态（每15帧一次）
  └─ 编码主帧 / Debug 帧（懒加载）→ MJPEG + Socket.IO 推送

门禁 DS-K1T341M
  ├─ DoorCapture          RTSP 取流 + 5s 自动抓拍 + 正脸/ReID 自动反哺 + ISAPI 人员拉取
  └─ DoorEventPoller      每 2s 轮询 AcsEvent (curl 子进程)
        └─ VerificationCorrelator (v4.5 降级)
             ├─ 验证事件仅记录（考勤日志）
             └─ 即时触发门禁机正脸采样入库（不再做 20s 窗口绑定）

Angular 前端（Flask 托管 dist/browser）
  /             DoorControlComponent   监控面板
  /door-stream  DoorStreamComponent    门禁取流与抓拍注册
  /faces        FaceManagementComponent 人员与人脸管理
  /logs         LogViewerComponent     后端日志
```

### 2.1 启动流程（`app.py` `__main__`）

```text
db.init_db() → person_db.init_person_db() → hik_check_connection()
→ start_rtsp_capture()          主摄像头线程
→ door_capture.start()          门禁取流线程
→ door_event_poller.start()     验证轮询线程 (回调 correlator.on_verification)
→ start_mqtt()                  MQTT 状态发布线程
→ socketio.run(app, 0.0.0.0:10110)
```

### 2.2 全局单例与依赖注入（`app.py` 模块级）

```python
door_detector   = GlassDoorDetector()
person_tracker  = PersonTracker()
face_recognizer = FaceRecognizer()
reid_recognizer = ReIDRecognizer()
person_tracker.face_recognizer = face_recognizer   # 注入
person_tracker.reid_recognizer = reid_recognizer   # 注入
door_capture    = DoorCapture(DOOR_DEVICE_CONFIG, face_recognizer)
door_event_poller = DoorEventPoller(DOOR_DEVICE_CONFIG)
correlator      = VerificationCorrelator(person_tracker,
                    door_capture=door_capture, reid_recognizer=reid_recognizer)
```

---

## 版本记录

| 版本 | 日期 | 关键变更 |
|---|---|---|
| v4.15 | 07-31 | ReID 采样翻倍(10→30帧)、出门阈值降低(0.65→0.55)、reid_crops 保留1000张 |
| v4.14 | 07-31 | 门禁抓拍关联已知人员、开门截图用原始帧(无HUD)、ReID下拉暗色主题 |
| v4.13 | 07-31 | Pose 识别禁用(权重归零)、防污染护栏完善 |
| v4.12 | 07-31 | ReID 关联页、YOLO 自动人体裁剪、开门截图管线 |
| v4.11 | 07-31 | FastReID SBS R50-IBN ONNX 替换 OSNet x0.5 (mAP 79.8→89.3) |
| v4.10 | 07-31 | 手动 ReID 上传、reid_recognizer 多模型架构(.pth/.onnx) |
| v4.9 | 07-31 | 自举防污染：无主脸拦截所有 auto_cross 样本 |

## 微调数据集采集

```text
D3 通道 (NVR 192.168.0.29:301) RTSP 实时流
  ↓ cron 定时: 工作日 08:30-09:00 / 17:25-17:35
  ↓ YOLO 人体检测 + InsightFace 人脸自动标注
finetune_data/
  ├── train/person_XX/    自动标注人体框
  ├── faces/person_XX/    自动标注人脸
  ├── manual_body/        背面人体框(需人工分类)
  └── manual_face/        未识别人脸(需人工分类)
```

---

## 3. 后端关键变量

### 3.1 `app.py` 配置与全局状态

| 变量 | 类型 | 说明 |
|---|---|---|
| `CAMERA_CONFIG` | dict | 摄像头 IP/账号/主/子码流 RTSP URL |
| `DOOR_DEVICE_CONFIG` | dict | DS-K1T341M IP/账号/超时 |
| `MQTT_CONFIG` | dict | Broker `test.mosquitto.org:1883`，5s 发布周期 |
| `door_state` | dict | 门状态总线：`is_open`、`visual_detected`、`visual_confidence`、`scores{seam,motion,diff,variance,edge,panel,night}`；被注入 `person_tracker.door_state` |
| `door_stats` | dict | 内存开关门统计（daily/hourly_today/today_total），DB 失败时回退用 |
| `rtsp_frame` / `rtsp_debug_frame` | bytes | 最新主画面/Debug 画面 JPEG（`rtsp_frame_lock` 保护） |
| `rtsp_connected` | bool | 摄像头 RTSP 连接状态 |
| `debug_viewers` / `debug_mode` | int / str | Debug 流观看计数；模式 `combined/door/face/body/pose`，**viewers>0 才生成 Debug 帧** |
| `person_events` | list | 最近跨越事件缓存，上限 50 条（`person_events_lock`） |
| `access_log` | list | 操作日志，上限 50 条 |
| `last_visual_state` | bool | 上一帧视觉门状态，`record_door_event()` 检测关→开跳变 |
| `hik_device_connected` | bool | 门禁 ISAPI 连通状态 |

### 3.2 `PersonTracker` 关键参数与轨迹字段

| 参数 | 值 | 说明 |
|---|---:|---|
| `door_line_ratio` | 0.234 | 门线中心高度（帧高比例） |
| `door_line_angle` | 45° | 门线旋转角 |
| `_line_start_x_ratio` | 0.52 | 门线起点（上端缩短 40%，绘制=判定区域） |
| `cross_zone_margin` | 0.05 | middle 迟滞带半宽（帧高比例） |
| `cross_confirm_frames` | 2 | 对侧连续确认帧数 |
| `cross_cooldown` | 1.0s | 同轨迹事件冷却 |
| `track_timeout` | 2.0s | 轨迹超时清理 |
| `_max_dist` | 150px | 质心最近邻匹配最大距离 |
| `detect_interval` | 1 | 全帧率检测 |
| `face_sample_interval` | 5 帧 | 轨迹期人脸采样周期 |
| `face_sample_max` | 5 | 单轨迹人脸投票候选数 |
| `harvest_threshold` | 0.55 | 高分自举阈值（高于 match 0.42） |
| `reid_id_threshold` | 0.65 | ReID 身份判定阈值（高于 reid match 0.55） |
| `pose_sample_interval/max` | 10 帧 / 5 | Pose 签名采集周期与轨迹缓存数 |
| `pose_id_threshold` | 0.90 | Pose 身份判定阈值（弱特征用高阈值） |
| `fusion_w_enter` | face 0.28 / reid 0.14 / pose 0.03 | 入门融合权重 |
| `fusion_w_exit` | face 0.12 / reid 0.25 / pose 0.08 | 出门融合权重（ReID/Pose 上调） |

每条 `tracks[tid]` 轨迹字段：`centroid`、`bbox`、`conf`、`last_seen/first_seen`、`path`(deque 60 点)、`color`、`zone`(outside/inside/middle)、`side`(稳定侧，不含 middle)、`pending_side`、`pending_count`、`last_event_ts`、`direction`(enter/exit)、`name`、`person_id`、`reid_samples`(≤80)、`face_samples`(≤5，投票候选)、`pose_samples`(≤5，骨骼签名)、`identity_source`、`identity_score`、`fusion`。

> 跨越判定 = 稳定侧翻转 + 连续 2 帧确认 + 1s 冷却；middle 带只更新显示、不改稳定侧。

### 3.3 `PersonTracker._live_detection`（前端识别卡数据源）

`face_jpeg`、`face_bbox`、`name`、`person_id`、`similarity`、`det_score`、`face_last_seen`、`face_live`、`pose_kp_count`、`pose_desc`、`direction`、`zone`、`track_id`、`timestamp`。

### 3.4 识别器与关联器阈值

| 模块 | 变量 | 值 |
|---|---|---|
| `FaceRecognizer` | `MATCH_THRESHOLD` | 0.42（余弦相似度） |
| | det_size / det_thresh | 320×320 / 0.3 |
| | `_gallery_ttl` | 30s（图库缓存） |
| `ReIDRecognizer` | `MATCH_THRESHOLD` | 0.55 |
| | 输入尺寸 | 256×128 |
| `DoorCapture` | `_capture_interval` | 5s 自动抓拍 |
| | 抓拍 det 阈值 / 去重阈值 / 反哺阈值 | 0.45 / 0.55 / 0.55 |
| `DoorEventPoller` | 轮询周期 | 2s（`major=5, minor=75/38`，仅记录+即时采样） |
| `person_db.store_sample_dedup` | `SAMPLE_DEDUP_SIM` | 0.65（样本去重） |
| | 自动来源配额 | face ≤10 / reid ≤20 每人 |
| 融合分数 | 权重 | `door×0.55 + face×0.30 + reid×0.15`（绑定停用后 door 恒为 0） |

---

## 4. 前端关键变量

### 4.1 `DoorControlComponent`（监控面板）

| 变量 | 类型 | 说明 |
|---|---|---|
| `doorStatus` | `DoorStatus` | 门状态（含 scores 七项评分） |
| `visualDetected` / `visualConfidence` | bool / number | 视觉门状态与置信度 |
| `scores` / `scoreKeys` / `scoreLabels` | object | 七项评分及中文标签（黑线/门扇/运动/差异/方差/边缘/夜间） |
| `streamMode` | `'mjpeg'\|'snapshot'` | 主画面模式；snapshot 模式 200ms 轮询 |
| `showDebug` / `debugView` | bool / string | Debug 开关；`combined/door/face/body/pose` |
| `liveDetection` | `LiveDetection` | 实时识别卡（name/person_id/similarity/pose/direction/zone） |
| `liveFaceUrl` / `lastFaceSeen` | string | 人脸裁剪图 URL；`face_last_seen` 变化才刷新图 |
| `recentRecognitions` | array | 最近 3 条识别记录（含 fusion 分数） |
| `dailyPeopleStats` | `DailyPeopleStats` | `{total_enter, total_exit, current_inside, peak_inside}` |
| `doorStats` / `todayOpens` / `totalOpens` | - | 开关门统计 + 周折线图（Chart.js） |
| `recentOpens` / `selectedSnapshot` | - | 最近开门记录与截图弹窗 |

轮询节奏：门状态 1s、实时识别 2s、识别记录 2.5s、人员统计 3s、摄像头状态 30s；Socket.IO 监听 `door_state_changed` / `door_stats_changed` / `personnel_update`。

### 4.2 `DoorStreamComponent`（门禁取流页）

`streamUrl`、`candidates`（抓拍候选人）、`devicePersons`（设备拉取人员，`employee_no`）、`enrollTarget/enrollName/enrollDept/enrollNameSelect`（注册弹窗）、`unregisteredPersons`。

### 4.3 `FaceManagementComponent`（人脸管理页）

人员列表 `FacePerson{id, name, department, phone, has_face, has_embedding, ...}`；操作均按 `p.id`（即 person_id）：注册 `registerFace(p.id, file)`、摄像头捕获 `captureFace(p.id)`、删除特征 `deleteFace(p.id)`、删人 `deletePerson(p.id)`。

### 4.4 Service 层

| Service | 关键方法 |
|---|---|
| `DoorService` | `getDoorStatus/openDoor/closeDoor/getDoorStats/getLiveDetection/getDailyPeopleStats/connectSocket`；Socket 连接 `io('')` 同源 |
| `DoorStreamService` | `getCandidates/enroll(candidateId,name,dept)/pullPersons/syncToFacedb(persons)` |
| `FaceService` | `getPersons/addPerson/registerFace/captureFace/deleteFace/reExtract` |

---

## 5. person_id 处理流程（核心）

**`person_id` = `known_persons.id`（SQLite AUTOINCREMENT 主键）**，是全系统唯一的人员身份标识。陌生人事件 `person_id = NULL`。

### 5.1 person_id 的产生（三个入口）

```text
① 人脸管理页手工添加
   FaceService.addPerson() → POST /api/personnel/known
   → person_db.add_known_person() → 返回新 person_id

② 门禁抓拍候选人注册
   DoorCapture 自动抓拍 → candidates[]
   → POST /api/door-capture/enroll
   → enroll_candidate() → add_known_person() + update_face_embedding()

③ 设备人员同步
   POST /api/door-capture/pull-persons  (ISAPI UserInfo/Search 分页)
   → POST /api/door-capture/sync-to-facedb（按姓名去重）
   → add_known_person(name, department=employee_no)
   ⚠ 设备工号 employee_no 存在 known_persons.department 字段！
```

### 5.2 person_id 的识别绑定

**跨越事件：轨迹级多帧人脸投票（v4.5 起，替代单帧赌博）**

```text
轨迹存活期间：每 5 个处理帧对人体框上部 35% 跑一次 detect_and_embed
→ track["face_samples"] 缓存 det_score 最高的 5 个 embedding

_check_crossings() 稳定侧翻转确认 → _create_event()
   ├─ 候选 = 轨迹缓存样本 + 跨越瞬间补采 1 次
   ├─ 逐个 match()（图库 = known_persons.face_embedding ∪ face_samples('face')）
   ├─ best-of-N 投票：票数优先，平票比最高相似度
   │    ├─ 有票 → person_id = 胜者; is_stranger=0; identity_source="face"
   │    └─ 无票 ↓
   ├─ ReID 身份投票（v4.6 兜底，出门背对/低头场景）
   │    轨迹 reid_samples 逐个 match()，sim ≥ 0.65 计票，同规则决胜
   │    ├─ 有票 → person_id = 胜者; identity_source="reid"
   │    └─ 无票 ↓
   ├─ Pose 骨骼签名投票（v4.7 第三级弱身份票）
   │    轨迹 pose_samples（体型比例 5 维签名）逐个 match，sim ≥ 0.90 计票
   │    ├─ 有票 → person_id = 胜者; identity_source="pose"
   │    └─ 无票 → person_id=None; is_stranger=1（"人员#tid"）
   ├─ person_db.insert_access_record(person_id, ...) → 实时事件
   └─ 高分自举（见 5.4）
```

**Pose 骨骼签名（v4.7）**：从 COCO 17 关键点提取 5 维尺度不变体型比例（肩宽/躯干、胯宽/躯干、腿长/躯干、臂长/躯干、全身跨度/躯干），L2 归一化后余弦匹配，图库存 `face_samples(sample_type='pose')`。弱特征，只做第三级身份票和低权重融合分量；Pose 确认的事件不反哺图库。

**方向相关融合权重（v4.6/v4.7）**：出门时人脸不可见概率高，ReID/Pose 权重上调——
`enter: door×0.55 + face×0.28 + reid×0.14 + pose×0.03`；`exit: door×0.55 + face×0.12 + reid×0.25 + pose×0.08`。
实测同一人当日 ReID 得分 0.87-0.89（高于人脸 0.58-0.77），因为 ReID 样本来自当天同衣着。

**门禁验证事件：仅记录 + 即时正脸采样（v4.5 起降级）**

原"20 秒窗口验证↔跨越关联绑定"已取消（身份确认延迟约 25s，实时性差）。
`DoorEventPoller` 每 2s 轮询 AcsEvent（major=5, minor=75卡/38脸），验证事件只做：

```text
correlator.on_verification(v)
   ├─ insert_door_verification() → status='recorded'（考勤日志用途）
   └─ _harvest_doorcam_face() 异步线程：2s 内 5 次门禁机正脸采样取最优
        → store_sample_dedup(source='door_verify') → 图库即时失效刷新
```

### 5.3 person_id 的消费（查询与展示）

| 消费点 | 说明 |
|---|---|
| `FaceRecognizer._refresh_gallery()` | 图库条目携带 person_id，`match()` 返回 `(person_id, name, sim)`；`invalidate_gallery()` 使样本即时生效 |
| `ReIDRecognizer` | 图库来自 `face_samples('reid')`，每次 match 实时读库（无 TTL） |
| `_live_detection.person_id` | → `/api/detection/live` → 前端识别卡 |
| `get_currently_inside()` | SQL 按 `COALESCE(person_id, person_name||'_stranger')` 分组判在内 |
| `get_person_today_stats(person_id)` | → `/api/personnel/person/<id>/stats` |
| `door_verifications` | 验证考勤记录（status 恒为 `recorded`） |
| 前端 | `LiveDetection.person_id`、`FacePerson.id`、识别记录的 `person_id` |

### 5.4 样本自举闭环（v4.5 实时版 → v4.9 防污染护栏）

三路自动来源，全部由**高分人脸匹配提供身份标签**，不依赖门禁验证窗口：

```text
① auto_cross  跨越事件身份确认（人脸 sim≥0.55 或 ReID sim≥0.65）
   → 人脸（仅人脸确认时）+ 轨迹 ReID（≤5条）+ Pose 签名（≤3条）立即入库

② door_cam    DoorCapture 每 5s 抓拍，人脸 match ≥ 0.55
   → 门禁机正脸入库；同框按人脸框外扩估算人体区域
   → ReID 样本入库（裁剪高<160px 或宽<80px 时放弃）

③ door_verify 验证事件到达即触发门禁机 2s 正脸采样（质量最高）

统一入口 person_db.store_sample_dedup()：
  去重阈值 0.65（与主特征及已有样本比对）
  自动来源配额：face ≤10 条/人，reid/pose ≤20 条/人（按 det_score 淘汰）
  防污染护栏：ReID 样本若 match 到他人则丢弃；Pose 确认的事件不反哺
→ face 样本入库后 invalidate_gallery()，下次 match 立即生效
```

**双阈值设计**：0.42 用于显示身份（match），0.55 才允许写入图库（harvest），防止误识别样本滚雪球污染图库。

**v4.9 新增防污染护栏（自举拦截）**：
- `_harvest_track_samples()` 入库前强制检查 `known_persons.face_embedding`
- **无主脸特征人员**：拦截所有 `auto_cross` 样本（人脸/ReID/Pose 均不写入）
- **有主人脸人员**：正常自举人脸+ReID+Pose
- 设计意图：主人脸是人工确认的身份锚点，无锚点时不允许自动扩展，避免错误标注持续污染图库
- 已清理历史污染样本：删除无主脸人员的 ReID 20 条、Pose 5 条、无主人脸多样本 26 条

### 5.5 person_id 全流程图

```text
员工首次录入(①②③) ──→ known_persons.id = person_id
                              │
        ┌─────────────────────┼──────────────────────┐
        ▼                     ▼                      ▼
  face_embedding         department=工号         face_samples
        │                     │                (auto_cross/door_cam/door_verify)
        │                     │                      │
   跨越多帧投票          门禁验证按工号查人      匹配图库(入库即刷新)
        │                     │                      │
        └──────→ access_records.person_id ←──────────┘
                              │
                    前端统计/在内人数/识别卡（实时，无25s延迟）
```

### 5.6 识别自动开门（v4.8）

识别到指定人员出门时，自动触发门禁 ISAPI 开门。配置在 `app.py` 顶部：

```python
AUTO_OPEN_CONFIG = {
    "enabled": True,
    "person_ids": [43],         # 自动开门人员名单
    "cooldown": 30,             # 同一人两次开门最小间隔（秒）
    "work_days": [0,1,2,3,4],   # 工作日：周一~周五
    "work_start_hour": 8,       # 工作时间 8:00 ~ 18:00
    "work_end_hour": 18,
}
```

触发条件（全部满足）：识别事件 `direction=exit` + 非陌生人 + `person_id` 在名单 + 工作日 + 工作时段 + 冷却通过。

> 架构教训（v4.8）：自动开门逻辑最初包在多层 `try/except` + 函数调用链中，某层抛异常被 `except Exception: pass` 静默吞掉，导致表面一切正常但 `hik_door_control("open")` 从未执行，排查极度困难。最终解法是**5 行内联代码、零 try/except、零函数调用**——扁平化是无声失败的克星。

---

## 6. 数据库结构

### 6.1 `door_events.db`

| 表 | 说明 |
|---|---|
| `door_events` | 视觉开关门事件（event_type/timestamp/confidence/snapshot_path） |
| `door_daily_stats` | 每日开关门统计 |

### 6.2 `personnel.db`

| 表 | 关键字段 | 说明 |
|---|---|---|
| `known_persons` | `id`(=person_id)、`name`、`department`(存设备工号)、`face_embedding`、`face_photo_path` | 已知人员 |
| `access_records` | `person_id`(可空)、`direction`、`is_stranger`、`confidence` | 跨越进出记录 |
| `face_samples` | `person_id`、`embedding`、`sample_type`(face/reid)、`source`、`det_score` | 多样本图库 |
| `door_verifications` | `employee_no`、`person_id`、`cross_record_id`、`status` | 验证↔跨越绑定结果 |
| `stranger_records` | - | 陌生人历史（当前未启用写入） |
| `daily_personnel` | `date`、`total_enter/exit`、`peak_inside`、`current_inside` | 每日人员统计 |

**在内判定**：该 person_id 最新一条记录为 `enter` 且之后无 `exit`。

---

## 7. 主要 REST API

| 分类 | 方法+路径 | 说明 |
|---|---|---|
| 门控 | GET `/api/door/status`、POST `/api/door/open|close|toggle` | ISAPI 控制 |
| 统计 | GET `/api/door/stats`、`/api/door/recent-opens`、`/api/door/snapshot/<id>` | 开门统计与截图 |
| 视频 | GET `/api/camera/live|stream|status`、`/api/camera/debug/stream|panel/<name>` | MJPEG 主/Debug 流 |
| 识别 | GET `/api/detection/live`、`/api/detection/face.jpg`、`/api/recognition/recent|photo` | 实时识别与记录 |
| 人员 | GET/POST `/api/personnel/known`、PUT/DELETE `/api/personnel/known/<person_id>` | 人员 CRUD |
| 人员 | GET `/api/personnel/inside|records|stats|daily-stats|tracked|events`、`/api/personnel/person/<person_id>/stats` | 进出与统计 |
| 人脸 | GET `/api/faces`、POST `/api/faces/register|capture/<person_id>|re-extract`、DELETE `/api/faces/<person_id>`、GET `/api/faces/photo/<person_id>` | 人脸管理 |
| 门禁 | GET `/api/door-capture/stream|status|candidates`、POST `/api/door-capture/enroll|pull-persons|sync-to-facedb`、GET `/api/door/verifications`、`/api/door/face-samples/<person_id>` | 取流/注册/绑定调试 |
| 日志 | GET `/api/logs`、`/api/logs/backend` | 日志 |

**Socket.IO**：服务端推送 `door_state_changed` / `door_stats_changed` / `person_events` / `personnel_update`；客户端请求 `request_door_open`。

---

## 8. 开发、构建与部署

```powershell
# 后端
cd C:\crestron\coding\hik_control\backend
pip install -r requirements.txt
python app.py                       # http://localhost:10110

# 前端（改完必须重新构建，Flask 托管 dist/browser）
cd C:\crestron\coding\hik_control\frontend
npx ng build

# 部署 LXC 202
cd C:\crestron\coding\hik_control
python deploy/sync_ct202.py         # 同步+重启+健康检查
python deploy/check_dep.py          # 远程状态检查
```

### 运行注意事项

1. **GPU 启动**：远端必须用 `/opt/hik_control/start.sh`（设置 cu12 `LD_LIBRARY_PATH`），直接 `python app.py` 会让 InsightFace 静默回退 CPU。
2. **前端先 build 再 sync**，否则远端仍是旧页面。
3. **密码保护**：勿将真实设备密码提交 Git。
4. **数据目录**：`backend/data/` 含数据库与人脸照片，删除前备份。
5. **门线调参**：集中在 `PersonTracker.__init__()`，改后用 Debug `door` 面板验证绘制与判定区域一致。
6. **端口**：以 `app.py` 的 10110 为准；`DEPLOY.md`/`DEPLOY_UBUNTU.md` 中的 5000 为历史版本。
