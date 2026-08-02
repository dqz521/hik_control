"""部署 OpenGait + SkeletonGait 到远端"""
import paramiko, time, os
from scp import SCPClient

HOST = "192.168.0.77"
USER = "root"
PWD = "aaaAAA111"
REMOTE = "/opt/hik_control/backend"

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, username=USER, password=PWD, timeout=20)
scp = SCPClient(c.get_transport())

local = r"C:\crestron\coding\hik_control\backend\models"

# 上传模型代码
c.exec_command(f"mkdir -p {REMOTE}/models/opengait")
for f in ["deepgaitv2.py", "base_model.py", "basic_blocks.py"]:
    src = os.path.join(local, "opengait", f)
    if os.path.isfile(src):
        scp.put(src, f"{REMOTE}/models/opengait/{f}")
        print(f"  {f} ✓")

# 上传权重 (761MB, 比较大)
print("Uploading model weights (761MB)...")
scp.put(
    os.path.join(local, "skeletongait_grew.pt"),
    f"{REMOTE}/models/skeletongait_grew.pt"
)
print("  weights ✓")

c.close()
print("Done")
