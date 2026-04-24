"""Глобальный rate-limiter для Telegram Bot API.

Telegram имеет два ограничения:
- ~30 сообщений в секунду глобально на бота
- 20 сообщений в минуту на один chat_id (для групповых/канальных)

Берём с запасом: 25 msg/s + 20 msg/min per chat.
Реализация — sliding window: храним timestamps последних отправок.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque


class RateLimiter:
    def __init__(
        self,
        global_per_second: int = 25,
        per_chat_per_minute: int = 20,
    ) -> None:
        self._global_limit = global_per_second
        self._per_chat_limit = per_chat_per_minute

        # timestamps отправок — разделены по chat_id и глобально
        self._global_history: deque[float] = deque()
        self._per_chat_history: dict[int, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def acquire(self, chat_id: int) -> None:
        """Блокируется столько, сколько нужно, чтобы не превысить лимиты."""
        while True:
            async with self._lock:
                now = time.monotonic()
                # Чистим истории
                self._trim(self._global_history, now - 1.0)
                chat_deq = self._per_chat_history.setdefault(chat_id, deque())
                self._trim(chat_deq, now - 60.0)

                # Проверяем лимиты
                global_wait = 0.0
                chat_wait = 0.0

                if len(self._global_history) >= self._global_limit:
                    # Нужно подождать, пока старейший выйдет из окна.
                    global_wait = 1.0 - (now - self._global_history[0])

                if len(chat_deq) >= self._per_chat_limit:
                    chat_wait = 60.0 - (now - chat_deq[0])

                wait = max(global_wait, chat_wait, 0.0)
                if wait <= 0:
                    # Место есть — записываем и выходим
                    self._global_history.append(now)
                    chat_deq.append(now)
                    return

            # Ждём вне блокировки, чтобы не блочить других
            await asyncio.sleep(wait)

    @staticmethod
    def _trim(dq: deque[float], cutoff: float) -> None:
        while dq and dq[0] < cutoff:
            dq.popleft()
