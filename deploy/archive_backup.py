# -*- coding: utf-8 -*-
"""每日归档备份（v4.28）：服务器 → SMB \\192.168.0.200\\ai_agent

由 Windows 任务计划每天凌晨 3:00 运行（任务名 hik_archive_backup）。

归档内容（SMB 目录 hik_archive/ 下）：
  db/personnel_YYYYMMDD.db          数据库全量（sqlite3 在线备份，安全拷活库）
  vectors/reid_vectors_*.npz        reid 向量增量（id/person_id/embedding/source/det_score/created_at）
                                    —— 季节翻译器训练原料，不受图库配额淘汰影响
  photos/reid_crops/*.jpg           开门截图人体框增量
  photos/reid_samples/*.jpg         跨越自举人体裁剪图增量（v4.28 新增目录）

增量状态保存在本机 deploy/archive_state.json（不依赖 SMB 可达性）。
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime

import numpy as np
import paramiko

# ============ 配置 ============
SERVER_HOST = "192.168.0.77"
SERVER_USER = "root"
SERVER_PASS = "aaaAAA111"
REMOTE_DB = "/opt/hik_control/backend/data/personnel.db"
REMOTE_PY = "/opt/hik_control/backend/.venv/bin/python3"
REMOTE_TMP_DB = "/tmp/personnel_archive.db"
REMOTE_PHOTO_DIRS = {  # 远端目录 → SMB 相对目录
    "/opt/hik_control/backend/data/reid_crops": "photos/reid_crops",
    "/opt/hik_control/backend/data/reid_samples": "photos/reid_samples",
}

SMB_HOST = "192.168.0.200"
SMB_USER = "ai_reader"
SMB_PASS = "aaaAAA111"
SMB_SHARE = r"\\192.168.0.200\ai_agent"
SMB_ROOT = SMB_SHARE + r"\hik_archive"

DB_KEEP = 30  # 数据库滚动保留份数

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(BASE_DIR, "archive_state.json")
LOG_PATH = os.path.join(BASE_DIR, "archive_backup.log")


def log(msg):
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def mount_smb():
    """net use 挂载 SMB 共享（已挂载/凭据冲突时忽略报错，以可达性为准）"""
    if os.path.isdir(SMB_SHARE):
        return True
    subprocess.run(
        ["net", "use", SMB_SHARE, f"/user:{SMB_USER}", SMB_PASS, "/persistent:no"],
        capture_output=True, timeout=30)
    return os.path.isdir(SMB_SHARE)


def smb_path(*parts):
    p = os.path.join(SMB_ROOT, *parts)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def load_state():
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)


def ssh_connect():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(SERVER_HOST, username=SERVER_USER, password=SERVER_PASS, timeout=15)
    return c


def backup_db(ssh, sftp, day):
    """服务器侧 sqlite3 在线备份 → 拉回 → 存 SMB，滚动保留 DB_KEEP 份"""
    cmd = (f"{REMOTE_PY} -c \"import sqlite3; "
           f"s=sqlite3.connect('{REMOTE_DB}'); "
           f"d=sqlite3.connect('{REMOTE_TMP_DB}'); "
           f"s.backup(d); d.close(); s.close()\"")
    _, stdout, stderr = ssh.exec_command(cmd, timeout=120)
    rc = stdout.channel.recv_exit_status()
    if rc != 0:
        raise RuntimeError(f"远端 sqlite 备份失败 rc={rc}: {stderr.read().decode(errors='replace')}")

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        tmp_path = tmp.name
    try:
        sftp.get(REMOTE_TMP_DB, tmp_path)
        dst = smb_path("db", f"personnel_{day}.db")
        with open(tmp_path, "rb") as src, open(dst, "wb") as out:
            while True:
                chunk = src.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
        size_mb = os.path.getsize(dst) / 1048576
        log(f"DB 全量: {dst} ({size_mb:.1f} MB)")
        return dst
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def rotate_db():
    db_dir = os.path.join(SMB_ROOT, "db")
    files = sorted(f for f in os.listdir(db_dir)
                   if f.startswith("personnel_") and f.endswith(".db"))
    for old in files[:max(0, len(files) - DB_KEEP)]:
        os.remove(os.path.join(db_dir, old))
        log(f"DB 滚动清理: {old}")


def archive_vectors(local_db, state, stamp):
    """reid 向量增量归档：id > last_id 的新样本写 npz"""
    last_id = int(state.get("reid_last_id", 0))
    conn = sqlite3.connect(f"file:{local_db}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            '''SELECT id, person_id, embedding, source, det_score, created_at
               FROM face_samples
               WHERE sample_type='reid' AND id > ? ORDER BY id''',
            (last_id,)).fetchall()
        max_id = conn.execute(
            "SELECT COALESCE(MAX(id), 0) FROM face_samples WHERE sample_type='reid'"
        ).fetchone()[0]
    finally:
        conn.close()

    if not rows:
        state["reid_last_id"] = max_id
        log(f"向量增量: 无新增 (last_id={max_id})")
        return

    ids, pids, embs, sources, dets, cats = [], [], [], [], [], []
    skipped = 0
    for rid, pid, blob, source, det, cat in rows:
        emb = np.frombuffer(blob, dtype=np.float32)
        if embs and emb.shape[0] != embs[0].shape[0]:
            skipped += 1  # 维度不一致（历史坏样本），跳过不阻塞归档
            continue
        ids.append(rid)
        pids.append(pid)
        embs.append(emb)
        sources.append(source or "")
        dets.append(det or 0.0)
        cats.append(cat or "")

    if ids:
        dst = smb_path("vectors", f"reid_vectors_{stamp}.npz")
        np.savez(dst,
                 ids=np.array(ids, dtype=np.int64),
                 person_ids=np.array(pids, dtype=np.int64),
                 embeddings=np.stack(embs).astype(np.float32),
                 sources=np.array(sources),
                 det_scores=np.array(dets, dtype=np.float32),
                 created_ats=np.array(cats))
        log(f"向量增量: +{len(ids)} 条 → {dst}"
            + (f"（跳过维度异常 {skipped} 条）" if skipped else ""))
    state["reid_last_id"] = max_id


def sync_photos(sftp, state):
    """照片增量：远端目录列出后，只拉 SMB 侧缺失的文件"""
    done = set(state.get("photos_synced", []))
    total_new = 0
    for remote_dir, smb_rel in REMOTE_PHOTO_DIRS.items():
        try:
            names = sftp.listdir(remote_dir)
        except IOError:
            log(f"照片增量: 远端目录不存在，跳过 {remote_dir}")
            continue
        smb_dir = os.path.join(SMB_ROOT, smb_rel)
        os.makedirs(smb_dir, exist_ok=True)
        new = 0
        for name in sorted(names):
            if not name.lower().endswith(".jpg") or name in done:
                continue
            dst = os.path.join(smb_dir, name)
            if os.path.exists(dst):
                done.add(name)
                continue
            try:
                sftp.get(f"{remote_dir}/{name}", dst)
                done.add(name)
                new += 1
            except IOError as e:
                log(f"照片增量: 拉取失败 {name}: {e}")
        total_new += new
        log(f"照片增量: {smb_rel} +{new} 张（累计已同步 {len(done)}）")
    state["photos_synced"] = sorted(done)[-400000:]  # 状态防爆，照片上限 20w×2 目录
    return total_new


def main():
    t0 = time.time()
    day = datetime.now().strftime("%Y%m%d")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log("=" * 50)
    log("归档开始")

    if not mount_smb():
        log(f"归档中止: SMB 不可达 {SMB_SHARE}")
        return 1

    ssh = ssh_connect()
    try:
        sftp = ssh.open_sftp()
        try:
            local_db = backup_db(ssh, sftp, day)
            rotate_db()
            state = load_state()
            archive_vectors(local_db, state, stamp)
            sync_photos(sftp, state)
            save_state(state)
        finally:
            sftp.close()
    finally:
        ssh.close()

    log(f"归档完成，耗时 {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
