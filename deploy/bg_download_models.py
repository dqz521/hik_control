"""在远端服务器上检查和下载模型，使用后台执行避免超时。"""

import paramiko
import time
import base64

HOST = "192.168.0.77"
USER = "root"
PWD = "aaaAAA111"

# 后台下载脚本：OSNet x1.0
download_script = '''
#!/bin/bash
cd /opt/hik_control/backend
echo "=== 检查现有模型 ===" >> /tmp/model_download.log
ls -lh models/*.pth models/*.onnx 2>/dev/null >> /tmp/model_download.log

echo "=== 下载 OSNet x1.0 ===" >> /tmp/model_download.log
.venv/bin/python3 -c "
import torchreid, torch
m = torchreid.models.build_model('osnet_x1_0', num_classes=1000, pretrained=True)
torch.save(m.state_dict(), 'models/osnet_x1_0.pth')
print('OSNet x1.0 DONE')
" >> /tmp/model_download.log 2>&1

echo "=== 完成 ===" >> /tmp/model_download.log
ls -lh models/osnet_x1_0.pth >> /tmp/model_download.log 2>&1
'''

payload = base64.b64encode(download_script.encode()).decode()

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, username=USER, password=PWD, timeout=10)

# 后台启动下载
cmd = f"echo {payload} | base64 -d | bash > /dev/null 2>&1 &"
client.exec_command(cmd, timeout=5)
print("后台下载已启动，pid 待确认...")
time.sleep(2)

# 检查是否启动
_, stdout, _ = client.exec_command("pgrep -f 'osnet_x1_0' 2>/dev/null; pgrep -f 'model_download' 2>/dev/null")
pids = stdout.read().decode().strip()
if pids:
    print(f"下载进程 PID: {pids}")
else:
    print("下载进程可能已完成或未启动")

# 先查看已存在的模型
print("\n=== 现有模型 ===")
_, stdout, _ = client.exec_command("ls -lh /opt/hik_control/backend/models/ 2>/dev/null")
print(stdout.read().decode())

# 先确认 torchreid 可用
print("=== torchreid 版本 ===")
_, stdout, _ = client.exec_command("cd /opt/hik_control/backend && .venv/bin/python3 -c 'import torchreid; print(torchreid.__version__)'")
print(stdout.read().decode())

client.close()
