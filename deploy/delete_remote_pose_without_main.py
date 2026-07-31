"""删除远端无主脸但有 Pose 样本的人员 Pose 样本。

仅删除 face_samples 中 sample_type='pose' 的记录，不删除：
- known_persons 人员记录
- 人脸样本（主特征或多样本）
- ReID 样本
- 进出记录

目标人员由查询时确认的当前数据库状态确定：
8, 11, 17, 18, 20。
"""

import base64
import os

import paramiko

HOST = os.getenv("HIK_SSH_HOST", "192.168.0.77")
USER = os.getenv("HIK_SSH_USER", "root")
PWD = os.getenv("HIK_SSH_PASSWORD", "aaaAAA111")
REMOTE_DB = "/opt/hik_control/backend/data/personnel.db"
PERSON_IDS = (8, 11, 17, 18, 20)

remote_script = f'''
import sqlite3

conn = sqlite3.connect({REMOTE_DB!r})
cur = conn.cursor()
ids = {PERSON_IDS!r}
placeholders = ",".join("?" for _ in ids)
params = (*ids, "pose")

select_sql = (
    "SELECT s.person_id, k.name, COUNT(*) "
    "FROM face_samples s JOIN known_persons k ON k.id=s.person_id "
    "WHERE s.person_id IN (" + placeholders + ") AND s.sample_type=? "
    "GROUP BY s.person_id, k.name ORDER BY s.person_id"
)
rows = cur.execute(select_sql, params).fetchall()
print("before:", rows)

delete_sql = (
    "DELETE FROM face_samples WHERE person_id IN (" + placeholders + ") "
    "AND sample_type=?"
)
deleted = cur.execute(delete_sql, params).rowcount
conn.commit()
remaining_sql = (
    "SELECT COUNT(*) FROM face_samples WHERE person_id IN (" + placeholders + ") "
    "AND sample_type=?"
)
remaining = cur.execute(remaining_sql, params).fetchone()[0]
print("deleted_count:", deleted)
print("remaining_pose_samples:", remaining)

people_sql = "SELECT COUNT(*) FROM known_persons WHERE id IN (" + placeholders + ")"
print("person_records_remaining:", cur.execute(people_sql, ids).fetchone()[0])
other_sql = (
    "SELECT sample_type, COUNT(*) FROM face_samples "
    "WHERE person_id IN (" + placeholders + ") GROUP BY sample_type"
)
print("other_sample_types:", cur.execute(other_sql, ids).fetchall())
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
