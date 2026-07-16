"""DS-K1T341M 认证探测脚本"""
import requests
from requests.auth import HTTPDigestAuth

ip = '192.168.1.110'

# 多端口
print('=== 多端口探测 ===')
for port in [80, 8000, 9010]:
    for auth in [None, ('admin', 'asdASD321'), ('admin', 'admin')]:
        try:
            url = f'http://{ip}:{port}/'
            if auth:
                r = requests.get(url, auth=HTTPDigestAuth(*auth), timeout=3)
            else:
                r = requests.get(url, timeout=3)
            if r.status_code != 404:
                ct = r.headers.get('content-type', '?')
                print(f'  Port {port} auth={auth[0] if auth else "none"}: HTTP {r.status_code} ct={ct[:50]}')
        except Exception as e:
            pass

# 不同的 session login XML
print('\n=== SessionLogin XML 格式 ===')
xmls = [
    '<SessionLogin><userName>admin</userName><password>asdASD321</password></SessionLogin>',
    '<SessionLogin version="1.0" xmlns="http://www.hikvision.com/ver20/XMLSchema"><userName>admin</userName><password>asdASD321</password></SessionLogin>',
]
for i, xml in enumerate(xmls):
    try:
        r = requests.post(f'http://{ip}/ISAPI/Security/sessionLogin',
                         data=xml, timeout=5,
                         headers={'Content-Type': 'application/xml'})
        print(f'  [{i}] HTTP {r.status_code}: {r.text[:200]}')
    except Exception as e:
        print(f'  [{i}] Error: {str(e)[:60]}')

# 不同的 login URL
print('\n=== 不同 Login URL ===')
paths = [
    '/ISAPI/Security/sessionLogin',
    '/ISAPI/Security/Login',
    '/ISAPI/Security/login',
    '/ISAPI/Security/userCheck',
]
xml = '<SessionLogin><userName>admin</userName><password>asdASD321</password></SessionLogin>'
for path in paths:
    for method in ['POST', 'PUT']:
        try:
            fn = requests.post if method == 'POST' else requests.put
            r = fn(f'http://{ip}{path}', data=xml, timeout=5,
                   headers={'Content-Type': 'application/xml'})
            print(f'  {method} {path}: HTTP {r.status_code} {r.text[:150]}')
        except Exception as e:
            print(f'  {method} {path}: Error {str(e)[:50]}')

# 尝试 ONVIF (常见于海康设备)
print('\n=== ONVIF 探测 ===')
try:
    r = requests.get(f'http://{ip}:80/onvif/device_service', timeout=3)
    print(f'  /onvif/device_service: HTTP {r.status_code}')
except:
    print('  /onvif/device_service: 不可达')

# 尝试 HTTP Basic (不带 Digest)
print('\n=== HTTP Basic Auth (强制) ===')
from requests.auth import HTTPBasicAuth
try:
    r = requests.get(f'http://{ip}/ISAPI/System/deviceInfo',
                    auth=HTTPBasicAuth('admin', 'asdASD321'), timeout=5)
    print(f'  Basic auth: HTTP {r.status_code}')
    if r.status_code == 200:
        print(f'  {r.text[:300]}')
    if 'www-authenticate' in str(r.headers).lower():
        print(f'  WWW-Authenticate: {r.headers.get("WWW-Authenticate", "")}')
except Exception as e:
    print(f'  Error: {str(e)[:60]}')

print('\nDone.')
