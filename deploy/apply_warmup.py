# -*- coding: utf-8 -*-
"""部署 CUDA 启动预热保护：上传 warmup_cuda.sh + 改 hik_control.service + 重启验证"""
import sys
import time
import paramiko

HOST = "192.168.0.77"
UNIT = "/etc/systemd/system/hik_control.service"
LOCAL_SH = r"C:\crestron\coding\hik_control\deploy\warmup_cuda.sh"
REMOTE_SH = "/opt/hik_control/warmup_cuda.sh"

sys.stdout.reconfigure(encoding="utf-8")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(HOST, username="root", timeout=10, allow_agent=True, look_for_keys=True)


def run(cmd, timeout=60):
    stdin, stdout, stderr = ssh.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode(errors="replace").strip()
    err = stderr.read().decode(errors="replace").strip()
    return out, err


# 1) 上传预热脚本
sftp = ssh.open_sftp()
sftp.put(LOCAL_SH, REMOTE_SH)
sftp.chmod(REMOTE_SH, 0o755)
print("[1] warmup_cuda.sh 已上传 →", REMOTE_SH)

# 2) 备份并修改 service 单元
run(f"cp {UNIT} {UNIT}.bak_warmup")
unit_text = sftp.open(UNIT).read().decode()
if "warmup_cuda.sh" in unit_text:
    print("[2] 单元已含预热配置，跳过修改")
else:
    new_unit = unit_text.replace(
        "ExecStart=/opt/hik_control/backend/.venv/bin/python3 app.py",
        f"ExecStartPre=-/bin/bash {REMOTE_SH}\n"
        "ExecStart=/opt/hik_control/backend/.venv/bin/python3 app.py",
    )
    if "TimeoutStartSec" not in new_unit:
        new_unit = new_unit.replace("RestartSec=10", "RestartSec=10\nTimeoutStartSec=240")
    assert "ExecStartPre" in new_unit, "ExecStartPre 插入失败"
    with sftp.open(UNIT, "w") as f:
        f.write(new_unit)
    print("[2] 单元已更新（备份 .bak_warmup）")
sftp.close()

out, _ = run(f"cat {UNIT}")
print("----- 当前单元 -----")
print(out)

# 3) daemon-reload + 重启（重启期间门禁识别短暂离线）
out, err = run("systemctl daemon-reload && systemctl restart hik_control && echo RESTART_OK")
print(f"\n[3] 重启: {out} {err}")

# 4) 等待启动并验证
print("[4] 等待 60s 让模型加载...")
time.sleep(60)
out, _ = run("systemctl is-active hik_control")
print("  服务状态:", out)
out, _ = run("tail -n 25 /opt/hik_control/logs/backend.log | grep -E 'warmup|模型加载|启动'")
print("  启动日志:")
print("  " + out.replace("\n", "\n  "))
out, _ = run("nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader")
print("  容器内 GPU:", out)

ssh.close()

# 5) 宿主侧看进程级显存
ssh2 = paramiko.SSHClient()
ssh2.set_missing_host_key_policy(paramiko.AutoAddPolicy())
try:
    ssh2.connect("192.168.1.3", username="root", timeout=10,
                 allow_agent=True, look_for_keys=True)
except Exception:
    ssh2.connect("192.168.1.3", username="root", password="aaaAAA111", timeout=10,
                 allow_agent=False, look_for_keys=False)
stdin, stdout, stderr = ssh2.exec_command("nvidia-smi --query-compute-apps=pid,used_memory --format=csv", timeout=30)
print("\n[5] 宿主侧 GPU 进程:")
print(stdout.read().decode(errors="replace").strip())
stdin, stdout, stderr = ssh2.exec_command("uptime", timeout=30)
print("  宿主负载:", stdout.read().decode().strip())
ssh2.close()
