"""Одноразовый скрипт: получить с Kwork справочник категорий и любимые рубрики пользователя.

После успешного запуска в config/ появятся два файла:
- categories_cache.json — весь справочник (иерархия parent → sub)
- categories.json      — ТОЛЬКО любимые рубрики пользователя (id, name, parent)

Именно categories.json потом читает main.py как список подкатегорий для мониторинга.

Запуск:
    source .venv/bin/activate
    python scripts/fetch_categories.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

# Чтобы скрипт запускался из корня проекта без `pip install -e .`
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kwork import Kwork  # noqa: E402

from kwork_notifier.config import PROJECT_ROOT, Settings  # noqa: E402


async def main() -> None:
    settings = Settings()

    print("→ Логинимся в Kwork...")
    async with Kwork(
        login=settings.kwork_login,
        password=settings.kwork_password.get_secret_value(),
        phone_last=settings.kwork_phone_last,
        retry_max_attempts=3,
        relogin_on_auth_error=True,
    ) as api:
        me = await api.get_me()
        print(f"  ✓ Залогинились как: {me.username or me.id}")

        # 1) Полный справочник
        print("→ Получаем полный справочник категорий...")
        parents = await api.get_categories()
        print(f"  ✓ Родительских категорий: {len(parents)}")

        parent_by_id: dict[int, str] = {}
        subs_by_parent: dict[int, list[dict]] = {}
        for p in parents:
            if p.id is None or p.name is None:
                continue
            parent_by_id[p.id] = p.name
            subs_by_parent[p.id] = []
            for sub in p.subcategories or []:
                if sub.id is None or sub.name is None:
                    continue
                subs_by_parent[p.id].append(
                    {
                        "id": sub.id,
                        "name": sub.name,
                        "parent_id": p.id,
                        "parent_name": p.name,
                    }
                )

        total_subs = sum(len(v) for v in subs_by_parent.values())
        print(f"  ✓ Подкатегорий всего: {total_subs}")

        cache = {
            "parents": [
                {
                    "id": p.id,
                    "name": p.name,
                    "subcategories": subs_by_parent.get(p.id, []),
                }
                for p in parents
                if p.id is not None
            ]
        }
        cache_path = PROJECT_ROOT / "config" / "categories_cache.json"
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"  ✓ Сохранено: {cache_path.relative_to(PROJECT_ROOT)}")

        # 2) Любимые рубрики пользователя
        print("→ Получаем твои любимые рубрики...")
        fav_response = await api.favorite_categories()

        # Метод возвращает dict — распарсим структуру максимально гибко
        favorite_ids = _extract_favorite_ids(fav_response)
        print(f"  ✓ Найдено любимых рубрик: {len(favorite_ids)}")

        if not favorite_ids:
            print(
                "\n⚠️  В твоём аккаунте не отмечено ни одной любимой рубрики.\n"
                "   Зайди на kwork.ru → Биржа проектов → слева в блоке 'Рубрики'\n"
                "   нажми '♡' рядом с нужными категориями и повтори запуск скрипта.\n"
            )
            return

        # Преобразуем ID в структурированный список с именами
        # Для этого соберём индекс "sub.id → {id, name, parent_name}"
        sub_index: dict[int, dict] = {}
        for subs in subs_by_parent.values():
            for s in subs:
                sub_index[s["id"]] = s

        resolved: list[dict] = []
        missing: list[int] = []
        for fid in favorite_ids:
            if fid in sub_index:
                info = sub_index[fid]
                resolved.append(
                    {
                        "id": info["id"],
                        "name": info["name"],
                        "parent": info["parent_name"],
                    }
                )
            else:
                missing.append(fid)

        if missing:
            print(f"  ⚠️  ID без имён (не нашли в справочнике): {missing}")

        # Красивая группировка для вывода
        by_parent: dict[str, list[str]] = {}
        for r in resolved:
            by_parent.setdefault(r["parent"], []).append(r["name"])

        print("\n  Твои любимые рубрики:")
        for parent, names in by_parent.items():
            print(f"    • {parent}")
            for n in names:
                print(f"        – {n}")

        out = {
            "_comment": (
                "Любимые рубрики пользователя с kwork.ru. "
                "Сгенерировано scripts/fetch_categories.py. "
                "Чтобы обновить — отметь/сними ♡ на сайте и запусти скрипт снова."
            ),
            "categories": resolved,
        }
        out_path = PROJECT_ROOT / "config" / "categories.json"
        out_path.write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"\n  ✓ Сохранено: {out_path.relative_to(PROJECT_ROOT)}")
        print("\nГотово. Теперь можно запускать scripts/test_kwork_fetch.py")


def _extract_favorite_ids(response: dict) -> list[int]:
    """Гибко вытаскиваем список ID из ответа favorite_categories().

    Kwork API возвращает разную форму в зависимости от версии. Пробуем варианты.
    """
    if not isinstance(response, dict):
        return []

    # Типичный путь: response["response"] = [{id: X, name: ...}, ...]
    candidates = []
    if "response" in response and isinstance(response["response"], list):
        candidates = response["response"]
    elif "data" in response and isinstance(response["data"], list):
        candidates = response["data"]
    elif "favoriteCategories" in response:
        candidates = response["favoriteCategories"]
    elif isinstance(response.get("response"), dict):
        # { response: { categories: [...] } }
        inner = response["response"]
        if "categories" in inner and isinstance(inner["categories"], list):
            candidates = inner["categories"]

    ids: list[int] = []
    for item in candidates:
        if isinstance(item, dict):
            for key in ("id", "category_id", "sub_category_id", "catId"):
                if key in item:
                    try:
                        ids.append(int(item[key]))
                        break
                    except (TypeError, ValueError):
                        pass
        elif isinstance(item, (int, str)):
            try:
                ids.append(int(item))
            except ValueError:
                pass

    # Убираем дубликаты, сохраняя порядок
    seen = set()
    unique: list[int] = []
    for i in ids:
        if i not in seen:
            seen.add(i)
            unique.append(i)
    return unique


if __name__ == "__main__":
    asyncio.run(main())
