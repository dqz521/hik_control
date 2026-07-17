"""远程修复脚本 - 添加 allow_unsafe_werkzeug 兼容参数"""
import paramiko

host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# Fix: add allow_unsafe_werkzeug=True
print("=== Fixing socketio.run() ===")
stdin, stdout, stderr = c.exec_command(
    "cd /home/binye/hik_control/backend && "
    "sed -i 's/socketio.run(app, host=\"0.0.0.0\", port=110110, debug=True)/socketio.run(app, host=\"0.0.0.0\", port=110110, debug=False, allow_unsafe_werkzeug=True)/' app.py && "
    "grep 'socketio.run' app.py"
)
print(stdout.read().decode())

# Kill old process and restart
print("=== Restarting ===")
stdin, stdout, stderr = c.exec_command(
    "pkill -f 'python3 app.py' 2>/dev/null; sleep 2; "
    "cd /home/binye/hik_control/backend && "
    "nohup .venv/bin/python3 app.py > /home/binye/hik_control/logs/backend.log 2>&1 & "
    "sleep 5 && echo 'RESTARTED'"
)
print(stdout.read().decode())

# Verify
print("=== Verifying ===")
stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; r=urllib.request.urlopen('http://localhost:110110/api/health'); print(r.read().decode()[:300])\""
)
result = stdout.read().decode()
if result.strip():
    print("SUCCESS:", result[:300])
else:
    stdin, stdout, stderr = c.exec_command("tail -5 /home/binye/hik_control/logs/backend.log")
    print("Logs:", stdout.read().decode())

c.close()
