import paramiko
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

print("=== 磁盘空间 ===")
print(run("df -h / | tail -1"))

print("\n=== 当前 onnxruntime ===")
print(run("cd /opt/hik_control/backend && .venv/bin/pip show onnxruntime 2>/dev/null | grep -E 'Version|Location'"))

print("\n=== CUDA 库 ===")
print(run("ls /usr/local/cuda-12.8/lib64/libcudnn* 2>/dev/null | head -3 || echo 'no cudnn in cuda-12.8'"))
print(run("ldconfig -p 2>/dev/null | grep -i cudnn | head -3 || echo 'no system cudnn'"))

print("\n=== pip 缓存占用 ===")
print(run("du -sh ~/.cache/pip 2>/dev/null || echo 'no pip cache'"))
c.close()
