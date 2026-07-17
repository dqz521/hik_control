"""检查远程 app.py 语法"""
import paramiko
c=paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.179', username='binye', password='aaaAAA111', timeout=10)
stdin,stdout,stderr=c.exec_command(
    "cd /home/binye/hik_control/backend && "
    ".venv/bin/python3 -c 'import py_compile; py_compile.compile(\"app.py\", doraise=True); print(\"SYNTAX OK\")' 2>&1"
)
print(stdout.read().decode())
err=stderr.read().decode()
if err: print("ERR:", err[-500:])
# Check if process running
stdin,stdout,stderr=c.exec_command("ps aux|grep 'python.*app'|grep -v grep")
print("Process:", stdout.read().decode() or "DEAD")
# Check logs
stdin,stdout,stderr=c.exec_command("tail -5 /home/binye/hik_control/logs/backend.log 2>/dev/null")
print("Logs:", stdout.read().decode())
c.close()
