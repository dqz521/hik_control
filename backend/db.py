# -*- coding: utf-8 -*-
"""
数据库模块 - SQLite 持久化存储
存储开关门事件记录、每日统计、开门截图
"""
import os
import sqlite3
from datetime import datetime, timedelta
from contextlib import contextmanager

DB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
DB_PATH = os.path.join(DB_DIR, "door_events.db")
SNAPSHOT_DIR = os.path.join(DB_DIR, "snapshots")


def init_db():
    """初始化数据库和目录"""
    os.makedirs(DB_DIR, exist_ok=True)
    os.makedirs(SNAPSHOT_DIR, exist_ok=True)

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    # 门事件表：记录每次开关门
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS door_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL CHECK(event_type IN ('open', 'close')),
            timestamp DATETIME DEFAULT (datetime('now', 'localtime')),
            confidence REAL DEFAULT 0,
            snapshot_path TEXT DEFAULT NULL
        )
    ''')

    # 每日统计表：按天聚合
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS door_daily_stats (
            date TEXT PRIMARY KEY,
            open_count INTEGER DEFAULT 0,
            close_count INTEGER DEFAULT 0
        )
    ''')

    # 索引：加速按时间查询
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_events_timestamp
        ON door_events(timestamp DESC)
    ''')
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_events_type
        ON door_events(event_type)
    ''')

    conn.commit()
    conn.close()
    print(f"[DB] 数据库已初始化: {DB_PATH}")
    print(f"[DB] 截图目录: {SNAPSHOT_DIR}")


@contextmanager
def get_conn():
    """获取数据库连接（上下文管理器，自动关闭）"""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


# ============================================================
# 事件写入
# ============================================================

def insert_door_event(event_type, confidence=0.0, snapshot_bytes=None):
    """
    插入一条开门/关门事件
    返回: 事件 ID
    """
    snapshot_path = None
    if snapshot_bytes and event_type == 'open':
        # 保存截图文件
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"open_{timestamp}.jpg"
        filepath = os.path.join(SNAPSHOT_DIR, filename)
        with open(filepath, 'wb') as f:
            f.write(snapshot_bytes)
        snapshot_path = filepath
        print(f"[DB] 截图已保存: {filepath}")

    with get_conn() as conn:
        cursor = conn.execute(
            'INSERT INTO door_events (event_type, confidence, snapshot_path) VALUES (?, ?, ?)',
            (event_type, round(confidence, 2), snapshot_path)
        )
        event_id = cursor.lastrowid
        conn.commit()
        print(f"[DB] 事件已记录: id={event_id}, type={event_type}, conf={confidence:.0%}")
        return event_id


def upsert_daily_stats():
    """更新今日统计（开门+1）"""
    today = datetime.now().strftime("%Y-%m-%d")
    with get_conn() as conn:
        conn.execute('''
            INSERT INTO door_daily_stats (date, open_count, close_count)
            VALUES (?, 1, 0)
            ON CONFLICT(date) DO UPDATE SET open_count = open_count + 1
        ''', (today,))
        conn.commit()


# ============================================================
# 查询
# ============================================================

def get_recent_opens(limit=10):
    """
    获取最近 N 次开门记录（含截图路径）
    返回: list of dict
    """
    with get_conn() as conn:
        rows = conn.execute(
            'SELECT id, event_type, timestamp, confidence, snapshot_path '
            'FROM door_events WHERE event_type = "open" '
            'ORDER BY timestamp DESC LIMIT ?',
            (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_total_open_count():
    """获取总开门次数"""
    with get_conn() as conn:
        row = conn.execute(
            'SELECT COUNT(*) as cnt FROM door_events WHERE event_type = "open"'
        ).fetchone()
        return row['cnt'] if row else 0


def get_today_stats():
    """获取今日统计"""
    today = datetime.now().strftime("%Y-%m-%d")
    with get_conn() as conn:
        row = conn.execute(
            'SELECT open_count, close_count FROM door_daily_stats WHERE date = ?',
            (today,)
        ).fetchone()
        if row:
            return {"date": today, "open_count": row["open_count"], "close_count": row["close_count"]}
        return {"date": today, "open_count": 0, "close_count": 0}


def get_week_stats():
    """获取近 7 天统计"""
    result = {}
    with get_conn() as conn:
        for i in range(6, -1, -1):
            d = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
            row = conn.execute(
                'SELECT open_count FROM door_daily_stats WHERE date = ?', (d,)
            ).fetchone()
            result[d] = row["open_count"] if row else 0
    return result


def get_hourly_today():
    """获取今日每小时开门次数（从事件表实时计算）"""
    today = datetime.now().strftime("%Y-%m-%d")
    hourly = {}
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT strftime('%H', timestamp) as hour, COUNT(*) as cnt "
            "FROM door_events "
            "WHERE event_type = 'open' AND date(timestamp) = ? "
            "GROUP BY hour",
            (today,)
        ).fetchall()
        for r in rows:
            hourly[r['hour']] = r['cnt']
    return hourly


def get_all_stats():
    """获取全部统计数据（兼容旧接口格式）"""
    today = datetime.now().strftime("%Y-%m-%d")
    today_data = get_today_stats()
    week_data = get_week_stats()
    hourly_data = get_hourly_today()
    return {
        "today": today_data["open_count"],
        "today_total": today_data["open_count"],
        "hourly_today": hourly_data,
        "week": week_data,
        "total": get_total_open_count(),
    }


def get_snapshot_path(event_id):
    """根据事件 ID 获取截图路径"""
    with get_conn() as conn:
        row = conn.execute(
            'SELECT snapshot_path FROM door_events WHERE id = ?', (event_id,)
        ).fetchone()
        return row['snapshot_path'] if row else None


# ============================================================
# 清理
# ============================================================

def cleanup_old_snapshots(keep_days=30):
    """清理超过 N 天的旧截图"""
    cutoff = (datetime.now() - timedelta(days=keep_days)).strftime("%Y-%m-%d")
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, snapshot_path FROM door_events "
            "WHERE event_type='open' AND date(timestamp) < ? AND snapshot_path IS NOT NULL",
            (cutoff,)
        ).fetchall()
        deleted = 0
        for r in rows:
            path = r['snapshot_path']
            if path and os.path.exists(path):
                os.remove(path)
                deleted += 1
        # 清除数据库中的路径引用
        conn.execute(
            "UPDATE door_events SET snapshot_path = NULL "
            "WHERE event_type='open' AND date(timestamp) < ?",
            (cutoff,)
        )
        conn.commit()
    print(f"[DB] 已清理 {deleted} 张过期截图（保留最近 {keep_days} 天）")
