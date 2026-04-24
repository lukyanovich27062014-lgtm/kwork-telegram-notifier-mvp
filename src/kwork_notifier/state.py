"""Состояние процесса (режим day/night, paused), персистентное между рестартами."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path


class Mode(str, Enum):
    DAY = "day"
    NIGHT = "night"


class AppState:
    """Shared mutable state между основным loop и Telegram-ботом.

    Любая мутация идёт под asyncio.Lock — чтобы команда от бота не
    пересеклась с чтением из loop'а.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = asyncio.Lock()

        # дефолты; load() может перезаписать
        self.mode: Mode = Mode.DAY
        self.paused: bool = False

        # статистика — не персистится, живёт только в процессе
        self.started_at: datetime = datetime.now(timezone.utc)
        self.last_tick_at: datetime | None = None
        self.last_tick_new_count: int = 0
        self.total_sent: int = 0
        self.total_errors: int = 0

    # --- персистентность ---

    def load(self) -> None:
        """Загружает сохранённое состояние с диска (если файл есть)."""
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            mode_value = raw.get("mode", Mode.DAY.value)
            self.mode = Mode(mode_value)
            self.paused = bool(raw.get("paused", False))
        except (json.JSONDecodeError, ValueError, KeyError):
            # Битый файл — стартуем с дефолтами, не падаем
            pass

    def _save_sync(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "mode": self.mode.value,
            "paused": self.paused,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        # Атомарная запись: сначала в temp, потом rename.
        tmp = self._path.with_suffix(self._path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self._path)

    async def save(self) -> None:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._save_sync)

    # --- мутации (всегда через lock + save) ---

    async def set_mode(self, mode: Mode) -> None:
        async with self._lock:
            self.mode = mode
            await self.save()

    async def set_paused(self, paused: bool) -> None:
        async with self._lock:
            self.paused = paused
            await self.save()

    # --- геттеры ---

    def current_interval_seconds(self, day: int, night: int) -> int:
        return day if self.mode == Mode.DAY else night
