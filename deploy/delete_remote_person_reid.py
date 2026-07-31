"""删除远端指定人员的 ReID 样本。

用途：清除某个 person_id 的 ReID embedding，让该人员重新积累 auto_cross 样本。
脚本只删除 face_samples 中 sample_type='reid' 的记录，不删除人员、人脸、Pose 或进出记录。
运行前请确认 PERSON_ID 和远端数据库路径正确。
"""

import base64
import os

import paramiko

HOST = os.getenv("HIK_SSH_HOST", "192.168.0.77")
USER = os.getenv("HIK_SSH_USER", "root")
PWD = os.getenv("HIK_SSH_PASSWORD", "aaaAAA111")
PERSON_ID = 43
REMOTE_DB = "/opt/hik_control/backend/data/personnel.db"

remote_script = f'''
import sqlite3

conn = sqlite3.connect({REMOTE_DB!r})
cur = conn.cursor()
params = ({PERSON_ID!r}, "reid")
rows = cur.execute(
    "SELECT id, source FROM face_samples WHERE person_id=? AND sample_type=?",
    params,
).fetchall()
print("before_count:", len(rows))
print("before_sources:", rows)
cur.execute(
    "DELETE FROM face_samples WHERE person_id=? AND sample_type=?",
    params,
)
conn.commit()
remaining = cur.execute(
    "SELECT COUNT(*) FROM face_samples WHERE person_id=? AND sample_type=?",
    params,
).fetchone()[0]
print("deleted_count:", len(rows))
print("remaining_count:", remaining)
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
