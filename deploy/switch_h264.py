import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

def run(cmd, t=15):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        out = o.read().decode()
        err = e.read().decode()
        return out + ("[err]" + err[-300:] if err.strip() else "")
    except:
        return "[timeout]"

# Try with proper namespace
script = """import requests
from requests.auth import HTTPDigestAuth
auth = HTTPDigestAuth('admin', 'asdASD321')

# Try different XML formats
xmls = [
    '<StreamingChannel version="2.0" xmlns="http://www.hikvision.com/ver20/XMLSchema"><Video><videoCodec>H.264</videoCodec></Video></StreamingChannel>',
    '<StreamingChannel><id>101</id><Video><videoCodec>H.264</videoCodec><videoResolutionWidth>2560</videoResolutionWidth><videoResolutionHeight>1440</videoResolutionHeight></Video></StreamingChannel>',
    '<StreamingChannel version="2.0" xmlns="http://www.hikvision.com/ver20/XMLSchema"><id>101</id><enabled>true</enabled><Video><enabled>true</enabled><videoCodec>H.264</videoCodec></Video></StreamingChannel>',
]
for i, xml in enumerate(xmls):
    r = requests.put('http://192.168.0.15/ISAPI/Streaming/channels/101', data=xml.encode(), auth=auth, timeout=8, headers={'Content-Type':'application/xml'})
    print(f'Try {i+1}: HTTP {r.status_code} {r.text[:200]}')
"""
import io
sftp = c.open_sftp()
sftp.putfo(io.BytesIO(script.encode()), "/tmp/switch2.py")
sftp.close()
print(run("cd /opt/hik_control/backend && .venv/bin/python3 /tmp/switch2.py"))

# Also try: just use H.264 sub stream for main capture
# The sub stream (Ch 102) is already H.264 640x360
print("\n=== 备选方案: 直接用子码流 H.264 ===")
print("Ch102: H.264 640x360, 零 HEVC 开销")
c.close()
