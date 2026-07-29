import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

# 检查 YOLO 和 Tracker 日志
i, o, e = c.exec_command("grep -iE 'Tracker|YOLO|yolo|detect|track' /opt/hik_control/logs/backend.log | tail -15", timeout=10)
o.channel.settimeout(10)
print("=== TRACKER LOGS ===")
print(o.read().decode())

# 检查 tracked persons API
i, o, e = c.exec_command("curl -s http://127.0.0.1:10110/api/personnel/tracked", timeout=10)
o.channel.settimeout(10)
print("=== TRACKED ===")
print(o.read().decode()[:500])

# 检查 debug2 流是否有数据
i, o, e = c.exec_command("curl -s --max-time 3 http://127.0.0.1:10110/api/camera/debug2/stream 2>/dev/null | head -c 200 | xxd | head -5", timeout=10)
o.channel.settimeout(10)
print("=== DEBUG2 STREAM ===")
print(o.read().decode())

c.close()
