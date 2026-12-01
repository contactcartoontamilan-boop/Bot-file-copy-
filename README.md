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

## V3: Authorized source channels

Only register channels you administer and whose media you have permission to distribute. Add this bot as a channel administrator first.

- `/source @your_channel` — register channel (numeric -100 channel ID also accepted).
- `/sources` — list registered sources.
- `/import https://t.me/your_channel/123` — import one existing post.
- `/sync @your_channel 1-20` — import explicit message IDs, up to 50 at a time.
- `/unsource -100...` — remove a source and its imported records.

Use caption `Story Name | 1` on each eligible media post. New posts are indexed while the bot runs; use /sync for missed posts. Duplicates are skipped. Protected and forwarded source posts are skipped. Permissions are checked during import and delivery. Source post IDs are not necessarily episode numbers.

The Master Access panel displays the configured administrator ID; it does not collect account OTPs or passwords. To run another bot you own, clone this repository into a different local directory and use its own BotFather token and separate database. There is no automatic third-party bot cloning or shared account session.
