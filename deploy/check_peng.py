import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

# 查人脸相关日志
i, o, e = c.exec_command("grep -iE 'FaceRec|register|face|embedding|model|buffalo|彭' /opt/hik_control/logs/backend.log | tail -20", timeout=10)
o.channel.settimeout(10)
print("=== LOGS ===")
print(o.read().decode())

# 查数据库中彭理的记录
i, o, e = c.exec_command("""cd /opt/hik_control/backend && .venv/bin/python3 -c "
import person_db
persons = person_db.get_persons_with_faces()
for p in persons:
    if '彭' in p['name']:
        print(p)
" """, timeout=10)
o.channel.settimeout(10)
print("=== DB RECORD ===")
print(o.read().decode())

# 检查 InsightFace 模型是否就绪
i, o, e = c.exec_command("""cd /opt/hik_control/backend && .venv/bin/python3 -c "
from face_recognizer import FaceRecognizer
fr = FaceRecognizer()
print('ready:', fr.ready)
ok = fr._ensure_model()
print('model loaded:', ok)
print('ready after:', fr.ready)
" """, timeout=30)
o.channel.settimeout(30)
print("=== MODEL CHECK ===")
print(o.read().decode())

c.close()
