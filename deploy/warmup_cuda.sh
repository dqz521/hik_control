#!/bin/bash
# hik_control 启动预热（ExecStartPre）
# 背景：LXC 冷启动后第一个 CUDA 客户端初始化会失败（宿主驱动 595.84 + 容器遗留 535 用户态，
# 掉电重启后必现，表现为 torch "CUDA unknown error" → 全量回退 CPU，主码流掉帧）。
# 对策：用全新 python 进程重试 CUDA 初始化——第一个进程失败后，后续进程即可正常初始化。
# 超时不阻塞服务启动（降级 CPU 模式，由 systemd 正常拉起）。
PY=/opt/hik_control/backend/.venv/bin/python3
for i in $(seq 1 6); do
    if "$PY" -c "import torch; torch.cuda.init(); torch.zeros(1, device='cuda'); print('[warmup] CUDA ready (attempt $i): ' + torch.cuda.get_device_name(0))" 2>/dev/null; then
        exit 0
    fi
    echo "[warmup] attempt $i: CUDA not ready, retry in 5s"
    sleep 5
done
echo "[warmup] CUDA unavailable after 6 attempts, service will start on CPU fallback"
exit 0
