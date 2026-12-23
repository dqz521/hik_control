# 海康威视智能门禁控制系统 (hik_control)

## 1. 项目概览

`hik_control` 是面向单入口门禁的视觉识别与门禁控制系统。系统用摄像头主码流做玻璃门状态检测、人体追踪、门线跨越判定、人脸/ReID/步态 多模态识别，同时轮询海康 DS-K1T341M 门禁设备的验证事件，把**门禁身份**与**视觉跨越轨迹**关联绑定，实现自举式身份标注。

- **后端**：Python / Flask / Flask-SocketIO / OpenCV / SQLite，端口 **10110**
- **前端**：Angular 17 / TypeScript / RxJS / socket.io-client，Hash 路由
- **人体检测**：YOLOv8n（仅 person 类）
- **姿态检测**：YOLO11n-pose（COCO 17 关键点）
- **人脸识别**：InsightFace `buffalo_l`（SCRFD + ArcFace，512 维特征）
- **行人 ReID**：FastReID SBS R50-IBN **自定义微调** ONNX（2048 维特征；官方 Market1501 权重 + 351 张人工标注微调，同事件 rank-1 78.3%，见"微调数据集采集"五~八节）
- **步态识别**：SkeletonGait GREW 权重（DeepGaitV2，4096 维特征，出门兜底 + 出门候选人工关联）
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
  ├─ PersonTracker.collect_reid_samples()  逐帧采集 FastReID 外观特征
  ├─ PersonTracker._collect_pose_samples()  逐帧采集 Pose 签名 + 时序步态关键点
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
  /faces        FaceManagementComponent 体征管理（人员+三模态样本计数/删除）
  /reid-link    ReidLinkComponent      ReID 开门截图人工关联
  /gait-link    GaitLinkComponent      出门步态候选人工关联
  /supervised   SupervisedTrainingComponent 监督训练（NVR 回放识别+样本关联）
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
gait_recognizer = GaitRecognizer()
person_tracker.face_recognizer = face_recognizer   # 注入
person_tracker.reid_recognizer = reid_recognizer   # 注入
person_tracker.gait_recognizer = gait_recognizer   # 注入
door_capture    = DoorCapture(DOOR_DEVICE_CONFIG, face_recognizer, reid_recognizer)
door_event_poller = DoorEventPoller(DOOR_DEVICE_CONFIG)
correlator      = VerificationCorrelator(door_capture=door_capture, face_recognizer=face_recognizer)
```

---

## 版本记录

| 版本 | 日期 | 关键变更 |
|---|---|---|
| v4.30 | 12-23 | **修帧率暴跌/开门截图抓不到人（慢 SQL 拖死帧处理线程）**：`overlay_hud()` 每帧调 `person_db.get_inside_count()`，该 SQL 在 `access_records` ~1 万行下耗时 1.47s/次 → 处理线程 1.5s/帧(≈0.7fps)、GPU 长期 0~2%、开门瞬间快照抓不到人。`get_currently_inside()` 改窗口函数 `ROW_NUMBER()` 分组取最新（语义逐 id 校验一致，1.47s→0.014s）；`overlay_hud` INSIDE 人数加 5s TTL 缓存；去掉每帧 1440p raw JPEG 编码(~31ms/帧)，`record_door_event(frame)` 改开门边沿按需编码。部署后 ≈18fps、新开门快照正常检出人。**另同步线上基线**：新增 `backend/hik_isapi.py`（`HikISAPIClient`：curl Digest 控制门禁 + deviceInfo 检查）、`face_recognizer.runtime_info`、`perform_door_action` 统一开门/关门/WebSocket、照片缺失返回 404 |
| v4.29 | 08-06 | **候选抓拍照片每日清理 + 页面滚动条**：`door_capture.py` 启动时+每小时清理 `data/captures/cap_*` 中超过 24h 的候选照片，并剔除照片已删除的内存候选人（防裂图）；门禁取流页候选人网格修复不滚动（`.candidate-grid` 缺 `min-height:0`，flex 子项被内容撑高导致 overflow 失效）+ 青色细滚动条样式；ReID 关联页 `.crop-grid` 限高 `calc(100vh-150px)` 内部滚动 + 紫色细滚动条样式 |
| v4.28 | 08-04 | **photo_path 回链 + SMB 每日归档**：手动关联（/api/reid/associate）与跨越自举的 reid 样本写入 photo_path，DB 行可溯源「人+时间+方向+向量+图片」（自举存 `data/reid_samples/cross_*`，人脸失败时复用 `cross_body_*`；同一事件 ≤5 条共用一张）；reid_samples/reid_crops 磁盘上限均 20w 张。新增 `deploy/archive_backup.py`：Windows 任务计划 `hik_archive_backup` 每天 03:00 把 DB 全量（sqlite 在线备份，滚动留 30 份）+ reid 向量增量 npz + reid_crops/reid_samples 照片增量归档到 `\\192.168.0.200\ai_agent\hik_archive\`，增量状态 `deploy/archive_state.json`。季节数据集用法见 `按季节收集模型+微调模式实施方案.md` |
| v4.27 | 08-03 | **正背配对数据集开工**：reid 自举样本来源按跨越方向标注 `auto_cross_enter`/`auto_cross_exit`（跨越+回溯两处自举都标，face/pose/gait 不变），`person_db` 配额判定改 startswith 兼容（仍走 auto 20 槽）；`reid_crops` 磁盘上限 1k→1w。为残差翻译器（正面 emb→背面 emb）攒训练配对，方案见 `残差翻译器9月30日部署.md`（配对组≥500、覆盖≥12 人后开工） |
| v4.25.3 | 08-03 | **sticky 视频修复**：`.dashboard` 原 `height:100%`+`max-height:calc(100vh-130px)` 把 grid 锁死在首屏高，sticky 视频滚一屏后随 grid 滚走（用户看到"只剩半截"）；末尾追加覆盖 `height:auto;min-height:100%;max-height:none` 修复。Playwright 无头浏览器实测：主滚动容器 `main.main-content` 下滚 284px 后 `.panel-left` 钉在视口 y=109 不动 |
| v4.26 | 08-03 | **ReID 全窗口加权投票**：票数制（票数优先平票比 sim，高分单票输低分多票）→ 加权制（每条样本 sim≥阈值按 sim 累加，总分高者胜平分比最高单分），投票窗口从最后 30 条扩到全缓冲（80 条），跨越瞬间与回溯共用 `_reid_weighted_vote`；**ReID 来源记录复审改判**：回溯 watch 从仅陌生人扩展到 reid 来源事件（人脸来源不挂，最强模态不被背影推翻），轨迹存活期全窗口重投，挑战者总分 ≥现身份×1.15 且 +0.3、连续 2 轮同一挑战者领先才改判（UPDATE 记录+卡片+轨迹身份+高分自举），解决出门跨越瞬间样本最差（刚转身）定错名字永不修正的问题 |
| v4.25 | 08-03 | **头像人体框回退**：跨越瞬间人脸检测失败（出门背对/低头，不分方向）时用人体全身框裁剪作为卡片头像（cross_body_*，人脸优先不变）；**识别记录卡片滚动 30 条**（/api/recognition/recent cap 10→30，列表限高滚动）；**最近开门记录 30 条 + 3s 自动刷新**（此前仅初始化加载一次）；**视频面板 sticky 跟随滚动**；**主画面人体框 F/R 大字身份行**：PIL 中文字体（文泉驿，修复 cv2 中文渲染为 ? 的问题），每轨迹显示 face/reid 最近邻名字+原始分（best_sim 无阈值新方法），达阈值绿色未达橙色 |
| v4.24 | 08-03 | **陌生人宽限回溯**：陌生人事件挂轨迹，track 删除前人脸/ReID 后验命中即 UPDATE access_records 与卡片（复用 update_access_record_identity；人脸≥0.42 投票 / ReID 进门 0.65 出门 0.55，每 5 帧纯缓存重试）；track_timeout 2→3s（减少遮挡断轨丢样本+拉长回溯窗口）；识别卡片 fusion/source/score 改事件冻结值消除新旧事件混显。**部署改 systemd 重启**：发现 hik_control.service（Restart=always）与 start.sh 双管导致双实例端口竞争（日志 Address already in use 刷屏），sync_ct202.py 重启改为 `systemctl restart hik_control` |
| v4.23 | 08-03 | **修复监控面板主码流卡顿**：RTSP 读取/处理拆分为双线程（读取线程全速排空 socket 只留最新帧，处理线程追不上就丢帧）。根因：单线程 1440p 双路 JPEG 编码+检测实测 66ms/帧 > 40ms 帧间隔，UDP 缓冲溢出丢包 → H264 花屏、每 ~3 分钟断流重连。附带发现：v4.20 全帧 pose 采集因 `frame_count % 1 == 3` 恒假实际从未生效，线上 gait 采集等于一直停用 |
| v4.22 | 08-02 | 人脸管理改「体征管理」：卡片显示 人脸/ReID/步态 样本计数，新增三模态删除按钮（DELETE /api/samples/<pid>/<type>，face 同时清主特征） |
| v4.21 | 08-02 | 步态预处理重写为 OpenGait 官方 skeleton map 管线（KNN 补齐/髋部居中/身高缩放/sigma=8 骨+关节双通道/对齐裁剪），修复特征坍缩（修复前纯噪声余弦 0.8）；实测高位俯视下区分度仍弱（同人 0.89-0.99 vs 跨人 0.93-0.95），gait 身份阈值 0.55→0.97 防误投 |
| v4.20 | 08-02 | 步态关键点全帧采集（生产 pose_sample_interval 10→1、gait_max_frames 60→150；监督页 pose 每帧采集）——SkeletonGait 官方 all_ordered 全帧率序列，抽稀会破坏时序 |
| v4.19 | 08-02 | 新增「监督训练」页：NVR 回放直读 + 三模态分数大字标注 + 人脸/ReID/步态样本关联入库；运行日志抑制 Werkzeug GET 请求行 |
| v4.18 | 08-02 | ReID 图库治理：reid 去重阈值独立下调（0.65→0.58，拦同衣近重复帧，20 槽位覆盖更多穿着）；reid 自举存真实质量分（此前恒 0，配额淘汰退化为纯按新旧） |
| v4.17 | 08-02 | **ReID 微调模型上线**：发现现网 sbs_r50_ibn.onnx 为坏件（与真模型特征无关），替换为官方权重+351张人工标注微调版（同事件 rank-1 10.9%→78.3%）；清理坏模型遗留 reid 图库样本；修复 onnxruntime-gpu 被 CPU 版覆盖 |
| v4.16 | 08-02 | SkeletonGait 步态识别集成：出门兜底识别、正面进入人脸确认时自举、新增步态关联页 |
| v4.15 | 07-31 | ReID 采样翻倍(10→30帧)、出门阈值降低(0.65→0.55)、reid_crops 保留1000张 |
| v4.14 | 07-31 | 门禁抓拍关联已知人员、开门截图用原始帧(无HUD)、ReID下拉暗色主题 |
| v4.13 | 07-31 | Pose 识别禁用(权重归零)、防污染护栏完善 |
| v4.12 | 07-31 | ReID 关联页、YOLO 自动人体裁剪、开门截图管线 |
| v4.11 | 07-31 | FastReID SBS R50-IBN ONNX 替换 OSNet x0.5 (mAP 79.8→89.3) |
| v4.10 | 07-31 | 手动 ReID 上传、reid_recognizer 多模型架构(.pth/.onnx) |
| v4.9 | 07-31 | 自举防污染：无主脸拦截所有 auto_cross 样本 |

## 微调数据集采集（批量管线）

### 一、自动化采集管线（`deploy/auto_collect.py`）

NVR 回放批量下载 → YOLOv8n 人体检测 → 删除源 mp4，4 线程并行下载。

```bash
# 一次性下载最近 N 个工作日的有效时段录像并提取人体框
cd /opt/hik_control/backend
SP=.venv/lib/python3.10/site-packages/nvidia
LD_LIBRARY_PATH=$SP/cublas/lib:$SP/cudnn/lib:$SP/cuda_runtime/lib:$SP/cufft/lib:... \
PYTHONUNBUFFERED=1 .venv/bin/python3 ../deploy/auto_collect.py --days 44 --workers 4
```

**流程**：
```text
NVR RTSP 回放 (08:50-09:10 / 17:30-17:35, 工作日)
  ↓ ffmpeg 探测 8s 确认有录像（无录像快速跳过，避免卡死 20 分钟）
  ↓ 4 线程并行下载 (NVR 支持多路回放)
  ↓ YOLOv8n 检测人体框 (classes=[0], conf=0.4, 帧间隔5, 原始分辨率保存)
  ↓ 删除 mp4 源文件（节省磁盘）
manual_body/  ← 人体框累积目录
```

**关键参数**（脚本顶部 `TIME_WINDOWS` / `FRAME_SKIP` / `MIN_BODY_H`）：
| 参数 | 值 | 说明 |
|---|---|---|
| `TIME_WINDOWS` | `[("08:50","09:10",1200), ("17:30","17:35",300)]` | 上班/下班时段 |
| `TRACK_ID` | 301 | NVR D3 通道 |
| `FRAME_SKIP` | 5 | 每 5 帧检测一次 |
| `YOLO_CONF` | 0.4 | 检测置信度 |
| `workers` | 4 | 并行下载线程数 |

> ⚠️ **NVR 时间格式坑**：RTSP 回放 URL 的 starttime/endtime 必须是 `HHMMSS`（`085000`），写成 `HHMM`（`0850`）会返回 400。
> ⚠️ **NVR 保留期**：DS-7908N-R4 默认只保留 ~1-2 个月录像，下载旧日期会"无录像"。

### 二、五阶段去重清理（`deploy/dedup_pipeline.py`）

YOLO-Pose（完整性/姿态）+ FastReID（外观去重）+ InsightFace（人脸校验），阈值集中在脚本顶部 `CONFIG`。

```bash
# 未标注批量清理（四阶段：时序/姿态/人脸/质量）
.venv/bin/python3 ../deploy/dedup_pipeline.py --unlabeled
# 标注数据完整五阶段（含 PK 采样均衡 + train_list.txt）
.venv/bin/python3 ../deploy/dedup_pipeline.py --labeled
```

**五阶段**：
| 阶段 | 方法 | 默认阈值 |
|---|---|---|
| 1. 时序去重 | 相邻帧姿态 L2 距离 + ReID 余弦相似度 | L2<30 且 sim>0.95 去一帧 |
| 2. 姿态分组去重 | 关键点分 front/left/right/back，组内外观去重 | 组内 sim>0.92 仅留最清晰 |
| 3. 人脸辅助校验 | face embedding 与 ID 人脸中心一致性 | sim<0.50 标记可疑 |
| 4. 质量过滤 | 尺寸/宽高比/可见关键点/拉普拉斯模糊/置信度 | 高<100px, 宽高比0.2-0.8, 关键点≥8, LAPVAR≥60 |
| 5. PK 采样均衡 | 每 ID×姿态组统计，少样本组过采样，生成 train_list.txt | P=16, K=4, 每姿态组≥8 |

**输出**：
```text
clean/person_XX-姓名/   ← 干净样本（标注数据按人分目录）
clean/manual_body/      ← 干净未标注样本
q_discard/              ← 质量不过关（保留不删）
suspicious/             ← 人脸校验可疑（保留不删）
train_list.txt          ← image_path person_id pose_label（--labeled 时生成）
dedup_report.json       ← 各阶段统计报告
```

> ⚠️ **单机位门禁数据的 ReID 特征局限**：固定机位+统一工装导致不同人 FastReID 特征高度重叠（两两余弦均值 0.84），无监督聚类无法区分人员。实测 mask 抠图会恶化特征（0.84→0.87）。**去重只能保"外观多样"，不能替代人工身份标注**。
>
> 📌 **更正（08-02）**：上述 0.84 是用当时的**坏 ONNX** 测得；正确的微调模型跨人余弦均值约 0.41、同事件约 0.60。结论方向不变（跨天换装仍难区分），但同日同衣场景微调后已可用。

### 三、人工标注

**网页版**：Flask :10111（`deploy/label_tool.py` + `label_tool.html`）
```bash
/opt/hik_control/backend/.venv/bin/python3 /opt/hik_control/deploy/label_tool.py
# 浏览器 http://192.168.0.95:10111（服务器 2026-12 由 .77 变更而来）
```
- 点图选中 → 数字键 1-9 / 点人名分配 → 自动跳下一个
- 已标注模式：查看人员图片 + 批量勾选删除
- NVR 下载 Tab：选日期范围 → 远端后台执行 auto_collect → 阶段/百分比实时显示 → 可停止
- 📥 下载训练集：打包 person_* + manual_body 为 zip

**本地 Qt 客户端**（`deploy/label_client.pyw`，Windows PyQt5）：
- 全量下载数据集到本地 `label_data/` → 本地标注秒响应 → 📤 同步回服务器
- 双击人名查看已标注图片 + 批量删除
- 5 页预加载缓存
- 运行：`python label_client.pyw`（Python 3.13，需 PyQt5 + requests）

### 四、目录结构（finetune_data/）

```text
finetune_data/
  videos/             ← 处理中临时 mp4（处理完删除）
  manual_body/        ← 待标注人体框（客户端/网页版下载源）
  manual_body_XXk_backup/  ← 原图备份（不删，按批次命名）
  clean/              ← 五阶段管线输出
  person_XX-姓名/     ← 已标注样本（body/ 人体框, face/ 人脸）
  labeled_reid/       ← 人工标注训练集（person_XX-姓名/body/，SBS 微调输入）
  sbs_runs/           ← 微调产出（<run>/model_final.pth + _eval/ 评估JSON + _export/ 导出ONNX）
  acceptance/         ← 验收标注视频
  discard_body/ dup_discard/  ← 不完整/重复（保留不删）
  reid/               ← 特征 JSON
```

### 五、SBS R50-IBN 微调训练（生产模型，`training/train_sbs_finetune.py`）

基于 FastReID 官方 `market_sbs_R50-ibn.pth` 微调，训练/评估/导出全部在服务器执行（本地 Windows 无 torch；本机仅用于下载权重与编写脚本）。

```bash
# 0. 环境（一次性）
#    权重: 本机外网下载后上传 /opt/hik_control/backend/models/market_sbs_R50-ibn.pth
#    https://github.com/JDAI-CV/fast-reid/releases/download/v0.1.1/market_sbs_R50-ibn.pth
#    (GitHub 直连慢可用 gh-proxy 加速: https://gh-proxy.com/<原URL>)
git clone --depth 1 https://github.com/JDAI-CV/fast-reid.git /opt/fast-reid
/opt/hik_control/backend/.venv/bin/pip install yacs termcolor tabulate cloudpickle scikit-learn prettytable tqdm

# 1. 标注数据上传（本地执行）→ /opt/hik_control/finetune_data/labeled_reid/
python deploy/upload_labeled.py

# 2. 训练（服务器）
cd /opt/hik_control/backend
.venv/bin/python3 /opt/hik_control/training/train_sbs_finetune.py \
    --run-name ps_bb5e5_e120 --class-mode person --cls-layer Linear \
    --lr 1e-3 --lr-backbone 5e-5 --epochs 120 --batch-p 4

# 3. 评估（同一划分 seed=42；--ckpt 评 pth，--onnx 评 onnx）
.venv/bin/python3 /opt/hik_control/training/eval_reid.py --ckpt /opt/hik_control/finetune_data/sbs_runs/<run>/model_final.pth --tag <run>
.venv/bin/python3 /opt/hik_control/training/eval_reid.py --onnx <model>.onnx --tag <tag>

# 4. 超参扫描（6 组串行训练+评估，日志 sbs_runs/sweep.log）
bash /opt/hik_control/training/sweep_sbs.sh

# 5. 导出单文件 ONNX（内置数值校验 cos>0.999）
.venv/bin/python3 /opt/hik_control/training/export_sbs_onnx.py \
    --ckpt /opt/hik_control/finetune_data/sbs_runs/ps_bb5e5_e120/model_final.pth \
    --out  /opt/hik_control/finetune_data/sbs_runs/_export/sbs_r50_ibn_ft.onnx
```

**关键实现要点**：
| 项 | 设置 |
|---|---|
| 数据划分 | 固定 seed=42，每人留出 max(1, 20%) 作 query（<4 张全进 train），train 集评估时兼作 gallery；train/eval 脚本共用同一 `make_split()` |
| 输入 | **fastreid 约定 0-255**（`ToTensor()` 后 `×255`，模型内部减 [123.7,116.3,103.5]） |
| 增强 | RandomResizedCrop(0.65~1.0) + 翻转 + 旋转±5° + ColorJitter + RandomErasing(p=0.5) |
| 损失 | CE(label_smoothing=0.1) + triplet（**归一化余弦距离 + hinge margin 0.3**；官方 soft-margin 未归一化在小数据上诱导锥形坍缩） |
| 采样 | PK 采样 P=4×K=4（batch 16，8GB 显卡与生产共存的安全值） |
| 优化 | Adam(wd 5e-4)，heads lr=1e-3、backbone lr=×0.1（`--lr-backbone` 可单独指定），warmup 2ep + cosine，AMP |
| `--class-mode` | `person`（默认，类=人）/ `event`（类=人×当次穿着，203 类） |
| 官方权重加载 | 需键名 remap `heads.bnneck.*`→`heads.bottleneck.0.*`，分类头 `heads.weight` 跳过 |

> 旧 `deploy/train_reid.py`（OSNet x0.5）为历史版本，已被本管线取代。

### 六、评估方法与本次选型结果（2026-08-02）

`eval_reid.py` 一次输出三类指标：

- **闭集**：Rank-1 / Rank-5 / mAP（query=留出集，gallery=train 集）
- **事件级分解（选型主指标）**：同事件（同人同日同衣）rank-1，余弦分层 [同事件 / 同人跨事件 / 跨人] —— 对应生产"当天进↔当天出"的匹配场景
- **开集 FAR**：manual_body 抽 1000 张作未知 query 的误识率（**会被高估**，见踩坑 8）

| 模型 | 类目标 | backbone lr | Rank-1 | 同事件 rank-1 | cos[同事件/同人跨事件/跨人] |
|---|---|---|---|---|---|
| **ps_bb5e5_e120（选定）** | person | 5e-5 | **84.3%** | **78.3%** | 0.604 / 0.483 / 0.409 |
| fix_check（10ep 验证组） | event | 1e-5 | 81.4% | 73.9% | 0.582 / 0.478 / 0.429 |
| ev_bb1e5_e120 | event | 1e-5 | 82.9% | 71.7% | 0.535 / 0.436 / 0.388 |
| ev_bb5e5_e120 | event | 5e-5 | 81.4% | 69.6% | 0.487 / 0.413 / 0.394 |
| ev_frozen_e300（冻 backbone） | event | 0 | 82.9% | 69.6% | 0.607 / 0.504 / 0.460 |
| ev_notri_e120（无 triplet） | event | 5e-5 | 65.7% | 54.3% | 0.434 / — / 0.423 |
| ev_bb1e4_e60（lr 过大） | event | 1e-4 | 61.4% | 47.8% | 0.475 / — / 0.419 |
| 官方权重（PyTorch 正确路径） | — | — | 75.7% | 65.2% | 0.702 / 0.611 / 0.590 |
| 现网坏 ONNX（原生产） | — | — | 20.0% | 10.9% | 0.888 / 0.896 / 0.911（倒挂） |

- person 级最终胜出：修复输入尺度后跨天穿着的余弦也被拉起（0.483），图库更通用；event 级可作为后续数据量增大后的对照。
- 选型结论已部署：`ps_bb5e5_e120` 导出的 ONNX 覆盖 `backend/models/sbs_r50_ibn.onnx`（坏件备份 `.broken_bak`），`MATCH_THRESHOLD` 维持 0.55（同事件 recall≈67%；生产图库小，实际 FAR 低于评估值）。
- 评估 JSON 存档：本地 `training/results/`（17 个），服务器 `finetune_data/sbs_runs/_eval/`。

### 七、验收视频（`training/annotate_video_reid.py`）

随机下载 NVR 一段录像（工作日 08:50-09:10 或 17:28-17:33 窗口）→ YOLOv8n 逐帧检测 → IoU 简易跟踪（滑窗均值 embedding 防抖）→ 微调 ONNX 识别 → **大字标注**（文泉驿字体，命中=绿框+姓名+分数，未命中=红框"陌生人"）→ 输出 mp4。

```bash
# 服务器执行：随机下载并标注
cd /opt/hik_control/backend
.venv/bin/python3 /opt/hik_control/training/annotate_video_reid.py \
    --download --onnx /opt/hik_control/backend/models/sbs_r50_ibn.onnx --threshold 0.55
# 或指定已有录像
.venv/bin/python3 /opt/hik_control/training/annotate_video_reid.py \
    --video /opt/hik_control/finetune_data/videos/xxx.mp4 --onnx ... --threshold 0.55
# 输出 /opt/hik_control/finetune_data/acceptance/*_labeled.mp4（mp4v 体积大，可转 H.264 再拉回）
```

### 八、踩坑记录（2026-08-02 ReID 微调）

1. **现网 ONNX 是坏件，且潜伏已久**：部署的 `sbs_r50_ibn.onnx` 与官方 PyTorch 模型特征余弦 ≈ -0.09（完全无关），此前所有"ReID 效果差"的结论（含本 README 旧版 0.84 重叠说）都建立在坏件上。**教训：替换/导出模型后第一件事——同图比对新旧模型 embedding 余弦（应 >0.999），再谈指标。**
2. **fastreid 输入是 0-255 尺度**：模型内 `pixel_mean=[123.675,116.28,103.53]`，训练必须 `ToTensor() 后 ×255`。误喂 0-1 时输入近乎常数（残差仅 0.017），模型照样能背到 train acc 84~100%（可怕），但 backbone BN running stats 被垃圾输入污染，导出即废——所有特征"锥形坍缩"（两两余弦≈1.0）。
3. **fastreid 版本键名差异**：官方 ckpt 的 `heads.bnneck.*` 在当前 master 代码里是 `heads.bottleneck.0.*`，直接 load 会静默跳过 BNNeck（strict=False 时不报错！），分类头之外的所有 missing/unexpected 键都必须逐个解释。
4. **fastreid `losses()` 依赖 EventStorage**：内部 `log_accuracy` 调 `get_event_storage()`，离开其 Trainer 直接调用会 assert 失败，训练循环需 `with EventStorage():` 包裹。
5. **torch 2.x dynamo 导出拆外部权重**：`torch.onnx.export` 默认新版导出器会生成 `model.onnx`(0.4MB) + `model.onnx.data`(94MB)，生产单文件加载会失败；需 `onnx.save_model(..., save_as_external_data=False)` 合并。
6. **`pip install -r requirements.txt` 会把 onnxruntime-gpu 覆盖成 CPU 版**（两个包同名命名空间，后装者胜），表现为推理静默回退 CPU。部署后检查 `ort.get_available_providers()`，必要时 `--force-reinstall --no-deps onnxruntime-gpu==<同版本>`。
7. **`pkill -f` 会匹配自身命令行**：SSH 远程命令串里含进程名时，`pkill -f xxx` 把执行它的 shell 一并杀掉（ssh  exit 255 且无输出）。用 `'[x]xx'` 括号写法避免自匹配。
8. **"开集 FAR"指标被高估**：manual_body 干扰集是未标注的**本楼人员**（含 29 个已知人员的未标注照片），算出的 FAR 把"正确认出已知人"也计为误识。选型以同事件 rank-1 + 余弦分层为主，开集 FAR 仅作参考。
9. **NVR RTSP 回放下载慢于实时 + ffmpeg 被杀缺 moov**：5 分钟片段实际要 6~12 分钟；`subprocess timeout` 硬杀 ffmpeg 会留下无 moov 的废文件。用 `timeout -s INT <秒> ffmpeg ...`——SIGINT 让 ffmpeg 写完 moov 再退出。
10. **跨季换装下 person 级 ReID 目标部分不可学**：同一人 3 月羽绒服 vs 6 月 T 恤，外观信号被穿着主导。评估要拆"同事件（同衣）/跨事件（跨衣）"分别看——生产用的是同日进出匹配，同衣指标才是选型依据；跨天身份交给 人脸+步态+门禁事件 链路。
11. **模型输入预处理必须与官方完全一致（ReID 之后步态再犯一次）**：SkeletonGait 手写的"关键点→热力图"与官方 `datasets/pretreatment_heatmap.py` 有三处致命差异（双通道同内容 vs 骨/关节两通道、全帧坐标 vs 髋部居中+身高缩放、sigma 1.5 vs 8.0），导致步态特征完全坍缩（纯噪声余弦 0.8、不同步频 0.994）。排查手段：合成对照序列 + 真实序列分段自比对。**任何第三方模型接入，先把官方预处理管线逐行对齐，再谈效果。**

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
| `reid_id_threshold_exit` | 0.55 | 出门时降低 ReID 阈值 |
| `gait_id_threshold` | 0.55 | Gait 身份判定阈值 |
| `gait_min_frames` | 20 | 步态识别最少时序关键点帧数（全帧采集≈0.8s） |
| `gait_max_frames` | 150 | 单轨迹步态关键点缓存上限（v4.20 由 60 上调，≈6s） |
| `pose_sample_interval/max` | **1 帧** / 5 | Pose/步态采集周期（v4.20 全帧采集，官方 all_ordered 全帧率）与轨迹签名缓存数 |
| `pose_id_threshold` | 0.90 | Pose 身份判定阈值（弱特征用高阈值，**当前禁用**） |
| `fusion_w_enter` | face 0.28 / reid 0.14 / gait 0.05 / pose 0.0 | 入门融合权重 |
| `fusion_w_exit` | face 0.12 / reid 0.25 / gait 0.08 / pose 0.0 | 出门融合权重（ReID/Gait 上调，Pose 禁用） |

每条 `tracks[tid]` 轨迹字段：`centroid`、`bbox`、`conf`、`last_seen/first_seen`、`path`(deque 60 点)、`color`、`zone`(outside/inside/middle)、`side`(稳定侧，不含 middle)、`pending_side`、`pending_count`、`last_event_ts`、`direction`(enter/exit)、`name`、`person_id`、`reid_samples`(≤80)、`face_samples`(≤5，投票候选)、`pose_samples`(≤5，骨骼签名)、`gait_kpts`(deque 60 帧 COCO17 关键点)、`gait_score`、`gait_harvested`、`identity_source`、`identity_score`、`fusion`。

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
| | 输入尺寸 | 384×128 |
| `GaitRecognizer` | `MATCH_THRESHOLD` | 0.55 |
| | 输入 | (T,17,3) COCO 关键点序列，T≥20 |
| | 输出 | 4096-dim 归一化 embedding |
| `DoorCapture` | `_capture_interval` | 5s 自动抓拍 |
| | 抓拍 det 阈值 / 去重阈值 / 反哺阈值 | 0.45 / 0.55 / 0.55 |
| `DoorEventPoller` | 轮询周期 | 2s（`major=5, minor=75/38`，仅记录+即时采样） |
| `person_db.store_sample_dedup` | `SAMPLE_DEDUP_SIM` | 0.65（face/pose/gait 去重）；`SAMPLE_DEDUP_SIM_REID`=0.58（reid 专用，v4.18） |
| | 自动来源配额 | face ≤10 / reid ≤20 / gait ≤15 每人 |
| 融合分数 | 权重 | `door×0.55 + face×w + reid×w + gait×w`（绑定停用后 door 恒为 0，w 见 3.2） |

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

### 4.5 关联页（ReID / Gait）

用于人工校正未识别样本，把自动采集到的「人体外观」或「步态序列」绑定到已知人员：

- **ReID 关联页** (`/reid-link`)：展示开门事件触发的人体框截图，选择人员后调用 `/api/reid/associate`，提取 ReID embedding 入库。
- **步态关联页** (`/gait-link`)：展示出门事件触发的步态候选（人体截图 + 预存 gait embedding），选择人员后调用 `/api/gait/associate`，直接写入 `face_samples(sample_type='gait')`。

### 4.6 监督训练页（`/supervised`，v4.19）

从 NVR 按时间直读回放码流（`cv2.VideoCapture` RTSP 回放，不落盘），逐帧做 YOLO 检测/IoU 跟踪 + 人脸/ReID/步态识别，**大字叠加**三模态分数与识别姓名（文泉驿字体，字号≥画面高/24）；右侧样本面板展示每个 track 的 人脸/ReID/步态 样本与识别分数，可对任一模态与已知人员关联（写入 `face_samples`，`source='supervised'`，`det_score=0.9`）。

- 时段：早 08:50-09:10 / 晚 17:29:30-17:35（`backend/supervised_training.py` 的 `WINDOWS`）；快捷按钮=最近 3 个工作日×早晚，支持自定义日期与自定义起止时间（v4.19.2）
- 会话单例：`SupervisedTraining`（同时只允许一个），`start/stop/status/stream/samples/associate` 见 API 表
- 显示名取过阈值且分数最高的模态（绿=已识别，红=陌生人）；图库为空时各分数显示 0.0 属正常
- 关联防呆：人脸需 det>0、步态需关键点序列 ≥20 帧才可入库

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

**跨越事件：多模态投票定身份（v4.16：人脸 → ReID → 步态，Pose 禁用）**

系统对每一次门线跨越事件，按可靠性从高到低逐级投票，直到确定 `person_id` 或判定为陌生人：

```text
轨迹存活期间：
  每 5 个处理帧对人体框上部 35% 跑一次 detect_and_embed
  → track["face_samples"] 缓存 det_score 最高的 5 个 embedding
  每 10 帧跑一次 YOLO11-pose
  → track["pose_samples"] 缓存 5 维体型比例签名（仅融合/自举，不参与身份投票）
  → track["gait_kpts"] 缓存最近 60 帧 COCO17 关键点（归一化到 [0,1]）

_check_crossings() 稳定侧翻转确认 → _create_event()
   ├─ 人脸投票（v4.5）
   │    候选 = 轨迹缓存样本 + 跨越瞬间补采 1 次
   │    逐个 match()（图库 = known_persons.face_embedding ∪ face_samples('face')）
   │    best-of-N：票数优先，平票比最高相似度
   │    ├─ 有票 → person_id=胜者; identity_source="face"; is_stranger=0
   │    └─ 无票 ↓
   ├─ ReID 身份投票（v4.6 兜底，出门背对/低头场景）
   │    轨迹 reid_samples[-30:] 逐个 match()，sim ≥ 阈值计票
   │    ├─ 有票 → person_id=胜者; identity_source="reid"; is_stranger=0
   │    └─ 无票 ↓
   ├─ Gait 步态投票（v4.16 兜底，时序关键点序列）
   │    当 gait_kpts ≥ 20 帧，提取 4096-dim gait embedding
   │    与 gait 图库（face_samples sample_type='gait'）match，sim ≥ 0.55 计票
   │    ├─ 有票 → person_id=胜者; identity_source="gait"; is_stranger=0
   │    └─ 无票 → person_id=None; is_stranger=1（"人员#tid"）
   ├─ person_db.insert_access_record(person_id, ...) → 实时事件
   └─ 高分自举（见 5.4）
```

**Pose 骨骼签名（v4.7/v4.16）**：从 COCO 17 关键点提取 5 维尺度不变体型比例，L2 归一化后余弦匹配。v4.16 起 **Pose 不再参与 person_id 判定**，仅作为融合分的一个低权重分量（当前权重已归零），也不反哺图库；其采集逻辑继续为步态关键点缓存服务。

**方向相关融合权重（v4.16）**：出门时人脸不可见概率高，ReID/Gait 权重上调，Pose 权重归零——
- `enter: door×0.55 + face×0.28 + reid×0.14 + gait×0.05 + pose×0.0`
- `exit:  door×0.55 + face×0.12 + reid×0.25 + gait×0.08 + pose×0.0`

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

四路自动来源，全部由**已确认身份提供标签**，不依赖门禁验证窗口：

```text
① auto_cross  跨越事件身份确认（face/reid/gait）
   → 人脸（仅人脸确认时）+ 轨迹 ReID（≤5条）+ Pose 签名（≤3条）立即入库
   → 步态样本：仅在 direction="enter" 且 identity_source="face" 时自举

② door_cam    DoorCapture 每 5s 抓拍，人脸 match ≥ 0.55
   → 门禁机正脸入库；同框按人脸框外扩估算人体区域
   → ReID 样本入库（裁剪高<160px 或宽<80px 时放弃）

③ door_verify 验证事件到达即触发门禁机 2s 正脸采样（质量最高）

④ gait_exit_candidate  出门步态候选人工关联
   → 每次出门若 gait_kpts ≥ 20 帧，保存人体截图 + gait embedding 到 data/gait_crops/
   → 前端「步态关联」页（/gait-link）选择已知人员绑定
   → 绑定后写入 face_samples(sample_type='gait')

统一入口 person_db.store_sample_dedup()：
  去重阈值 0.65（face/pose/gait；与主特征及已有样本比对）
           0.58（reid 专用，v4.18：拦同衣近重复帧，槽位覆盖更多穿着）
  自动来源配额：face ≤10 / reid ≤20 / gait ≤15 条/人
  淘汰排序：det_score DESC, id DESC（reid 自举存匹配分/中性0.5，v4.18 前恒 0）
  防污染护栏：所有 auto_cross 样本入库前检查 known_persons.face_embedding，
              无主脸特征人员的人脸/ReID/Pose/Gait 均不写入；
              ReID 样本若 match 到他人则丢弃。
→ face 样本入库后 invalidate_gallery()，下次 match 立即生效
```

**双阈值设计**：0.42 用于显示身份（match），0.55 才允许写入图库（harvest），防止误识别样本滚雪球污染图库。

**v4.9/v4.16 防污染护栏（自举拦截）**：
- `_harvest_track_samples()` / `_harvest_gait_sample()` 入库前强制检查 `known_persons.face_embedding`
- **无主脸特征人员**：拦截所有 `auto_cross` 样本（人脸/ReID/Pose/Gait 均不写入）
- **有主人脸人员**：正常自举人脸+ReID+Pose；步态仅在「正面进入且人脸已识别」时自举
- 设计意图：主人脸是人工确认的身份锚点，无锚点时不允许自动扩展，避免错误标注持续污染图库

### 5.5 person_id 全流程图

```text
员工首次录入(①②③) ──→ known_persons.id = person_id
                              │
        ┌─────────────────────┼──────────────────────┐
        ▼                     ▼                      ▼
  face_embedding         department=工号         face_samples
        │                     │    (face/reid/pose/gait from auto_cross/door_cam/
        │                     │     door_verify / gait-link 人工关联)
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
| `face_samples` | `person_id`、`embedding`、`sample_type`(face/reid/pose/gait)、`source`、`det_score` | 多样本图库 |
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
| 体征 | DELETE `/api/samples/<person_id>/<face\|reid\|gait>` | 按模态删除图库样本（v4.22，face 同时清主特征） |
| 步态 | GET `/api/gait/candidates`、GET `/api/gait/candidates/<id>/photo`、POST `/api/gait/associate` | 出门步态候选/关联 |
| 监督训练 | POST `/api/supervised/start|stop`、GET `/api/supervised/status|stream|samples`、`/api/supervised/samples/<id>/photo/<kind>`、POST `/api/supervised/associate` | NVR 回放识别+样本关联 |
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
7. **Git 仓库**：内部 Gitea（群辉 NAS）为日常推送目标——remote `gitea` = `ssh://git@192.168.0.200:223/dqz521/hik_control.git`（SSH 公钥已登记，分支 `通道识别` upstream 指向它，`git push` 直达）；GitHub `origin` 保留为备份。注意：QuickConnect 中继的 HTTPS 方式 git push 不稳定（401 重试后间歇 404），克隆/网页浏览没问题，推送一律走内网 SSH。
7. **步态模型依赖**：`backend/models/opengait/utils.py` 与 `einops` 为 SkeletonGait 推理必需；部署时需确认 `skeletongait_grew.pt`（~761MB）已上传。
