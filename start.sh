#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
if [ ! -f .env ]; then
  read -rsp "Bot token: " token; echo
  read -rp "API ID: " api_id
  read -rsp "API hash: " api_hash; echo
  read -rp "Admin Telegram ID: " admin
  [[ "$token" =~ ^[0-9]+:[A-Za-z0-9_-]+$ && "$api_id" =~ ^[0-9]+$ && "$api_hash" =~ ^[a-fA-F0-9]{32}$ && "$admin" =~ ^[1-9][0-9]*$ ]] || { echo "Invalid configuration"; exit 1; }
  printf 'BOT_TOKEN=%s\nAPI_ID=%s\nAPI_HASH=%s\nADMIN_ID=%s\n' "$token" "$api_id" "$api_hash" "$admin" > .env
fi
chmod 600 .env
set -a
source .env
set +a
python -m pip install -r requirements.txt
python -m py_compile bot.py
exec python bot.py
