"""在容器上尝试多个镜像下载 buffalo_l"""
import paramiko

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

mirrors = [
    "https://ghfast.top/https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip",
    "https://gh-proxy.com/https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip",
    "https://ghproxy.net/https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip",
]

for i, url in enumerate(mirrors):
    print(f"\n--- Mirror {i+1}: {url[:50]}... ---")
    cmd = f"mkdir -p /root/.insightface/models && curl -L --connect-timeout 10 --max-time 30 -o /tmp/buffalo_l_test.zip '{url}' 2>&1 | tail -3; ls -la /tmp/buffalo_l_test.zip 2>/dev/null"
    inst, out, err = c.exec_command(cmd, timeout=45)
    out.channel.settimeout(45)
    try:
        result = out.read().decode()
        print(result[-300:])
        if "buffalo_l_test.zip" in result:
            # Check file size
            inst2, out2, _ = c.exec_command("stat -c%s /tmp/buffalo_l_test.zip 2>/dev/null", timeout=5)
            out2.channel.settimeout(5)
            size = out2.read().decode().strip()
            print(f"Size: {size} bytes")
            if size and int(size) > 1000000:
                print(">>> This mirror works! Starting full download...")
                # Do full download
                cmd2 = f"curl -L --connect-timeout 10 -o /root/.insightface/models/buffalo_l.zip '{url}' 2>&1 &"
                c.exec_command(cmd2)
                print("Download started in background on container")
                break
    except Exception as e:
        print(f"Timeout/error: {e}")

c.close()
