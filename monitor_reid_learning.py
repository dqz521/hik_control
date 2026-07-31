"""ReID 学习状态实时监控工具

每 1 秒轮询远端 personnel.db，展示每个人：
  - 主人脸 (main)
  - 多样本人脸 (face)
  - ReID 样本 (reid)
  - Pose 样本 (pose)

变化时高亮显示。
"""

import os
import time
import sys
import base64
from datetime import datetime

import paramiko

HOST = os.getenv("HIK_SSH_HOST", "192.168.0.77")
USER = os.getenv("HIK_SSH_USER", "root")
PWD = os.getenv("HIK_SSH_PASSWORD", "aaaAAA111")
REMOTE_DB = "/opt/hik_control/backend/data/personnel.db"

QUERY_SCRIPT = r'''
import sqlite3
conn = sqlite3.connect("/opt/hik_control/backend/data/personnel.db")
cur = conn.cursor()
rows = cur.execute("""
SELECT k.id, k.name,
       CASE WHEN k.face_embedding IS NOT NULL AND length(k.face_embedding) > 0 THEN 1 ELSE 0 END AS main,
       (SELECT COUNT(*) FROM face_samples s WHERE s.person_id=k.id AND s.sample_type='face') AS face,
       (SELECT COUNT(*) FROM face_samples s WHERE s.person_id=k.id AND s.sample_type='reid') AS reid,
       (SELECT COUNT(*) FROM face_samples s WHERE s.person_id=k.id AND s.sample_type='pose') AS pose
FROM known_persons k
WHERE k.is_active=1
ORDER BY k.id
""").fetchall()
for row in rows:
    print(f"{row[0]}|{row[1]}|{row[2]}|{row[3]}|{row[4]}|{row[5]}")
# summary line
total = cur.execute("SELECT COUNT(*) FROM known_persons WHERE is_active=1").fetchone()[0]
main_count = cur.execute("SELECT COUNT(*) FROM known_persons WHERE is_active=1 AND face_embedding IS NOT NULL AND length(face_embedding)>0").fetchone()[0]
face_count = cur.execute("SELECT COUNT(DISTINCT person_id) FROM face_samples WHERE sample_type='face' AND person_id IN (SELECT id FROM known_persons WHERE is_active=1)").fetchone()[0]
reid_count = cur.execute("SELECT COUNT(DISTINCT person_id) FROM face_samples WHERE sample_type='reid' AND person_id IN (SELECT id FROM known_persons WHERE is_active=1)").fetchone()[0]
pose_count = cur.execute("SELECT COUNT(DISTINCT person_id) FROM face_samples WHERE sample_type='pose' AND person_id IN (SELECT id FROM known_persons WHERE is_active=1)").fetchone()[0]
print(f"SUM|{total}|{main_count}|{face_count}|{reid_count}|{pose_count}")
conn.close()
'''

PAYLOAD = base64.b64encode(QUERY_SCRIPT.encode()).decode()

# ---- color helpers (ANSI for Windows 10+) ----
os.system("")  # enable ANSI on Windows
C_RESET = "\033[0m"
C_BOLD = "\033[1m"
C_DIM = "\033[2m"
C_GREEN = "\033[32m"
C_YELLOW = "\033[33m"
C_CYAN = "\033[36m"
C_MAGENTA = "\033[35m"
C_RED = "\033[31m"
C_BG_GREEN = "\033[42m"
C_BG_RED = "\033[41m"

HEADER = f"{C_BOLD}{'ID':>4} {'姓名':<8} 主脸 face reid pose  状态{C_RESET}"
SEP = f"{C_DIM}{'─'*52}{C_RESET}"


def fetch(ssh):
    """执行远端查询，返回 [(id, name, main, face, reid, pose), ...], summary"""
    _, stdout, _ = ssh.exec_command(
        f"echo {PAYLOAD} | base64 -d | python3", timeout=10
    )
    lines = stdout.read().decode().strip().split("\n")
    rows = []
    summary = None
    for line in lines:
        if not line.strip():
            continue
        parts = line.split("|")
        if parts[0] == "SUM":
            summary = tuple(parts[1:])
        else:
            rows.append((int(parts[0]), parts[1], int(parts[2]), int(parts[3]), int(parts[4]), int(parts[5])))
    return rows, summary


def status_icon(main, face, reid, pose):
    """生成状态标记"""
    parts = []
    if main:
        parts.append(f"{C_GREEN}●{C_RESET}")
    else:
        parts.append(f"{C_RED}○{C_RESET}")
    if face:
        parts.append(f"{C_CYAN}{face}{C_RESET}")
    else:
        parts.append(f"{C_DIM}0{C_RESET}")
    if reid:
        parts.append(f"{C_MAGENTA}{reid}{C_RESET}")
    else:
        parts.append(f"{C_DIM}0{C_RESET}")
    if pose:
        parts.append(f"{C_YELLOW}{pose}{C_RESET}")
    else:
        parts.append(f"{C_DIM}0{C_RESET}")
    return "  ".join(parts)


def label(main, face, reid, pose):
    """学习状态标签"""
    tags = []
    if main:
        tags.append("主")
    if face:
        tags.append(f"脸×{face}")
    if reid:
        tags.append(f"R×{reid}")
    if pose:
        tags.append(f"P×{pose}")
    if not tags:
        return f"{C_RED}空{C_RESET}"
    if not main:
        return f"{C_YELLOW}缺主{C_RESET}"
    return f"{C_GREEN}{'+'.join(tags)}{C_RESET}"


def main():
    print(f"{C_BOLD}ReID 学习状态监控  —  {HOST}{C_RESET}")
    print(f"刷新间隔: 1s | {C_DIM}Ctrl+C 退出{C_RESET}")
    print()
    print(HEADER)
    print(SEP)

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=PWD, timeout=10)

    prev = {}  # person_id → (main, face, reid, pose)

    try:
        while True:
            try:
                rows, summary = fetch(client)
            except Exception:
                # SSH 断开重连
                try:
                    client.close()
                except Exception:
                    pass
                client = paramiko.SSHClient()
                client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                client.connect(HOST, username=USER, password=PWD, timeout=10)
                rows, summary = fetch(client)

            # 清屏 + 回退光标到头部下方
            sys.stdout.write(f"\033[{len(rows) + 4}A")
            sys.stdout.write("\033[J")

            now = datetime.now().strftime("%H:%M:%S")
            print(f"{C_DIM}{now}{C_RESET}")
            print(HEADER)
            print(SEP)

            changed = 0
            for r in rows:
                pid, name, main, face, reid, pose = r
                key = (main, face, reid, pose)
                is_new = pid not in prev
                is_changed = not is_new and prev[pid] != key

                # 高亮变化行
                if is_changed:
                    changed += 1
                    prefix = f"{C_BG_GREEN} {C_RESET}"
                else:
                    prefix = " "

                print(f"{prefix}{pid:>4} {name:<8} {status_icon(main, face, reid, pose)}  {label(main, face, reid, pose)}")
                prev[pid] = key

            print(SEP)
            if summary:
                t, mc, fc, rc, pc = summary
                print(f"{C_DIM}  合计 {t}人 | 主脸 {mc} | face {fc} | reid {rc} | pose {pc}{C_RESET}")
            if changed:
                print(f"{C_BOLD}{C_GREEN}  ▲ {changed} 人发生变化{C_RESET}")

            sys.stdout.flush()
            time.sleep(1)

    except KeyboardInterrupt:
        print(f"\n{C_DIM}已退出{C_RESET}")
    finally:
        client.close()


if __name__ == "__main__":
    main()
