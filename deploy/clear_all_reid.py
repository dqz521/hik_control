import base64, paramiko

script = """import sqlite3
c=sqlite3.connect('/opt/hik_control/backend/data/personnel.db')
before=c.execute("SELECT COUNT(*) FROM face_samples WHERE sample_type='reid'").fetchone()[0]
c.execute("DELETE FROM face_samples WHERE sample_type='reid'")
c.commit()
after=c.execute("SELECT COUNT(*) FROM face_samples WHERE sample_type='reid'").fetchone()[0]
print(f'deleted: {before} -> {after}')
c.close()"""

payload = base64.b64encode(script.encode()).decode()
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=10)
_, o, _ = c.exec_command(f"echo {payload} | base64 -d | python3")
print(o.read().decode())
c.close()
