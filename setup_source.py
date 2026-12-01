"""Set up an owned source and a local Telegram user session; never send login codes to a bot."""
import asyncio
import getpass
import os
import re
from pathlib import Path
from pyrogram import Client

async def main():
    api_id = int(os.environ["API_ID"])
    api_hash = os.environ["API_HASH"]
    token = getpass.getpass("BotFather token of the source bot you own: ").strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) or token == os.environ["BOT_TOKEN"]:
        raise SystemExit("Use a valid token for a separate bot you own.")
    async with Client("verify_source", api_id=api_id, api_hash=api_hash,
                      bot_token=token, in_memory=True, no_updates=True) as source:
        me = await source.get_me()
        if not me.username:
            raise SystemExit("Source bot username unavailable.")
        username = me.username
    print(f"Verified source: @{username}")
    print("Sign into your own Telegram account in this local terminal only.")
    async with Client("local_source_account", api_id=api_id, api_hash=api_hash,
                      in_memory=True, no_updates=True) as account:
        session = await account.export_session_string()
    os.umask(0o077)
    target = Path(".source.env")
    temp = target.with_suffix(".env.tmp")
    with temp.open("w", encoding="utf-8") as file:
        file.write(f"OWN_SOURCE_BOT_TOKEN={token}\nMASTER_SESSION={session}\n")
    temp.chmod(0o600)
    temp.replace(target)
    print(f"Local setup complete. Start original mode and register @{username}.")

if __name__ == "__main__":
    asyncio.run(main())
