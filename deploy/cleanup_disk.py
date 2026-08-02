import base64, paramiko

script = '''
echo "=== 删除旧项目副本 ==="
rm -rf /root/hik_control && echo "deleted /root/hik_control (6.5GB)" || echo "delete failed"
echo ""
echo "=== 清理后磁盘 ==="
df -h / | tail -1
echo ""
echo "=== 找项目无关大文件 ==="
echo "--- /root 下的大文件 ---"
find /root -maxdepth 3 -type f -size +10M -exec ls -lh {} \; 2>/dev/null | sort -k5 -rh | head -20
echo ""
echo "--- /opt 下的大文件(排除hik_control) ---"
find /opt -maxdepth 4 -type f -size +10M -not -path "*/hik_control/*" -exec ls -lh {} \; 2>/dev/null | sort -k5 -rh | head -20
echo ""
echo "--- /tmp 大文件 ---"
du -sh /tmp/*/ 2>/dev/null | sort -rh | head -10
echo ""
echo "--- pip cache ---"
du -sh /root/.cache/pip 2>/dev/null
echo ""
echo "--- apt cache ---"
du -sh /var/cache/apt 2>/dev/null
echo ""
echo "--- 日志大文件 ---"
find /var/log -type f -size +10M -exec ls -lh {} \; 2>/dev/null
echo ""
echo "--- Docker (如果有) ---"
docker system df 2>/dev/null || echo "no docker"
'''

payload = base64.b64encode(script.encode()).decode()
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=10)
_, o, _ = c.exec_command(f"echo {payload} | base64 -d | bash")
print(o.read().decode())
c.close()
