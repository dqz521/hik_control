import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

# 检查日志中人脸相关
i, o, e = c.exec_command("grep -iE 'FaceRec|insightface|register|buffalo|model|face' /opt/hik_control/logs/backend.log | tail -20", timeout=10)
o.channel.settimeout(10)
print("=== LOGS ===")
print(o.read().decode())

# 检查 insightface 模型目录
i, o, e = c.exec_command("ls -la ~/.insightface/models/buffalo_l/ 2>/dev/null || echo NO_MODEL_DIR", timeout=5)
o.channel.settimeout(5)
print("=== MODEL DIR ===")
print(o.read().decode())

# 检查 faces 目录
i, o, e = c.exec_command("ls -la /opt/hik_control/backend/data/faces/ 2>/dev/null || echo NO_FACES", timeout=5)
o.channel.settimeout(5)
print("=== FACES DIR ===")
print(o.read().decode())

# 测试人脸注册 API
i, o, e = c.exec_command("curl -s -X POST http://127.0.0.1:10110/api/faces/register -F 'person_id=1' -F 'photo=@/tmp/face_1.jpg' 2>/dev/null || echo NO_TEST_FILE", timeout=30)
o.channel.settimeout(30)
print("=== REGISTER TEST ===")
print(o.read().decode())

c.close()
