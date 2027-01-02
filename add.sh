#!/bin/bash
set -e
if [ -z "$1" ]; then
  echo "Использование: ./add.sh \"ССЫЛКА_НА_YOUTUBE\""
  exit 1
fi
set -a
source .env
set +a
export YOUTUBE_URL="$1"
git pull --rebase --autostash
.venv/bin/python scripts/add_video.py
.venv/bin/python scripts/sync_supabase.py
git add data/
git commit -m "Add R2 video clips" || true
git push
echo "✅ Всё готово, синхронизировано с Supabase и загружено на сайт!"
