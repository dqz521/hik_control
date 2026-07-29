import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

def run(cmd, t=20):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        return o.read().decode()
    except:
        return "[timeout]"

# 1. 检查 GPU 解码工具
print("=== GStreamer nvdec ===")
print(run("gst-inspect-1.0 nvdec 2>&1 | head -5"))
print(run("gst-inspect-1.0 nvh264dec 2>&1 | head -3"))

print("\n=== FFmpeg cuvid ===")
print(run("ffmpeg -hide_banner -hwaccels 2>&1"))
print(run("ffmpeg -hide_banner -decoders 2>&1 | grep -iE 'cuvid|nvdec|h264_cuvid|h264_nv'"))

print("\n=== NVIDIA decode libs ===")
print(run("ldconfig -p 2>/dev/null | grep -iE 'nvcuvid|nvcdec|nvcodec' | head -5"))
print(run("find /usr -name 'libnvcuvid*' 2>/dev/null | head -3"))

# 2. 检查 Python GPU decode 包
print("\n=== PyNvCodec ===")
print(run("cd /opt/hik_control/backend && .venv/bin/pip list 2>/dev/null | grep -iE 'nvc|nvcodec|gstreamer|pygst'"))
print(run(".venv/bin/pip install PyNvCodec 2>&1 | tail -3", t=30))
c.close()
