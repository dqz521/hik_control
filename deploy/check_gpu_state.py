import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

def run(cmd, t=30):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        return o.read().decode()
    except Exception as ex:
        return f"[timeout] {ex}"

print("=== GPU 进程 ===")
print(run("nvidia-smi --query-compute-apps=pid,used_memory --format=csv"))
print(run("nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader"))

print("\n=== 残留 python 测试进程 ===")
print(run("ps aux | grep 'face_recognizer' | grep -v grep | head -3"))
# 清理残留测试进程
print(run("pkill -9 -f 'face_recognizer' 2>/dev/null; echo cleaned"))
c.close()
