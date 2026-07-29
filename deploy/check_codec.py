import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

def run(cmd, t=15):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        return o.read().decode()
    except:
        return "[timeout]"

# Get full ISAPI response
print(run("cd /opt/hik_control/backend && .venv/bin/python3 -c \"import requests;from requests.auth import HTTPDigestAuth;r=requests.get('http://192.168.0.15/ISAPI/Streaming/channels/101',auth=HTTPDigestAuth('admin','asdASD321'),timeout=5);print(r.text)\" | grep -i -E 'codec|h264|h265|hevc|video'"))
c.close()
