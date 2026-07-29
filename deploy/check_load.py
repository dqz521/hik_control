import paramiko, time
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

# Give it time to process some frames
time.sleep(8)

def run(cmd, t=15):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        return o.read().decode()
    except:
        return "[timeout]"

print("=== GPU ===")
print(run("nvidia-smi --query-gpu=utilization.gpu,memory.used,temperature.gpu --format=csv,noheader"))

print("=== CPU (python process) ===")
print(run("top -bn1 -p $(pgrep -f 'python.*app.py' | head -1) | tail -2"))

print("=== 最近日志 (确认无跳帧) ===")
print(run("tail -5 /opt/hik_control/logs/backend.log"))
c.close()
