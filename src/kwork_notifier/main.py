"""Оркестратор процесса: цикл fetch → фильтр → форматирование → отправка.

Параллельно в том же event-loop:
- основной tick-loop (интервал day/night, jitter ±5s)
- aiogram polling — обрабатывает команды бота
- watchdog — детектит, что тиков давно не было
"""

from __future__ import annotations

import asyncio
import logging
import random
import signal
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .bot import NotifierBot
from .config import PROJECT_ROOT, CategoryRef, Settings
from .formatter import format_project
from .kwork_client import KworkClient
from .models import Project
from .state import AppState
from .storage import SeenStore

log = logging.getLogger("kwork_notifier")

# Сколько GC раз в сутки + сколько дней хранить в seen
GC_INTERVAL_SECONDS = 24 * 3600
SEEN_TTL_DAYS = 30

# Максимум последовательных 403 до фатального останова. Поднято с 3 до 5
# после реального инцидента, когда серия 403 на /signIn (rate-limit Kwork
# на частые попытки логина), помноженная на засыпания Mac, давала фатал
# за час даже без реального бана аккаунта.
MAX_CONSECUTIVE_403 = 5

# Адаптивные паузы между попытками после 403 (индекс — серия 403, начиная с 1).
# Растущая лесенка: даём Kwork время "забыть" нас.
_403_PAUSES_SECONDS = [60, 180, 600, 1800, 3600]

# Если между прошлым и текущим тиком прошло больше этого — считаем что
# Mac/процесс был в sleep. Тогда перед фетчем ждём WAKE_UP_GRACE_SECONDS,
# чтобы сетевой стек/DNS поднялись и Kwork "успокоился".
WAKE_UP_THRESHOLD_SECONDS = 5 * 60
WAKE_UP_GRACE_SECONDS = 90

# Watchdog: если тика не было больше этого — лог CRITICAL
WATCHDOG_FACTOR = 2.5

# Между отправкой уведомлений в рамках одного тика (анти-спам)
INTER_MESSAGE_MIN_DELAY = 0.5
INTER_MESSAGE_MAX_DELAY = 1.5


def _setup_logging(level: str) -> None:
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(level)

    # Чистим хэндлеры от возможных предыдущих конфигураций
    for h in list(root.handlers):
        root.removeHandler(h)

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    stream = logging.StreamHandler()
    stream.setFormatter(fmt)
    root.addHandler(stream)

    file_handler = RotatingFileHandler(
        log_dir / "notifier.log",
        maxBytes=10 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)

    # Сбиваем шум от aiogram/aiohttp на WARNING (кроме нашей логики)
    logging.getLogger("aiogram").setLevel(logging.WARNING)
    logging.getLogger("aiohttp").setLevel(logging.WARNING)


async def _run(settings: Settings) -> None:
    _setup_logging(settings.log_level)
    log.info("=" * 60)
    log.info("kwork-notifier запускается")
    log.info("DRY_RUN=%s, интервал день=%ss, ночь=%ss",
             settings.dry_run,
             settings.poll_interval_day_seconds,
             settings.poll_interval_night_seconds)

    # 1) Категории
    categories: list[CategoryRef] = settings.load_categories()
    category_ids = sorted({c.id for c in categories})
    category_name_by_id = {c.id: c.name for c in categories}
    log.info("Мониторим категории: %s", [f"[{c.id}] {c.name}" for c in categories])

    # 2) Инфраструктура
    state = AppState(settings.state_full_path)
    state.load()
    log.info("Загружено состояние: режим=%s, paused=%s", state.mode.value, state.paused)

    storage = SeenStore(settings.db_full_path)
    await storage.init()
    initial_seen = await storage.count()
    log.info("SeenStore готов, в БД %d ID", initial_seen)

    bot = NotifierBot(settings, state, storage)
    bot_username = await bot.verify_token()
    log.info("Telegram-бот: @%s", bot_username)

    kwork = KworkClient(settings)
    kwork_user = await kwork.connect()
    log.info("Kwork залогинен как: %s", kwork_user)

    # Стартовое уведомление пользователю
    await bot.send_plain(
        f"✅ <b>Парсер запущен</b>\n"
        f"Бот: @{bot_username}\n"
        f"Kwork: {kwork_user}\n"
        f"Режим: {state.mode.value} ({_current_interval(settings, state)} сек)\n"
        f"Категорий: {len(categories)}\n\n"
        f"Команды: /help"
    )

    # 3) Конкурентные таски: tick-loop, aiogram polling, watchdog, gc
    shutdown_event = asyncio.Event()
    last_tick_holder = {"at": datetime.now(timezone.utc)}
    consecutive_403 = {"count": 0}

    async def tick_loop() -> None:
        first_tick = initial_seen == 0  # warm-up если БД пустая
        while not shutdown_event.is_set():
            try:
                await _one_tick(
                    settings=settings,
                    state=state,
                    storage=storage,
                    bot=bot,
                    kwork=kwork,
                    category_ids=category_ids,
                    category_name_by_id=category_name_by_id,
                    is_warm_up=first_tick,
                    consecutive_403=consecutive_403,
                )
                first_tick = False
                last_tick_holder["at"] = datetime.now(timezone.utc)
            except _Fatal403 as e:
                log.critical("Фатальный 403 %d раз подряд — останавливаемся: %s",
                             MAX_CONSECUTIVE_403, e)
                await bot.send_plain(
                    f"⛔ Kwork вернул 403 {MAX_CONSECUTIVE_403} раза подряд. "
                    "Останов парсера. Проверь аккаунт на сайте kwork.ru "
                    "и перезапусти скрипт."
                )
                shutdown_event.set()
                break
            except Exception as e:
                log.exception("Тик упал с необработанной ошибкой: %s", e)
                state.total_errors += 1

            # Ждём следующий тик (с учётом pause и режима)
            interval = _current_interval(settings, state)
            jitter = random.uniform(-5, 5)
            delay = max(10.0, interval + jitter)
            try:
                await asyncio.wait_for(shutdown_event.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass  # нормальный случай: выспались, идём на следующий тик

    async def watchdog() -> None:
        while not shutdown_event.is_set():
            await asyncio.sleep(30)
            since = datetime.now(timezone.utc) - last_tick_holder["at"]
            interval = _current_interval(settings, state)
            if since > timedelta(seconds=interval * WATCHDOG_FACTOR):
                log.critical(
                    "Watchdog: последний тик был %s сек назад (интервал %s сек). "
                    "Возможно, процесс завис или MacBook ушёл в sleep.",
                    int(since.total_seconds()), interval,
                )

    async def gc_loop() -> None:
        while not shutdown_event.is_set():
            try:
                deleted = await storage.gc_old(days=SEEN_TTL_DAYS)
                if deleted:
                    log.info("GC: удалено %d старых записей (старше %d дней)",
                             deleted, SEEN_TTL_DAYS)
            except Exception:
                log.exception("GC упал")
            try:
                await asyncio.wait_for(
                    shutdown_event.wait(), timeout=GC_INTERVAL_SECONDS
                )
            except asyncio.TimeoutError:
                pass

    # Graceful shutdown на SIGINT/SIGTERM
    loop = asyncio.get_running_loop()

    def _handle_signal(sig: signal.Signals) -> None:
        log.info("Получен сигнал %s — graceful shutdown", sig.name)
        shutdown_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _handle_signal, sig)
        except NotImplementedError:
            # На Windows сигналы не работают через loop — не наша платформа, ок.
            pass

    bot_task = asyncio.create_task(bot.run_polling(), name="bot_polling")
    tick_task = asyncio.create_task(tick_loop(), name="tick_loop")
    watch_task = asyncio.create_task(watchdog(), name="watchdog")
    gc_task = asyncio.create_task(gc_loop(), name="gc_loop")

    # Ждём shutdown_event. Если падает любая таска — логируем.
    try:
        await shutdown_event.wait()
    finally:
        log.info("Останавливаем задачи...")
        for t in (bot_task, tick_task, watch_task, gc_task):
            t.cancel()
        await asyncio.gather(bot_task, tick_task, watch_task, gc_task,
                             return_exceptions=True)

        try:
            await bot.send_plain("⏹ Парсер остановлен.")
        except Exception:
            pass

        await bot.close()
        await kwork.close()
        await storage.close()
        log.info("Завершено.")


async def _one_tick(
    *,
    settings: Settings,
    state: AppState,
    storage: SeenStore,
    bot: NotifierBot,
    kwork: KworkClient,
    category_ids: list[int],
    category_name_by_id: dict[int, str],
    is_warm_up: bool,
    consecutive_403: dict,
) -> None:
    """Одна итерация: fetch → dedupe → send."""
    now = datetime.now(timezone.utc)

    # Wake-up detection: если прошлый тик был очень давно — Mac засыпал.
    # Не бросаемся в API сразу, ждём WAKE_UP_GRACE_SECONDS.
    if state.last_tick_at is not None:
        gap = (now - state.last_tick_at).total_seconds()
        if gap > WAKE_UP_THRESHOLD_SECONDS:
            log.warning(
                "Wake-up detected (предыдущий тик %.0f сек назад). "
                "Ждём %d сек перед запросом.",
                gap, WAKE_UP_GRACE_SECONDS,
            )
            await asyncio.sleep(WAKE_UP_GRACE_SECONDS)
            now = datetime.now(timezone.utc)

    state.last_tick_at = now

    try:
        projects = await kwork.fetch_projects(category_ids)
    except Exception as e:
        msg = str(e).lower()
        if "403" in msg or "forbidden" in msg or "captcha" in msg:
            consecutive_403["count"] += 1
            log.error("Получен 403 (серия: %d/%d): %s",
                      consecutive_403["count"], MAX_CONSECUTIVE_403, e)
            if consecutive_403["count"] >= MAX_CONSECUTIVE_403:
                raise _Fatal403(str(e))
            # Адаптивная пауза по таблице
            idx = min(consecutive_403["count"] - 1, len(_403_PAUSES_SECONDS) - 1)
            pause = _403_PAUSES_SECONDS[idx]
            log.warning("Пауза %d секунд перед следующей попыткой", pause)
            await asyncio.sleep(pause)
            return
        log.warning("fetch_projects упал: %s. Пропускаем тик.", e)
        state.total_errors += 1
        return

    # Успех — сбрасываем счётчик 403 (он мог быть >0 после прошлых неудач).
    if consecutive_403["count"] > 0:
        log.info("Восстановились после %d подряд 403", consecutive_403["count"])
    consecutive_403["count"] = 0

    # Обогащаем именем категории + дедупликация
    new_projects: list[Project] = []
    for p in projects:
        if await storage.is_seen(p.id):
            continue
        if p.category_id and p.category_id in category_name_by_id:
            p = p.model_copy(update={"category_name": category_name_by_id[p.category_id]})
        new_projects.append(p)

    # Сортируем по posted_at — старые первыми (естественный порядок)
    new_projects.sort(
        key=lambda p: p.posted_at or datetime.min.replace(tzinfo=timezone.utc)
    )

    state.last_tick_new_count = len(new_projects)
    log.info("Тик: всего %d проектов, из них НОВЫХ %d",
             len(projects), len(new_projects))

    if is_warm_up:
        # На первом запуске НЕ шлём, только пишем в seen — чтобы не спамить
        for p in new_projects:
            await storage.mark_seen(p.id, p.title, p.category_id)
        if new_projects:
            log.info("Warm-up: %d проектов помечены как seen без отправки",
                     len(new_projects))
        return

    if state.paused:
        # На паузе: помечаем как seen (чтобы не кидаться ими при resume),
        # но не шлём. Это сознательное поведение: paused ≈ "пока я сплю".
        for p in new_projects:
            await storage.mark_seen(p.id, p.title, p.category_id)
        if new_projects:
            log.info("Paused: %d проектов помечены seen без отправки",
                     len(new_projects))
        return

    # Штатная отправка
    for p in new_projects:
        try:
            msgs = format_project(p)
            await bot.send_notification(msgs)
            await storage.mark_seen(p.id, p.title, p.category_id)
            state.total_sent += 1
        except Exception:
            log.exception(
                "Не удалось отправить уведомление о проекте %s (%s); "
                "НЕ помечаем seen, попробуем снова на следующем тике",
                p.id, p.title[:60],
            )
            state.total_errors += 1
            continue

        # Мелкая пауза между разными заказами — снижает шанс Telegram 429
        if len(new_projects) > 1:
            await asyncio.sleep(
                random.uniform(INTER_MESSAGE_MIN_DELAY, INTER_MESSAGE_MAX_DELAY)
            )


def _current_interval(settings: Settings, state: AppState) -> int:
    return state.current_interval_seconds(
        settings.poll_interval_day_seconds,
        settings.poll_interval_night_seconds,
    )


class _Fatal403(Exception):
    """Сигнальное исключение: достаточно 403 подряд — пора останавливаться."""


def main() -> None:
    """Entry point. Синхронный — чтобы `python -m kwork_notifier.main` работал."""
    settings = Settings()
    try:
        asyncio.run(_run(settings))
    except KeyboardInterrupt:
        # asyncio.run может выкинуть это при SIGINT до того, как мы перехватим.
        pass


if __name__ == "__main__":
    main()
