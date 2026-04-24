"""Форматирование Project в Telegram-сообщение (parse_mode=HTML)."""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone

from .models import Project

# Telegram жёсткий лимит — 4096 символов на сообщение.
# Оставляем запас под служебные части / emoji / разметку.
MAX_MESSAGE_LEN = 3800

# Маркер "продолжение" для разбитых на части сообщений.
_CONT_PREFIX = "<i>(продолжение)</i>\n\n"

# Kwork отдаёт описание с HTML-тегами (<br>, <br/>, &nbsp; и т.п.) —
# Telegram HTML таких не поддерживает, превращаем в обычный текст.
_BR_RE = re.compile(r"<br\s*/?>", flags=re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")


def _clean_description(text: str) -> str:
    """Нормализует HTML-мусор из Kwork в читаемый plain-text."""
    if not text:
        return ""
    # <br> → перевод строки
    text = _BR_RE.sub("\n", text)
    # Остальные теги (ссылки, жирный и т.п.) — просто вырезаем
    text = _TAG_RE.sub("", text)
    # HTML-сущности (&nbsp;, &amp;, &quot;) — декодируем
    text = html.unescape(text)
    # Нормализуем \r\n → \n и убираем 3+ подряд пустых строк
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _fmt_price(project: Project) -> str:
    """Бюджет в человеческом виде."""
    pf, pt = project.price_from, project.price_to
    if pf is not None and pt is not None and pf != pt:
        return f"от {int(pf):,} до {int(pt):,} ₽".replace(",", " ")
    if pf is not None:
        return f"{int(pf):,} ₽".replace(",", " ")
    if pt is not None:
        return f"до {int(pt):,} ₽".replace(",", " ")
    return "не указан"


def _fmt_deadline(project: Project) -> str:
    d = project.deadline_days
    if d is None:
        return "не указан"
    if d == 1:
        return "1 день"
    if 2 <= d <= 4:
        return f"{d} дня"
    return f"{d} дней"


def _fmt_posted_at(project: Project) -> str:
    if project.posted_at is None:
        return ""
    # Переводим в локальное время процесса для читаемости.
    dt = project.posted_at
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local = dt.astimezone()
    return local.strftime("%d.%m %H:%M")


def _header(project: Project) -> str:
    """Первая часть: заголовок, мета-данные. Всегда умещается в 1 сообщение."""
    title = html.escape(project.title)
    category = html.escape(project.category_name or "—")
    customer = html.escape(project.customer_name or "—")
    price = _fmt_price(project)
    deadline = _fmt_deadline(project)
    posted = _fmt_posted_at(project)
    url = html.escape(project.url, quote=True)

    lines = [
        f"🆕 <b>{title}</b>",
        "",
        f"📂 <b>Рубрика:</b> {category}",
        f"💰 <b>Бюджет:</b> {price}",
        f"⏱ <b>Срок:</b> {deadline}",
    ]
    if project.offers_count is not None:
        lines.append(f"👥 <b>Откликов:</b> {project.offers_count}")
    lines.append(f"👤 <b>Заказчик:</b> {customer}")
    if posted:
        lines.append(f"🕒 <b>Опубликован:</b> {posted}")
    lines.append(f"🔗 <a href=\"{url}\">Открыть на Kwork</a>")
    return "\n".join(lines)


def format_project(project: Project) -> list[str]:
    """Форматирует заказ в 1..N Telegram-сообщений (parse_mode=HTML).

    Возвращает список строк, каждая ≤ MAX_MESSAGE_LEN.
    Первая строка — header (мета), следующая — описание (может быть разбита).
    """
    header = _header(project)
    description = _clean_description(project.description or "")

    if not description:
        # Заказ без описания (бывает) — шлём одно сообщение.
        return [header]

    # Собираем первое сообщение: header + разделитель + описание.
    separator = "\n\n📝 <b>Описание:</b>\n"
    description_escaped = html.escape(description)

    first_body_candidate = header + separator + description_escaped
    if len(first_body_candidate) <= MAX_MESSAGE_LEN:
        return [first_body_candidate]

    # Не умещается — первое сообщение: header + начало описания,
    # следующие — продолжение.
    messages: list[str] = []
    budget_for_first = MAX_MESSAGE_LEN - len(header) - len(separator)
    first_desc_part = description_escaped[:budget_for_first]
    remainder = description_escaped[budget_for_first:]
    messages.append(header + separator + first_desc_part)

    # Разбиваем остаток по MAX_MESSAGE_LEN с учётом префикса.
    body_budget = MAX_MESSAGE_LEN - len(_CONT_PREFIX)
    while remainder:
        chunk = remainder[:body_budget]
        remainder = remainder[body_budget:]
        messages.append(_CONT_PREFIX + chunk)

    return messages
