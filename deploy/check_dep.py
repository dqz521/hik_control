import paramiko, time
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)
time.sleep(3)

def run(cmd, t=15):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        return o.read().decode()
    except:
        return "[timeout]"

print("=== Health ===")
print(run("curl -s http://127.0.0.1:10110/api/health")[:200])

print("\n=== CPU ===")
print(run("top -bn1 -p $(pgrep -f 'python.*app.py' | head -1) | tail -2"))

print("\n=== GPU ===")
print(run("nvidia-smi --query-gpu=utilization.gpu,memory.used,temperature.gpu --format=csv,noheader"))

print("\n=== 人员统计 ===")
print(run("curl -s http://127.0.0.1:10110/api/personnel/daily-stats"))

print("\n=== 追踪 ===")
print(run("curl -s http://127.0.0.1:10110/api/personnel/tracked"))

print("\n=== 最近跨越 ===")
print(run("curl -s http://127.0.0.1:10110/api/personnel/events"))
c.close()
