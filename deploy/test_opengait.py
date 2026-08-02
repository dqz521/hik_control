import base64, paramiko

script = '''
cd /opt/hik_control/backend
.venv/bin/python3 -c "
import sys, traceback; sys.path.insert(0, 'models/opengait')
try:
    from skeleton_gait import SkeletonGaitRecognizer
    g = SkeletonGaitRecognizer()
    g._ensure_model()
except Exception:
    traceback.print_exc()
" 2>&1
'''

payload = base64.b64encode(script.encode()).decode()
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=10)
_, o, _ = c.exec_command(f"echo {payload} | base64 -d | bash", timeout=60)
print(o.read().decode())
c.close()
