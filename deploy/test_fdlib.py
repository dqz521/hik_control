"""测试更多人脸图片端点"""
import paramiko

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

cmd = r"""cd /opt/hik_control/backend && .venv/bin/python3 -c "
import requests
from requests.auth import HTTPDigestAuth

auth = HTTPDigestAuth('admin', 'asdASD321')
base = 'http://192.168.1.110'

# 1. 查看404错误详情
print('=== 404 error detail ===')
r = requests.get(base + '/ISAPI/Intelligent/FDLib/faceDataRecord/1/blackFD/1/picture', auth=auth, timeout=8)
print(r.text[:500])

# 2. UserInfo 人脸端点
print()
print('=== UserInfo face ===')
for ep in [
    '/ISAPI/AccessControl/UserInfo/1/face',
    '/ISAPI/AccessControl/UserInfo/1/face?format=json',
    '/ISAPI/AccessControl/UserInfo/Search/face?format=json',
]:
    r2 = requests.get(base + ep, auth=auth, timeout=5)
    print(f'{ep}: HTTP {r2.status_code} len={len(r2.content)}')
    if r2.status_code == 200 and len(r2.content) < 500:
        print(r2.text[:300])

# 3. 尝试 FDID=1 不同 faceLibType
print()
print('=== Different faceLibType ===')
for flt in ['blackFD', 'infraredFD', 'normalFD', 'whiteFD']:
    url = f'{base}/ISAPI/Intelligent/FDLib/faceDataRecord/1/{flt}/1/picture'
    r3 = requests.get(url, auth=auth, timeout=5)
    print(f'{flt}: HTTP {r3.status_code} len={len(r3.content)}')

# 4. 尝试 POST FDSetUp JSON (不同格式)
print()
print('=== POST FDSetUp JSON ===')
import json
body = json.dumps({
    'FDLibSearchCond': {
        'searchID': 'test2',
        'maxResults': 5,
        'searchResultPosition': 0,
        'FDID': '1',
        'faceLibType': 'blackFD',
        'searchMode': 'all',
    }
})
r4 = requests.post(base + '/ISAPI/Intelligent/FDLib/FDSetUp?format=json',
    data=body, auth=auth, timeout=8,
    headers={'Content-Type': 'application/json'})
print(f'HTTP {r4.status_code}')
print(r4.text[:500])
"
"""
i, o, e = c.exec_command(cmd, timeout=30)
o.channel.settimeout(30)
print(o.read().decode())
c.close()
