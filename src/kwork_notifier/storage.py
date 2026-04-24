"""SQLite-хранилище уже показанных заказов (дедупликация)."""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path


_SCHEMA = """
CREATE TABLE IF NOT EXISTS seen_projects (
    project_id  INTEGER PRIMARY KEY,
    title       TEXT NOT NULL,
    category_id INTEGER,
    seen_at     TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_seen_at ON seen_projects(seen_at);
"""


class SeenStore:
    """Минималистичный wrapper над sqlite3. Один процесс — одно соединение.

    Синхронный sqlite3 оборачивается в run_in_executor, чтобы не блокировать
    event loop. Частота обращений << 1/сек, этого более чем достаточно.
    """

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._conn: sqlite3.Connection | None = None

    async def init(self) -> None:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._init_sync)

    def _init_sync(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(
            str(self._db_path),
            isolation_level=None,  # autocommit
            check_same_thread=False,  # разрешаем использование из executor-threads
        )
        self._conn.executescript(_SCHEMA)

    async def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    # --- операции ---

    async def is_seen(self, project_id: int) -> bool:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._is_seen_sync, project_id)

    def _is_seen_sync(self, project_id: int) -> bool:
        assert self._conn is not None, "SeenStore не инициализирован (вызови init())"
        cur = self._conn.execute(
            "SELECT 1 FROM seen_projects WHERE project_id = ? LIMIT 1",
            (project_id,),
        )
        return cur.fetchone() is not None

    async def mark_seen(
        self, project_id: int, title: str, category_id: int | None = None
    ) -> None:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(
            None, self._mark_seen_sync, project_id, title, category_id
        )

    def _mark_seen_sync(
        self, project_id: int, title: str, category_id: int | None
    ) -> None:
        assert self._conn is not None
        self._conn.execute(
            "INSERT OR IGNORE INTO seen_projects (project_id, title, category_id) "
            "VALUES (?, ?, ?)",
            (project_id, title[:80], category_id),
        )

    async def gc_old(self, days: int = 30) -> int:
        """Удаляет записи старше N дней. Возвращает число удалённых строк."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._gc_old_sync, days)

    def _gc_old_sync(self, days: int) -> int:
        assert self._conn is not None
        cur = self._conn.execute(
            "DELETE FROM seen_projects "
            "WHERE seen_at < datetime('now', ?)",
            (f"-{int(days)} days",),
        )
        return cur.rowcount

    async def count(self) -> int:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._count_sync)

    def _count_sync(self) -> int:
        assert self._conn is not None
        cur = self._conn.execute("SELECT COUNT(*) FROM seen_projects")
        row = cur.fetchone()
        return int(row[0]) if row else 0
