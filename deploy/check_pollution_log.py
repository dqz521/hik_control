"""检查远端后端日志中的防污染拦截记录。"""

import paramiko

HOST = "192.168.0.77"
USER = "root"
PWD = "aaaAAA111"

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, username=USER, password=PWD, timeout=10)

print("=== 自举拦截日志 ===")
_, stdout, _ = client.exec_command("grep '自举拦截' /opt/hik_control/logs/backend.log | tail -5")
print(stdout.read().decode() or "暂无拦截记录（需要等待新的跨越事件）")

print("\n=== 最近自举记录 ===")
_, stdout, _ = client.exec_command("grep -E '自举(人脸|ReID|Pose)' /opt/hik_control/logs/backend.log | tail -10")
print(stdout.read().decode() or "暂无自举记录")

client.close()
