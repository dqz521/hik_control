"""重启容器202服务并验证"""
import paramiko, time

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

def run(cmd, t=120):
    print(f"> {cmd[:80]}...")
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        out = o.read().decode(errors="replace")
        if out.strip():
            print(out.strip()[-300:])
        return out
    except Exception as ex:
        print(f"  [timeout] {ex}")
        return ""

# 验证 YOLO
run("cd /opt/hik_control/backend && .venv/bin/python3 -c 'from ultralytics import YOLO; print(\"YOLO OK\")'", 60)

# 重启
run("pkill -9 -f 'python.*app.py' 2>/dev/null; sleep 1")
ch = c.get_transport().open_session()
ch.exec_command("bash /opt/hik_control/start.sh")
ch.close()
print("等待服务启动 (12s, GPU 模式)...")
time.sleep(12)

# 验证
out = run("curl -s http://127.0.0.1:10110/api/health 2>/dev/null || python3 -c \"import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:10110/api/health',timeout=5).read().decode()[:300])\"")
if "ok" in out:
    print("\n✅ 服务运行正常！访问 http://192.168.0.77:10110")
else:
    print("\n⚠️ 检查日志:")
    run("tail -30 /opt/hik_control/logs/backend.log")

c.close()
