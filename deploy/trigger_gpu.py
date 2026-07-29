import paramiko, time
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

# 触发检测（让主循环跑 YOLO，detection/live 跑 InsightFace）
print("触发检测...")
for _ in range(5):
    run("curl -s http://127.0.0.1:10110/api/detection/live > /dev/null")
    run("curl -s http://127.0.0.1:10110/api/personnel/tracked > /dev/null")
    time.sleep(1)

print("等待模型加载 (15s)...")
time.sleep(15)

print("=== GPU 进程 ===")
print(run("nvidia-smi --query-compute-apps=pid,used_memory --format=csv"))
print(run("nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader"))

print("\n=== detection/live 返回 ===")
print(run("curl -s http://127.0.0.1:10110/api/detection/live")[:300])

print("\n=== 模型加载日志 ===")
print(run("grep -iE 'YOLOv8n|YOLO11n|FaceRec.*加载|cuda' /opt/hik_control/logs/backend.log | tail -8"))
c.close()
