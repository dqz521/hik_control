"""查询远端人脸图库库存，只读 personnel.db。"""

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

print("=== summary ===")
queries = [
    ("active_persons", "SELECT COUNT(*) FROM known_persons WHERE is_active=1"),
    ("persons_with_main_face", """
        SELECT COUNT(*) FROM known_persons
        WHERE is_active=1 AND face_embedding IS NOT NULL
              AND length(face_embedding) > 0
    """),
    ("persons_with_face_samples", """
        SELECT COUNT(DISTINCT s.person_id)
        FROM face_samples s JOIN known_persons k ON k.id=s.person_id
        WHERE k.is_active=1 AND s.sample_type='face'
    """),
    ("face_sample_rows", """
        SELECT COUNT(*) FROM face_samples s
        JOIN known_persons k ON k.id=s.person_id
        WHERE k.is_active=1 AND s.sample_type='face'
    """),
]
for name, sql in queries:
    print(name + ":", cur.execute(sql).fetchone()[0])

print("=== per person ===")
rows = cur.execute("""
SELECT k.id, k.name,
       CASE WHEN k.face_embedding IS NOT NULL
                  AND length(k.face_embedding) > 0 THEN 1 ELSE 0 END AS main_face,
       COUNT(CASE WHEN s.sample_type='face' THEN s.id END) AS face_samples
FROM known_persons k
LEFT JOIN face_samples s ON s.person_id=k.id
WHERE k.is_active=1
GROUP BY k.id, k.name, k.face_embedding
ORDER BY k.id
""").fetchall()
print("person_id | name | main_face | face_samples")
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
