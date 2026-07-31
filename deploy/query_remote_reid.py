"""查询实际运行后端上的逐人员 ReID 样本库存。

用途：
    确认每个 person_id 是否已经通过实时自举积累 ReID 样本，
    并查看样本来源及最近采集时间。脚本只读远端 personnel.db，
    不会修改数据库或重启服务。

运行：
    使用项目虚拟环境执行：
    .venv\\Scripts\\python.exe deploy\\query_remote_reid.py

安全：
    优先从环境变量读取 SSH 密码，避免把真实密码提交到 Git：
    PowerShell: $env:HIK_SSH_PASSWORD = "..."
    未设置时使用下面的本地默认值，仅用于兼容当前内网部署环境。
"""

import base64
import os

import paramiko

HOST = os.getenv("HIK_SSH_HOST", "192.168.0.77")
USER = os.getenv("HIK_SSH_USER", "root")
PWD = os.getenv("HIK_SSH_PASSWORD", "aaaAAA111")
REMOTE_DB = "/opt/hik_control/backend/data/personnel.db"

# 通过 Base64 把脚本传到远端，避免 SQL 多行字符串被远端 shell 的引号规则破坏。
remote_script = f'''
import sqlite3

conn = sqlite3.connect({REMOTE_DB!r})
cur = conn.cursor()

print("person_id | name | reid_count")
rows = cur.execute("""
SELECT k.id, k.name, COUNT(s.id)
FROM known_persons k
LEFT JOIN face_samples s
  ON s.person_id = k.id AND s.sample_type = 'reid'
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
WHERE s.sample_type = 'reid'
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
