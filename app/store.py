# -*- coding: utf-8 -*-
"""阅读进度与书籍索引（SQLite）。"""

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime


SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    title TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    mtime REAL NOT NULL DEFAULT 0,
    updated TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS progress (
    book_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT '',
    page INTEGER NOT NULL DEFAULT 1,
    total INTEGER NOT NULL DEFAULT 0,
    percent REAL NOT NULL DEFAULT 0,
    locator TEXT NOT NULL DEFAULT '',
    updated TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_progress_updated ON progress(updated);
"""


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _path_value(path):
    """SQLite 的 TEXT 存不了 surrogateescape 字符，必要时改成 BLOB。"""
    raw = os.fsencode(path)
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return sqlite3.Binary(raw)
    return path


def _path_text(value):
    if isinstance(value, memoryview):
        value = bytes(value)
    if isinstance(value, (bytes, bytearray)):
        return os.fsdecode(bytes(value))
    return value


def _book_row(row):
    data = dict(row)
    data["path"] = _path_text(data.get("path"))
    return data


class Store(object):
    def __init__(self, db_path):
        self.db_path = db_path
        parent = os.path.dirname(db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(SCHEMA)

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.db_path, timeout=20)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
            yield connection
            connection.commit()
        finally:
            connection.close()

    def get_book(self, bid):
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id, path, title, size, mtime FROM books WHERE id = ?",
                (bid,),
            ).fetchone()
        return _book_row(row) if row else None

    def ensure_book(self, bid, path, title, size, mtime):
        """打开书籍时登记；书名始终跟随磁盘上的原始文件名。"""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id FROM books WHERE id = ?", (bid,),
            ).fetchone()
            now = _now()
            path_value = _path_value(path)
            if row:
                connection.execute(
                    "UPDATE books SET path = ?, title = ?, size = ?, mtime = ?, "
                    "updated = ? WHERE id = ?",
                    (path_value, title, size, mtime, now, bid),
                )
            else:
                connection.execute(
                    "INSERT INTO books (id, path, title, size, mtime, updated) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (bid, path_value, title, size, mtime, now),
                )
        return self.get_book(bid)

    def get_progress(self, bid):
        with self._connect() as connection:
            row = connection.execute(
                "SELECT book_id, kind, page, total, percent, locator, updated "
                "FROM progress WHERE book_id = ?", (bid,),
            ).fetchone()
        return dict(row) if row else None

    def save_progress(self, bid, kind, page, total, percent, locator):
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO progress "
                "(book_id, kind, page, total, percent, locator, updated) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    bid, kind, int(page), int(total), float(percent),
                    locator or "", _now(),
                ),
            )

    def recent(self, limit=8):
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT b.id, b.path, b.title, p.kind, p.page, p.total, "
                "p.percent, p.locator, p.updated "
                "FROM progress p JOIN books b ON b.id = p.book_id "
                "ORDER BY p.updated DESC LIMIT ?", (int(limit),),
            ).fetchall()
        return [_book_row(row) for row in rows]
