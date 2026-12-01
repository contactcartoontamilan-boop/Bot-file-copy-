# Telegram Story Library V2

For audio, video, voice, photos and documents you own or have permission to distribute.

## Termux

```bash
cd ~/Bot-file-copy-
git pull origin main
bash start.sh
```

For a new installation, install python, git and clang, then clone the repository first. The launcher asks only for missing credentials and saves them locally. Never commit credentials.

## Bot commands

- /start — Main Menu
- /menu or /dashboard — Classic Dashboard
- /cancel — return home
- /plan — access status
- /admin — admin panel
- /allow USER_ID 30 — grant or restore access for 30 days in private mode
- /ban USER_ID — block access

Admin uploads authorized media with caption `Story Name | 1`. Users select a story and request an episode or up to 20 episodes. Each story/episode pair holds one media file; re-upload replaces it.

Public access is the default, with bans enforced. Admin can switch to private mode to require an unexpired pass. Existing audio records are migrated automatically. Continue reading opens the last selected story.

No third-party bot cloning, account login collection, or scraping. Live runtime verification requires your Telegram bot credentials and device.
