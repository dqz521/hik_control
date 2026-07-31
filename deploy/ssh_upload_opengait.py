import base64, paramiko

# 读取本地文件，base64 编码后通过 SSH 写入远端
files = {
    "/opt/hik_control/deploy/collect_nvr_training_data.py":
        r"C:\crestron\coding\hik_control\deploy\collect_nvr_training_data.py",
}

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect('192.168.0.77', username='root', password='aaaAAA111', timeout=10)

for remote_path, local_path in files.items():
    try:
        with open(local_path, "rb") as f:
            data = base64.b64encode(f.read()).decode()
        remote_dir = remote_path.rsplit("/", 1)[0]
        c.exec_command(f"mkdir -p {remote_dir}")
        cmd = f"echo {data} | base64 -d > {remote_path}"
        _, stdout, stderr = c.exec_command(cmd, timeout=30)
        err = stderr.read().decode()
        if err:
            print(f"ERR {remote_path}: {err[:100]}")
        else:
            # 验证
            _, o, _ = c.exec_command(f"wc -c < {remote_path}")
            size = o.read().decode().strip()
            print(f"OK {remote_path.split('/')[-1]}: {size} bytes")
    except Exception as e:
        print(f"FAIL {local_path}: {e}")

c.close()
print("Done")
