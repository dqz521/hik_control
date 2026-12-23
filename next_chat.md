# 下次对话上下文交接（2026-12-23 中午）

> 本文档用于下次会话快速恢复上下文。最后更新：**v4.30**（帧率暴跌/开门截图抓不到人 — 慢 SQL 修复，已部署验证）+ 服务器 IP 变更至 **192.168.0.95**。

## 0a. 本次会话（12-23 中午）新增事实

- **服务器换了 IP**：旧 `192.168.0.77` 已不可达，现在是 **`root@192.168.0.95`**（hostname `hik-gpu`，Ubuntu 22.04.5，6 核 / 12GB / RTX 4060 Ti 8GB），SSH 仍走本机 `~/.ssh/id_rsa` 密钥（密码方式已失效）。服务文档/旧脚本里出现的 `.77` 都要按 `.95` 替换
- **本机 git 仓库落后于线上**：线上代码比本地仓库新（多了 `backend/hik_isapi.py` 的 `HikISAPIClient`、`face_recognizer.runtime_info`、`perform_door_action` 统一开门/关门/WebSocket 等）。**已在本次提交里把线上基线整份同步回本地仓库**，后续改动请先 `deploy/` 下载对账，别再拿旧本地文件直接覆盖
- **帧率暴跌 + 开门截图抓不到人（v4.30 已修复并部署）**：本次根因**不是** 08-12 的 GPU 冷启动回退 CPU（`[warmup] CUDA ready (attempt 1)`、四模型 `cuda:0`/`CUDAExecutionProvider` 全程正常、显存 1.8~2.5GB），而是 **SQLite 慢查询把帧处理线程拖死**：
  - `rtsp_process_loop` 每帧顺序调 `overlay_hud() → person_db.get_inside_count() → get_currently_inside()`，该 SQL 用相关子查询 + `NOT EXISTS`，在 `access_records` 9946 行（陌生人 `person_id IS NULL` 3354 行）下单次 **1.44~1.47s** → 处理线程 ~1.5s/帧（≈0.7fps），GPU 利用率长期 0~2%，于是开门瞬间快照抓不到人（10:53~11:22 的 `open_*.jpg` 全 person=0）
  - 另有一处：每帧无条件对 1440p 帧 `cv2.imencode(q=85)`（实测 ~31ms/帧），只为给开门截图用
  - **修复 1**：`get_currently_inside()` 改窗口函数 `ROW_NUMBER() OVER (PARTITION BY COALESCE(person_id, person_name||'_stranger') ORDER BY id DESC)` 取每组最大 id、保留 `direction='enter'`；逐 id 校验与旧实现完全一致（1401 行差集 0），耗时 **1.47s → 0.014s**（~100x）
  - **修复 2**：`overlay_hud` 的 INSIDE 人数加 5s TTL 缓存（`_get_inside_count_cached`），不再每帧查库
  - **修复 3**：`rtsp_process_loop` 去掉每帧 raw JPEG 编码；`record_door_event(frame)` 改为**开门边沿**才即时编码当前原始帧（此时 frame 尚未叠加 HUD/人体框），`rtsp_raw_jpeg` 标废弃
  - **部署**（`py deploy/deploy_v430.py`，11:31:45 重启 MainPID=278109）验证：`/api/camera/live` 20s 内 361 次更新 **≈18fps**（修复前 ~0.7fps）；`/api/personnel/inside` 1.46s → **0.023s**；新开门快照 `open_20261223_113254.jpg` YOLO 检出 person=1 (conf 0.90) 且 ReID body crop 正常生成；`/api/health` device=cuda
  - **排查工具**：容器内已装 `py-spy`（`/opt/hik_control/backend/.venv/bin/py-spy dump --pid <pid>` 后 grep `rtsp_process_loop` 栈段，不支持 `--thread-id`）；`/proc/<pid>/task/*/stat` 线程 CPU 采样可定位 100% CPU 的线程
  - 历史误判提醒：日志里 `AssertionError: write() before start_response`（Werkzeug，MJPEG/Socket.IO 客户端断开）与 ONNX `pthread_setaffinity_np failed` 都是既有无害噪音，别当成故障
- **待查的独立问题（非本次修复范围）**：门禁设备 **`192.168.1.110` ISAPI HTTP 8s 超时**（`[HIK] deviceInfo 检查失败 => curl 错误 28`、`/api/health` 里 `door_device.connected=false`、`/api/door/verifications` `listener_connected:false`），但 ping 正常、RTSP 554 取流正常、`[DoorCap] connected=true`。**手动开门/关门、设备验证轮询会失败**，需单独排查（设备端 HTTP 服务/端口/Digest 认证/防火墙？）

## 0. 历史会话（08-12 晚上）新增事实

- **GPU 掉 CPU 事故（已修复 + 加启动预热保护）**：8-11 宿主异常掉电重启后，容器每次**冷启动的第一个 CUDA 客户端初始化必失败**（torch `CUDA unknown error`）→ YOLO/pose/ReID 全回退 CPU → 主码流掉帧 + 开门截图抓不到人 + 容器 load 10+（6 核）。8-12 14:40 有人从 PVE 控制台手动 vzreboot 了 202（`root@pam`，14:38 还开过 203 console），又踩中同一个坑
  - 判断依据：历次启动日志 YOLO 从 `(cuda:0)` 变 `(cpu)`（8-11 16:55 冷启动首次出现）；nvidia-smi 显存 9MiB 无进程；宿主 93% 空闲、内存 17GB 富余——**不是宿主资源问题**
  - 背景：宿主驱动 7-20 用 .run 从 535 升到 **595.84**，容器内仍残留 535 用户态工具（nvidia-smi/persistenced），开机刷 `NVRM: API mismatch (535 vs 595)`；8-01 那次停电（`last` 标 crash）后 GPU 一切正常，8-11 掉电重启后才开始翻车
- **修复**：`hik_control.service` 加 `ExecStartPre=-/bin/bash /opt/hik_control/warmup_cuda.sh`（全新 python 进程重试 CUDA 初始化 6 次×5s，超时不阻塞启动）+ `TimeoutStartSec=240`，原单元备份 `/etc/systemd/system/hik_control.service.bak_warmup`；本机 `deploy/warmup_cuda.sh` + `deploy/apply_warmup.py`（幂等，可重跑）。重启后验证：`[warmup] CUDA ready (attempt 1)`、四模型全 `(cuda:0)`/`(CUDAExecutionProvider)`、显存 1701MiB、load 回落
- **SSH 变更**：202 的 root 密码 `aaaAAA111` **已失效**，SSH 改走本机 `~/.ssh` 密钥（paramiko `look_for_keys=True`）；PVE 宿主 192.168.1.3 root 仍用密码 `aaaAAA111`（本机密钥未登记）
- **环境变化（08-12 现状）**：CT 200 (Ollama)/201 (Dify) 已停机；新增 **CT 203 (ragflow)** 运行中；202 容器内还跑着 **open_webui (:8080)**；宿主 GPU 现仅 202 使用
- **待办遗留**：① 清理容器内 535 遗留 nvidia 工具/nvidia-persistenced（API mismatch 噪音源，进一步降冷启动失败率）② 8-11 掉电前宿主刷 `CIFS STATUS_LOGON_FAILURE`——确认 v4.28 每日归档（`\\192.168.0.200\ai_agent\hik_archive\`，ai_reader）是否仍成功（看 `deploy/archive_backup.log`）

## 0b. 历史会话（08-06 下午）新增事实

- v4.29 已部署：门禁候选抓拍照片每日清理（`door_capture.py` 启动+每小时清理 `data/captures/cap_*` 超 24h 旧照，剔除失效候选人防裂图）；门禁取流页候选人网格滚动修复（根因 `.candidate-grid` 缺 `min-height:0`，flex 子项被内容撑高 overflow 失效）+ 青色细滚动条；ReID 关联页 `.crop-grid` 限高 `calc(100vh-150px)` 内部滚动 + 紫色细滚动条
- **Git 改推公司内部 Gitea**：群辉 NAS（192.168.0.200）Gitea 1.27.1，仓库 `dqz521/hik_control`（私有，已建）；remote `gitea` = `ssh://git@192.168.0.200:223/dqz521/hik_control.git`，本机 `~/.ssh/id_rsa.pub` 已登记（win-52dqz）；`通道识别` upstream 已指向 gitea，`git push` 直达；三分支（通道识别/main/9画面+回放乱了版）已全推。**QuickConnect HTTPS 方式 push 不稳定（401 重试后间歇 404），推送只走内网 SSH**；连接细节见 `C:\crestron\coding\gittea\Gitea连接指南.md`
- **待观察**：日志 `[DoorCap] 候选照片清理:` 每日清理效果（首跑已打印 1 次）；页面滚动条需 Ctrl+F5 强刷确认
- 上一会话遗留仍有效：v4.25.3 sticky 缓存需 Ctrl+F5；reid 样本无时间老化、淘汰只看 det_score；翻译器方案见 `残差翻译器9月30日部署.md`；pose 采集条件 bug（`% pose_sample_interval == 3` 恒假）未修，启用步态微调前必须处理

## 1. 环境与部署

- **项目根**：`C:\crestron\coding\hik_control`（Windows 本机，无 torch；`py` 可用，`python` 命令在 Git Bash 中是坏的商店占位符）
- **生产服务器**：`root@192.168.0.95`（hostname `hik-gpu`，**2026-12 由 `192.168.0.77` 变更而来**，`.77` 已不可达），**root 密码方式已失效，SSH 走本机 `C:\Users\52dqz\.ssh\id_rsa` 密钥**（`look_for_keys=True` / paramiko `key_filename`），路径 `/opt/hik_control/`
  - 后端 venv：`/opt/hik_control/backend/.venv/bin/python3`
  - 启动：已由 systemd 托管（见下方部署节），`start.sh` 仅由 service 单元内部调用，勿手动执行
  - 日志：`/opt/hik_control/logs/backend.log`
  - DB：`/opt/hik_control/backend/data/personnel.db`（备份在同目录 `.bak_*`）
  - GPU：RTX 4060 Ti 8GB；torch 2.13、torchreid 0.2.5、onnxruntime-gpu 1.23.2
  - **GPU 环境（08-12）**：宿主 PVE 192.168.1.3 驱动 595.84（7-20 .run 升级），容器残留 535 用户态工具待清理；**冷启动 CUDA 首客户端必失败坑**，已加 `ExecStartPre` 预热脚本 `warmup_cuda.sh` 兜底（详见第 0 节）
- **部署**：本机 `py deploy/sync_ct202.py`（后端文件清单在脚本内硬编码）→ 健康检查 `py deploy/check_dep.py`
  - **重启已改 systemd（v4.24）**：`systemctl restart hik_control`。服务单元 `/etc/systemd/system/hik_control.service`（Restart=always 看门狗，日志 append 到 backend.log，ExecStartPre 带 CUDA 预热，TimeoutStartSec=240）。**不要再用 pkill+start.sh**——会与 systemd 自动重启竞争产生双实例抢 10110 端口
  - **容器重启后必须验证 GPU 恢复**：日志有 `[warmup] CUDA ready` + 各模型 `(cuda:0)`/`(CUDAExecutionProvider)`，nvidia-smi 显存 ≥1.7GB；只 systemctl 重启服务（不重启容器）无此风险
  - stdout 有块缓冲（systemd 未设 PYTHONUNBUFFERED），日志打印会延迟几分钟出现，功能不受影响
- **快速上传单文件**：paramiko/scp 脚本模式见 `deploy/upload_labeled.py`
- **pkill 坑**：远程命令含进程名时 `pkill -f` 会自杀 ssh，必须用 `'[x]xx'` 括号写法
- **NVR**：192.168.0.29（admin/asdASD321），track 301=CH3 前台；回放 URL `rtsp://.../Streaming/tracks/301?starttime=YYYYMMDDTHHMMSSZ&endtime=...`，下载慢于实时（5 分钟片需 6-12 分钟），用 `timeout -s INT` 让 ffmpeg 优雅退出保 moov
- **GitHub 加速**：`https://gh-proxy.com/<原URL>`（直连 ~57KB/s，加速后 ~700KB/s）

## 2. 当前版本线（git 分支：通道识别，remote gitea=内网 SSH 推送）

| 版本 | 内容 |
|---|---|
| **v4.30** | **修帧率暴跌/开门截图抓不到人（慢 SQL 拖死帧处理线程，12-23）**：`get_currently_inside()` 改窗口函数（1.47s→0.014s）、`overlay_hud` INSIDE 人数 5s TTL 缓存、去掉每帧 raw JPEG 编码改开门边沿按需编码；同步线上基线（`hik_isapi.py`、`runtime_info`、`perform_door_action`）。详见第 0a 节。**遗留**：门禁设备 `192.168.1.110` ISAPI HTTP 8s 超时未解 |
| (08-12 ops) | **GPU 冷启动预热保护**：`hik_control.service` 加 `ExecStartPre=/opt/hik_control/warmup_cuda.sh`（新进程重试 CUDA 初始化 6 次）+ `TimeoutStartSec=240`，治 8-11 掉电后冷启动 CUDA 首客户端必失败、推理全回退 CPU 的坑；详见第 0 节 |
| v4.29 | **候选照片每日清理 + 页面滚动条**：门禁候选抓拍 `data/captures/cap_*` 超 24h 自动删（启动+每小时，同步剔除失效候选人）；候选人网格滚动修复（`.candidate-grid` 补 `min-height:0`）；ReID 关联页 `.crop-grid` 限高内部滚动；两处细滚动条样式 |
| v4.28 | **photo_path 回链 + SMB 每日归档**：associate 接口与跨越自举的 reid 样本写 photo_path（自举存 `data/reid_samples/cross_*`，上限 20w；reid_crops 上限同步提到 20w）；`deploy/archive_backup.py` 每天 03:00（任务计划 `hik_archive_backup`）把 DB 全量+reid 向量增量 npz+照片增量归档到 `\\192.168.0.200\ai_agent\hik_archive\`（ai_reader），增量状态 `deploy/archive_state.json`。季节数据集用法见 `按季节收集模型+微调模式实施方案.md`。**待观察**：真实跨越后 data/reid_samples 是否落图、face_samples.photo_path 是否写入 |
| v4.26 | **ReID 加权投票+复审改判**：票数制→全窗口（80 条）加权制（Σ sim 高者胜，`_reid_weighted_vote` 跨越/回溯共用）；回溯 watch 扩到 reid 来源事件（`stranger_pending` 记录含 person_id/flip_pid/flip_count），挑战者总分≥现身份×1.15 且+0.3、连续 2 轮领先才改判（`_review_reid_record`→`_apply_retro_identity`）；人脸来源事件不挂复审。**待观察**：真实改判案例（日志 `回溯改判: A->B total=x vs y`）、加权制下出门误识率变化 |
| v4.27 | **正背配对数据集开工**：reid 自举样本来源按方向标注 `auto_cross_enter`/`auto_cross_exit`（跨越+回溯两处自举都标，face/pose/gait 不变）；`person_db.py` 配额判定改 startswith 兼容；`reid_crops` 磁盘上限 1k→1w。目的：攒残差翻译器（正面 emb→背面 emb）训练配对集，**完整部署方案见 `残差翻译器9月30日部署.md`**，预定样本攒够（配对组≥500、覆盖≥12 人，约 9 月底）后按该文档开工 |
| v4.25.3 | **sticky 视频修复**（v4.25.1~3）：`.dashboard` 原规则有 `height:100%` + `max-height:calc(100vh-130px)`，grid 被锁死在首屏高，sticky 视频滚一屏后随 grid 滚走（用户看到"只剩下半截"）。修复=末尾追加覆盖 `height:auto;min-height:100%;max-height:none`。已用 Playwright 无头浏览器滚动 284px 实测：`.panel-left` 钉在视口 y=109 不动。主滚动容器是 `main.main-content`（不是 window） |
| v4.25 | **头像人体框回退**（人脸失败用 cross_body_* 全身裁剪，已上线验证：exit 记录 reid 0.766 + 人体照）；识别记录滚动 30 条（cap 10→30）；开门记录 30 条 + 3s 轮询；视频面板 sticky；**主画面人体框 F/R 大字身份行**（PIL 文泉驿中文渲染，best_sim 无阈值新方法在 face/reid_recognizer，达阈值绿/未达橙，每 15 帧刷新）。注意：`door-control.component.css` 是 GBK/NEL 编码，Edit 工具不可写，样式改动一律在文件末尾追加纯 ASCII 覆盖规则 |
| v4.24 | **陌生人宽限回溯**：陌生人事件挂 `track["stranger_pending"]`，每 5 帧纯缓存重试（人脸投票≥0.42 / ReID 按方向 0.65/0.55），命中即 `update_access_record_identity` + 改卡片事件对象 + 高分自举；硬上限 60s，随 track 删除结束。track_timeout 2→3s。卡片 fusion/source/score 冻结。**发现并治理 systemd/start.sh 双管冲突**：hik_control.service 看门狗每 ~35s 抢启导致 Address already in use 刷屏，部署脚本重启改 `systemctl restart hik_control`。**待观察**：等真实陌生人跨越验证 `回溯定身份` 打印与 is_stranger 1→0 修正 |
| v4.23 | **修复面板主码流卡顿**：RTSP 读取/处理双线程拆分（`rtsp_reader_loop` 全速排空 socket 只留最新帧，`rtsp_process_loop` 追不上丢帧）。根因：单线程 1440p 双路 JPEG 编码+检测 66ms/帧 > 40ms 预算 → UDP 丢包花屏、每 ~3 分钟断流重连。**附带发现：v4.20 全帧 pose 采集因 `frame_count % pose_sample_interval == 3`（interval=1 恒假）从未生效，线上 gait 关键点采集实际一直停用**，启用前需先修这个条件（如改 `== 0`）并重新评估处理线程负载 |
| v4.17 | **ReID 微调模型上线**：现网 sbs_r50_ibn.onnx 是坏件（与真模型 cos≈-0.09），替换为官方权重+351 张人工标注微调版（同事件 rank-1 10.9%→78.3%，闭集 84.3%） |
| v4.18 | ReID 图库治理：去重阈值独立 0.65→0.58；reid 自举存真实质量分 |
| v4.19 | 新增「监督训练」页 `/supervised`：NVR 回放直读+三模态大字标注+样本关联；抑制 Werkzeug GET 日志 |
| v4.20 | 步态关键点全帧采集（官方 all_ordered 全帧率） |
| v4.21 | **步态预处理重写为 OpenGait 官方 skeleton map 管线**，修复特征坍缩；gait 身份阈值 0.55→0.97 |
| v4.22 | 人脸管理改「体征管理」：三模态样本计数 + DELETE /api/samples/<pid>/<type> |

## 3. 模型状态（重要）

### ReID（主力，健康）
- 生产模型：`backend/models/sbs_r50_ibn.onnx` = 微调版 `ps_bb5e5_e120`（person 级，heads lr 1e-3 / backbone 5e-5，120 epoch）
- 指标：闭集 rank-1 84.3%，**同事件 rank-1 78.3%**（cos: 同事件 0.604 / 同人跨事件 0.483 / 跨人 0.409）
- 阈值：`MATCH_THRESHOLD=0.55`（生产 match）；投票阈值进门 0.65 / 出门 0.55
- **局限**：跨天换装不可靠（0.483<0.55），跨天身份靠 face+门禁事件；图库当前只有几条样本（8 条 reid），明天随 face 确认自举积累
- 备份：服务器 `sbs_r50_ibn.onnx.broken_bak`（坏件）、`models/market_sbs_R50-ibn.pth`（官方权重 287MB）

### 步态（弱，阈值已静音到 0.97）
- `backend/skeleton_gait.py` 已重写为官方预处理（KNN 补齐→髋部居中+身高缩放→sigma=8 骨/关节双通道→对齐裁剪）
- 实测：**同人 0.89-0.985 vs 跨人 0.93-0.95 仍重叠**——高位俯视下步态信号物理性弱
- 图库 6 条旧坏样本已删（v4.21 前坏预处理产物）
- **注意**：v4.20 起线上 pose/gait 关键点采集因取模条件 bug 实际未运行（v4.23 已记录），图库只能靠监督页关联积累
- **待办**：攒数据后微调（见第 6 节）

### 人脸（稳定主力）
- InsightFace buffalo_l，阈值 0.42，图库 60 样本

## 4. 训练管线（全部在服务器跑，脚本在本机 training/ 同步到 /opt/hik_control/training/）

- `train_sbs_finetune.py`：SBS 微调（--class-mode person/event、--lr-backbone、--freeze-backbone、--cls-layer Linear）
- `eval_reid.py`：统一评估（闭集 rank/mAP + 事件级分解 + 阈值分析 + 开集 FAR），同一划分 seed=42
- `sweep_sbs.sh`：扫参串行跑；`export_sbs_onnx.py`：导出单文件 ONNX（内置 cos>0.999 校验）
- `annotate_video_reid.py`：NVR 录像标注验收视频
- 评估结果存档：本机 `training/results/`、服务器 `finetune_data/sbs_runs/_eval/`
- **关键环境事实**：fastreid 输入 0-255（pixel_mean=[123.7,116.3,103.5]）；fastreid 源码在 `/opt/fast-reid`；官方 ckpt 需 remap `heads.bnneck.*`→`heads.bottleneck.0.*`；`losses()` 需要 `with EventStorage():`

## 5. 数据现状

- 标注集：本机 `training/label_data/person_*/body/`（29 人 351 张）↔ 服务器 `finetune_data/labeled_reid/`
- DB 图库：face 60 / reid 8 / gait 0 / pose 12（reid、gait 待自然积累+监督页人工关联）
- `manual_body*` 干扰集约 1.1 万张（注意：含已知人员未标注照片，开集 FAR 会被高估）

## 6. 待办与方向（优先级排序）

1. **观察 v4.23 后生产表现**：面板卡顿应已消除（重启后 6 分钟 0 断流 0 解码错误，MJPEG ~20fps）；ReID 自举积累、监督页关联流程
2. **步态微调**（条件：每人 ≥5 条序列后再启动；启用前必须先修 pose 采集条件 bug，见 v4.23）：
   - 收集：监督页回放每天顺手关联 2-3 人（卡片 gait n≥20 即可入库）
   - 先冻结 backbone 只调头部小试，用 eval 看同/跨人分布是否拉开；不承诺上限（俯视信号弱）
3. 可选优化：`pose_sample_interval` 若 GPU 吃紧可降 1→2；reid 阈值观察误识后可微调
4. **清理容器内 535 遗留 nvidia 工具/nvidia-persistenced**（08-12 排查遗留）：开机 `NVRM API mismatch` 噪音源，清理后可进一步降低冷启动 CUDA 失败概率
5. **确认宿主→NAS 的 SMB 凭据**（08-12 排查遗留）：8-11 掉电前宿主刷 `CIFS STATUS_LOGON_FAILURE`，检查 `deploy/archive_backup.log` 确认 v4.28 每日归档是否仍正常

## 7. 踩坑速查（详见 README「八、踩坑记录」11 条）

1. 换模型先做同图新旧 embedding 余弦校验（>0.999）
2. fastreid 输入 0-255；torchreid/其他模型各自核对
3. strict=False 加载时 missing/unexpected 键必须逐个解释
4. pip install -r requirements.txt 会把 onnxruntime-gpu 覆盖成 CPU 版
5. torch 2.x dynamo 导出 ONNX 拆外部权重文件，需合并
6. 第三方模型预处理必须逐行对齐官方（步态热力图事件）
7. 小数据训练先验证划分不泄漏、先跑官方基线对照
8. **LXC 冷启动 CUDA 首客户端必失败**（08-12 发现，8-11 掉电后必现）：服务启动即回退 CPU，主码流掉帧+抓不到人。已用 `ExecStartPre` 预热脚本兜底；容器重启后按第 1 节方法验证 GPU 恢复。若日志仍见 `(cpu)`，手动再 `systemctl restart hik_control` 一次即可（新进程初始化正常）

## 8. 本次会话关键产出文件

- **08-12 会话**：`deploy/warmup_cuda.sh`（CUDA 冷启动预热，服务器 `/opt/hik_control/warmup_cuda.sh`）、`deploy/apply_warmup.py`（幂等部署脚本）、`deploy/diag_perf.py`（宿主+容器一键诊断，只读）；服务单元改动见第 0 节，备份 `.bak_warmup`
- 后端改动：`backend/door_capture.py`（`_cleanup_old_captures` 每日清理 cap_* 超 24h + 剔除失效候选人，`start()`/取流主循环挂钩）
- 前端改动：`door-stream.component.css`（candidate-grid min-height:0 + 滚动条）、`reid-link.component.css`（crop-grid 限高滚动 + 滚动条）
- Git：Gitea 仓库 `dqz521/hik_control` 建立、SSH remote 配置、公钥登记（无新增文件，纯配置）
- 文档：README 版本记录 v4.29 + 运行注意事项第 7 条（Git 仓库说明）、本文件
