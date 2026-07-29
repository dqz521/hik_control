import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)
# Check camera status API
i, o, e = c.exec_command("curl -s http://127.0.0.1:10110/api/camera/status", timeout=10)
o.channel.settimeout(10)
print("=== CAMERA STATUS ===")
print(o.read().decode())
# Check recent logs for resolution
i, o, e = c.exec_command("grep -i 'connect\\|resolution\\|DoorCap.*connect' /opt/hik_control/logs/backend.log", timeout=10)
o.channel.settimeout(10)
print("=== LOGS ===")
print(o.read().decode()[-500:])
c.close()
