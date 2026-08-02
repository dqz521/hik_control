import base64, paramiko

script = '''
echo "=== Docker 清理前 ==="
docker system df
echo ""
echo "=== 执行清理 ==="
docker system prune -a --volumes -f
echo ""
echo "=== Docker 清理后 ==="
docker system df
echo ""
echo "=== 磁盘 ==="
df -h / | tail -1
'''

payload = base64.b64encode(script.encode()).decode()
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=30)
_, o, _ = c.exec_command(f"echo {payload} | base64 -d | bash")
print(o.read().decode())
c.close()
