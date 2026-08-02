# -*- coding: utf-8 -*-
"""上传人工标注的 ReID 数据到服务器 /opt/hik_control/finetune_data/labeled_reid/"""
import os
import paramiko
from scp import SCPClient

HOST = "192.168.0.77"
LOCAL_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "training", "label_data")
REMOTE_ROOT = "/opt/hik_control/finetune_data/labeled_reid"

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, username="root", password="aaaAAA111", timeout=10)
scp = SCPClient(c.get_transport())

total = 0
persons = 0
for d in sorted(os.listdir(LOCAL_ROOT)):
    if not d.startswith("person_"):
        continue
    body_dir = os.path.join(LOCAL_ROOT, d, "body")
    if not os.path.isdir(body_dir):
        continue
    files = [f for f in os.listdir(body_dir) if f.lower().endswith(".jpg")]
    if not files:
        print(f"  [SKIP] {d} (0 张)")
        continue
    persons += 1
    remote_dir = f"{REMOTE_ROOT}/{d}/body"
    c.exec_command(f"mkdir -p '{remote_dir}'")
    for f in files:
        scp.put(os.path.join(body_dir, f), f"{remote_dir}/{f}")
    total += len(files)
    print(f"  [OK] {d}: {len(files)} 张")

scp.close()
# 服务器侧核对
i, o, e = c.exec_command(
    f"find {REMOTE_ROOT} -name '*.jpg' | wc -l; ls {REMOTE_ROOT} | wc -l")
print(f"\n服务器核对: 图片总数 / 人员目录数")
print(o.read().decode())
print(f"本地上传: {persons} 人, {total} 张")
c.close()
