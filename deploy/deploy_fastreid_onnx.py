"""部署 FastReID ONNX 并切换模型。

1. 上传 sbs_r50_ibn.onnx 到远端
2. 修改 reid_recognizer.py 配置
3. 清空旧 ReID 样本（128维 → 2048维不兼容）
4. 重启后端
"""

import paramiko
from scp import SCPClient
import time
import os

HOST = "192.168.0.77"
USER = "root"
PWD = "aaaAAA111"
REMOTE_DIR = "/opt/hik_control"
PROJECT_DIR = r"C:\crestron\coding\hik_control"

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, username=USER, password=PWD, timeout=10)
scp = SCPClient(client.get_transport())

# 1. 上传 ONNX 模型
print("1/5 上传 ONNX 模型 (89.8MB)...")
scp.put(
    os.path.join(PROJECT_DIR, "backend", "models", "sbs_r50_ibn.onnx"),
    f"{REMOTE_DIR}/backend/models/sbs_r50_ibn.onnx",
)
print("   ONNX 上传完成")

# 2. 修改 reid_recognizer.py 配置
print("2/5 切换模型配置...")
_, stdout, _ = client.exec_command(
    f"sed -i 's/^MODEL_NAME = .*/MODEL_NAME = \"sbs_r50_ibn\"/' "
    f"{REMOTE_DIR}/backend/reid_recognizer.py"
)
_, stdout, _ = client.exec_command(
    f"grep 'MODEL_NAME' {REMOTE_DIR}/backend/reid_recognizer.py | head -1"
)
print("   配置:", stdout.read().decode().strip())

# 3. 清空旧 ReID 样本
print("3/5 清空旧 ReID 样本...")
_, stdout, _ = client.exec_command(
    f"cd {REMOTE_DIR}/backend && "
    ".venv/bin/python3 -c \""
    "import sqlite3; "
    "c=sqlite3.connect('data/personnel.db'); "
    "before=c.execute('SELECT COUNT(*) FROM face_samples WHERE sample_type=\\'reid\\'').fetchone()[0]; "
    "c.execute('DELETE FROM face_samples WHERE sample_type=\\'reid\\''); "
    "c.commit(); "
    "after=c.execute('SELECT COUNT(*) FROM face_samples WHERE sample_type=\\'reid\\'').fetchone()[0]; "
    "print(f'before={before} after={after}'); "
    "c.close()\""
)
print("   ", stdout.read().decode().strip())

# 4. 重启后端
print("4/5 重启后端...")
client.exec_command("pkill -9 -f 'python.*app.py' 2>/dev/null; sleep 2")
cmd = (
    f"cd {REMOTE_DIR}/backend && "
    "setsid .venv/bin/python3 app.py > /opt/hik_control/logs/backend.log 2>&1 &"
)
client.exec_command(cmd, timeout=10)
time.sleep(5)

# 5. 验证
print("5/5 验证...")
_, stdout, _ = client.exec_command("pgrep -f 'python.*app.py'")
pids = stdout.read().decode().strip()
print(f"   后端 PID: {pids or '未找到'}")

_, stdout, _ = client.exec_command("curl -s http://127.0.0.1:10110/api/health")
health = stdout.read().decode()[:150]
print(f"   健康检查: {health}")

print("\n=== ReID 启动日志 ===")
_, stdout, _ = client.exec_command("grep ReID /opt/hik_control/logs/backend.log | tail -3")
print(stdout.read().decode())

print("\n=== 模型文件 ===")
_, stdout, _ = client.exec_command("ls -lh /opt/hik_control/backend/models/")
print(stdout.read().decode())

scp.close()
client.close()
print("\n部署完成！")
