"""重新下载并用 Python 解压 buffalo_l"""
import paramiko, time

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

def run(cmd, t=120):
    print(f"> {cmd[:80]}")
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        out = o.read().decode()
        if out.strip():
            print(out.strip()[-400:])
        return out
    except Exception as ex:
        print(f"  [timeout] {ex}")
        return ""

# 重新下载
print("=== 下载 buffalo_l.zip ===")
run("curl -L --connect-timeout 10 -o /tmp/buffalo_l.zip 'https://ghfast.top/https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip' 2>&1 | tail -3", t=300)

# 用 Python 解压
print("\n=== Python 解压 ===")
run("""python3 -c "
import zipfile, os
os.makedirs('/root/.insightface/models/buffalo_l', exist_ok=True)
with zipfile.ZipFile('/tmp/buffalo_l.zip', 'r') as z:
    z.extractall('/root/.insightface/models/buffalo_l')
    print('Extracted:', z.namelist())
" """, t=30)

run("ls -la /root/.insightface/models/buffalo_l/")
run("rm -f /tmp/buffalo_l.zip")

# 重启
print("\n=== 重启服务 ===")
run("pkill -9 -f 'python.*app.py' 2>/dev/null; sleep 1")
ch = c.get_transport().open_session()
ch.exec_command("cd /opt/hik_control/backend && setsid .venv/bin/python3 app.py > /opt/hik_control/logs/backend.log 2>&1 &")
ch.close()
print("等待启动 (15s)...")
time.sleep(15)

out = run("curl -s http://127.0.0.1:10110/api/health")
print("Health:", "OK" if "ok" in out else "FAIL")
run("grep -iE 'FaceRec|buffalo|model' /opt/hik_control/logs/backend.log | tail -5")

c.close()
