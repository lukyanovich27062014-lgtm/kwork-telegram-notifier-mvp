"""Прогон парсера в DRY_RUN режиме на указанное время (по умолчанию 3 минуты).

В этом режиме:
- Telegram-сообщения НЕ отправляются, только печатаются в stdout
- Бот НЕ запускается в polling (иначе он бы конфликтовал с реальным, если тот работает)
- Один тик выполняется и выводится результат, потом пауза, потом ещё тик

Запуск:
    source .venv/bin/activate
    python scripts/dry_run.py          # 3 минуты
    python scripts/dry_run.py 60       # 60 секунд
"""

from __future__ import annotations

import asyncio
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kwork_notifier.config import Settings  # noqa: E402
from kwork_notifier.formatter import format_project  # noqa: E402
from kwork_notifier.kwork_client import KworkClient  # noqa: E402


async def main(duration_sec: int) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    settings = Settings()
    categories = settings.load_categories()
    category_ids = sorted({c.id for c in categories})
    category_name_by_id = {c.id: c.name for c in categories}

    print(f"DRY-RUN: {duration_sec} сек, категории {category_ids}")

    client = KworkClient(settings)
    username = await client.connect()
    print(f"Залогинен: {username}")

    started_at = datetime.now(timezone.utc)
    seen_in_session: set[int] = set()
    tick_num = 0

    try:
        while (datetime.now(timezone.utc) - started_at).total_seconds() < duration_sec:
            tick_num += 1
            print(f"\n{'=' * 60}")
            print(f"Тик #{tick_num}")
            print(f"{'=' * 60}")

            projects = await client.fetch_projects(category_ids)
            new_in_this_tick = [p for p in projects if p.id not in seen_in_session]
            print(f"Всего: {len(projects)} | Новых за сессию: {len(new_in_this_tick)}")

            for p in new_in_this_tick[:3]:  # показываем до 3 первых новых
                seen_in_session.add(p.id)
                if p.category_id in category_name_by_id:
                    p = p.model_copy(update={"category_name": category_name_by_id[p.category_id]})
                msgs = format_project(p)
                print(f"\n--- [{len(msgs)} сообщ.] {p.title[:70]} ---")
                for i, m in enumerate(msgs, 1):
                    print(f"[сообщение {i}/{len(msgs)}, {len(m)} символов]")
                    print(m[:800])
                    if len(m) > 800:
                        print(f"... (ещё {len(m) - 800} символов)")

            for p in new_in_this_tick[3:]:
                seen_in_session.add(p.id)

            # До следующего тика — 70 сек (дневной режим по умолчанию)
            remaining = duration_sec - (datetime.now(timezone.utc) - started_at).total_seconds()
            if remaining <= 0:
                break
            sleep_for = min(70, remaining)
            print(f"\n... ожидание {int(sleep_for)} сек до следующего тика ...")
            await asyncio.sleep(sleep_for)
    finally:
        await client.close()
        print("\n\nDRY-RUN завершён.")


if __name__ == "__main__":
    duration = int(sys.argv[1]) if len(sys.argv) > 1 else 180
    asyncio.run(main(duration))
