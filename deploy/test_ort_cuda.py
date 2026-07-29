import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.0.77", username="root", password="aaaAAA111", timeout=10)

def run(cmd, t=90):
    i, o, e = c.exec_command(cmd, timeout=t)
    o.channel.settimeout(t)
    try:
        out = o.read().decode()
        err = e.read().decode()
        return "STDOUT:\n" + out + "\nSTDERR:\n" + err
    except Exception as ex:
        return f"[timeout] {ex}"

SP = "/opt/hik_control/backend/.venv/lib/python3.10/site-packages/nvidia"
ldpath = ":".join([
    f"{SP}/cublas/lib", f"{SP}/cudnn/lib", f"{SP}/cuda_runtime/lib",
    f"{SP}/cufft/lib", f"{SP}/curand/lib", f"{SP}/cusparse/lib",
    f"{SP}/nvjitlink/lib", f"{SP}/cuda_nvrtc/lib",
])

# 最小测试：创建 CUDA session
print("=== onnxruntime CUDA session 测试 ===")
print(run(f"cd /opt/hik_control/backend && LD_LIBRARY_PATH={ldpath} .venv/bin/python3 -c \""
    "import onnxruntime as ort; "
    "print('creating CUDA session...'); "
    "so = ort.SessionOptions(); "
    "sess = ort.InferenceSession('/root/.insightface/models/buffalo_l/det_10g.onnx', so, providers=['CUDAExecutionProvider','CPUExecutionProvider']); "
    "print('ACTIVE PROVIDER:', sess.get_providers())\" 2>&1 | tail -15", t=90))
c.close()
