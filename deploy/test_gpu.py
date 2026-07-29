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
        return out + (("\n[err] " + err[-500:]) if err.strip() else "")
    except Exception as ex:
        return f"[timeout] {ex}"

# 1. 测试 torch GPU 计算
print("=== torch GPU 计算测试 ===")
print(run("cd /opt/hik_control/backend && .venv/bin/python3 -c \"import torch; x=torch.randn(1000,1000).cuda(); y=(x@x).sum(); print('GPU compute OK:', y.item() is not None); print('device:', x.device)\""))

# 2. 测试 YOLO 强制 GPU 推理
print("\n=== YOLO 强制 device=0 测试 ===")
print(run("cd /opt/hik_control/backend && .venv/bin/python3 -c \"from ultralytics import YOLO; import numpy as np; m=YOLO('yolov8n.pt'); m.to('cuda'); print('model device:', m.device); r=m(np.zeros((640,640,3),dtype=np.uint8), verbose=False); print('inference OK on GPU')\"", t=90))

c.close()
