import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

def run(cmd, t=30):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        out = o.read().decode()
        err = e.read().decode()
        return out + (("\n[err] " + err) if err.strip() else "")
    except Exception as ex:
        return f"[timeout] {ex}"

print("=== GPU 型号 ===")
print(run("nvidia-smi -L"))
print(run("nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv"))

print("\n=== 当前 torch 版本 ===")
print(run("cd /opt/hik_control/backend && .venv/bin/python3 -c \"import torch; print('torch', torch.__version__); print('cuda built:', torch.version.cuda)\""))

print("\n=== pip 当前包 ===")
print(run("cd /opt/hik_control/backend && .venv/bin/pip list 2>/dev/null | grep -iE 'torch|onnx|ultralytics|insightface'"))

print("\n=== CUDA 工具链 ===")
print(run("nvcc --version 2>/dev/null | tail -2 || echo 'NO_NVCC'"))
print(run("ls /usr/local/ | grep -i cuda || echo 'no /usr/local/cuda'"))

print("\n=== 磁盘空间 ===")
print(run("df -h /opt /root | tail -3"))

c.close()
