import paramiko, time
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)
time.sleep(10)

def run(cmd, t=15):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        return o.read().decode()
    except:
        return "[timeout]"

print("=== CPU ===")
print(run("top -bn1 -H -p $(pgrep -f 'python.*app.py' | head -1) | head -15"))

print("=== GPU ===")
print(run("nvidia-smi --query-gpu=utilization.gpu,memory.used,temperature.gpu --format=csv,noheader"))

print("=== 解码线程数 ===")
print(run("ps -T -p $(pgrep -f 'python.*app.py' | head -1) 2>/dev/null | grep -c 'av:' || echo 0"))
c.close()
