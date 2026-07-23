# -*- coding: utf-8 -*-
"""
远程部署 + 端到端测试脚本
目标: 192.168.0.179 (binye)
PVE宿主: 192.168.1.3 (读取CPU负载)
"""
import os
import sys
import time
import paramiko
import requests

REMOTE_HOST = "192.168.0.179"
REMOTE_USER = "binye"
REMOTE_PASS = "aaaAAA111"
REMOTE_DIR = "/home/binye/hik_control"

PVE_HOST = "192.168.1.3"
PVE_USER = "root"
PVE_PASS = "aaaAAA111"

LOCAL_BACKEND = r"C:\crestron\coding\hik_control\backend"
LOCAL_DIST = r"C:\crestron\coding\hik_control\frontend\dist"

BACKEND_FILES = [
    "app.py", "person_tracker.py", "hik_event_reader.py",
    "person_db.py", "db.py", "door_detector.py",
]

API_BASE = f"http://{REMOTE_HOST}:10110"


def ssh_connect(host, user, pwd):
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(host, username=user, password=pwd, timeout=10)
    return c


def run_cmd(ssh, cmd, wait=True):
    stdin, stdout, stderr = ssh.exec_command(cmd, get_pty=True)
    if wait:
        out = stdout.read().decode(errors='replace').strip()
        return out
    return ""


def upload_files(ssh, local_dir, remote_dir, files):
    sftp = ssh.open_sftp()
    for f in files:
        lp = os.path.join(local_dir, f)
        rp = f"{remote_dir}/{f}"
        if os.path.exists(lp):
            sftp.put(lp, rp)
            print(f"  ✓ {f}")
        else:
            print(f"  ✗ {f} (不存在)")
    sftp.close()


def upload_dir_recursive(ssh, local_dir, remote_dir):
    sftp = ssh.open_sftp()

    def mkdir_p(path):
        parts = path.split("/")
        cur = ""
        for p in parts:
            cur += "/" + p
            try:
                sftp.stat(cur)
            except FileNotFoundError:
                try:
                    sftp.mkdir(cur)
                except Exception:
                    pass

    count = 0
    for root, dirs, files in os.walk(local_dir):
        rel = os.path.relpath(root, local_dir).replace("\\", "/")
        rdir = f"{remote_dir}/{rel}" if rel != "." else remote_dir
        mkdir_p(rdir)
        for f in files:
            lp = os.path.join(root, f)
            rp = f"{rdir}/{f}"
            sftp.put(lp, rp)
            count += 1
    sftp.close()
    return count


def test_api(name, url, method="GET"):
    try:
        if method == "GET":
            r = requests.get(url, timeout=10)
        else:
            r = requests.post(url, json={}, timeout=10)
        data = r.json()
        code = data.get("code", data.get("status", -1))
        ok = code == 0 or code == "ok"
        print(f"  {'✓' if ok else '✗'} {name} (code={code})")
        return ok
    except Exception as e:
        print(f"  ✗ {name} ({e})")
        return False


if __name__ == "__main__":
    print("=" * 60)
    print("  远程部署 + E2E 测试")
    print("=" * 60)

    # 1. 连接
    print("\n[1/7] SSH 连接...")
    ssh = ssh_connect(REMOTE_HOST, REMOTE_USER, REMOTE_PASS)
    print(f"  ✓ {REMOTE_HOST}")

    # 2. 停止旧服务
    print("\n[2/7] 停止旧服务...")
    run_cmd(ssh, 'pkill -9 -f "python.*app" 2>/dev/null')
    time.sleep(2)
    print("  ✓ 已停止")

    # 3. 上传后端
    print("\n[3/7] 上传后端文件...")
    upload_files(ssh, LOCAL_BACKEND, f"{REMOTE_DIR}/backend", BACKEND_FILES)
    # 删除旧的人脸识别文件
    run_cmd(ssh, f"rm -f {REMOTE_DIR}/backend/face_recognizer.py {REMOTE_DIR}/backend/test_personnel_e2e.py")
    print("  ✓ 已清理旧文件")

    # 4. 上传前端 dist
    print("\n[4/7] 上传前端 dist...")
    if os.path.exists(LOCAL_DIST):
        run_cmd(ssh, f"rm -rf {REMOTE_DIR}/frontend/dist/browser")
        time.sleep(1)
        n = upload_dir_recursive(ssh, LOCAL_DIST, f"{REMOTE_DIR}/frontend/dist")
        print(f"  ✓ {n} 文件")
    else:
        print("  ⚠ 本地 dist 不存在，跳过")

    # 5. 启动服务
    print("\n[5/7] 启动服务...")
    run_cmd(ssh, f"mkdir -p {REMOTE_DIR}/logs", wait=True)
    run_cmd(ssh,
        f"cd {REMOTE_DIR}/backend && setsid .venv/bin/python3 app.py "
        f"> {REMOTE_DIR}/logs/backend.log 2>&1 < /dev/null &",
        wait=False)
    print("  等待启动 (10s)...")
    time.sleep(10)

    # 检查进程
    ps = run_cmd(ssh, 'ps aux | grep "[p]ython.*app" | head -3')
    print(f"  进程: {ps[:200]}")

    # 检查启动日志
    log = run_cmd(ssh, f"tail -15 {REMOTE_DIR}/logs/backend.log")
    print(f"  启动日志:\n{log}")

    # 6. PVE CPU 负载
    print("\n[6/7] PVE 宿主 CPU 负载...")
    try:
        pve = ssh_connect(PVE_HOST, PVE_USER, PVE_PASS)
        print(f"  ✓ PVE 连接成功: {PVE_HOST}")

        # 整体负载
        cpu1 = run_cmd(pve, "uptime; echo '---'; top -bn1 | head -8")
        print(f"\n  服务启动后:\n{cpu1}")

        # 等 15 秒让服务稳定
        print("\n  等待 15s 稳定...")
        time.sleep(15)
        cpu2 = run_cmd(pve, "uptime; echo '---'; top -bn1 | head -8")
        print(f"\n  稳定后:\n{cpu2}")
        pve.close()
    except Exception as e:
        print(f"  ⚠ PVE 连接失败: {e}")
        print("  从远程服务器直接读取:")
        cpu = run_cmd(ssh, "uptime; echo '---'; top -bn1 | head -8")
        print(f"\n{cpu}")

    # 7. API 测试
    print("\n[7/7] API 端到端测试...")
    results = []
    results.append(test_api("健康检查", f"{API_BASE}/api/health"))
    results.append(test_api("门禁状态", f"{API_BASE}/api/door/status"))
    results.append(test_api("设备事件", f"{API_BASE}/api/device/events?limit=5"))
    results.append(test_api("设备人员", f"{API_BASE}/api/device/persons"))
    results.append(test_api("设备陌生人", f"{API_BASE}/api/device/strangers"))
    results.append(test_api("人员统计", f"{API_BASE}/api/personnel/stats"))
    results.append(test_api("追踪人员", f"{API_BASE}/api/personnel/tracked"))
    results.append(test_api("摄像头状态", f"{API_BASE}/api/camera/status"))

    # 视频快照
    try:
        r = requests.get(f"{API_BASE}/api/camera/live", timeout=8)
        ok = r.status_code == 200 and len(r.content) > 1000
        print(f"  {'✓' if ok else '✗'} 视频快照 ({len(r.content)} bytes)")
        results.append(ok)
    except Exception as e:
        print(f"  ✗ 视频快照 ({e})")
        results.append(False)

    # 最终 CPU
    print("\n[最终CPU] 远程服务器负载:")
    final_cpu = run_cmd(ssh, "uptime; echo '---'; ps aux --sort=-%cpu | head -5")
    print(f"  {final_cpu}")

    ssh.close()

    # 汇总
    passed = sum(results)
    total = len(results)
    print("\n" + "=" * 60)
    print(f"  结果: {passed}/{total} 通过 {'✅' if passed == total else '⚠'}")
    print("=" * 60)
