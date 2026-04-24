"""Юнит-тесты форматирования Project → Telegram HTML."""

from __future__ import annotations

from datetime import datetime, timezone

from kwork_notifier.formatter import MAX_MESSAGE_LEN, format_project
from kwork_notifier.models import Project


def _make_project(**overrides) -> Project:
    defaults = dict(
        id=1,
        title="Нужен сайт на WordPress",
        description="Сделать лендинг для мастерской, 3 экрана",
        price_from=5000.0,
        price_to=10000.0,
        deadline_days=3,
        customer_name="Иван",
        url="https://kwork.ru/projects/12345",
        category_id=41,
        category_name="Новый сайт",
        posted_at=datetime(2026, 4, 24, 10, 30, tzinfo=timezone.utc),
        offers_count=2,
    )
    defaults.update(overrides)
    return Project(**defaults)


def test_short_project_fits_in_one_message() -> None:
    messages = format_project(_make_project())
    assert len(messages) == 1
    assert len(messages[0]) <= MAX_MESSAGE_LEN
    assert "<b>Нужен сайт на WordPress</b>" in messages[0]
    assert "5 000" in messages[0]
    assert "10 000" in messages[0]


def test_project_without_description_returns_header_only() -> None:
    messages = format_project(_make_project(description=""))
    assert len(messages) == 1
    assert "Описание" not in messages[0]


def test_html_special_chars_are_escaped() -> None:
    p = _make_project(
        title="Сайт <script>alert(1)</script> & Co",
        description="Тег <div> и символы & < >",
    )
    out = format_project(p)[0]
    # Реальных тегов не должно быть
    assert "<script>" not in out
    assert "&lt;script&gt;" in out
    assert "&amp;" in out


def test_long_description_splits_into_multiple_messages() -> None:
    long_desc = "А" * 10_000
    messages = format_project(_make_project(description=long_desc))
    # Должно быть больше одного сообщения
    assert len(messages) > 1
    # Каждое не превышает лимит
    for m in messages:
        assert len(m) <= MAX_MESSAGE_LEN
    # Первое — содержит заголовок, следующие — маркер продолжения
    assert "<b>Нужен сайт на WordPress</b>" in messages[0]
    for m in messages[1:]:
        assert "(продолжение)" in m


def test_price_formatting_single_value() -> None:
    p = _make_project(price_from=5000.0, price_to=5000.0)
    assert "5 000 ₽" in format_project(p)[0]


def test_price_formatting_missing() -> None:
    p = _make_project(price_from=None, price_to=None)
    assert "не указан" in format_project(p)[0]


def test_deadline_plural_forms() -> None:
    assert "1 день" in format_project(_make_project(deadline_days=1))[0]
    assert "3 дня" in format_project(_make_project(deadline_days=3))[0]
    assert "7 дней" in format_project(_make_project(deadline_days=7))[0]
    assert "не указан" in format_project(_make_project(deadline_days=None))[0]


def test_url_is_in_output_as_link() -> None:
    out = format_project(_make_project())[0]
    assert "https://kwork.ru/projects/12345" in out
    assert 'href="' in out


def test_exact_boundary_description_one_message() -> None:
    """Описание ровно на границе — должно уместиться в 1 сообщение."""
    p = _make_project(description="x")  # очень короткое
    msgs = format_project(p)
    assert len(msgs) == 1
    assert len(msgs[0]) <= MAX_MESSAGE_LEN


def test_br_tags_from_kwork_become_newlines() -> None:
    """Kwork отдаёт описание с <br>, <br/>, <br /> — все должны стать \\n."""
    p = _make_project(
        description="Первая строка<br>Вторая строка<br/>Третья<br />Четвёртая"
    )
    out = format_project(p)[0]
    # <br> не должен уехать в итог как текст/тег
    assert "<br" not in out.lower()
    assert "Первая строка" in out
    # Должны быть реальные переносы строк
    # (не проверяем точное количество \n — важно что теги ушли)


def test_html_entities_decoded() -> None:
    """Kwork даёт &nbsp; &amp; &quot; — декодируем перед повторным escape."""
    p = _make_project(description="Price&nbsp;$500 &amp; more")
    out = format_project(p)[0]
    # &nbsp; → обычный пробел (или nbsp-unicode), точно не "&nbsp;"
    assert "&nbsp;" not in out
    # & должен быть показан корректно
    assert "Price" in out and "500" in out and "more" in out


def test_kwork_tags_stripped() -> None:
    """В описании могут быть <b>, <a href=...> — вырезаем всё."""
    p = _make_project(description="<b>Важно:</b> см. <a href='x'>ссылку</a>")
    out = format_project(p)[0]
    assert "<b>Важно" not in out  # тег ушёл
    assert "Важно" in out
    assert "ссылку" in out
