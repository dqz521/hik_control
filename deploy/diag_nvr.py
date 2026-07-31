import base64, paramiko

script = """
echo "=== 1. D3录像状态 ==="
curl -s --digest -u admin:asdASD321 http://192.168.0.29/ISAPI/ContentMgmt/record/tracks/301 2>&1 | grep -oP 'Enable[^<]+'

echo ""
echo "=== 2. 搜索(JSON) ==="
curl -s --digest -u admin:asdASD321 "http://192.168.0.29/ISAPI/ContentMgmt/search?format=json" -X POST -H "Content-Type: application/json" -d '{"CMSearchDescription":{"searchID":"s1","trackList":[{"trackID":"301"}],"timeSpanList":[{"timeSpan":{"startTime":"2026-07-31T08:00:00+08:00","endTime":"2026-07-31T09:00:00+08:00"}}]}}' 2>&1 | head -c 500

echo ""
echo "=== 3. 搜索(XML v2) ==="
curl -s --digest -u admin:asdASD321 -X POST "http://192.168.0.29/ISAPI/ContentMgmt/record/search" -H "Content-Type: application/xml" -d '<RecordSearchDescription version="1.0" xmlns="http://www.isapi.org/ver20/XMLSchema"><searchID>r1</searchID><trackList><track><trackID>301</trackID></track></trackList><timeSpanList><timeSpan><startTime>2026-07-31T08:00:00+08:00</startTime><endTime>2026-07-31T09:00:00+08:00</endTime></timeSpan></timeSpanList></RecordSearchDescription>' 2>&1 | head -c 500

echo ""
echo "=== 4. crontab ==="
crontab -l
"""

payload = base64.b64encode(script.encode()).decode()
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=15)
_, o, _ = c.exec_command(f"echo {payload} | base64 -d > /tmp/check_nvr.sh && bash /tmp/check_nvr.sh", timeout=25)
print(o.read().decode())
c.close()
