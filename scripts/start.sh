#!/bin/bash
# Запуск парсера в фоне через screen + caffeinate.
# Процесс переживает закрытие терминала, Mac не засыпает.
#
# Использование:
#   ./scripts/start.sh          — запустить бота
#   ./scripts/stop.sh           — остановить
#   screen -r kwork             — посмотреть живые логи (Ctrl+A D — выйти)
#   tail -f logs/notifier.log   — логи из файла

set -e
cd "$(dirname "$0")/.."

if screen -ls 2>/dev/null | grep -q "\.kwork[[:space:]]"; then
  echo "Парсер уже запущен. screen -r kwork — посмотреть логи."
  exit 0
fi

# -dmS kwork        — detached session с именем 'kwork'
# caffeinate -i     — запрещает Mac уходить в idle-sleep
screen -dmS kwork \
  caffeinate -i "$(pwd)/.venv/bin/python" -m kwork_notifier.main

sleep 2

if screen -ls 2>/dev/null | grep -q "\.kwork[[:space:]]"; then
  echo "✅ Парсер запущен в фоне (screen session 'kwork')."
  echo "   Посмотреть логи:  screen -r kwork   (Ctrl+A D — выйти)"
  echo "   Или:              tail -f logs/notifier.log"
  echo "   Остановить:       ./scripts/stop.sh"
else
  echo "❌ Не удалось запустить. Проверь logs/notifier.log"
  exit 1
fi
