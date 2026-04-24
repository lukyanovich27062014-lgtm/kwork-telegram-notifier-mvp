# Kwork-notifier

Telegram-бот, который присматривает за биржей заказов **kwork.ru** и присылает тебе
новые заказы из выбранных категорий.

- Проверяет биржу каждые 70 секунд (дневной режим) или 5 минут (ночной).
- Присылает полный текст заказа: заголовок, бюджет, срок, описание, ссылку.
- Не дублирует уже показанные заказы (SQLite-база ID'шников).
- Управление режимами прямо из Telegram (`/day`, `/night`, `/pause`, `/resume`, `/status`).

## Структура

```
kwork-notifier/
├── .env                          # ТВОИ СЕКРЕТЫ (не в git)
├── .env.example                  # шаблон .env
├── config/
│   ├── categories.json           # какие категории мониторим (6 ID)
│   └── categories_cache.json     # справочник Kwork, обновляется скриптом
├── data/
│   ├── seen.sqlite               # база уже присланных заказов
│   └── state.json                # текущий режим (day/night, paused)
├── logs/
│   └── notifier.log              # ротируемый лог (10МБ × 5)
├── src/kwork_notifier/           # сам код
├── scripts/                      # вспомогательные скрипты
└── tests/                        # автотесты
```

## Первый запуск (с нуля)

### 1. Зависимости

```bash
cd ~/kwork/kwork-notifier
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
```

### 2. Сертификаты SSL (один раз)

Python 3.12 на macOS не знает про корневые SSL-сертификаты — ставим:

```bash
"/Applications/Python 3.12/Install Certificates.command"
```

### 3. Заполни .env

```bash
cp .env.example .env
open -a TextEdit .env
```

В файле — 5 обязательных значений:

- **`KWORK_LOGIN`**, **`KWORK_PASSWORD`** — твои логин и пароль от kwork.ru
- **`KWORK_PHONE_LAST`** — последние 4 цифры привязанного телефона
- **`TELEGRAM_BOT_TOKEN`** — создай бота у @BotFather, команда `/newbot`
- **`TELEGRAM_CHAT_ID`** — напиши @userinfobot → получишь свой ID

**Важно:** 2FA на Kwork должна быть **отключена** (API-библиотека её не умеет).

### 4. Запуск

Самый простой способ — чтобы MacBook не засыпал:

```bash
source .venv/bin/activate
caffeinate -i python -m kwork_notifier.main
```

Для работы в фоне удобно использовать `tmux`:

```bash
tmux new -s kwork
caffeinate -i python -m kwork_notifier.main
# Ctrl+B, потом D — detach (парсер продолжит работать)
tmux attach -t kwork       # вернуться обратно
```

## Команды в Telegram

Шлёшь боту:

| Команда | Что делает |
|---|---|
| `/start` | Приветствие, текущий статус |
| `/help` | Список команд |
| `/status` | Режим, pause, последний тик, кол-во отправленного |
| `/day` | Дневной режим (проверка каждые 70 сек) |
| `/night` | Ночной режим (каждые 5 мин) |
| `/pause` | Приостановить уведомления |
| `/resume` | Возобновить |

## Категории

Что мониторим — в [`config/categories.json`](config/categories.json). Сейчас там
6 подкатегорий Kwork:

- **37** Создание сайта
- **38** Доработка и настройка сайта
- **41** Скрипты, боты и mini apps
- **300** ИИ-генерация видео
- **303** ИИ-тексты
- **306** ИИ-генерация изображений

Чтобы добавить/убрать — отредактируй файл руками и перезапусти парсер.
Чтобы посмотреть полный список доступных категорий Kwork —
`python scripts/fetch_categories.py` → он обновит `config/categories_cache.json`.

## Типичные проблемы

**«SSL certificate verify failed»** — не выполнил шаг 2 (Install Certificates).

**«401 Unauthorized» / «не могу залогиниться»** — неправильный пароль, или у аккаунта
Kwork включена 2FA. Отключи 2FA в настройках kwork.ru → попробуй снова.

**«Bot token invalid»** — неправильный `TELEGRAM_BOT_TOKEN`. Проверь — он должен
быть в формате `1234567890:ABC...` (цифры, двоеточие, буквы).

**«🚫 Нет доступа» от бота на мои команды** — неправильный `TELEGRAM_CHAT_ID`
в `.env`. Узнай точный через @userinfobot.

**Бот не шлёт сообщения, но в логах всё работает** — ты не нажал `Start` в чате с
ботом. Telegram-бот не может писать пользователю, который первым не написал ему.
Найди бота по его username и нажми `/start`.

**«Watchdog: последний тик был N сек назад»** — MacBook ушёл в sleep (закрыл крышку).
Запусти через `caffeinate -i` (см. раздел 4).

## Тестирование

```bash
source .venv/bin/activate
pytest              # все юнит-тесты
python scripts/test_kwork_fetch.py     # ручной тест логина + запроса проектов
python scripts/send_fake.py            # ручной тест Telegram — шлёт 2 фейковых заказа
python scripts/dry_run.py 180          # 3-минутный прогон без отправки в TG
```

## Перенос на VPS (потом)

```bash
# на VPS (Ubuntu/Debian):
rsync -av --exclude '.venv' --exclude 'data' --exclude 'logs' \
  ~/kwork/kwork-notifier/ user@vps:/home/user/kwork-notifier/

# там же:
cd /home/user/kwork-notifier
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && pip install -e .

# systemd:
sudo tee /etc/systemd/system/kwork-notifier.service << 'EOF'
[Unit]
Description=Kwork freelance notifier
After=network-online.target

[Service]
Type=simple
User=user
WorkingDirectory=/home/user/kwork-notifier
ExecStart=/home/user/kwork-notifier/.venv/bin/python -m kwork_notifier.main
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl enable --now kwork-notifier
journalctl -u kwork-notifier -f        # смотреть логи
```
