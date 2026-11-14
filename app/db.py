"""SQLite（利用者の学習状態だけを保存）。教材は content/ のファイルが正本でDBには入れない。

migration は番号順に一度だけ適用する。コース拡張（例: ST実務経験）は名前空間付きのテーブルを
同じ仕組みで追加する。
"""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.environ.get("STUDY_DB", ROOT / "var" / "study.db"))

MIGRATIONS: list[tuple[str, str]] = [
    ("001_core", """
    CREATE TABLE attempts (
        id INTEGER PRIMARY KEY,
        course TEXT NOT NULL,
        subject TEXT NOT NULL,
        item_id TEXT NOT NULL,
        session_id INTEGER,
        mode TEXT NOT NULL,
        choice TEXT,
        correct INTEGER NOT NULL,
        confidence INTEGER,
        cause TEXT,
        elapsed_ms INTEGER,
        created_at TEXT NOT NULL
    );
    CREATE INDEX attempts_course_item ON attempts(course, item_id);
    CREATE INDEX attempts_course_time ON attempts(course, created_at);

    CREATE TABLE item_state (
        course TEXT NOT NULL,
        item_id TEXT NOT NULL,
        subject TEXT NOT NULL,
        step INTEGER NOT NULL DEFAULT 0,
        due_on TEXT,
        last_at TEXT,
        last_correct INTEGER,
        last_confidence INTEGER,
        attempts INTEGER NOT NULL DEFAULT 0,
        wrong INTEGER NOT NULL DEFAULT 0,
        favorite INTEGER NOT NULL DEFAULT 0,
        retry INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (course, item_id)
    );

    CREATE TABLE sessions (
        id INTEGER PRIMARY KEY,
        course TEXT NOT NULL,
        mode TEXT NOT NULL,
        title TEXT NOT NULL,
        config TEXT NOT NULL DEFAULT '{}',
        items TEXT NOT NULL,
        reasons TEXT NOT NULL DEFAULT '{}',
        cursor INTEGER NOT NULL DEFAULT 0,
        answers TEXT NOT NULL DEFAULT '{}',
        time_limit_sec INTEGER,
        elapsed_sec INTEGER NOT NULL DEFAULT 0,
        started_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        finished_at TEXT,
        result TEXT
    );

    CREATE TABLE activity (
        course TEXT NOT NULL,
        day TEXT NOT NULL,
        kind TEXT NOT NULL,
        seconds INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (course, day, kind)
    );

    CREATE TABLE settings (
        course TEXT NOT NULL,
        key TEXT NOT NULL,
        value TEXT NOT NULL,
        PRIMARY KEY (course, key)
    );

    CREATE TABLE ai_messages (
        id INTEGER PRIMARY KEY,
        thread TEXT NOT NULL,
        course TEXT NOT NULL,
        item_id TEXT,
        role TEXT NOT NULL,
        kind TEXT NOT NULL,
        content TEXT NOT NULL DEFAULT '',
        provider TEXT,
        model TEXT,
        status TEXT NOT NULL DEFAULT 'done',
        error TEXT,
        created_at TEXT NOT NULL,
        finished_at TEXT
    );
    CREATE INDEX ai_messages_thread ON ai_messages(thread, id);

    CREATE TABLE written_answers (
        id INTEGER PRIMARY KEY,
        course TEXT NOT NULL,
        item_id TEXT NOT NULL,
        answers TEXT NOT NULL DEFAULT '{}',
        self_grades TEXT NOT NULL DEFAULT '{}',
        elapsed_sec INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        submitted_at TEXT
    );

    CREATE TABLE essays (
        id INTEGER PRIMARY KEY,
        course TEXT NOT NULL,
        item_id TEXT NOT NULL,
        stage TEXT NOT NULL DEFAULT 'theme',
        analysis TEXT NOT NULL DEFAULT '{}',
        experience_ids TEXT NOT NULL DEFAULT '[]',
        outline TEXT NOT NULL DEFAULT '{}',
        body TEXT NOT NULL DEFAULT '{}',
        timer_started_at TEXT,
        elapsed_sec INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE essay_versions (
        id INTEGER PRIMARY KEY,
        essay_id INTEGER NOT NULL,
        body TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    );
    """),
    ("002_st_experience", """
    CREATE TABLE st_experiences (
        id INTEGER PRIMARY KEY,
        title TEXT NOT NULL,
        data TEXT NOT NULL DEFAULT '{}',
        tags TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """),
    ("003_ai_cache", """
    -- 一度作ったAIの解説を保存し、次からはAIを呼ばずに出す。教材とは別に持つ（AIの出力は教材へ書き戻さない）。
    CREATE TABLE ai_cache (
        id INTEGER PRIMARY KEY,
        item_id TEXT NOT NULL,
        key TEXT NOT NULL,
        version TEXT NOT NULL,
        content TEXT NOT NULL,
        provider TEXT NOT NULL,
        model TEXT,
        created_at TEXT NOT NULL,
        hits INTEGER NOT NULL DEFAULT 0,
        UNIQUE (item_id, key, version)
    );
    ALTER TABLE ai_messages ADD COLUMN cache_key TEXT;
    ALTER TABLE ai_messages ADD COLUMN cached INTEGER NOT NULL DEFAULT 0;
    """),
    ("004_item_reported", """
    -- 生成問題の「この問題はおかしい」。通報した時点の確認ハッシュを持ち、同じハッシュの間は出題しない
    -- （点検をやり直して中身が変われば、ハッシュが変わり通報は自動で外れる）。
    ALTER TABLE item_state ADD COLUMN reported TEXT;
    ALTER TABLE item_state ADD COLUMN reported_at TEXT;
    """),
]

_lock = threading.Lock()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = Path(path or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    with _lock:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (id TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
        done = {r[0] for r in conn.execute("SELECT id FROM schema_migrations")}
        for mid, sql in MIGRATIONS:
            if mid in done:
                continue
            conn.executescript(sql)
            conn.execute("INSERT INTO schema_migrations VALUES (?, ?)", (mid, now_iso()))
            conn.commit()


class Database:
    """接続を1本共有し、書込みはロックで直列化する（個人利用・単一プロセス前提）。"""

    def __init__(self, path: Path | None = None):
        self.conn = connect(path)
        migrate(self.conn)
        self.lock = threading.RLock()

    @contextmanager
    def tx(self):
        with self.lock:
            try:
                yield self.conn
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def q(self, sql: str, args=()) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def one(self, sql: str, args=()) -> sqlite3.Row | None:
        with self.lock:
            return self.conn.execute(sql, args).fetchone()
