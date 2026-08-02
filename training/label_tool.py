#!/usr/bin/env python3
"""
人工标注工具：为 manual_body 人体框分配 person_id

用法(远端):
  cd /opt/hik_control/backend
  .venv/bin/python3 ../deploy/label_tool.py

  浏览器打开 http://192.168.0.77:10111

操作:
  点击图片选中 → 点击人员按钮分配 / 按数字键 1-9
  Del: 删除当前图片
  ← →: 翻页
  S: 跳过（留在 manual_body）
"""

import os, sys, sqlite3, shutil
from pathlib import Path
from flask import Flask, jsonify, request, send_file

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))

MANUAL_DIR   = "/opt/hik_control/finetune_data/manual_body"
OUTPUT_ROOT  = "/opt/hik_control/finetune_data"
PERSON_DB    = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "..", "backend", "data", "personnel.db")
PAGE_SIZE    = 30

app = Flask(__name__)


def get_persons():
    db = sqlite3.connect(PERSON_DB)
    rows = db.execute("SELECT id, name FROM known_persons ORDER BY id").fetchall()
    db.close()
    return [{"id": r[0], "name": r[1]} for r in rows]


def person_dir(pid, names):
    name = names.get(pid, f"unknown{pid}")
    safe = name.replace("/", "_").replace("\\", "_").strip()
    return os.path.join(OUTPUT_ROOT, f"person_{pid}-{safe}")


def get_image_list():
    files = sorted(Path(MANUAL_DIR).glob("*.jpg"))
    return [f.name for f in files]


@app.route("/")
def index():
    return send_file(os.path.join(os.path.dirname(__file__), "label_tool.html"))


@app.route("/api/persons")
def api_persons():
    return jsonify(get_persons())


@app.route("/api/images")
def api_images():
    page = int(request.args.get("page", 1))
    all_files = get_image_list()
    total = len(all_files)
    start = (page - 1) * PAGE_SIZE
    end = start + PAGE_SIZE
    page_files = all_files[start:end]
    return jsonify({
        "images": page_files,
        "total": total,
        "page": page,
        "pages": (total + PAGE_SIZE - 1) // PAGE_SIZE,
    })


@app.route("/api/stats")
def api_stats():
    manual = len(list(Path(MANUAL_DIR).glob("*.jpg")))
    persons = {}
    for d in sorted(Path(OUTPUT_ROOT).glob("person_*")):
        if d.is_dir():
            body_dir = d / "body"
            if body_dir.is_dir():
                persons[d.name] = len(list(body_dir.glob("*.jpg")))
    return jsonify({"manual": manual, "persons": persons})


@app.route("/api/assign", methods=["POST"])
def api_assign():
    data = request.json
    filename = data["filename"]
    person_id = data["person_id"]

    src = os.path.join(MANUAL_DIR, filename)
    if not os.path.isfile(src):
        return jsonify({"ok": False, "error": "文件不存在"}), 404

    names = {p["id"]: p["name"] for p in get_persons()}
    dst_dir = os.path.join(person_dir(person_id, names), "body")
    os.makedirs(dst_dir, exist_ok=True)
    dst = os.path.join(dst_dir, filename)
    shutil.move(src, dst)
    # 返回下一个未分配的图片名（前端自动跳转用）
    remaining = sorted(Path(MANUAL_DIR).glob("*.jpg"))
    next_file = remaining[0].name if remaining else None
    return jsonify({"ok": True, "dst": dst, "next": next_file})


@app.route("/api/delete", methods=["POST"])
def api_delete():
    data = request.json
    filename = data["filename"]
    person_dir = data.get("person_dir", "")  # 可选：从 person 目录删
    if person_dir:
        src = os.path.join(OUTPUT_ROOT, person_dir, "body", filename)
    else:
        src = os.path.join(MANUAL_DIR, filename)
    if os.path.isfile(src):
        os.remove(src)
    return jsonify({"ok": True})


@app.route("/api/batch-images", methods=["POST"])
def api_batch_images():
    """批量获取图片（zip 压缩返回）"""
    import tempfile, zipfile
    data = request.json or {}
    filenames = data.get("filenames", [])
    person_dir = data.get("person_dir", "")
    if not filenames:
        return "no filenames", 400
    fd, tmp = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        for fn in filenames:
            if person_dir:
                fp = os.path.join(OUTPUT_ROOT, person_dir, "body", fn)
            else:
                fp = os.path.join(MANUAL_DIR, fn)
                if not os.path.isfile(fp):
                    # 也可能在 person 目录
                    for d in Path(OUTPUT_ROOT).glob("person_*/body"):
                        p2 = d / fn
                        if p2.is_file():
                            fp = str(p2)
                            break
            if os.path.isfile(fp):
                zf.write(fp, fn)
    return send_file(tmp, mimetype="application/zip",
                     as_attachment=True, download_name="batch.zip")


@app.route("/api/person-images")
def api_person_images():
    """浏览某个 person 的图片"""
    person_dir = request.args.get("person", "")
    if not person_dir:
        return jsonify({"images": [], "total": 0})
    body_dir = os.path.join(OUTPUT_ROOT, person_dir, "body")
    if not os.path.isdir(body_dir):
        return jsonify({"images": [], "total": 0})
    page = int(request.args.get("page", 1))
    files = sorted(Path(body_dir).glob("*.jpg"))
    total = len(files)
    start = (page - 1) * PAGE_SIZE
    end = start + PAGE_SIZE
    return jsonify({
        "images": [f.name for f in files[start:end]],
        "total": total,
        "page": page,
        "pages": (total + PAGE_SIZE - 1) // PAGE_SIZE,
        "person_dir": person_dir,
    })


@app.route("/image/<filename>")
def serve_image(filename):
    # 先查 manual_body
    p = os.path.join(MANUAL_DIR, filename)
    if os.path.isfile(p):
        return send_file(p, mimetype="image/jpeg")
    # 再查各 person 目录
    for d in Path(OUTPUT_ROOT).glob("person_*/body"):
        p = d / filename
        if p.is_file():
            return send_file(str(p), mimetype="image/jpeg")
    return "not found", 404


@app.route("/api/download")
def api_download():
    """打包已标注数据下载（Python zipfile，不依赖系统 zip）"""
    import tempfile, zipfile as zf
    fd, tmp = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    src_dir = OUTPUT_ROOT
    with zf.ZipFile(tmp, "w", zf.ZIP_DEFLATED) as z:
        for item in sorted(os.listdir(src_dir)):
            if item.startswith("person_") or item == "manual_body":
                for root, _, files in os.walk(os.path.join(src_dir, item)):
                    for fn in files:
                        fp = os.path.join(root, fn)
                        an = os.path.relpath(fp, src_dir)
                        z.write(fp, an)
    return send_file(tmp, mimetype="application/zip",
                     as_attachment=True, download_name="reid_dataset.zip")


# ── NVR 下载任务状态 ──
_nvr_job = {"running": False, "pid": None, "log": "", "progress": "", "phase": ""}
_nvr_proc = None  # subprocess.Popen 对象


def _parse_nvr_progress(lines):
    """从日志行解析当前阶段、进度百分比和详情"""
    import re
    phase = "处理中"
    detail = ""
    pct = -1  # -1 表示不可量化
    for line in reversed(lines):
        line_s = line.strip()
        if not line_s or any(x in line_s for x in ["pthread", "torch/cuda", "onnxruntime", "Memcpy"]):
            continue
        if "[下载]" in line_s:
            phase = "📥 下载NVR录像"
            detail = line_s
        elif "[检测]" in line_s or "CH3_" in line_s:
            phase = "🔍 YOLO人体检测"
            detail = line_s
            # 解析帧进度: "帧 1000/30001"
            m = re.search(r'帧\s+(\d+)/(\d+)', line_s)
            if m:
                pct = int(m.group(1)) * 100 // int(m.group(2))
        elif "[去重]" in line_s:
            phase = "🔄 ReID去重"
            detail = line_s
        elif "完成!" in line_s:
            phase = "✓"
            detail = line_s
            pct = 100
        elif "error" in line_s.lower() or "失败" in line_s:
            phase = "✗ 错误"
            detail = line_s
    if not detail:
        for line in reversed(lines):
            line_s = line.strip()
            if line_s and not any(x in line_s for x in ["pthread", "torch/cuda", "onnxruntime", "[ReID]", "Memcpy"]):
                detail = line_s[-80:]
                break
    return phase, pct, detail


@app.route("/api/nvr/download", methods=["POST"])
def api_nvr_download():
    """触发 NVR 下载+人体框提取"""
    global _nvr_job, _nvr_proc
    if _nvr_job["running"]:
        return jsonify({"ok": False, "error": "已有任务在运行"}), 409
    data = request.json or {}
    date_start = data.get("date_start", "")
    date_end = data.get("date_end", "")
    auto_script = os.path.join(os.path.dirname(__file__), "auto_collect.py")
    if not os.path.isfile(auto_script):
        return jsonify({"ok": False, "error": "auto_collect.py 不存在"}), 500
    venv_python = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                                "backend", ".venv", "bin", "python3")
    log_file = "/opt/hik_control/logs/nvr_job.log"
    # 清空旧日志
    with open(log_file, "w") as f:
        f.write("")
    cmd = f"{venv_python} {auto_script}"
    if date_start:
        from datetime import date as dt_date
        d1 = dt_date.fromisoformat(date_start)
        d2 = dt_date.fromisoformat(date_end) if date_end else dt_date.today()
        days = (d2 - d1).days + 1
        cmd += f" --days {days}"
    cmd += f" >> {log_file} 2>&1"
    import subprocess
    _nvr_proc = subprocess.Popen(cmd, shell=True)
    _nvr_job = {"running": True, "pid": _nvr_proc.pid, "log": log_file,
                "progress": "启动中...", "phase": "启动"}
    return jsonify({"ok": True, "pid": _nvr_proc.pid})


@app.route("/api/nvr/stop", methods=["POST"])
def api_nvr_stop():
    """中断 NVR 下载任务"""
    global _nvr_job, _nvr_proc
    if not _nvr_job["running"]:
        return jsonify({"ok": False, "error": "无任务在运行"})
    try:
        if _nvr_proc:
            _nvr_proc.kill()
            _nvr_proc = None
    except Exception:
        pass
    _nvr_job = {"running": False, "pid": None, "log": "", "progress": "用户中断", "phase": "⏹ 已停止"}
    return jsonify({"ok": True})


@app.route("/api/nvr/status")
def api_nvr_status():
    """查询 NVR 下载任务状态"""
    global _nvr_job
    if not _nvr_job["running"]:
        return jsonify({"running": False, "phase": _nvr_job.get("phase", "")})
    log = _nvr_job.get("log", "")
    if os.path.isfile(log):
        with open(log, "r") as f:
            lines = f.readlines()
        phase, pct, detail = _parse_nvr_progress(lines)
        _nvr_job["phase"] = phase
        _nvr_job["progress"] = detail
        _nvr_job["pct"] = pct
        if "✓" in phase or "完成!" in ("".join(lines[-3:]) if lines else ""):
            _nvr_job["running"] = False
            _nvr_job["phase"] = "✓ 完成"
            _nvr_job["pct"] = 100
    return jsonify(_nvr_job)


if __name__ == "__main__":
    print("=" * 50)
    print("  人工标注工具")
    print(f"  http://192.168.0.77:10111")
    print(f"  待标注: {len(get_image_list())} 张")
    print("=" * 50)
    app.run(host="0.0.0.0", port=10111, debug=False)
