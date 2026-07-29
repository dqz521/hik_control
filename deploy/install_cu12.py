import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

def run(cmd, t=600):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        out = o.read().decode()
        err = e.read().decode()
        return out + (("\n[err] " + err[-400:]) if err.strip() else "")
    except Exception as ex:
        return f"[timeout] {ex}"

# 安装 CUDA 12 nvidia 库（供 onnxruntime-gpu 使用，与 torch 的 cu13 共存）
print("=== 安装 nvidia cu12 库 ===")
print(run("cd /opt/hik_control/backend && .venv/bin/pip install "
    "nvidia-cublas-cu12 nvidia-cudnn-cu12 nvidia-cuda-runtime-cu12 "
    "nvidia-cufft-cu12 nvidia-curand-cu12 nvidia-cusparse-cu12 nvidia-nvjitlink-cu12 "
    "-i https://pypi.tuna.tsinghua.edu.cn/simple 2>&1 | tail -6", t=600))

# 找 cu12 库路径
print("\n=== cu12 库路径 ===")
print(run("find /opt/hik_control/backend/.venv -name 'libcublasLt.so.12*' 2>/dev/null | head -3"))
print(run("find /opt/hik_control/backend/.venv -path '*cu12*' -name 'libcudnn.so.9*' 2>/dev/null | head -3"))
print(run("ls -d /opt/hik_control/backend/.venv/lib/python3.10/site-packages/nvidia/*/lib 2>/dev/null"))

print("\n=== 磁盘 ===")
print(run("df -h / | tail -1"))
c.close()
