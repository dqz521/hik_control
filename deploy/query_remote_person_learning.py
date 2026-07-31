"""按 known_persons 查询逐人员人脸、ReID、Pose 学习情况。

只读远端 /opt/hik_control/backend/data/personnel.db，不修改数据库。
统计字段：
- main_face：known_persons.face_embedding 主人脸特征是否存在
- face_samples：face_samples 表中的人脸多样本数量
- reid_samples：ReID embedding 数量
- pose_samples：Pose 签名数量
- sources：各类型样本来源汇总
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
from collections import defaultdict

conn = sqlite3.connect({REMOTE_DB!r})
cur = conn.cursor()

people = cur.execute("""
SELECT id, name,
       CASE WHEN face_embedding IS NOT NULL AND length(face_embedding) > 0
            THEN 1 ELSE 0 END AS main_face
FROM known_persons
WHERE is_active=1
ORDER BY id
""").fetchall()

counts = defaultdict(lambda: {{"face": 0, "reid": 0, "pose": 0}})
sources = defaultdict(lambda: defaultdict(lambda: defaultdict(int)))
rows = cur.execute("""
SELECT person_id, sample_type, source, COUNT(*)
FROM face_samples
GROUP BY person_id, sample_type, source
""").fetchall()
for pid, sample_type, source, count in rows:
    if sample_type in counts[pid]:
        counts[pid][sample_type] += count
        sources[pid][sample_type][source or "(empty)"] += count

print("person_id | name | main_face | face_samples | reid_samples | pose_samples | learning_status")
for pid, name, main_face in people:
    c = counts[pid]
    if main_face and c["reid"] and c["pose"]:
        status = "face+reid+pose"
    elif main_face and c["reid"]:
        status = "face+reid"
    elif main_face and c["pose"]:
        status = "face+pose"
    elif main_face:
        status = "face_only"
    elif c["face"] or c["reid"] or c["pose"]:
        status = "samples_without_main_face"
    else:
        status = "no_samples"
    print(f"{{pid}} | {{name}} | {{main_face}} | {{c['face']}} | {{c['reid']}} | {{c['pose']}} | {{status}}")

print("--- summary ---")
print("active_persons:", len(people))
print("with_main_face:", sum(row[2] for row in people))
for sample_type in ("face", "reid", "pose"):
    print(f"with_{{sample_type}}_samples:", sum(1 for pid, _, _ in people if counts[pid][sample_type] > 0))
    print(f"total_{{sample_type}}_samples:", sum(counts[pid][sample_type] for pid, _, _ in people))
print("--- sources ---")
for pid, name, _ in people:
    parts = []
    for sample_type in ("face", "reid", "pose"):
        detail = ", ".join(f"{{source}}={{count}}" for source, count in sorted(sources[pid][sample_type].items()))
        if detail:
            parts.append(f"{{sample_type}}[{{detail}}]")
    if parts:
        print(f"{{pid}} | {{name}} | " + " ; ".join(parts))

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
