"""Ручной тест KworkClient: логин + один запрос проектов.

Запуск:
    source .venv/bin/activate
    python scripts/test_kwork_fetch.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kwork_notifier.config import PROJECT_ROOT, Settings  # noqa: E402
from kwork_notifier.kwork_client import KworkClient  # noqa: E402


async def main() -> None:
    settings = Settings()

    # Читаем категории из config/categories.json, если он есть.
    categories_path = PROJECT_ROOT / "config" / "categories.json"
    if not categories_path.exists():
        print(
            f"⚠️ Не нашёл {categories_path.relative_to(PROJECT_ROOT)}.\n"
            "   Сначала запусти: python scripts/resolve_categories.py"
        )
        return
    data = json.loads(categories_path.read_text(encoding="utf-8"))
    categories = data.get("categories", [])
    if not categories:
        print("⚠️ В categories.json нет категорий")
        return

    # parent_category_id — именно по нему фильтрует API (уровень 2)
    parent_ids: list[int] = sorted(
        {int(c["parent_category_id"]) for c in categories if c.get("parent_category_id")}
    )
    print(f"→ Парсим категории уровня 2: {parent_ids}")

    client = KworkClient(settings)
    print("→ Логинимся...")
    username = await client.connect()
    print(f"  ✓ Залогинились как: {username}")

    try:
        print(f"→ Запрашиваем проекты (один API-запрос)...")
        projects = await client.fetch_projects(parent_ids)
        print(f"  ✓ Получено проектов: {len(projects)}")

        if projects:
            p = projects[0]
            print(
                "\n--- Пример первого проекта ---\n"
                f"ID: {p.id}\n"
                f"Заголовок: {p.title}\n"
                f"Бюджет: {p.price_from}..{p.price_to}\n"
                f"Срок (дней): {p.deadline_days}\n"
                f"Откликов: {p.offers_count}\n"
                f"Заказчик: {p.customer_name}\n"
                f"Категория (уровень 2): {p.category_id}\n"
                f"URL: {p.url}\n"
                f"Опубликован: {p.posted_at}\n"
                f"Описание (первые 200): {(p.description or '')[:200]}"
            )
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
