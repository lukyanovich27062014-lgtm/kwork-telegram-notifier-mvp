"""Обёртка над kwork.Kwork — единственная точка контакта с API биржи."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from kwork import Kwork
from kwork.schema.project import WantWorker

from .config import Settings
from .models import Project

log = logging.getLogger(__name__)


class KworkClient:
    """Высокоуровневый клиент: login + fetch_projects + detail + close.

    Встроенный в библиотеку механизм `relogin_on_auth_error=True` берёт на
    себя восстановление сессии, когда пользователь параллельно зашёл на Kwork
    с другого устройства и наша сессия слетела.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._api: Kwork | None = None

    async def connect(self) -> str:
        """Логин. Возвращает username — для сообщения 'залогинились как X'."""
        self._api = Kwork(
            login=self._settings.kwork_login,
            password=self._settings.kwork_password.get_secret_value(),
            phone_last=self._settings.kwork_phone_last,
            retry_max_attempts=3,
            retry_backoff_base=2.0,
            retry_backoff_max=15.0,
            relogin_on_auth_error=True,
            timeout=30.0,
        )
        me = await self._api.get_me()
        return me.username or str(me.id)

    async def close(self) -> None:
        if self._api is not None:
            await self._api.close()
            self._api = None

    async def fetch_projects(self, category_ids: list[int]) -> list[Project]:
        """Один запрос — получить все текущие заказы из нужных категорий."""
        assert self._api is not None, "Клиент не подключён — вызови connect()"
        wants: list[WantWorker] = await self._api.get_projects(
            categories_ids=list(category_ids),
        )
        return [_map_to_project(w) for w in wants]

    async def fetch_want_details(self, want_id: int) -> dict[str, Any] | None:
        """Сырой ответ деталей заказа — пригодится для определения классификатора
        уровня 3 (тег-подраздел), которого нет в базовом projects().
        Возвращает dict либо None при ошибке.
        """
        assert self._api is not None
        try:
            raw = await self._api.get_kwork_details(id=want_id)
        except Exception as e:
            log.warning("Не удалось получить детали заказа %s: %s", want_id, e)
            return None
        if not isinstance(raw, dict):
            return None
        return raw.get("response", raw)


def _map_to_project(w: WantWorker) -> Project:
    """Преобразование WantWorker (pydantic kwork) → наш Project."""
    url = f"https://kwork.ru/projects/{w.id}/view" if w.id else ""
    posted_at: datetime | None = None
    if w.date_confirm:
        posted_at = datetime.fromtimestamp(int(w.date_confirm), tz=timezone.utc)

    # allow_higher_price + possible_price_limit дают диапазон цены
    price_from = float(w.price) if w.price is not None else None
    price_to: float | None = None
    if (
        w.allow_higher_price
        and w.possible_price_limit is not None
        and w.possible_price_limit > (w.price or 0)
    ):
        price_to = float(w.possible_price_limit)

    # time_left на Kwork приходит в секундах. Если известно — конвертируем в дни
    # (для показа), иначе None.
    deadline_days: int | None = None
    if w.time_left is not None and w.time_left > 0:
        deadline_days = max(1, int(round(w.time_left / 86400)))

    return Project(
        id=int(w.id) if w.id else 0,
        title=w.title or "",
        description=w.description or "",
        price_from=price_from,
        price_to=price_to,
        deadline_days=deadline_days,
        customer_name=w.username,
        url=url,
        category_id=w.category_id,
        category_name=None,  # заполняется в main.py по справочнику
        posted_at=posted_at,
        offers_count=w.offers,
    )
