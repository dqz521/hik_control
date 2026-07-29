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

# torch 带的 nvidia 包
print("=== 已安装 nvidia pip 包 ===")
print(run("cd /opt/hik_control/backend && .venv/bin/pip list 2>/dev/null | grep -i nvidia"))

# 找 libcublasLt
print("\n=== 搜索 libcublasLt.so ===")
print(run("find /opt/hik_control/backend/.venv -name 'libcublasLt.so*' 2>/dev/null | head -5"))
print(run("find /opt/hik_control/backend/.venv -name 'libcudnn*.so*' 2>/dev/null | head -5"))

# torch lib 目录
print("\n=== torch/nvidia lib 目录 ===")
print(run("ls /opt/hik_control/backend/.venv/lib/python3.10/site-packages/nvidia/ 2>/dev/null"))
c.close()
