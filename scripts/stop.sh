#!/bin/bash
# Корректная остановка парсера (SIGINT → graceful shutdown).

if ! screen -ls 2>/dev/null | grep -q "\.kwork[[:space:]]"; then
  echo "Парсер не запущен (screen session 'kwork' не найдена)."
  exit 0
fi

# Сначала пытаемся послать SIGINT в процесс — main.py корректно завершится
# (graceful shutdown, закроет БД, отправит '⏹ Парсер остановлен.' в Telegram).
echo "Отправляю SIGINT парсеру (graceful shutdown)..."
pkill -INT -f "kwork_notifier.main" || true

# Даём до 10 секунд завершиться самому
for i in {1..10}; do
  sleep 1
  if ! pgrep -f "kwork_notifier.main" > /dev/null; then
    break
  fi
done

# Добиваем, если не завершился
if pgrep -f "kwork_notifier.main" > /dev/null; then
  echo "Не завершился за 10с, использую SIGTERM..."
  pkill -TERM -f "kwork_notifier.main" || true
  sleep 2
fi

# Закрываем screen-сессию (если осталась)
screen -S kwork -X quit 2>/dev/null || true

echo "✅ Остановлен."
