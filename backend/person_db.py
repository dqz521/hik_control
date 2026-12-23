# -*- coding: utf-8 -*-
"""
人员数据库模块 - 存储已知人员、进出记录、陌生人记录
"""
import os
import sqlite3
from datetime import datetime, timedelta
from contextlib import contextmanager

import numpy as np

# 样本去重阈值（余弦相似度）
SAMPLE_DEDUP_SIM = 0.65
# ReID 单独去重阈值（v4.18）：拦截同衣近重复帧（同事件 cos≈0.60），
# 让 20 个槽位覆盖更多不同穿着；换装样本 cos≈0.48 不受影响
SAMPLE_DEDUP_SIM_REID = 0.58
# 自动来源样本配额（手工注册来源不受此限）
MAX_AUTO_FACE_SAMPLES = 10
MAX_AUTO_REID_SAMPLES = 20
MAX_AUTO_GAIT_SAMPLES = 15

DB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
PERSON_DB_PATH = os.path.join(DB_DIR, "personnel.db")
FACE_DATA_DIR = os.path.join(DB_DIR, "faces")


def init_person_db():
    """初始化人员数据库"""
    os.makedirs(DB_DIR, exist_ok=True)
    os.makedirs(FACE_DATA_DIR, exist_ok=True)

    conn = sqlite3.connect(PERSON_DB_PATH)
    cursor = conn.cursor()

    # 已知人员表
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS known_persons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            department TEXT DEFAULT '',
            phone TEXT DEFAULT '',
            face_embedding BLOB DEFAULT NULL,
            face_photo_path TEXT DEFAULT NULL,
            is_active INTEGER DEFAULT 1,
            created_at DATETIME DEFAULT (datetime('now', 'localtime')),
            updated_at DATETIME DEFAULT (datetime('now', 'localtime'))
        )
    ''')

    # 进出记录表
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS access_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            person_id INTEGER DEFAULT NULL,
            person_name TEXT DEFAULT '陌生人',
            direction TEXT NOT NULL CHECK(direction IN ('enter', 'exit')),
            confidence REAL DEFAULT 0,
            face_photo_path TEXT DEFAULT NULL,
            is_stranger INTEGER DEFAULT 0,
            timestamp DATETIME DEFAULT (datetime('now', 'localtime')),
            FOREIGN KEY (person_id) REFERENCES known_persons(id)
        )
    ''')

    # 陌生人记录表
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS stranger_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            face_embedding BLOB DEFAULT NULL,
            face_photo_path TEXT DEFAULT NULL,
            first_seen DATETIME DEFAULT (datetime('now', 'localtime')),
            last_seen DATETIME DEFAULT (datetime('now', 'localtime')),
            seen_count INTEGER DEFAULT 1,
            is_identified INTEGER DEFAULT 0,
            identified_as INTEGER DEFAULT NULL,
            FOREIGN KEY (identified_as) REFERENCES known_persons(id)
        )
    ''')

    # 当日人员统计
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS daily_personnel (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            total_enter INTEGER DEFAULT 0,
            total_exit INTEGER DEFAULT 0,
            peak_inside INTEGER DEFAULT 0,
            current_inside INTEGER DEFAULT 0,
            UNIQUE(date)
        )
    ''')

    # 人脸多样本图库（门禁验证自举积累 + 手工注册）
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS face_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            person_id INTEGER NOT NULL,
            embedding BLOB NOT NULL,
            sample_type TEXT DEFAULT 'face',
            source TEXT DEFAULT '',
            photo_path TEXT DEFAULT NULL,
            det_score REAL DEFAULT 0,
            created_at DATETIME DEFAULT (datetime('now', 'localtime')),
            FOREIGN KEY (person_id) REFERENCES known_persons(id)
        )
    ''')

    # 门禁验证事件 ↔ 跨越绑定记录
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS door_verifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            employee_no TEXT DEFAULT '',
            name TEXT DEFAULT '',
            verify_mode TEXT DEFAULT '',
            attendance TEXT DEFAULT '',
            person_id INTEGER DEFAULT NULL,
            cross_record_id INTEGER DEFAULT NULL,
            status TEXT DEFAULT 'pending',
            detail TEXT DEFAULT '',
            created_at DATETIME DEFAULT (datetime('now', 'localtime'))
        )
    ''')

    # 索引
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_access_time ON access_records(timestamp DESC)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_access_person ON access_records(person_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_access_direction ON access_records(direction)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_stranger_seen ON stranger_records(last_seen DESC)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_face_samples_person ON face_samples(person_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_door_verify_ts ON door_verifications(ts DESC)')

    conn.commit()
    conn.close()
    print(f"[PersonDB] 人员数据库已初始化: {PERSON_DB_PATH}")


@contextmanager
def get_person_conn():
    conn = sqlite3.connect(PERSON_DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


# ============================================================
# 已知人员管理
# ============================================================

def add_known_person(name, department="", phone="", face_photo_path=None):
    """添加已知人员"""
    with get_person_conn() as conn:
        cursor = conn.execute(
            '''INSERT INTO known_persons (name, department, phone, face_photo_path)
               VALUES (?, ?, ?, ?)''',
            (name, department, phone, face_photo_path)
        )
        conn.commit()
        pid = cursor.lastrowid
        print(f"[PersonDB] 已添加人员: id={pid}, name={name}")
        return pid


def update_person_name(person_id, name):
    """更新人员姓名（人工标注）"""
    with get_person_conn() as conn:
        conn.execute(
            'UPDATE known_persons SET name=?, updated_at=datetime("now","localtime") WHERE id=?',
            (name, person_id))
        conn.commit()


def delete_person(person_id):
    """删除已知人员（级联清理关联数据）

    - face_samples：删除（人脸/ReID 样本随人销毁）
    - access_records / door_verifications / stranger_records：
      person_id 置 NULL 保留历史（记录上的 person_name 快照仍在）
    """
    with get_person_conn() as conn:
        n = conn.execute('DELETE FROM face_samples WHERE person_id=?',
                         (person_id,)).rowcount
        conn.execute('UPDATE access_records SET person_id=NULL WHERE person_id=?',
                     (person_id,))
        conn.execute('UPDATE door_verifications SET person_id=NULL WHERE person_id=?',
                     (person_id,))
        conn.execute('UPDATE stranger_records SET identified_as=NULL WHERE identified_as=?',
                     (person_id,))
        conn.execute('DELETE FROM known_persons WHERE id=?', (person_id,))
        conn.commit()
        print(f"[PersonDB] Deleted person #{person_id} (+{n} samples)")


def get_all_known_persons():
    """获取所有已知人员"""
    with get_person_conn() as conn:
        rows = conn.execute(
            'SELECT id, name, department, phone, face_photo_path, is_active, created_at '
            'FROM known_persons ORDER BY name'
        ).fetchall()
        return [dict(r) for r in rows]


def get_person_by_id(person_id):
    """通过ID获取人员"""
    with get_person_conn() as conn:
        row = conn.execute(
            'SELECT * FROM known_persons WHERE id=?', (person_id,)
        ).fetchone()
        return dict(row) if row else None


# ============================================================
# 进出记录
# ============================================================

def insert_access_record(person_id=None, person_name="陌生人", direction="enter",
                         confidence=0.0, face_photo_path=None, is_stranger=0):
    """插入进出记录"""
    with get_person_conn() as conn:
        cursor = conn.execute(
            '''INSERT INTO access_records (person_id, person_name, direction, confidence, face_photo_path, is_stranger)
               VALUES (?, ?, ?, ?, ?, ?)''',
            (person_id, person_name, direction, round(confidence, 2), face_photo_path, is_stranger)
        )
        conn.commit()
        return cursor.lastrowid


def get_access_records(limit=50, offset=0, date=None):
    """获取进出记录"""
    with get_person_conn() as conn:
        if date:
            rows = conn.execute(
                '''SELECT * FROM access_records WHERE date(timestamp)=?
                   ORDER BY timestamp DESC LIMIT ? OFFSET ?''',
                (date, limit, offset)
            ).fetchall()
        else:
            rows = conn.execute(
                'SELECT * FROM access_records ORDER BY timestamp DESC LIMIT ? OFFSET ?',
                (limit, offset)
            ).fetchall()
        return [dict(r) for r in rows]


def get_person_records(person_id, limit=50):
    """获取特定人员的进出记录"""
    with get_person_conn() as conn:
        rows = conn.execute(
            'SELECT * FROM access_records WHERE person_id=? ORDER BY timestamp DESC LIMIT ?',
            (person_id, limit)
        ).fetchall()
        return [dict(r) for r in rows]


def get_currently_inside():
    """
    获取当前在公司内的人员列表
    逻辑：最近一次记录为 enter 且没有对应 exit 的人员

    v4.30：原实现用相关子查询 + NOT EXISTS（每次全表扫描，约 9946 行时
    单次耗时 1.47s，overlay_hud 每帧调用 → 帧处理线程被拖慢到 1.5s/帧，
    表现为识别帧率暴跌、开门截图抓不到人）。改为窗口函数按
    COALESCE(person_id, person_name||'_stranger') 分组取每组最大 id，
    只保留 direction='enter'。语义与原实现完全等价（已逐 id 校验），
    单次约 0.014s（100x+）。
    """
    with get_person_conn() as conn:
        rows = conn.execute('''
            SELECT person_id, person_name, entry_time, face_photo_path,
                   is_stranger, confidence, department, phone
            FROM (
                SELECT a.id,
                       a.person_id,
                       a.person_name,
                       a.timestamp AS entry_time,
                       a.face_photo_path,
                       a.is_stranger,
                       a.confidence,
                       a.direction,
                       k.department,
                       k.phone,
                       ROW_NUMBER() OVER (
                           PARTITION BY COALESCE(a.person_id, a.person_name || '_stranger')
                           ORDER BY a.id DESC
                       ) AS rn
                FROM access_records a
                LEFT JOIN known_persons k ON a.person_id = k.id
            )
            WHERE rn = 1 AND direction = 'enter'
            ORDER BY entry_time DESC
        ''').fetchall()
        return [dict(r) for r in rows]


def get_inside_count():
    """获取当前在内人数"""
    inside = get_currently_inside()
    return len(inside)


def get_daily_personnel_stats(date=None):
    """获取当日人员统计"""
    if date is None:
        date = datetime.now().strftime("%Y-%m-%d")

    with get_person_conn() as conn:
        # 当日进出统计
        row = conn.execute(
            'SELECT * FROM daily_personnel WHERE date=?', (date,)
        ).fetchone()

        if row:
            stats = dict(row)
        else:
            # 实时计算
            enter_count = conn.execute(
                "SELECT COUNT(*) as cnt FROM access_records WHERE direction='enter' AND date(timestamp)=?",
                (date,)
            ).fetchone()['cnt']
            exit_count = conn.execute(
                "SELECT COUNT(*) as cnt FROM access_records WHERE direction='exit' AND date(timestamp)=?",
                (date,)
            ).fetchone()['cnt']
            stats = {
                'date': date,
                'total_enter': enter_count,
                'total_exit': exit_count,
                'peak_inside': 0,
                'current_inside': get_inside_count()
            }

        return stats


def upsert_daily_personnel():
    """更新当日人员统计"""
    today = datetime.now().strftime("%Y-%m-%d")
    inside = get_inside_count()

    with get_person_conn() as conn:
        row = conn.execute(
            'SELECT * FROM daily_personnel WHERE date=?', (today,)
        ).fetchone()

        if row:
            # 更新最高峰
            new_peak = max(row['peak_inside'], inside)
            conn.execute(
                '''UPDATE daily_personnel
                   SET total_enter = total_enter + 1, peak_inside = ?, current_inside = ?
                   WHERE date = ?''',
                (new_peak, inside, today)
            )
        else:
            conn.execute(
                '''INSERT INTO daily_personnel (date, total_enter, total_exit, peak_inside, current_inside)
                   VALUES (?, 1, 0, ?, ?)''',
                (today, inside, inside)
            )
        conn.commit()


def upsert_daily_personnel_exit():
    """更新当日人员统计（离开）"""
    today = datetime.now().strftime("%Y-%m-%d")
    inside = get_inside_count()

    with get_person_conn() as conn:
        conn.execute(
            '''INSERT INTO daily_personnel (date, total_enter, total_exit, peak_inside, current_inside)
               VALUES (?, 0, 1, 0, ?)
               ON CONFLICT(date) DO UPDATE SET
               total_exit = total_exit + 1, current_inside = ?''',
            (today, inside, inside)
        )
        conn.commit()


# ============================================================
# 今日人员统计（供前端统计卡）
# ============================================================
def get_daily_stats_for_frontend():
    """返回 {total_enter, total_exit, current_inside, peak_inside}"""
    today = datetime.now().strftime("%Y-%m-%d")
    with get_person_conn() as conn:
        row = conn.execute(
            'SELECT * FROM daily_personnel WHERE date=?', (today,)
        ).fetchone()
        if row:
            return {
                "total_enter": row["total_enter"],
                "total_exit": row["total_exit"],
                "current_inside": row["current_inside"],
                "peak_inside": row["peak_inside"],
            }
        return {"total_enter": 0, "total_exit": 0, "current_inside": 0, "peak_inside": 0}


def get_person_today_stats(person_id):
    """获取某人今日统计"""
    today = datetime.now().strftime("%Y-%m-%d")
    with get_person_conn() as conn:
        enter = conn.execute(
            "SELECT COUNT(*) as cnt FROM access_records WHERE person_id=? AND direction='enter' AND date(timestamp)=?",
            (person_id, today)
        ).fetchone()['cnt']
        exit_ = conn.execute(
            "SELECT COUNT(*) as cnt FROM access_records WHERE person_id=? AND direction='exit' AND date(timestamp)=?",
            (person_id, today)
        ).fetchone()['cnt']

        last_record = conn.execute(
            'SELECT * FROM access_records WHERE person_id=? ORDER BY timestamp DESC LIMIT 1',
            (person_id,)
        ).fetchone()

        is_inside = False
        if last_record and last_record['direction'] == 'enter':
            is_inside = True

        return {
            'person_id': person_id,
            'today_enter': enter,
            'today_exit': exit_,
            'is_inside': is_inside,
            'last_record': dict(last_record) if last_record else None
        }


# ============================================================
# 人脸特征管理
# ============================================================

def update_face_embedding(person_id, embedding_bytes, face_photo_path=None):
    """更新人员的人脸特征向量"""
    with get_person_conn() as conn:
        conn.execute(
            '''UPDATE known_persons
               SET face_embedding=?, face_photo_path=COALESCE(?, face_photo_path),
                   updated_at=datetime("now","localtime")
               WHERE id=?''',
            (embedding_bytes, face_photo_path, person_id)
        )
        conn.commit()
        print(f"[PersonDB] 已更新人员 #{person_id} 的人脸特征")


def get_all_face_embeddings():
    """获取所有已注册人脸特征（用于匹配库）"""
    with get_person_conn() as conn:
        rows = conn.execute(
            'SELECT id, name, face_embedding FROM known_persons '
            'WHERE is_active=1 AND face_embedding IS NOT NULL'
        ).fetchall()
        return [dict(r) for r in rows]


def find_person_by_employee(employee_no):
    """按工号查人员（设备同步时工号写在 department 字段）"""
    if not employee_no:
        return None
    with get_person_conn() as conn:
        return conn.execute(
            'SELECT * FROM known_persons WHERE department=? AND is_active=1',
            (employee_no,)
        ).fetchone()


def find_person_by_name(name):
    """按姓名查人员"""
    if not name:
        return None
    with get_person_conn() as conn:
        return conn.execute(
            'SELECT * FROM known_persons WHERE name=? AND is_active=1',
            (name,)
        ).fetchone()


def update_access_record_identity(record_id, person_id, person_name):
    """回写跨越记录的身份（门禁绑定后修正陌生人记录）"""
    with get_person_conn() as conn:
        conn.execute(
            'UPDATE access_records SET person_id=?, person_name=?, is_stranger=0 WHERE id=?',
            (person_id, person_name, record_id)
        )
        conn.commit()


# ============================================================
# 人脸多样本图库（门禁验证自举积累）
# ============================================================

def add_face_sample(person_id, embedding_bytes, source="door_bind",
                    photo_path=None, det_score=0.0, sample_type="face",
                    max_keep=20):
    """写入人脸样本；每人每类型超出 max_keep 时按 det_score 最低淘汰"""
    with get_person_conn() as conn:
        conn.execute(
            '''INSERT INTO face_samples (person_id, embedding, sample_type, source, photo_path, det_score)
               VALUES (?,?,?,?,?,?)''',
            (person_id, embedding_bytes, sample_type, source, photo_path, det_score)
        )
        rows = conn.execute(
            '''SELECT id FROM face_samples WHERE person_id=? AND sample_type=?
               ORDER BY det_score DESC, id DESC''',
            (person_id, sample_type)
        ).fetchall()
        if len(rows) > max_keep:
            drop_ids = [r["id"] for r in rows[max_keep:]]
            conn.execute(
                f'DELETE FROM face_samples WHERE id IN ({",".join("?" * len(drop_ids))})',
                drop_ids
            )
        conn.commit()


def get_all_face_samples(sample_type="face"):
    """获取全部有效样本（匹配库用，关联姓名）"""
    with get_person_conn() as conn:
        return conn.execute(
            '''SELECT s.id, s.person_id, s.embedding, s.det_score, s.source, k.name
               FROM face_samples s JOIN known_persons k ON k.id = s.person_id
               WHERE s.sample_type=? AND k.is_active=1''',
            (sample_type,)
        ).fetchall()


def get_face_samples_for_person(person_id, sample_type="face"):
    """获取某人的全部样本（去重判定用）"""
    with get_person_conn() as conn:
        return conn.execute(
            'SELECT id, embedding, det_score FROM face_samples '
            'WHERE person_id=? AND sample_type=?',
            (person_id, sample_type)
        ).fetchall()


def store_sample_dedup(person_id, embedding, det_score=0.0, source="",
                       photo_path=None, sample_type="face", max_keep=None):
    """带去重的样本统一入库入口

    与人员主特征及已有同类样本余弦相似度 >= 去重阈值 视为重复
    （face/pose/gait 用 SAMPLE_DEDUP_SIM，reid 用 SAMPLE_DEDUP_SIM_REID）。
    自动来源（auto_cross*/door_cam）默认使用较小配额，手工注册不限。
    返回 True=已入库，False=重复丢弃。
    """
    emb = np.asarray(embedding, dtype=np.float32)
    if emb.ndim != 1 or not np.all(np.isfinite(emb)):
        return False

    dedup_sim = SAMPLE_DEDUP_SIM_REID if sample_type == "reid" else SAMPLE_DEDUP_SIM

    if max_keep is None:
        # auto_cross 带方向后缀（auto_cross_enter/exit，v4.27）也算自动来源
        if source.startswith(("auto_cross", "door_cam", "door_bind", "door_verify")):
            if sample_type == "face":
                max_keep = MAX_AUTO_FACE_SAMPLES
            elif sample_type == "reid":
                max_keep = MAX_AUTO_REID_SAMPLES
            elif sample_type == "gait":
                max_keep = MAX_AUTO_GAIT_SAMPLES
            else:
                max_keep = MAX_AUTO_REID_SAMPLES
        else:
            max_keep = 50

    # 与人员主特征比对（face 类型）
    if sample_type == "face":
        main = get_person_by_id(person_id)
        if main and main["face_embedding"]:
            ref = np.frombuffer(main["face_embedding"], dtype=np.float32)
            if ref.size == emb.size and float(np.dot(emb, ref)) >= dedup_sim:
                return False

    # 与已有同类样本比对
    for s in get_face_samples_for_person(person_id, sample_type):
        old = np.frombuffer(s["embedding"], dtype=np.float32)
        if old.size == emb.size and float(np.dot(emb, old)) >= dedup_sim:
            return False

    add_face_sample(
        person_id, emb.tobytes(), source=source, photo_path=photo_path,
        det_score=det_score, sample_type=sample_type, max_keep=max_keep)
    return True


# ============================================================
# 门禁验证事件记录
# ============================================================

def insert_door_verification(v):
    """记录门禁验证事件，返回行 id"""
    with get_person_conn() as conn:
        cur = conn.execute(
            '''INSERT INTO door_verifications (ts, employee_no, name, verify_mode, attendance, status)
               VALUES (?,?,?,?,?,'pending')''',
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
             v.get("employee_no", ""), v.get("name", ""),
             v.get("verify_mode", ""), v.get("attendance", ""))
        )
        conn.commit()
        return cur.lastrowid


def set_door_verification_result(vid, status, person_id=None, cross_record_id=None, detail=""):
    """更新验证事件的绑定结果"""
    with get_person_conn() as conn:
        conn.execute(
            '''UPDATE door_verifications
               SET status=?, person_id=?, cross_record_id=?, detail=? WHERE id=?''',
            (status, person_id, cross_record_id, detail, vid)
        )
        conn.commit()


def get_recent_door_verifications(limit=50):
    """最近门禁验证事件（调试 API 用）"""
    with get_person_conn() as conn:
        rows = conn.execute(
            'SELECT * FROM door_verifications ORDER BY id DESC LIMIT ?',
            (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def save_face_photo(person_id, jpeg_bytes):
    """保存人脸照片到磁盘，返回相对路径"""
    os.makedirs(FACE_DATA_DIR, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"person_{person_id}_{ts}.jpg"
    filepath = os.path.join(FACE_DATA_DIR, filename)
    with open(filepath, "wb") as f:
        f.write(jpeg_bytes)
    return f"data/faces/{filename}"


def get_persons_with_faces():
    """获取所有人员（含人脸注册状态 + 各模态样本计数）"""
    with get_person_conn() as conn:
        rows = conn.execute(
            '''SELECT k.id, k.name, k.department, k.phone, k.face_photo_path, k.is_active,
                      k.created_at, k.updated_at,
                      CASE WHEN k.face_photo_path IS NOT NULL THEN 1 ELSE 0 END as has_face,
                      CASE WHEN k.face_embedding IS NOT NULL THEN 1 ELSE 0 END as has_embedding,
                      (SELECT COUNT(*) FROM face_samples s WHERE s.person_id=k.id AND s.sample_type='face') as face_count,
                      (SELECT COUNT(*) FROM face_samples s WHERE s.person_id=k.id AND s.sample_type='reid') as reid_count,
                      (SELECT COUNT(*) FROM face_samples s WHERE s.person_id=k.id AND s.sample_type='gait') as gait_count
               FROM known_persons k ORDER BY k.name'''
        ).fetchall()
        return [dict(r) for r in rows]


def delete_samples(person_id, sample_type):
    """删除某人某类图库样本；face 类型同时清主特征与照片（v4.22）。

    Returns: 删除的样本条数
    """
    if sample_type not in ("face", "reid", "gait", "pose"):
        raise ValueError(f"不支持的样本类型: {sample_type}")
    with get_person_conn() as conn:
        n = conn.execute(
            'DELETE FROM face_samples WHERE person_id=? AND sample_type=?',
            (person_id, sample_type)).rowcount
        if sample_type == "face":
            conn.execute(
                'UPDATE known_persons SET face_embedding=NULL, face_photo_path=NULL WHERE id=?',
                (person_id,))
        conn.commit()
        return n
