import requests
from requests.auth import HTTPDigestAuth
auth = HTTPDigestAuth('admin', 'asdASD321')
xml = '<?xml version="1.0" encoding="UTF-8"?><StreamingChannel><id>101</id><Video><videoCodec>H.264</videoCodec></Video></StreamingChannel>'
r = requests.put('http://192.168.0.15/ISAPI/Streaming/channels/101', data=xml.encode(), auth=auth, timeout=8, headers={'Content-Type':'application/xml'})
print('HTTP', r.status_code, r.text[:300])
