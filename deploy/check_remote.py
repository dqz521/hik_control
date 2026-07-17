"""远程状态检查脚本 - 通过 SSH 检查远程服务 API 和日志"""
import paramiko
import json

host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# Check service
stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; r=urllib.request.urlopen('http://localhost:110110/api/health'); print(r.read().decode())\""
)
result = stdout.read().decode()
print("Health check:", result[:500])

# Check logs if failed
if not result.strip():
    stdin, stdout, stderr = c.exec_command("tail -20 /home/binye/hik_control/logs/backend.log")
    print("Logs:", stdout.read().decode()[-500:])

c.close()
