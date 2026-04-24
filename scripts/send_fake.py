"""Ручной тест Telegram-уведомления: посылает ОДНО форматированное фейковое
сообщение в твой чат. Проверяет, что токен валиден, chat_id правильный,
HTML-разметка приходит красиво, разбиение длинных описаний работает.

Запуск:
    source .venv/bin/activate
    python scripts/send_fake.py
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kwork_notifier.bot import NotifierBot  # noqa: E402
from kwork_notifier.config import Settings  # noqa: E402
from kwork_notifier.formatter import format_project  # noqa: E402
from kwork_notifier.models import Project  # noqa: E402
from kwork_notifier.state import AppState  # noqa: E402
from kwork_notifier.storage import SeenStore  # noqa: E402

_LONG_DESCRIPTION = (
    "Нужен опытный разработчик для создания парсера кворковских заказов. "
    "Проект для личного использования, некоммерческий. Работа делается в связке "
    "Python + aiogram + SQLite + Telegram Bot API. Все детали техзадания обсудим "
    "в личных сообщениях. Работу оцениваю по итогу, ориентируюсь на 10-15 тысяч. "
    "Срок — неделя. Жду отклики.\n\n"
    "Требования: чистый код, без лишних библиотек, подробные комментарии. "
    + "Длинный хвост описания для проверки split-логики. " * 30
)


async def main() -> None:
    settings = Settings()
    # SeenStore и AppState нужны только как зависимости для бота — не используем
    storage = SeenStore(settings.db_full_path)
    await storage.init()
    state = AppState(settings.state_full_path)

    bot = NotifierBot(settings, state, storage)

    try:
        print("→ Проверяем токен бота...")
        username = await bot.verify_token()
        print(f"  ✓ Бот: @{username}")

        # Короткое сообщение (1 часть)
        short = Project(
            id=111111,
            title="ТЕСТ: короткий заказ",
            description="Это тестовое уведомление от парсера Kwork. Если ты это читаешь — бот работает.",
            price_from=5000.0,
            price_to=10000.0,
            deadline_days=3,
            customer_name="Тестовый Заказчик",
            url="https://kwork.ru/projects/111111/view",
            category_id=41,
            category_name="Скрипты, боты и mini apps (тест)",
            posted_at=datetime.now(timezone.utc),
            offers_count=0,
        )

        print("→ Шлём короткое тестовое сообщение...")
        msgs = format_project(short)
        print(f"  (сгенерировано {len(msgs)} сообщение(ий))")
        await bot.send_notification(msgs)
        print("  ✓ Отправлено.")

        # Длинное сообщение (2+ части)
        long = short.model_copy(update={"id": 222222, "title": "ТЕСТ: длинное описание — split на 2+ сообщения", "description": _LONG_DESCRIPTION})
        print("→ Шлём длинное тестовое сообщение...")
        msgs = format_project(long)
        print(f"  (сгенерировано {len(msgs)} сообщение(ий))")
        await bot.send_notification(msgs)
        print("  ✓ Отправлено.")

        print("\n🎉 Оба сообщения улетели. Проверь свой Telegram — они должны быть у тебя.")
    finally:
        await bot.close()
        await storage.close()


if __name__ == "__main__":
    asyncio.run(main())
