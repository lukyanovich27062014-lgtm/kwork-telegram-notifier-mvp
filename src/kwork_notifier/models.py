"""Доменные модели, с которыми работает приложение."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class Project(BaseModel):
    """Заказ с биржи Kwork в нормализованном виде.

    Сюда kwork_client маппит ответ API Kwork — остальные модули не знают,
    как выглядит сырой payload, и работают только с этой структурой.
    """

    model_config = ConfigDict(frozen=True)

    id: int = Field(description="Уникальный идентификатор заказа")
    title: str = Field(description="Заголовок заказа")
    description: str = Field(default="", description="Полное описание")
    price_from: float | None = Field(default=None, description="Бюджет от, руб.")
    price_to: float | None = Field(default=None, description="Бюджет до, руб.")
    deadline_days: int | None = Field(default=None, description="Срок в днях")
    customer_name: str | None = Field(default=None, description="Имя заказчика")
    url: str = Field(description="Ссылка на заказ")
    category_id: int | None = Field(default=None, description="ID подкатегории Kwork")
    category_name: str | None = Field(default=None, description="Человекочитаемое имя подкатегории")
    posted_at: datetime | None = Field(default=None, description="Время публикации (UTC)")
    offers_count: int | None = Field(default=None, description="Сколько откликов уже есть")
