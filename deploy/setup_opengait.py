import base64, paramiko

script = '''
echo "=== 克隆 OpenGait ==="
cd /tmp
rm -rf OpenGait 2>/dev/null
git clone --depth 1 https://github.com/ShiqiYu/OpenGait.git 2>&1 | tail -5
echo "Exit: $?"
echo "=== 文件列表 ==="
ls /tmp/OpenGait/opengait/modeling/models/ 2>/dev/null | head -20
echo "=== skeleton相关 ==="
find /tmp/OpenGait -name "*skeleton*" -o -name "*Skeleton*" 2>/dev/null
echo "=== 安装依赖 ==="
pip3 install torch torchvision tqdm pyyaml tensorboard 2>&1 | tail -3
'''

payload = base64.b64encode(script.encode()).decode()
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=20)
_, o, _ = c.exec_command(f"echo {payload} | base64 -d | bash", timeout=120)
print(o.read().decode())
c.close()
