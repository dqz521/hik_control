import base64, paramiko

script = '''
echo "=== 最近识别记录 ==="
curl -s http://127.0.0.1:10110/api/recognition/recent?limit=10 | python3 -m json.tool 2>/dev/null | head -80
echo ""
echo "=== 识别统计 ==="
cd /opt/hik_control/backend
.venv/bin/python3 -c "
import sqlite3
c=sqlite3.connect('data/personnel.db')
total=c.execute('SELECT COUNT(*) FROM access_records').fetchone()[0]
strangers=c.execute('SELECT COUNT(*) FROM access_records WHERE is_stranger=1').fetchone()[0]
identified=c.execute('SELECT COUNT(*) FROM access_records WHERE is_stranger=0').fetchone()[0]
print(f'总进出: {total} | 识别: {identified} | 陌生人: {strangers}')
# 最近10条
print('--- 最近10条 ---')
rows=c.execute('SELECT id,person_id,identity_source,direction,is_stranger,ts FROM access_records ORDER BY id DESC LIMIT 10').fetchall()
for r in rows:
    pid=r[1] or '-'
    src=r[2] or 'unknown'
    dr=r[3] or '?'
    s='陌生' if r[4] else '识别'
    print(f'  {r[0]:>4} pid={str(pid):>4} {src:<8} {dr:<6} {s}')
c.close()
"
echo ""
echo "=== ReID 自举日志 ==="
grep "自举ReID" /opt/hik_control/logs/backend.log | tail -10
echo ""
echo "=== ReID 图库大小 ==="
cd /opt/hik_control/backend
.venv/bin/python3 -c "
import sqlite3
c=sqlite3.connect('data/personnel.db')
total=c.execute('SELECT COUNT(*) FROM face_samples WHERE sample_type=\"reid\"').fetchone()[0]
persons=c.execute('SELECT COUNT(DISTINCT person_id) FROM face_samples WHERE sample_type=\"reid\"').fetchone()[0]
print(f'ReID样本: {total}条, {persons}人')
rows=c.execute('SELECT k.name,COUNT(*) FROM face_samples s JOIN known_persons k ON k.id=s.person_id WHERE s.sample_type=\"reid\" GROUP BY s.person_id ORDER BY COUNT(*) DESC').fetchall()
for r in rows:
    print(f'  {r[0]}: {r[1]}条')
c.close()
"
'''

payload = base64.b64encode(script.encode()).decode()
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=10)
_, o, _ = c.exec_command(f"echo {payload} | base64 -d | bash", timeout=30)
print(o.read().decode())
c.close()
