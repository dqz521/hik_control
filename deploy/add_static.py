"""静态文件托管配置脚本 - 为后端添加前端静态文件路由"""
import paramiko
import time

host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# Check if static serving is in app.py
print("=== Checking static serving ===")
stdin, stdout, stderr = c.exec_command("grep -n 'send_from_directory\|FRONTEND_DIR' /home/binye/hik_control/backend/app.py")
print(stdout.read().decode() or "NOT FOUND - need to add")

# Add if not present
stdin, stdout, stderr = c.exec_command("grep -q 'FRONTEND_DIR' /home/binye/hik_control/backend/app.py && echo FOUND || echo NOT_FOUND")
if 'NOT_FOUND' in stdout.read().decode():
    print("Adding static serving...")
    # Read current app.py, modify, write back
    stdin, stdout, stderr = c.exec_command("cat /home/binye/hik_control/backend/app.py | wc -l")
    lines = stdout.read().decode().strip()
    print(f"app.py has {lines} lines")
    
    # Append static serving before if __name__
    patch = '''
from flask import send_from_directory
import os as _os
FRONTEND_DIR = _os.path.join(_os.path.dirname(__file__), "..", "frontend", "dist", "browser")

@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def serve_frontend(path):
    if path and _os.path.exists(_os.path.join(FRONTEND_DIR, path)):
        return send_from_directory(FRONTEND_DIR, path)
    return send_from_directory(FRONTEND_DIR, "index.html")
'''
    # Use sed to insert before if __name__
    c.exec_command(
        "cd /home/binye/hik_control/backend && "
        "sed -i '/^if __name__/i\\\nfrom flask import send_from_directory\\nimport os as _os\\nFRONTEND_DIR = _os.path.join(_os.path.dirname(__file__), \"..\", \"frontend\", \"dist\", \"browser\")\\n\\n@app.route(\"/\", defaults={\"path\": \"\"})\\n@app.route(\"/<path:path>\")\\ndef serve_frontend(path):\\n    if path and _os.path.exists(_os.path.join(FRONTEND_DIR, path)):\\n        return send_from_directory(FRONTEND_DIR, path)\\n    return send_from_directory(FRONTEND_DIR, \"index.html\")\\n' app.py"
    )
    stdin, stdout, stderr = c.exec_command("grep -c 'FRONTEND_DIR' /home/binye/hik_control/backend/app.py")
    print("FRONTEND_DIR count:", stdout.read().decode().strip())

# Restart
print("\n=== Restarting ===")
transport = c.get_transport()
chan = transport.open_session()
chan.exec_command('pkill -9 -f "python.*app" 2>/dev/null; sleep 2; cd /home/binye/hik_control/backend && rm -f logs/backend.log && .venv/bin/python3 app.py > logs/backend.log 2>&1 &')
chan.close()
time.sleep(8)

# Test frontend
print("=== Testing frontend ===")
stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:10110/', timeout=3); print('Status:', r.status); print('Content-Type:', r.headers.get('Content-Type','?')); print('Length:', len(r.read()))\""
)
print(stdout.read().decode())

# Test API still works
print("=== Testing API ===")
stdin, stdout, stderr = c.exec_command(
    "python3 -c \"import urllib.request; r=urllib.request.urlopen('http://127.0.0.1:10110/api/health', timeout=3); print(r.read().decode()[:150])\""
)
print(stdout.read().decode())

c.close()
