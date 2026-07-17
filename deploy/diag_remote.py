"""远程诊断脚本 - 检查进程/端口/日志，服务未运行时尝试启动"""
import paramiko

host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# Check process
stdin, stdout, stderr = c.exec_command("ps aux | grep 'python.*app' | grep -v grep")
proc = stdout.read().decode()
print("Process:", proc if proc.strip() else "NOT RUNNING")

# Check port
stdin, stdout, stderr = c.exec_command("ss -tlnp | grep 110110")
port = stdout.read().decode()
print("Port 110110:", port if port.strip() else "NOT LISTENING")

# Check logs
stdin, stdout, stderr = c.exec_command("tail -15 /home/binye/hik_control/logs/backend.log 2>/dev/null || echo 'NO LOG'")
print("Logs:", stdout.read().decode())

# If not running, start with eventlet
if not proc.strip():
    print("=== Attempting to start with eventlet ===")
    stdin, stdout, stderr = c.exec_command(
        "cd /home/binye/hik_control/backend && "
        "nohup .venv/bin/python3 -c \""
        "import eventlet; eventlet.monkey_patch(); "
        "from app import app, socketio; "
        "socketio.run(app, host='0.0.0.0', port=110110, debug=False)"
        "\" > /home/binye/hik_control/logs/backend.log 2>&1 & "
        "sleep 4 && echo STARTED"
    )
    print(stdout.read().decode())

c.close()
