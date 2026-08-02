"""在远端服务器上下载 OSNet x1.0 并尝试 FastReID ONNX 导出。

步骤：
1. 下载 OSNet x1.0 预训练权重（torchreid）
2. 保存到 /opt/hik_control/backend/models/
3. 如果 GitHub 可达，尝试克隆 FastReID 并导出 ONNX
"""

import paramiko

HOST = "192.168.0.77"
USER = "root"
PWD = "aaaAAA111"

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, username=USER, password=PWD, timeout=10)

# 步骤 1: 下载 OSNet x1.0 权重
print("=== 步骤 1: 下载 OSNet x1.0 ===")
cmd = (
    "cd /opt/hik_control/backend && "
    ".venv/bin/python3 -c \""
    "import torchreid; "
    "m = torchreid.models.build_model('osnet_x1_0', num_classes=1000, pretrained=True); "
    "import torch; "
    "torch.save(m.state_dict(), 'models/osnet_x1_0.pth'); "
    "print('OSNet x1.0 saved to models/osnet_x1_0.pth')\""
)
_, stdout, stderr = client.exec_command(cmd, timeout=120)
print(stdout.read().decode())
err = stderr.read().decode()
if err:
    print("STDERR:", err[:500])

# 步骤 2: 检查 FastReID 可访问性
print("\n=== 步骤 2: 检查 GitHub 可访问性 ===")
_, stdout, stderr = client.exec_command(
    "timeout 10 curl -s -o /dev/null -w '%{http_code}' https://github.com 2>&1",
    timeout=15,
)
print("GitHub HTTP:", stdout.read().decode().strip())

# 步骤 3: 检查文件
print("\n=== 步骤 3: 检查模型文件 ===")
_, stdout, _ = client.exec_command("ls -lh /opt/hik_control/backend/models/*.pth /opt/hik_control/backend/models/*.onnx 2>/dev/null")
print(stdout.read().decode())

client.close()
