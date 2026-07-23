# -*- coding: utf-8 -*-
import paramiko

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect('192.168.1.3', username='root', password='aaaAAA111', timeout=10)

cmds = [
    ("CPU型号", "cat /proc/cpuinfo | grep 'model name' | head -1"),
    ("CPU核数", "nproc"),
    ("核显检查", "lspci | grep -i 'vga\\|3d\\|display'"),
    ("/dev/dri", "ls /dev/dri/ 2>/dev/null || echo 'no /dev/dri'"),
    ("VM102配置", "cat /etc/pve/qemu-server/102.conf"),
    ("CT200配置", "cat /etc/pve/lxc/200.conf 2>/dev/null || echo 'not LXC'"),
    ("nvidia-smi", "nvidia-smi -L 2>/dev/null || echo 'nvidia-smi not on host'"),
    ("IOMMU", "dmesg | grep -i 'iommu\\|vfio' | tail -5"),
]

for label, cmd in cmds:
    stdin, stdout, stderr = ssh.exec_command(cmd)
    out = stdout.read().decode().strip()
    err = stderr.read().decode().strip()
    print(f"\n=== {label} ===")
    print(out if out else err if err else "(empty)")

ssh.close()
