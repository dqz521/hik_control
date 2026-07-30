# -*- coding: utf-8 -*-
"""
人员数据库模块 - 存储已知人员、进出记录、陌生人记录
"""
import os
import sqlite3
from datetime import datetime, timedelta
from contextlib import contextmanager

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

    # 索引
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_access_time ON access_records(timestamp DESC)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_access_person ON access_records(person_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_access_direction ON access_records(direction)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_stranger_seen ON stranger_records(last_seen DESC)')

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
    """删除已知人员"""
    with get_person_conn() as conn:
        conn.execute('DELETE FROM known_persons WHERE id=?', (person_id,))
        conn.commit()
        print(f"[PersonDB] Deleted person #{person_id}")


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
    """
    with get_person_conn() as conn:
        rows = conn.execute('''
            SELECT a.person_id, a.person_name, a.timestamp as entry_time, a.face_photo_path,
                   a.is_stranger, a.confidence, k.department, k.phone
            FROM access_records a
            LEFT JOIN known_persons k ON a.person_id = k.id
            WHERE a.direction = 'enter'
              AND a.id IN (
                  SELECT MAX(id) FROM access_records
                  WHERE person_id = a.person_id OR
                        (person_id IS NULL AND a.person_id IS NULL AND person_name = a.person_name)
                  GROUP BY COALESCE(person_id, person_name || '_stranger')
              )
              AND NOT EXISTS (
                  SELECT 1 FROM access_records e
                  WHERE (e.person_id = a.person_id OR
                         (e.person_id IS NULL AND a.person_id IS NULL AND e.person_name = a.person_name))
                    AND e.direction = 'exit'
                    AND e.timestamp > a.timestamp
              )
            ORDER BY a.timestamp DESC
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
    """获取所有人员（含人脸注册状态）"""
    with get_person_conn() as conn:
        rows = conn.execute(
            '''SELECT id, name, department, phone, face_photo_path, is_active,
                      created_at, updated_at,
                      CASE WHEN face_photo_path IS NOT NULL THEN 1 ELSE 0 END as has_face,
                      CASE WHEN face_embedding IS NOT NULL THEN 1 ELSE 0 END as has_embedding
               FROM known_persons ORDER BY name'''
        ).fetchall()
        return [dict(r) for r in rows]
