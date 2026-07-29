"""测试 ISAPI UserInfo 拉取"""
import paramiko

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

# 用 Python requests 在远程测试 ISAPI
cmd = """cd /opt/hik_control/backend && .venv/bin/python3 -c "
import requests, json
from requests.auth import HTTPDigestAuth
auth = HTTPDigestAuth('admin', 'asdASD321')
url = 'http://192.168.1.110/ISAPI/AccessControl/UserInfo/Search?format=json'
body = json.dumps({'UserInfoSearchCond': {'searchID': 'test', 'maxResults': 10, 'searchResultPosition': 0}})
r = requests.post(url, data=body, auth=auth, timeout=8, headers={'Content-Type': 'application/json'})
print('HTTP', r.status_code)
print(r.text[:1000])
"
"""
i, o, e = c.exec_command(cmd, timeout=20)
o.channel.settimeout(20)
print(o.read().decode())
err = e.read().decode()
if err.strip():
    print("ERR:", err[-500:])
c.close()
