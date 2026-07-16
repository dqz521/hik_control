"""DS-K1T341M 认证最终测试"""
import requests
from requests.auth import HTTPDigestAuth, HTTPBasicAuth

ip = '192.168.1.110'
user, pwd = 'admin', 'asdASD321'

# 1. 尝试获取 capabilities
print('=== 获取 capabilities ===')
caps_urls = [
    '/ISAPI/Security/sessionLogin/capabilities',
    '/ISAPI/Security/capabilities',
    '/ISAPI/System/capabilities',
    '/ISAPI/AccessControl/capabilities',
    '/ISAPI/AccessControl/RemoteControl/capabilities',
]
for url in caps_urls:
    try:
        r = requests.get(f'http://{ip}{url}',
                        auth=HTTPDigestAuth(user, pwd), timeout=5)
        print(f'  GET {url}: HTTP {r.status_code}')
        if r.status_code == 200:
            print(f'  {r.text[:500]}')
    except Exception as e:
        print(f'  GET {url}: {str(e)[:50]}')

# 2. 尝试正确格式的 SessionLogin (带完整属性)
print('\n=== 正确格式 SessionLogin ===')
xml_variants = [
    # 基本格式
    '<SessionLogin><userName>admin</userName><password>asdASD321</password></SessionLogin>',
    # 带 sessionList
    '<SessionLogin><userName>admin</userName><password>asdASD321</password><sessionList><session><id>1</id></session></sessionList></SessionLogin>',
    # 纯文本密码在属性中
    '<SessionLogin version="1.0"><userName>admin</userName><password>asdASD321</password></SessionLogin>',
]
for i, xml in enumerate(xml_variants):
    try:
        r = requests.post(f'http://{ip}/ISAPI/Security/sessionLogin',
                         data=xml, timeout=5,
                         headers={'Content-Type': 'application/xml'})
        print(f'  [{i}] HTTP {r.status_code}: {r.text[:250]}')
    except Exception as e:
        print(f'  [{i}] Error: {str(e)[:60]}')

# 3. 尝试 HTTP Digest 直接访问门禁相关 endpoint
print('\n=== 直接用 Digest 访问门禁 API ===')
door_endpoints = [
    '/ISAPI/AccessControl/RemoteControl/door/1',
    '/ISAPI/AccessControl/RemoteControl/door/1?format=json',
    '/ISAPI/AccessControl/RemoteControl/door/1/open',
    '/ISAPI/AccessControl/RemoteControl/Door/1',
    '/ISAPI/AccessControl/RemoteControl',
    '/ISAPI/AccessControl/Door/paramControl/1',
    '/ISAPI/AccessControl/Door/',
]
for ep in door_endpoints:
    for method in ['GET', 'PUT', 'POST']:
        try:
            fn = {'GET': requests.get, 'PUT': requests.put, 'POST': requests.post}[method]
            r = fn(f'http://{ip}{ep}',
                   auth=HTTPDigestAuth(user, pwd), timeout=5)
            if r.status_code != 404:
                print(f'  {method:4s} {ep:55s} => HTTP {r.status_code} {r.text[:100]}')
        except:
            pass

# 4. 看看 401 返回什么 WWW-Authenticate
print('\n=== 认证头信息 ===')
try:
    r = requests.get(f'http://{ip}/ISAPI/System/deviceInfo', timeout=5)
    print(f'  无认证: HTTP {r.status_code}')
    for k, v in r.headers.items():
        if 'auth' in k.lower() or 'server' in k.lower():
            print(f'  {k}: {v}')
except:
    pass

print('\nDone.')
