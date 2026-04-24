"""Типизированный конфиг, читает .env один раз на старте."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Корень проекта — на две директории выше этого файла
# (src/kwork_notifier/config.py → проект).
PROJECT_ROOT = Path(__file__).resolve().parents[2]


class CategoryRef:
    """Одна подкатегория из config/categories.json."""

    __slots__ = ("id", "name", "parent")

    def __init__(self, id: int, name: str, parent: str | None = None) -> None:
        self.id = id
        self.name = name
        self.parent = parent

    def __repr__(self) -> str:
        return f"CategoryRef(id={self.id}, name={self.name!r})"


class Settings(BaseSettings):
    """Конфигурация процесса.

    Все поля приходят из .env (в корне проекта). Валидация на старте —
    падаем сразу, а не через 3 часа работы.
    """

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Kwork ---
    kwork_login: str = Field(min_length=1)
    kwork_password: SecretStr
    kwork_phone_last: str = Field(min_length=4, max_length=4)

    # --- Telegram ---
    telegram_bot_token: SecretStr
    telegram_chat_id: int

    # --- Поведение парсера ---
    poll_interval_day_seconds: int = Field(default=70, ge=30, le=3600)
    poll_interval_night_seconds: int = Field(default=300, ge=60, le=3600)
    log_level: str = Field(default="INFO")
    db_path: str = "data/seen.sqlite"
    state_path: str = "data/state.json"
    dry_run: bool = False

    @field_validator("kwork_phone_last")
    @classmethod
    def _phone_digits_only(cls, v: str) -> str:
        if not v.isdigit():
            raise ValueError("KWORK_PHONE_LAST должен содержать только цифры")
        return v

    @field_validator("log_level")
    @classmethod
    def _log_level_upper(cls, v: str) -> str:
        v = v.upper()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if v not in allowed:
            raise ValueError(f"LOG_LEVEL должен быть одним из {allowed}, получили {v}")
        return v

    @property
    def db_full_path(self) -> Path:
        p = Path(self.db_path)
        return p if p.is_absolute() else PROJECT_ROOT / p

    @property
    def state_full_path(self) -> Path:
        p = Path(self.state_path)
        return p if p.is_absolute() else PROJECT_ROOT / p

    def load_categories(self) -> list[CategoryRef]:
        """Читает config/categories.json и возвращает список подкатегорий."""
        path = PROJECT_ROOT / "config" / "categories.json"
        if not path.exists():
            raise FileNotFoundError(
                f"Не найден файл {path}. "
                "Сначала запусти: python scripts/fetch_categories.py "
                "и потом: python scripts/resolve_categories.py"
            )
        data = json.loads(path.read_text(encoding="utf-8"))
        categories = data.get("categories", [])
        if not categories:
            raise ValueError(f"В файле {path} пустой список categories")
        return [
            CategoryRef(id=c["id"], name=c["name"], parent=c.get("parent"))
            for c in categories
        ]
