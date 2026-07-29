import paramiko, time
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

def run(cmd, t=60):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        out = o.read().decode()
        err = e.read().decode()
        return out + (("\n[err] " + err[-300:]) if err.strip() else "")
    except Exception as ex:
        return f"[timeout] {ex}"

# 创建启动脚本（自动设置 CUDA 库路径）
start_sh = """#!/bin/bash
cd /opt/hik_control/backend
SP=/opt/hik_control/backend/.venv/lib/python3.10/site-packages/nvidia
export LD_LIBRARY_PATH=$SP/cublas/lib:$SP/cudnn/lib:$SP/cuda_runtime/lib:$SP/cufft/lib:$SP/curand/lib:$SP/cusparse/lib:$SP/nvjitlink/lib:$SP/cuda_nvrtc/lib:$LD_LIBRARY_PATH
setsid .venv/bin/python3 app.py > /opt/hik_control/logs/backend.log 2>&1 &
echo "started pid $!"
"""

# 写入 start.sh
sftp = c.open_sftp()
with sftp.file("/opt/hik_control/start.sh", "w") as f:
    f.write(start_sh)
sftp.close()
run("chmod +x /opt/hik_control/start.sh")
print("✓ start.sh 已创建")

# 重启服务
run("pkill -9 -f 'python.*app.py'")
time.sleep(2)
print(run("bash /opt/hik_control/start.sh"))
print("等待启动 (20s, GPU 初始化较慢)...")
time.sleep(20)

print("Health:", "OK" if "ok" in run("curl -s http://127.0.0.1:10110/api/health") else "FAIL")
print("\n=== GPU 进程（应含 InsightFace）===")
print(run("nvidia-smi --query-compute-apps=pid,used_memory --format=csv"))
print(run("nvidia-smi --query-gpu=memory.used --format=csv,noheader"))
c.close()
