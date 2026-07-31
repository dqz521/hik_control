"""查询远端逐人员 Pose 样本库存。

只读 /opt/hik_control/backend/data/personnel.db，统计每个有效人员的
sample_type='pose' 样本数量、来源和最近采集时间。
"""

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
print("person_id | name | pose_count")
rows = cur.execute("""
SELECT k.id, k.name, COUNT(s.id)
FROM known_persons k
LEFT JOIN face_samples s
  ON s.person_id = k.id AND s.sample_type = 'pose'
WHERE k.is_active = 1
GROUP BY k.id, k.name
ORDER BY k.id
""").fetchall()
for row in rows:
    print(row)

print("--- sources ---")
rows = cur.execute("""
SELECT s.person_id, k.name, s.source, COUNT(*), MAX(s.created_at)
FROM face_samples s
JOIN known_persons k ON k.id = s.person_id
WHERE s.sample_type = 'pose'
GROUP BY s.person_id, k.name, s.source
ORDER BY s.person_id, s.source
""").fetchall()
for row in rows:
    print(row)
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
