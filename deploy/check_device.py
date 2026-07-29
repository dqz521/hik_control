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

# 1. 检查 GPU 硬件
print("=== GPU 硬件 ===")
print(run("nvidia-smi 2>/dev/null | head -5 || echo 'NO_NVIDIA_GPU'"))
print(run("ls /dev/dri/ 2>/dev/null || echo 'NO_DRI'"))

# 2. 检查 torch CUDA 可用性
print("=== PyTorch CUDA ===")
print(run("cd /opt/hik_control/backend && .venv/bin/python3 -c \"import torch; print('cuda available:', torch.cuda.is_available()); print('device count:', torch.cuda.device_count())\""))

# 3. 检查 onnxruntime providers
print("=== onnxruntime providers ===")
print(run("cd /opt/hik_control/backend && .venv/bin/python3 -c \"import onnxruntime; print(onnxruntime.get_available_providers())\""))

# 4. 检查 YOLO 实际使用的设备
print("=== YOLO device ===")
print(run("cd /opt/hik_control/backend && .venv/bin/python3 -c \"from ultralytics import YOLO; m=YOLO('yolov8n.pt'); print('YOLO device:', m.device)\"", t=60))

c.close()
