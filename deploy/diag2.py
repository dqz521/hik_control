"""深度诊断脚本 - 语法检查、导入验证、静态文件目录检查"""
import paramiko

host = '192.168.0.179'
user = 'binye'
pwd = 'aaaAAA111'

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, username=user, password=pwd, timeout=10)

# Check latest log
print("=== Latest logs ===")
stdin, stdout, stderr = c.exec_command("cat /home/binye/hik_control/logs/backend.log 2>/dev/null | tail -30")
print(stdout.read().decode())

# Check for syntax errors
print("=== Syntax check ===")
stdin, stdout, stderr = c.exec_command(
    "cd /home/binye/hik_control/backend && .venv/bin/python3 -c 'import py_compile; py_compile.compile(\"app.py\", doraise=True); print(\"SYNTAX OK\")' 2>&1"
)
print(stdout.read().decode())
err = stderr.read().decode()
if err: print("ERR:", err[-500:])

# Check frontend dir
print("=== Frontend dir ===")
stdin, stdout, stderr = c.exec_command("ls -la /home/binye/hik_control/frontend/dist/browser/ 2>/dev/null | head -10")
print(stdout.read().decode())

# Check if import works
print("=== Import test ===")
stdin, stdout, stderr = c.exec_command(
    "cd /home/binye/hik_control/backend && .venv/bin/python3 -c 'from app import app; print(\"IMPORT OK\")' 2>&1"
)
print(stdout.read().decode())
err = stderr.read().decode()
if err: print("ERR:", err[-500:])

c.close()
