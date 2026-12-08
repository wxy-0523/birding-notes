"""在本机保存和读取观鸟日志。"""

import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime


def plain_journal_text(body):
    """清理 AI 常用的 Markdown 标记，保留文字和换行。"""
    body = body.replace("\r\n", "\n").strip()
    body = re.sub(r"^[ \t]*`{3}(?:markdown|md|text|plaintext)?[ \t]*$", "", body,
                  flags=re.MULTILINE | re.IGNORECASE)
    body = re.sub(r"^[ \t]{0,3}(?:#{1,6}|[-*+•]|[0-9]{1,2}[.)])[ \t]+", "", body, flags=re.MULTILINE)
    body = re.sub(r"(?<![A-Za-z0-9_*])(\*{1,3}|_{1,3})(?=\S)([^\n]+?)(?<=\S)\1(?![A-Za-z0-9_*])",
                  r"\2", body)
    return body.strip()


class Journal:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.path)
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            with connection:
                connection.execute("""
                    CREATE TABLE IF NOT EXISTS entries (
                        id INTEGER PRIMARY KEY,
                        created_at TEXT NOT NULL,
                        body TEXT NOT NULL
                    )
                """)
                connection.execute("""
                    CREATE TABLE IF NOT EXISTS entry_photos (
                        entry_id INTEGER NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
                        position INTEGER NOT NULL,
                        filename TEXT NOT NULL,
                        content BLOB NOT NULL,
                        PRIMARY KEY (entry_id, position)
                    )
                """)
                yield connection
        finally:
            connection.close()

    def save(self, body, photos=()):
        body = body.strip()
        if not body and not photos:
            raise ValueError("日志内容为空。")
        created_at = datetime.now().astimezone().isoformat(timespec="microseconds")
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO entries (created_at, body) VALUES (?, ?)", (created_at, body)
            )
            entry_id = cursor.lastrowid
            connection.executemany(
                "INSERT INTO entry_photos (entry_id, position, filename, content) VALUES (?, ?, ?, ?)",
                ((entry_id, position, filename, content) for position, (filename, content) in enumerate(photos)),
            )
            return entry_id

    def entries(self):
        if not self.path.exists():
            return []
        with self._connect() as connection:
            return connection.execute(
                "SELECT id, created_at, substr(body, 1, 80) FROM entries ORDER BY id DESC"
            ).fetchall()

    def read(self, entry_id):
        if not self.path.exists():
            return None
        with self._connect() as connection:
            return connection.execute(
                "SELECT id, created_at, body FROM entries WHERE id = ?", (entry_id,)
            ).fetchone()

    def photos(self, entry_id, created_at):
        if not self.path.exists():
            return []
        with self._connect() as connection:
            return connection.execute(
                """
                SELECT filename, content FROM entry_photos
                JOIN entries ON entries.id = entry_photos.entry_id
                WHERE entries.id = ? AND entries.created_at = ? ORDER BY position
                """,
                (entry_id, created_at),
            ).fetchall()

    def delete(self, entry_id, created_at):
        if not self.path.exists():
            return False
        with self._connect() as connection:
            cursor = connection.execute("DELETE FROM entries WHERE id = ? AND created_at = ?", (entry_id, created_at))
            return cursor.rowcount == 1
