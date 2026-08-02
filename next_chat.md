# 下次对话上下文交接（2026-08-02 深夜）

> 本文档用于下次会话快速恢复上下文。最后更新：v4.22 之后。

## 1. 环境与部署

- **项目根**：`C:\crestron\coding\hik_control`（Windows 本机，无 torch；`py` 可用，`python` 命令在 Git Bash 中是坏的商店占位符）
- **生产服务器**：`root@192.168.0.77` / `aaaAAA111`，路径 `/opt/hik_control/`
  - 后端 venv：`/opt/hik_control/backend/.venv/bin/python3`
  - 启动：`bash /opt/hik_control/start.sh`（必须用它，设置 GPU LD_LIBRARY_PATH）
  - 日志：`/opt/hik_control/logs/backend.log`
  - DB：`/opt/hik_control/backend/data/personnel.db`（备份在同目录 `.bak_*`）
  - GPU：RTX 4060 Ti 8GB；torch 2.13、torchreid 0.2.5、onnxruntime-gpu 1.23.2
- **部署**：本机 `py deploy/sync_ct202.py`（后端文件清单在脚本内硬编码）→ 健康检查 `py deploy/check_dep.py`
- **快速上传单文件**：paramiko/scp 脚本模式见 `deploy/upload_labeled.py`
- **pkill 坑**：远程命令含进程名时 `pkill -f` 会自杀 ssh，必须用 `'[x]xx'` 括号写法
- **NVR**：192.168.0.29（admin/asdASD321），track 301=CH3 前台；回放 URL `rtsp://.../Streaming/tracks/301?starttime=YYYYMMDDTHHMMSSZ&endtime=...`，下载慢于实时（5 分钟片需 6-12 分钟），用 `timeout -s INT` 让 ffmpeg 优雅退出保 moov
- **GitHub 加速**：`https://gh-proxy.com/<原URL>`（直连 ~57KB/s，加速后 ~700KB/s）

## 2. 当前版本线（git 分支：通道识别）

| 版本 | 内容 |
|---|---|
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

1. **观察明天生产表现**：新 ReID 模型的自举积累、监督页关联流程、GPU 负载（YOLO-pose 全帧）
2. **步态微调**（条件：每人 ≥5 条序列后再启动）：
   - 收集：监督页回放每天顺手关联 2-3 人（卡片 gait n≥20 即可入库）
   - 先冻结 backbone 只调头部小试，用 eval 看同/跨人分布是否拉开；不承诺上限（俯视信号弱）
3. 可选优化：`pose_sample_interval` 若 GPU 吃紧可降 1→2；reid 阈值观察误识后可微调

## 7. 踩坑速查（详见 README「八、踩坑记录」11 条）

1. 换模型先做同图新旧 embedding 余弦校验（>0.999）
2. fastreid 输入 0-255；torchreid/其他模型各自核对
3. strict=False 加载时 missing/unexpected 键必须逐个解释
4. pip install -r requirements.txt 会把 onnxruntime-gpu 覆盖成 CPU 版
5. torch 2.x dynamo 导出 ONNX 拆外部权重文件，需合并
6. 第三方模型预处理必须逐行对齐官方（步态热力图事件）
7. 小数据训练先验证划分不泄漏、先跑官方基线对照

## 8. 本次会话关键产出文件

- 后端新增/改动：`supervised_training.py`、`skeleton_gait.py`（重写预处理）、`person_db.py`（reid 阈值/计数/删样本）、`person_tracker.py`（reid 质量分、pose 全帧、gait 阈值 0.97）、`app.py`（监督 API、samples 删除 API、werkzeug 日志抑制）
- 前端新增：`components/supervised-training/`；改版：`face-management`（体征管理）
- 文档：README（版本记录到 v4.22、微调管线文档、踩坑 11 条）、本文件
