import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

def run(cmd, t=120):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        out = o.read().decode()
        err = e.read().decode()
        return out + (("\n[err] " + err[-500:]) if err.strip() else "")
    except Exception as ex:
        return f"[timeout] {ex}"

# 构造 LD_LIBRARY_PATH（所有 nvidia cu12 库目录）
SP = "/opt/hik_control/backend/.venv/lib/python3.10/site-packages/nvidia"
ldpath = ":".join([
    f"{SP}/cublas/lib", f"{SP}/cudnn/lib", f"{SP}/cuda_runtime/lib",
    f"{SP}/cufft/lib", f"{SP}/curand/lib", f"{SP}/cusparse/lib",
    f"{SP}/nvjitlink/lib", f"{SP}/cuda_nvrtc/lib",
])

# 测试 InsightFace GPU
print("=== InsightFace GPU 推理（带 LD_LIBRARY_PATH）===")
print(run(f"cd /opt/hik_control/backend && LD_LIBRARY_PATH={ldpath} .venv/bin/python3 -c \""
    "import numpy as np; "
    "from face_recognizer import FaceRecognizer; "
    "fr = FaceRecognizer(); "
    "img = np.random.randint(0,255,(480,640,3),dtype=np.uint8); "
    "fr._ensure_model(); "
    "res = fr.recognize(img); "
    "print('RECOGNIZE_OK faces:', len(res))\" 2>&1 | grep -iE 'Applied providers|RECOGNIZE_OK|FAIL|cublas|cudnn|error' | head -10", t=120))

print("\n=== GPU 内存 ===")
print(run("nvidia-smi --query-gpu=memory.used --format=csv,noheader"))
c.close()
