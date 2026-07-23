# -*- coding: utf-8 -*-
"""PVE VM CPU 调整脚本 - 将 VM 102 (HIK) 从当前核数增加到 4 核"""
import paramiko
import time

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect('192.168.1.3', username='root', password='aaaAAA111', timeout=10)

# 查看当前配置
stdin, stdout, stderr = ssh.exec_command('qm config 102')
config = stdout.read().decode()
print("=== VM 102 (HIK) CPU 配置 ===")
for line in config.splitlines():
    if any(k in line for k in ['cores', 'sockets', 'cpu:', 'memory']):
        print(f"  {line}")

cores_line = [l for l in config.splitlines() if l.strip().startswith('cores:')]
current_cores = int(cores_line[0].split(':')[1].strip()) if cores_line else 1
print(f"\n当前: {current_cores} 核")

new_cores = 4
print(f"调整为: {new_cores} 核")
stdin, stdout, stderr = ssh.exec_command(f'qm set 102 --cores {new_cores}')
print(f"  set 结果: {stdout.read().decode().strip()} {stderr.read().decode().strip()}")

# 重启 VM 使配置生效
print("\n重启 VM 102 使 CPU 配置生效...")
stdin, stdout, stderr = ssh.exec_command('qm reboot 102')
print(f"  reboot: {stdout.read().decode().strip()} {stderr.read().decode().strip()}")

print("等待 VM 启动 (30s)...")
time.sleep(30)

# 验证 VM 状态
stdin, stdout, stderr = ssh.exec_command('qm status 102')
print(f"  VM 状态: {stdout.read().decode().strip()}")

# 验证 CPU 配置
stdin, stdout, stderr = ssh.exec_command('qm config 102 | grep cores')
print(f"  配置验证: {stdout.read().decode().strip()}")

ssh.close()
print("\n完成。VM 重启后服务会自动启动（如果有 systemd）或需手动启动。")
