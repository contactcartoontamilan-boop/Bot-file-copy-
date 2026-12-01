#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
# Read only recognized settings; never execute configuration as shell code.
if [ -f .env ]; then
  while IFS='=' read -r key value || [ -n "${key:-}" ]; do
    value="${value%$'\r'}"
    case "$key" in
      BOT_TOKEN|API_ID|API_HASH|ADMIN_ID|LIBRARY_DB) export "$key=$value" ;;
    esac
  done < .env
fi
if [[ ! "${BOT_TOKEN:-}" =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]]; then read -rsp "Bot token: " BOT_TOKEN; echo; fi
if [[ ! "${API_ID:-}" =~ ^[1-9][0-9]*$ ]]; then read -rp "API ID: " API_ID; fi
if [[ ! "${API_HASH:-}" =~ ^[a-fA-F0-9]{32}$ ]]; then read -rsp "API hash: " API_HASH; echo; fi
if [[ ! "${ADMIN_ID:-}" =~ ^[1-9][0-9]*$ ]]; then read -rp "Admin Telegram ID: " ADMIN_ID; fi
[[ "$BOT_TOKEN" =~ ^[0-9]+:[A-Za-z0-9_-]+$ && "$API_ID" =~ ^[1-9][0-9]*$ && "$API_HASH" =~ ^[a-fA-F0-9]{32}$ && "$ADMIN_ID" =~ ^[1-9][0-9]*$ ]] || { echo "Invalid configuration"; exit 1; }
export BOT_TOKEN API_ID API_HASH ADMIN_ID
export LIBRARY_DB="${LIBRARY_DB:-story_library.db}"
printf 'BOT_TOKEN=%s\nAPI_ID=%s\nAPI_HASH=%s\nADMIN_ID=%s\nLIBRARY_DB=%s\n' "$BOT_TOKEN" "$API_ID" "$API_HASH" "$ADMIN_ID" "$LIBRARY_DB" > .env
chmod 600 .env
python -m pip install -r requirements.txt
case "${1:-v3}" in
  original|setup-source)
    if [ -f .source.env ]; then
      chmod 600 .source.env
      while IFS='=' read -r key value || [ -n "${key:-}" ]; do
        case "$key" in
          MASTER_SESSION|OWN_SOURCE_BOT_TOKEN) export "$key=$value" ;;
        esac
      done < .source.env
    fi
    if [ "$1" = setup-source ]; then
      exec python setup_source.py
    fi
    python -m py_compile original_bot.py
    exec python original_bot.py ;;
  v3)
    python -m py_compile bot.py
    exec python bot.py ;;
  *) echo "Usage: bash start.sh [original|v3|setup-source]"; exit 2 ;;
esac
