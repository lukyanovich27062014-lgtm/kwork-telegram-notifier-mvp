"""Юнит-тесты дедупликации в SeenStore."""

from __future__ import annotations

from pathlib import Path

import pytest

from kwork_notifier.storage import SeenStore


@pytest.fixture
async def store(tmp_path: Path) -> SeenStore:
    s = SeenStore(tmp_path / "seen.sqlite")
    await s.init()
    yield s
    await s.close()


async def test_is_seen_returns_false_for_unknown(store: SeenStore) -> None:
    assert await store.is_seen(42) is False


async def test_mark_then_is_seen_returns_true(store: SeenStore) -> None:
    await store.mark_seen(100, "Нужен сайт на WordPress", category_id=41)
    assert await store.is_seen(100) is True


async def test_mark_twice_is_idempotent(store: SeenStore) -> None:
    await store.mark_seen(1, "A")
    await store.mark_seen(1, "A")
    assert await store.count() == 1


async def test_count_grows(store: SeenStore) -> None:
    for i in range(5):
        await store.mark_seen(i, f"title-{i}")
    assert await store.count() == 5


async def test_title_is_truncated_to_80_chars(store: SeenStore) -> None:
    long_title = "x" * 500
    await store.mark_seen(777, long_title)
    # Проверяем через raw sqlite, что в БД лежит 80 символов
    cur = store._conn.execute("SELECT title FROM seen_projects WHERE project_id = 777")
    row = cur.fetchone()
    assert row is not None
    assert len(row[0]) == 80


async def test_gc_old_deletes_nothing_for_recent(store: SeenStore) -> None:
    await store.mark_seen(1, "A")
    deleted = await store.gc_old(days=30)
    assert deleted == 0


async def test_gc_old_deletes_only_stale_records(store: SeenStore) -> None:
    """gc_old(days=30) удаляет только записи старше 30 дней."""
    # Свежая — должна остаться
    await store.mark_seen(1, "fresh")
    # "Старая" — вставляем напрямую с seen_at 40 дней назад
    store._conn.execute(
        "INSERT INTO seen_projects (project_id, title, seen_at) "
        "VALUES (?, ?, datetime('now', '-40 days'))",
        (2, "stale"),
    )
    assert await store.count() == 2
    deleted = await store.gc_old(days=30)
    assert deleted == 1
    assert await store.is_seen(1) is True
    assert await store.is_seen(2) is False


async def test_survives_reopen(tmp_path: Path) -> None:
    """Данные должны переживать закрытие-открытие БД."""
    db_file = tmp_path / "seen.sqlite"

    s1 = SeenStore(db_file)
    await s1.init()
    await s1.mark_seen(999, "persistent")
    await s1.close()

    s2 = SeenStore(db_file)
    await s2.init()
    try:
        assert await s2.is_seen(999) is True
    finally:
        await s2.close()
