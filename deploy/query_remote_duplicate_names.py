"""查询远端有效人员姓名是否重复，只读 personnel.db。"""

import base64
import os

import paramiko

HOST = os.getenv("HIK_SSH_HOST", "192.168.0.77")
USER = os.getenv("HIK_SSH_USER", "root")
PWD = os.getenv("HIK_SSH_PASSWORD", "aaaAAA111")
REMOTE_DB = "/opt/hik_control/backend/data/personnel.db"

remote_script = f'''
import sqlite3

conn = sqlite3.connect({REMOTE_DB!r})
cur = conn.cursor()
rows = cur.execute("""
SELECT name, COUNT(*) AS count, GROUP_CONCAT(id, ',') AS person_ids
FROM known_persons
WHERE is_active=1
GROUP BY name
HAVING COUNT(*) > 1
ORDER BY name
""").fetchall()
print("duplicate_names:", len(rows))
if rows:
    print("name | count | person_ids")
    for row in rows:
        print(row)
else:
    print("没有发现有效人员姓名重复")
conn.close()
'''

payload = base64.b64encode(remote_script.encode()).decode()
client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, username=USER, password=PWD, timeout=10)
cmd = f"echo {payload} | base64 -d | python3"
_, stdout, stderr = client.exec_command(cmd, timeout=20)
print(stdout.read().decode())
err = stderr.read().decode()
if err:
    print("ERROR:", err)
client.close()
