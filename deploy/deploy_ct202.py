"""
部署到 LXC 容器 202 (192.168.0.77)
上传代码 + 安装依赖 + 启动服务
"""
import paramiko
from scp import SCPClient
import os
import time
import sys

HOST = "192.168.0.77"
USER = "root"
PWD = "aaaAAA111"
REMOTE_DIR = "/opt/hik_control"
LOCAL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PIP_MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"

BACKEND_FILES = [
    "app.py", "db.py", "person_db.py", "door_detector.py",
    "person_tracker.py", "face_recognizer.py", "door_capture.py",
    "requirements.txt",
]


def ssh_exec(client, cmd, timeout=120):
    print(f"  > {cmd[:100]}...")
    try:
        stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
        stdout.channel.settimeout(timeout)
        stderr.channel.settimeout(timeout)
        out = stdout.read().decode(errors="replace")
        err = stderr.read().decode(errors="replace")
        if out.strip():
            for line in out.strip().split("\n")[-5:]:
                print(f"    {line}")
        if err.strip() and "WARNING" not in err:
            for line in err.strip().split("\n")[-3:]:
                print(f"    [err] {line}")
        return out, err
    except Exception as e:
        print(f"    [timeout/error] {e}")
        return "", str(e)


def main():
    print(f"{'=' * 50}")
    print(f"  部署到容器 202: {HOST}")
    print(f"{'=' * 50}")

    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    print(f"\n[1/6] 连接 {HOST}...")
    c.connect(HOST, username=USER, password=PWD, timeout=10)
    print("  连接成功")

    # 创建目录
    print(f"\n[2/6] 创建目录结构...")
    ssh_exec(c, f"mkdir -p {REMOTE_DIR}/backend/data {REMOTE_DIR}/logs {REMOTE_DIR}/frontend/dist")
    ssh_exec(c, f"mkdir -p {REMOTE_DIR}/backend/data/faces {REMOTE_DIR}/backend/data/captures {REMOTE_DIR}/backend/data/snapshots")

    # 上传后端文件
    print(f"\n[3/6] 上传后端文件...")
    scp = SCPClient(c.get_transport())
    for f in BACKEND_FILES:
        local = os.path.join(LOCAL_DIR, "backend", f)
        remote = f"{REMOTE_DIR}/backend/{f}"
        if os.path.exists(local):
            scp.put(local, remote)
            print(f"  ✓ {f}")
        else:
            print(f"  ✗ {f} (不存在)")

    # 上传前端 dist
    print(f"\n[4/6] 上传前端构建产物...")
    local_dist = os.path.join(LOCAL_DIR, "frontend", "dist", "browser")
    remote_dist = f"{REMOTE_DIR}/frontend/dist/browser"
    ssh_exec(c, f"mkdir -p {remote_dist}")
    if os.path.isdir(local_dist):
        for f in os.listdir(local_dist):
            fp = os.path.join(local_dist, f)
            if os.path.isfile(fp):
                scp.put(fp, f"{remote_dist}/{f}")
                print(f"  ✓ {f}")
    else:
        print(f"  ✗ 前端 dist 不存在: {local_dist}")
        print("  请先运行: cd frontend && npx ng build")
    scp.close()

    # 安装依赖
    print(f"\n[5/6] 安装 Python 依赖（使用清华镜像）...")
    ssh_exec(c, f"apt install -y -qq python3-venv python3-pip libgl1-mesa-glx libglib2.0-0 2>&1 | tail -2", timeout=180)

    ssh_exec(c, (
        f"cd {REMOTE_DIR}/backend && "
        f"python3 -m venv .venv && "
        f".venv/bin/pip install --upgrade pip -q -i {PIP_MIRROR} && "
        f".venv/bin/pip install -q -i {PIP_MIRROR} "
        f"flask flask-cors flask-socketio eventlet requests paho-mqtt "
        f"opencv-python-headless numpy Pillow && "
        f"echo BASE_DEPS_OK"
    ), timeout=180)

    # YOLO + InsightFace（较大，单独安装）
    print("  安装 ultralytics (YOLO)...")
    ssh_exec(c, (
        f"cd {REMOTE_DIR}/backend && "
        f".venv/bin/pip install -q -i {PIP_MIRROR} ultralytics && "
        f"echo YOLO_OK"
    ), timeout=300)

    print("  安装 insightface + onnxruntime...")
    ssh_exec(c, (
        f"cd {REMOTE_DIR}/backend && "
        f".venv/bin/pip install -q -i {PIP_MIRROR} insightface onnxruntime && "
        f"echo INSIGHTFACE_OK"
    ), timeout=300)

    # 验证导入
    print("  验证依赖导入...")
    out, _ = ssh_exec(c, (
        f"cd {REMOTE_DIR}/backend && "
        f".venv/bin/python3 -c '"
        f"import flask, cv2, requests, numpy; "
        f"print(\"基础依赖 OK\"); "
        f"from ultralytics import YOLO; "
        f"print(\"YOLO OK\"); "
        f"import insightface; "
        f"print(\"InsightFace OK\")'"
    ), timeout=60)

    # 启动服务
    print(f"\n[6/6] 启动服务...")
    ssh_exec(c, "pkill -9 -f 'python.*app.py' 2>/dev/null; sleep 1")
    transport = c.get_transport()
    chan = transport.open_session()
    chan.exec_command(
        f"cd {REMOTE_DIR}/backend && "
        f"setsid .venv/bin/python3 app.py > {REMOTE_DIR}/logs/backend.log 2>&1 &"
    )
    chan.close()
    print("  服务启动中，等待 8 秒...")
    time.sleep(8)

    # 验证
    print("\n验证服务...")
    out, _ = ssh_exec(c, (
        "python3 -c \""
        "import urllib.request; "
        "r=urllib.request.urlopen('http://127.0.0.1:10110/api/health',timeout=5); "
        "print(r.read().decode()[:300])\""
    ))
    if "ok" in out:
        print(f"\n{'=' * 50}")
        print(f"  ✅ 部署成功！")
        print(f"  访问: http://{HOST}:10110")
        print(f"  日志: tail -f {REMOTE_DIR}/logs/backend.log")
        print(f"{'=' * 50}")
    else:
        print("\n⚠️ 服务可能未正常启动，检查日志:")
        ssh_exec(c, f"tail -20 {REMOTE_DIR}/logs/backend.log")

    c.close()


if __name__ == "__main__":
    main()
