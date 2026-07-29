import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

def run(cmd, t=300):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        out = o.read().decode()
        err = e.read().decode()
        return out + (("\n[err] " + err[-400:]) if err.strip() else "")
    except Exception as ex:
        return f"[timeout] {ex}"

# 1. 清理 pip 缓存
print("=== 清理 pip 缓存 ===")
print(run("rm -rf /root/.cache/pip && echo 'cache cleared'"))
print(run("df -h / | tail -1"))

# 2. 卸载 CPU 版 onnxruntime，安装 GPU 版
print("\n=== 安装 onnxruntime-gpu 1.23.2 ===")
print(run("cd /opt/hik_control/backend && .venv/bin/pip uninstall -y onnxruntime 2>&1 | tail -2", t=120))
print(run("cd /opt/hik_control/backend && .venv/bin/pip install onnxruntime-gpu==1.23.2 -i https://pypi.tuna.tsinghua.edu.cn/simple 2>&1 | tail -8", t=600))

# 3. 验证 CUDAExecutionProvider
print("\n=== 验证 providers ===")
print(run("cd /opt/hik_control/backend && .venv/bin/python3 -c \"import onnxruntime; print(onnxruntime.get_available_providers())\"", t=60))

print("\n=== 磁盘 ===")
print(run("df -h / | tail -1"))
c.close()
