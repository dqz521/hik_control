import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

def run(cmd, t=60):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        return o.read().decode()
    except Exception as ex:
        return f"[timeout] {ex}"

# GPU 进程和内存
print("=== nvidia-smi 进程 ===")
print(run("nvidia-smi --query-compute-apps=pid,used_memory --format=csv 2>/dev/null"))
print(run("nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader"))

# 直接测试 tracker 的 YOLO 设备
print("\n=== 直接测试 PersonTracker YOLO device ===")
print(run("cd /opt/hik_control/backend && .venv/bin/python3 -c \"from person_tracker import PersonTracker, _pick_device; print('pick_device:', _pick_device()); t=PersonTracker(); t._ensure_yolo(); print('yolo device:', t._yolo.device); t._ensure_yolo_pose(); print('pose device:', t._yolo_pose.device)\"", t=90))
c.close()
