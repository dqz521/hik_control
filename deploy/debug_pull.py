"""调试 ISAPI JSON 尾部"""
import paramiko

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

cmd = r"""cd /opt/hik_control/backend && .venv/bin/python3 -c "
import requests, json
from requests.auth import HTTPDigestAuth

auth = HTTPDigestAuth('admin', 'asdASD321')
url = 'http://192.168.1.110/ISAPI/AccessControl/UserInfo/Search?format=json'
body = json.dumps({'UserInfoSearchCond': {'searchID': 'dbg', 'maxResults': 50, 'searchResultPosition': 0}})
r = requests.post(url, data=body, auth=auth, timeout=8, headers={'Content-Type': 'application/json'})
t = r.text
print('LAST 200 chars:')
print(repr(t[-200:]))
print()
# try multiple regex passes
import re
t2 = re.sub(r',(\s*[}\]])', r'\1', t)
t2 = re.sub(r',(\s*[}\]])', r'\1', t2)  # second pass
try:
    d = json.loads(t2)
    print('JSON OK after 2-pass strip')
    print('Users:', len(d.get('UserInfoSearch',{}).get('UserInfo',[])))
except Exception as e:
    print('Still fails:', e)
    print('LAST 200 after strip:', repr(t2[-200:]))
"
"""
i, o, e = c.exec_command(cmd, timeout=20)
o.channel.settimeout(20)
print(o.read().decode())
c.close()
