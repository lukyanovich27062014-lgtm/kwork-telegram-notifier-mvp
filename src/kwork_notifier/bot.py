"""Двусторонний Telegram-бот: отправка уведомлений + обработка команд."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramRetryAfter,
)
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand,
    BotCommandScopeChat,
    Message,
    MenuButtonCommands,
)

from .config import Settings
from .rate_limiter import RateLimiter
from .state import AppState, Mode
from .storage import SeenStore

log = logging.getLogger(__name__)

# Эфемерные ответы на команды: ответ бота + сама команда пользователя
# удаляются через TTL секунд, чтобы чат не замусоривался.
_EPHEMERAL_TTL_SECONDS = 10

# Команды, которые появляются в меню "Меню" слева от поля ввода.
# Порядок — в том же порядке, что увидит пользователь.
_MENU_COMMANDS = [
    BotCommand(command="status", description="Статус парсера"),
    BotCommand(command="day", description="Дневной режим (70 сек)"),
    BotCommand(command="night", description="Ночной режим (5 мин)"),
    BotCommand(command="pause", description="Поставить на паузу"),
    BotCommand(command="resume", description="Возобновить работу"),
    BotCommand(command="help", description="Список команд"),
    BotCommand(command="start", description="Перезапустить бота"),
]


class NotifierBot:
    """Инкапсулирует Bot + Dispatcher aiogram'а.

    - `send_notification(messages)` — вызывается main-loop'ом для доставки
      отформатированных сообщений о новых заказах.
    - `run_polling()` — параллельная таска, принимает команды от пользователя.
    """

    def __init__(
        self,
        settings: Settings,
        state: AppState,
        storage: SeenStore,
    ) -> None:
        self._settings = settings
        self._state = state
        self._storage = storage

        self._bot = Bot(
            token=settings.telegram_bot_token.get_secret_value(),
            default=DefaultBotProperties(
                parse_mode=ParseMode.HTML,
                link_preview_is_disabled=True,
            ),
        )
        self._dispatcher = Dispatcher()
        self._rate_limiter = RateLimiter()
        self._register_handlers()

    # --- публичные методы, вызываемые извне ---

    async def verify_token(self) -> str:
        """Проверка токена через getMe + регистрация меню команд.
        Возвращает username бота."""
        me = await self._bot.get_me()
        await self._register_menu()
        return me.username or str(me.id)

    async def _register_menu(self) -> None:
        """Регистрирует меню-кнопку и список команд в Telegram.

        scope=Chat — команды видны только в приватном чате владельца,
        а не всем подряд, кто найдёт бота.
        """
        scope = BotCommandScopeChat(chat_id=self._settings.telegram_chat_id)
        try:
            await self._bot.set_my_commands(_MENU_COMMANDS, scope=scope)
            await self._bot.set_chat_menu_button(
                chat_id=self._settings.telegram_chat_id,
                menu_button=MenuButtonCommands(),
            )
        except TelegramAPIError as e:
            # Без меню-кнопки бот всё равно работоспособен, поэтому не падаем.
            log.warning("Не удалось зарегистрировать меню: %s", e)

    async def send_notification(self, messages: list[str]) -> None:
        """Отправка одного заказа (1..N сообщений) в целевой чат."""
        if self._settings.dry_run:
            for m in messages:
                print("=" * 60)
                print(m)
            return
        for m in messages:
            await self._send_with_retries(self._settings.telegram_chat_id, m)

    async def send_plain(self, text: str) -> None:
        """Служебное сообщение (статус, алерт) без форматирования полного заказа."""
        if self._settings.dry_run:
            print(f"[DRY_RUN plain] {text}")
            return
        await self._send_with_retries(self._settings.telegram_chat_id, text)

    async def run_polling(self) -> None:
        """Блокирующая (в смысле await) задача — aiogram polling команд."""
        # Удалим webhook, если случайно был настроен, иначе polling не работает.
        await self._bot.delete_webhook(drop_pending_updates=True)
        await self._dispatcher.start_polling(
            self._bot,
            handle_signals=False,  # сигналы ловит main.py
        )

    async def close(self) -> None:
        await self._bot.session.close()

    # --- внутреннее ---

    async def _ephemeral_reply(self, message: Message, text: str) -> None:
        """Отвечает на команду и планирует удаление обоих сообщений
        (ответа бота + самой команды пользователя) через TTL."""
        sent = await message.answer(text)
        asyncio.create_task(
            self._delete_pair_later(
                chat_id=message.chat.id,
                bot_message_id=sent.message_id,
                user_message_id=message.message_id,
                delay=_EPHEMERAL_TTL_SECONDS,
            ),
            name="ephemeral-delete",
        )

    async def _delete_pair_later(
        self,
        chat_id: int,
        bot_message_id: int,
        user_message_id: int,
        delay: float,
    ) -> None:
        """Ждёт delay сек, затем удаляет оба сообщения. Ошибки гасим тихо."""
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        # Удаляем ответ бота первым (он визуально заметнее),
        # потом саму команду пользователя.
        for mid in (bot_message_id, user_message_id):
            try:
                await self._bot.delete_message(chat_id=chat_id, message_id=mid)
            except TelegramBadRequest:
                # Уже удалено / не найдено / старше 48ч — штатный случай.
                pass
            except TelegramAPIError as e:
                log.warning(
                    "Не удалось удалить сообщение %s в чате %s: %s",
                    mid, chat_id, e,
                )

    async def _send_with_retries(self, chat_id: int, text: str) -> None:
        """Отправка с ретраями на 429 и сетевые ошибки."""
        backoffs = [1, 3, 9]
        attempt = 0
        while True:
            await self._rate_limiter.acquire(chat_id)
            try:
                await self._bot.send_message(chat_id=chat_id, text=text)
                return
            except TelegramRetryAfter as e:
                wait = int(e.retry_after) + 1
                log.warning("Telegram 429: ждём %s сек и повторяем", wait)
                await asyncio.sleep(wait)
                # не увеличиваем attempt — 429 это ожидаемая ситуация
            except TelegramAPIError as e:
                attempt += 1
                if attempt > len(backoffs):
                    log.error("Telegram API сдался после %d попыток: %s", attempt, e)
                    raise
                delay = backoffs[attempt - 1]
                log.warning(
                    "Telegram API ошибка (попытка %d/%d): %s; ждём %d сек",
                    attempt,
                    len(backoffs),
                    e,
                    delay,
                )
                await asyncio.sleep(delay)

    # --- хендлеры команд ---

    def _register_handlers(self) -> None:
        dp = self._dispatcher

        # Все сообщения фильтруем по chat_id владельца.
        allowed_chat = self._settings.telegram_chat_id

        @dp.message(F.chat.id != allowed_chat)
        async def _reject_foreigners(message: Message) -> None:
            await message.answer("🚫 Нет доступа. Этот бот приватный.")

        @dp.message(CommandStart())
        async def _start(message: Message) -> None:
            mode_word = "дневной" if self._state.mode == Mode.DAY else "ночной"
            paused_word = " (⏸ на паузе)" if self._state.paused else ""
            await self._ephemeral_reply(
                message,
                "👋 Привет! Я слежу за биржей Kwork и присылаю новые заказы "
                "из твоих любимых рубрик.\n\n"
                f"Сейчас режим: <b>{mode_word}</b>{paused_word}\n\n"
                "Команды — в меню слева (кнопка «Меню»).",
            )

        @dp.message(Command("help"))
        async def _help(message: Message) -> None:
            await self._ephemeral_reply(
                message,
                "<b>Команды:</b>\n"
                "/status — текущий режим и статистика\n"
                "/day — дневной режим "
                f"(интервал {self._settings.poll_interval_day_seconds} сек)\n"
                "/night — ночной режим "
                f"(интервал {self._settings.poll_interval_night_seconds} сек)\n"
                "/pause — приостановить уведомления\n"
                "/resume — возобновить",
            )

        @dp.message(Command("status"))
        async def _status(message: Message) -> None:
            s = self._state
            mode_word = "дневной" if s.mode == Mode.DAY else "ночной"
            interval = s.current_interval_seconds(
                self._settings.poll_interval_day_seconds,
                self._settings.poll_interval_night_seconds,
            )
            last_tick = (
                s.last_tick_at.astimezone().strftime("%d.%m %H:%M:%S")
                if s.last_tick_at
                else "ещё не было"
            )
            uptime = datetime.now(timezone.utc) - s.started_at
            uptime_str = _fmt_uptime(uptime.total_seconds())
            db_count = await self._storage.count()
            await self._ephemeral_reply(
                message,
                f"<b>Статус парсера</b>\n\n"
                f"Режим: <b>{mode_word}</b> (интервал {interval} сек)\n"
                f"Пауза: {'✅ да' if s.paused else '❌ нет'}\n"
                f"Последний тик: {last_tick}\n"
                f"Найдено в последнем тике: {s.last_tick_new_count}\n"
                f"Всего отправлено: {s.total_sent}\n"
                f"Ошибок: {s.total_errors}\n"
                f"В БД помечено как seen: {db_count}\n"
                f"Uptime: {uptime_str}",
            )

        @dp.message(Command("day"))
        async def _day(message: Message) -> None:
            await self._state.set_mode(Mode.DAY)
            await self._ephemeral_reply(
                message,
                f"☀️ Дневной режим включён. Интервал: "
                f"{self._settings.poll_interval_day_seconds} сек.",
            )

        @dp.message(Command("night"))
        async def _night(message: Message) -> None:
            await self._state.set_mode(Mode.NIGHT)
            await self._ephemeral_reply(
                message,
                f"🌙 Ночной режим включён. Интервал: "
                f"{self._settings.poll_interval_night_seconds} сек.",
            )

        @dp.message(Command("pause"))
        async def _pause(message: Message) -> None:
            await self._state.set_paused(True)
            await self._ephemeral_reply(
                message, "⏸ Пауза. Фетч продолжается, уведомления не шлём."
            )

        @dp.message(Command("resume"))
        async def _resume(message: Message) -> None:
            await self._state.set_paused(False)
            await self._ephemeral_reply(message, "▶️ Возобновил работу.")


def _fmt_uptime(seconds: float) -> str:
    s = int(seconds)
    days, s = divmod(s, 86400)
    hours, s = divmod(s, 3600)
    minutes, s = divmod(s, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}д")
    if hours:
        parts.append(f"{hours}ч")
    if minutes or not parts:
        parts.append(f"{minutes}м")
    parts.append(f"{s}с")
    return " ".join(parts)
