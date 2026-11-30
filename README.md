# Telegram Story Library Bot

Standalone bot for distributing audio episodes that you own or have permission to share. Includes Main Menu, Classic Dashboard, search, episode selection (up to 20), and an admin panel.

## Setup

```bash
python -m pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` with your own values; **do not commit it**. Load the environment before running, for example on Linux:

```bash
set -a; source .env; set +a
python bot.py
```

Admin uploads an audio file to the bot in a private chat with caption `Story Name | 1`; users choose that story and an episode range. The bot can only deliver media already stored and indexed by the administrator. It does not automatically copy content from other bots, scrape groups, or run background clones.

## Commands

`/start` Main Menu; `/menu` Classic Dashboard; `/dashboard` Classic Dashboard; `/cancel` cancel selection.

## Security

Do not put Bot Token, API Hash or Telegram session strings in public files. Rotate any token previously shared publicly. An active server or local runtime is needed to keep the bot running.
