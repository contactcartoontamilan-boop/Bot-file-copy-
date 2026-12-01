import asyncio
import hashlib
import logging
import os
import re
import signal
import time
from datetime import datetime
from typing import Any, Optional

import aiosqlite
import pytz
from pyrogram import Client, enums, filters, idle
from pyrogram.errors import FloodWait, RPCError, SessionPasswordNeeded
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)



BOT_TOKEN = os.environ["BOT_TOKEN"]
API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
ADMIN_ID = int(os.environ["ADMIN_ID"])
if ADMIN_ID <= 0:
    raise ValueError("ADMIN_ID must be positive")

TZ = pytz.timezone("Asia/Kolkata")
os.makedirs("data", exist_ok=True)
os.makedirs("downloads", exist_ok=True)
os.makedirs("posters", exist_ok=True)
DB_PATH = "data/bot_data.db"

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("cloned_bot")

loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

bot = Client(
    "savepro_master_bot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN,
    in_memory=True,
)

USER_STATES: dict[int, dict[str, Any]] = {}
MENU_SEARCH: dict[int, str] = {}
LOGIN_STATES: dict[int, dict[str, Any]] = {}


async def init_db() -> None:
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT)")
        await db.execute(
            "CREATE TABLE IF NOT EXISTS users ("
            "user_id INTEGER PRIMARY KEY, name TEXT, username TEXT, allowed INTEGER DEFAULT 1, "
            "last_story_id INTEGER, created_at TEXT)"
        )
        for col in ("allowed INTEGER DEFAULT 1", "last_story_id INTEGER"):
            try:
                await db.execute(f"ALTER TABLE users ADD COLUMN {col}")
            except Exception:
                pass
        await db.execute(
            "CREATE TABLE IF NOT EXISTS stories ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, source_bot TEXT, title TEXT UNIQUE, "
            "caption TEXT, poster_path TEXT, updated_at TEXT)"
        )
        await db.execute(
            "CREATE TABLE IF NOT EXISTS subscriptions ("
            "user_id INTEGER PRIMARY KEY, plan TEXT DEFAULT 'free', expires_at TEXT)"
        )
        await db.execute(
            "CREATE TABLE IF NOT EXISTS cloned_bots ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, bot_token TEXT UNIQUE, bot_username TEXT, "
            "source_bot TEXT, created_at TEXT)"
        )
        await db.commit()


async def get_config(key: str, default: Optional[str] = None) -> Optional[str]:
    if key == "master_session":
        return os.environ.get("MASTER_SESSION") or default
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cur = await db.execute("SELECT value FROM config WHERE key = ?", (key,))
        row = await cur.fetchone()
        return row[0] if row else default


async def set_config(key: str, value: Optional[str]) -> None:
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        if value is None:
            await db.execute("DELETE FROM config WHERE key = ?", (key,))
        else:
            await db.execute("INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)", (key, value))
        await db.commit()


async def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


async def register_user(user_id: int, name: str = "User", username: Optional[str] = None) -> dict[str, Any]:
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        if not row:
            await db.execute(
                "INSERT INTO users(user_id, name, username, allowed, created_at) VALUES (?, ?, ?, 1, ?)",
                (user_id, name, username, datetime.now(TZ).isoformat()),
            )
            await db.commit()
            cur = await db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
            row = await cur.fetchone()
        return dict(row)


async def get_subscription(user_id: int) -> dict[str, Any]:
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM subscriptions WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        if not row:
            return {"user_id": user_id, "plan": "free", "expires_at": None}
        return dict(row)


async def set_subscription(user_id: int, plan: str, days: Optional[int] = None) -> str:
    await register_user(user_id)
    exp_iso: Optional[str] = None
    if plan.lower() != "free" and days and days > 0:
        exp_dt = datetime.now(TZ).timestamp() + (days * 86400)
        exp_iso = datetime.fromtimestamp(exp_dt, TZ).isoformat()
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute(
            "INSERT INTO subscriptions (user_id, plan, expires_at) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET plan=excluded.plan, expires_at=excluded.expires_at",
            (user_id, plan.lower(), exp_iso),
        )
        await db.commit()
    return exp_iso or "Lifetime / Free"


async def has_access(user_id: int) -> bool:
    if await is_admin(user_id):
        return True
    u = await register_user(user_id)
    if not bool(u.get("allowed", 1)):
        return False
    sub = await get_subscription(user_id)
    plan = (sub.get("plan") or "free").lower()
    if plan == "free":
        return await get_config("access_mode", "public") == "public"
    exp = sub.get("expires_at")
    if not exp:
        return True
    try:
        return datetime.fromisoformat(exp).timestamp() > datetime.now(TZ).timestamp()
    except Exception:
        return False


async def set_user_allowed(user_id: int, allowed: int) -> None:
    await register_user(user_id)
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute("UPDATE users SET allowed = ? WHERE user_id = ?", (allowed, user_id))
        await db.commit()


async def set_user_last_story(user_id: int, story_id: int) -> None:
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute("UPDATE users SET last_story_id = ? WHERE user_id = ?", (story_id, user_id))
        await db.commit()


async def get_all_stories(search: Optional[str] = None) -> list[dict[str, Any]]:
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        db.row_factory = aiosqlite.Row
        if search:
            cur = await db.execute(
                "SELECT * FROM stories WHERE LOWER(title) LIKE ? ORDER BY id ASC",
                (f"%{search.strip().lower()}%",),
            )
        else:
            cur = await db.execute("SELECT * FROM stories ORDER BY id ASC")
        return [dict(r) for r in await cur.fetchall()]


async def get_story_by_id(story_id: int) -> Optional[dict[str, Any]]:
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM stories WHERE id = ?", (story_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def upsert_story(source_bot: str, title: str, caption: str, poster_path: Optional[str]) -> int:
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        now = datetime.now(TZ).isoformat()
        await db.execute(
            "INSERT INTO stories (source_bot, title, caption, poster_path, updated_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(title) DO UPDATE SET "
            "source_bot=excluded.source_bot, caption=excluded.caption, "
            "poster_path=COALESCE(excluded.poster_path, stories.poster_path), updated_at=excluded.updated_at",
            (source_bot, title, caption, poster_path, now),
        )
        await db.commit()
        cur = await db.execute("SELECT id FROM stories WHERE title = ?", (title,))
        row = await cur.fetchone()
        return int(row[0])


async def build_home_markup(user_id: int, page: int = 0, search: Optional[str] = None) -> InlineKeyboardMarkup:
    stories = await get_all_stories(search)
    per_page = 8
    total_pages = max(1, (len(stories) + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    start = page * per_page
    chunk = stories[start : start + per_page]

    rows: list[list[InlineKeyboardButton]] = []
    for i in range(0, len(chunk), 2):
        row = [InlineKeyboardButton(f"📖 {chunk[i]['title']}", callback_data=f"st:{chunk[i]['id']}")]
        if i + 1 < len(chunk):
            row.append(InlineKeyboardButton(f"📖 {chunk[i + 1]['title']}", callback_data=f"st:{chunk[i + 1]['id']}"))
        rows.append(row)

    if stories:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ Prev", callback_data=f"pg:{page - 1}"))
        nav.append(InlineKeyboardButton(f"📄 {page + 1}/{total_pages}", callback_data="noop"))
        if page + 1 < total_pages:
            nav.append(InlineKeyboardButton("Next ➡️", callback_data=f"pg:{page + 1}"))
        rows.append(nav)

    tools = [InlineKeyboardButton("🔍 Search Story", callback_data="act:search")]
    if search:
        tools.append(InlineKeyboardButton("📚 All Stories", callback_data="act:home"))
    rows.append(tools)
    rows.append([InlineKeyboardButton("✨ Classic Dashboard", callback_data="cm:menu")])

    if await is_admin(user_id):
        rows.append([
            InlineKeyboardButton("🔄 Clone Full Bot", callback_data="adm:clone"),
            InlineKeyboardButton("⚙️ Admin Panel", callback_data="adm:panel"),
        ])
    return InlineKeyboardMarkup(rows)


async def build_admin_markup() -> InlineKeyboardMarkup:
    mode = await get_config("access_mode", "public")
    mode_label = "Public (All Access)" if mode == "public" else "VIP Only"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Clone / Sync Full Bot", callback_data="adm:clone")],
        [InlineKeyboardButton(f"👥 Access: {mode_label}", callback_data="adm:toggle_access")],
        [
            InlineKeyboardButton("💎 Plans", callback_data="adm:plan"),
            InlineKeyboardButton("🤖 New Clone Bot", callback_data="adm:newclone"),
        ],
        [
            InlineKeyboardButton("📊 Stats", callback_data="adm:stats"),
            InlineKeyboardButton("📢 Broadcast", callback_data="adm:broadcast"),
        ],
        [
            InlineKeyboardButton("🔐 Master Login", callback_data="login:phone"),
            InlineKeyboardButton("🏠 Home", callback_data="act:home"),
        ],
    ])


def buttons_of(msg: Message) -> list[tuple[int, int, str]]:
    markup = msg.reply_markup
    if not markup or not markup.inline_keyboard:
        return []
    return [(r, c, btn.text or "") for r, row in enumerate(markup.inline_keyboard) for c, btn in enumerate(row)]


def is_nav_button(title: str) -> bool:
    t = title.strip().lower()
    if not t or re.match(r"^\d+\s*/\s*\d+$", t):
        return True
    nav_words = ["அடுத்த", "முந்தைய", "next", "prev", "previous", "back", "home", "menu", "close", "cancel", ">>", "<<", "▶", "◀", "➡", "⬅"]
    return any(w in t for w in nav_words)


def is_next_button(title: str) -> bool:
    t = title.strip().lower()
    return any(k in t for k in ["அடுத்த", "next", ">>", ">", "▶", "➡"]) and not any(k in t for k in ["முந்தைய", "prev", "<<", "<", "◀", "⬅"])


def parse_tg_link(link: str) -> Optional[tuple[Any, int]]:
    clean = link.strip()
    m_priv = re.search(r"https?://t\.me/c/(\d+)/(\d+)", clean)
    if m_priv:
        return int(f"-100{m_priv.group(1)}"), int(m_priv.group(2))
    m_pub = re.search(r"https?://t\.me/([^/]+)/(\d+)", clean)
    if m_pub and m_pub.group(1).lower() != "c":
        return m_pub.group(1), int(m_pub.group(2))
    return None


async def safe_send(u_client: Client, chat_id: int, text: str, status_msg: Optional[Message] = None) -> Message:
    while True:
        try:
            return await u_client.send_message(chat_id, text)
        except FloodWait as fw:
            wait_s = int(getattr(fw, "value", 30)) + 3
            if status_msg:
                try:
                    await status_msg.edit_text(f"Telegram FloodWait: Waiting `{wait_s}s` before auto-resuming...")
                except Exception:
                    pass
            await asyncio.sleep(wait_s)


async def safe_click(msg: Message, r: int, c: int, delay: float = 1.5, status_msg: Optional[Message] = None) -> bool:
    while True:
        try:
            await msg.click(x=c, y=r)
            await asyncio.sleep(delay)
            return True
        except FloodWait as fw:
            wait_s = int(getattr(fw, "value", 30)) + 3
            if status_msg:
                try:
                    await status_msg.edit_text(f"Telegram FloodWait: Waiting `{wait_s}s` before auto-resuming...")
                except Exception:
                    pass
            await asyncio.sleep(wait_s)
        except Exception:
            await asyncio.sleep(delay)
            return False


async def download_with_sem(
    sem: asyncio.Semaphore, u_client: Client, tag: str, msg: Message, folder: str = "downloads"
) -> Optional[str]:
    async with sem:
        for attempt in range(5):
            try:
                path = await asyncio.wait_for(
                    u_client.download_media(msg, file_name=f"{folder}/{tag}_{msg.id}"),
                    timeout=300,
                )
                if path and os.path.exists(path) and os.path.getsize(path) > 0:
                    return path
            except Exception as e:
                log.warning("Download attempt %s failed for %s: %s", attempt + 1, msg.id, e)
                await asyncio.sleep(3.0)
        return None


async def upload_file(
    bot_client: Client, chat_id: int, msg: Message, file_path: Optional[str], delete_after: bool = True
) -> bool:
    if not file_path or not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
        return False
    try:
        caption = msg.caption or ""
        low = file_path.lower()
        for _ in range(5):
            try:
                if msg.audio or low.endswith((".mp3", ".m4a", ".opus", ".wav", ".flac", ".ogg")):
                    await bot_client.send_audio(
                        chat_id=chat_id,
                        audio=file_path,
                        caption=caption,
                        duration=getattr(msg.audio, "duration", 0) if msg.audio else 0,
                        title=getattr(msg.audio, "title", None) if msg.audio else None,
                        performer=getattr(msg.audio, "performer", None) if msg.audio else None,
                    )
                elif msg.photo or low.endswith((".jpg", ".jpeg", ".png", ".webp")):
                    try:
                        await bot_client.send_photo(chat_id=chat_id, photo=file_path, caption=caption)
                    except Exception:
                        await bot_client.send_document(chat_id=chat_id, document=file_path, caption=caption)
                elif msg.video or low.endswith((".mp4", ".mkv", ".webm", ".mov")):
                    await bot_client.send_video(chat_id=chat_id, video=file_path, caption=caption)
                else:
                    await bot_client.send_document(chat_id=chat_id, document=file_path, caption=caption)
                return True
            except Exception as e:
                log.warning("Upload retry %s: %s", msg.id, e)
                await asyncio.sleep(3.0)
        return False
    finally:
        if delete_after and file_path and os.path.exists(file_path):
            try:
                os.remove(file_path)
            except Exception:
                pass


async def send_any_message(
    bot_client: Client,
    u_client: Optional[Client],
    dest_chat_id: int,
    src_msg: Message,
    dl_sem: asyncio.Semaphore,
    tag: str = "item",
) -> bool:
    txt = src_msg.caption or src_msg.text or ""
    has_media = bool(
        src_msg.media or src_msg.audio or src_msg.voice or src_msg.video
        or src_msg.video_note or src_msg.photo or src_msg.document
        or src_msg.animation or src_msg.sticker
    )
    if getattr(src_msg, "has_protected_content", False) or getattr(src_msg.chat, "has_protected_content", False):
        return False
    if getattr(src_msg, "forward_date", None):
        return False
    if u_client and has_media:
        try:
            await u_client.copy_message(chat_id=dest_chat_id, from_chat_id=src_msg.chat.id, message_id=src_msg.id)
            return True
        except RPCError:
            return False
    if not has_media and txt:
        try:
            await bot_client.send_message(dest_chat_id, txt[:4000], parse_mode=enums.ParseMode.DISABLED)
            return True
        except Exception:
            return False
    return False


async def create_new_clone_bot(new_bot_token: str, source_bot: str) -> tuple[bool, str]:
    return False, "Deploy a separate instance with its own BotFather token; do not send tokens to chat."

async def verify_owned_source(source_bot: str) -> bool:
    token = os.environ.get("OWN_SOURCE_BOT_TOKEN", "")
    if not token or token == BOT_TOKEN:
        return False
    child = Client("verify_owned_source", api_id=API_ID, api_hash=API_HASH,
                   bot_token=token, in_memory=True, no_updates=True)
    try:
        await child.start()
        me = await child.get_me()
        return bool(me.username and me.username.casefold() == source_bot.lstrip("@").casefold())
    except Exception:
        return False
    finally:
        if child.is_connected:
            await child.stop()


async def find_and_open_story(u_client: Client, bot_id: int, keyword: str, max_pages: int = 25) -> bool:
    await safe_send(u_client, bot_id, "/start")
    await asyncio.sleep(1.5)
    kw = keyword.strip().casefold()
    for _ in range(max_pages):
        menu: Optional[Message] = None
        async for m in u_client.get_chat_history(bot_id, limit=15):
            if m.from_user and m.from_user.id == bot_id and buttons_of(m):
                menu = m
                break
        if not menu:
            await asyncio.sleep(0.8)
            continue
        btns = buttons_of(menu)
        match = next(
            ((r, c) for r, c, title in btns if not is_nav_button(title) and (kw == title.strip().casefold() or kw in title.casefold())),
            None,
        )
        if match:
            await safe_click(menu, match[0], match[1], delay=1.5)
            return True
        nxt = next(((r, c) for r, c, title in btns if is_next_button(title)), None)
        if not nxt:
            break
        await safe_click(menu, nxt[0], nxt[1], delay=1.2)
    return False


async def fetch_missing_poster(story: dict[str, Any]) -> Optional[str]:
    if not await verify_owned_source(story["source_bot"]):
        return None
    ss = await get_config("master_session")
    if not ss:
        return None
    u_client = Client(
        f"poster_{int(time.time() * 1000)}",
        api_id=API_ID,
        api_hash=API_HASH,
        session_string=ss,
        in_memory=True,
        no_updates=True,
    )
    try:
        await u_client.connect()
        bot_user = await u_client.get_users(story["source_bot"].lstrip("@"))
        if await find_and_open_story(u_client, bot_user.id, story["title"]):
            async for info_msg in u_client.get_chat_history(bot_user.id, limit=2):
                if info_msg.from_user and info_msg.from_user.id == bot_user.id and info_msg.photo:
                    slug = hashlib.md5(story["title"].encode("utf-8")).hexdigest()[:12]
                    out_file = f"posters/poster_{slug}.jpg"
                    saved = await u_client.download_media(info_msg, file_name=out_file)
                    if saved and os.path.exists(saved) and os.path.getsize(saved) > 0:
                        await upsert_story(story["source_bot"], story["title"], story.get("caption") or "", saved)
                        return saved
    except Exception as exc:
        log.warning("Auto-fetch poster error: %s", exc)
    finally:
        if u_client.is_connected:
            try:
                await u_client.disconnect()
            except Exception:
                pass
    return None


async def execute_story_batch(
    bot_client: Client, message: Message, story: dict[str, Any], start_ep: int, end_ep: int
) -> None:
    user_id = message.chat.id
    ss = await get_config("master_session")
    if not ss:
        await message.reply_text("Set the local MASTER_SESSION on the server first.")
        return

    target_bot = story["source_bot"]
    if not await verify_owned_source(target_bot):
        await message.reply_text("Source bot ownership is not verified.")
        return
    if not 1 <= start_ep <= end_ep or end_ep - start_ep >= 20:
        await message.reply_text("Choose a valid range of up to 20 episodes.")
        return
    keyword = story["title"]
    await set_user_last_story(user_id, story["id"])
    total = (end_ep - start_ep) + 1
    status = await message.reply_text(f"**{keyword}** (`{start_ep}-{end_ep}`) episodes edukka padugirathu...")

    u_client: Optional[Client] = None
    try:
        u_client = Client(
            f"batch_{user_id}_{int(time.time() * 1000)}",
            api_id=API_ID,
            api_hash=API_HASH,
            session_string=ss,
            in_memory=True,
            no_updates=True,
            sleep_threshold=30,
        )
        await u_client.connect()
        bot_user = await u_client.get_users(target_bot.lstrip("@"))
        if not await find_and_open_story(u_client, bot_user.id, keyword):
            await status.edit_text(f"`{keyword}` original bot-la open aagala.")
            return

        last_seen_id = 0
        async for h_msg in u_client.get_chat_history(bot_user.id, limit=1):
            last_seen_id = h_msg.id

        await safe_send(u_client, bot_user.id, f"{start_ep}-{end_ep}", status)

        collected: list[Message] = []
        seen: set[int] = set()
        idle_ticks = 0
        deadline = time.monotonic() + max(90.0, total * 5.0)

        while len(collected) < total and time.monotonic() < deadline:
            new_msgs: list[Message] = []
            async for m in u_client.get_chat_history(bot_user.id, limit=max(40, total + 15)):
                if m.id <= last_seen_id:
                    break
                if m.from_user and m.from_user.id == bot_user.id and m.media and m.id not in seen:
                    new_msgs.append(m)
            if new_msgs:
                new_msgs.sort(key=lambda x: x.id)
                for m in new_msgs:
                    seen.add(m.id)
                    collected.append(m)
                idle_ticks = 0
            else:
                idle_ticks += 1
                if collected and idle_ticks >= 30:
                    break
            await asyncio.sleep(0.5)

        sent = 0
        failed = 0
        dl_sem = asyncio.Semaphore(1)

        for idx, media_msg in enumerate(collected, start=1):
            ok = await send_any_message(bot_client, u_client, user_id, media_msg, dl_sem, tag=f"{user_id}")
            if ok:
                sent += 1
            else:
                failed += 1
            if idx % 2 == 0 or idx == len(collected):
                try:
                    await status.edit_text(f"**{keyword}** • Anuppappattathu: `{sent}/{total}`")
                except Exception:
                    pass
            await asyncio.sleep(0.4)

        next_start = end_ep + 1
        next_end = end_ep + total
        await status.edit_text(
            f"**Task Complete!**\n"
            f"Story: **{keyword}**\n"
            f"Sent: `{sent}/{total}` • Failed: `{failed}`\n\n"
            f"Adutha episodes-ku direct-ah `{next_start}-{next_end}` nu anuppunga.",
            reply_markup=await build_home_markup(user_id, 0),
        )
    except RPCError as exc:
        await status.edit_text(f"Telegram Error: {exc.MESSAGE}")
    except Exception as exc:
        log.exception("Batch error")
        await status.edit_text(f"Error: {exc}")
    finally:
        if u_client and u_client.is_connected:
            try:
                await u_client.disconnect()
            except Exception:
                pass


async def send_story_card(client: Client, user_id: int, story: dict[str, Any]) -> None:
    await set_user_last_story(user_id, story["id"])
    USER_STATES[user_id] = {"step": "WAITING_RANGE", "story_id": story["id"]}
    cap = (story.get("caption") or story["title"]).strip()
    prompt_text = f"{cap}\n\nUngalukku vendiya episode range anuppunga (eg: 1-10):"
    poster = story.get("poster_path")
    if not (poster and os.path.exists(poster) and os.path.getsize(poster) > 0):
        poster = await fetch_missing_poster(story)
    if poster and os.path.exists(poster) and os.path.getsize(poster) > 0:
        try:
            with open(poster, "rb") as f:
                await client.send_photo(
                    user_id,
                    photo=f,
                    caption=prompt_text[:1020],
                    parse_mode=enums.ParseMode.DISABLED,
                )
            return
        except Exception as exc:
            log.warning("Poster send failed for %s: %s", story.get("title"), exc)
    await client.send_message(user_id, prompt_text[:4000], parse_mode=enums.ParseMode.DISABLED)


@bot.on_message(filters.command("start") & filters.private)
async def start_handler(_: Client, msg: Message) -> None:
    if not msg.from_user:
        return
    user_id = msg.chat.id
    USER_STATES.pop(user_id, None)
    MENU_SEARCH.pop(user_id, None)
    LOGIN_STATES.pop(user_id, None)
    await register_user(user_id, msg.from_user.first_name or "User", msg.from_user.username)
    if not await has_access(user_id):
        await msg.reply_text(f"VIP Subscription required. Your ID: `{user_id}`")
        return
    stories = await get_all_stories()
    await msg.reply_text(
        f"**Welcome to Universal Cloner & Library**\nStories Available: `{len(stories)}`\n\n"
        "Story button click pannunga, link (`t.me/...`) anuppunga, allathu `@botusername` anuppunga:",
        reply_markup=await build_home_markup(user_id, 0),
    )


@bot.on_message(filters.command("admin") & filters.private)
async def admin_cmd(_: Client, msg: Message) -> None:
    if await is_admin(msg.chat.id):
        await msg.reply_text("**Admin Control Panel:**", reply_markup=await build_admin_markup())


@bot.on_message(filters.command("login") & filters.private)
async def login_cmd(_: Client, msg: Message) -> None:
    if await is_admin(msg.chat.id):
        await msg.reply_text("Master session: configure locally on the server. Never send OTP or account passwords in chat.")

@bot.on_message(filters.command("plan") & filters.private)
async def plan_cmd(_: Client, msg: Message) -> None:
    if not msg.from_user:
        return
    uid = msg.chat.id
    if await is_admin(uid):
        parts = (msg.text or "").split()
        if len(parts) >= 3 and parts[1].isdigit():
            target_uid = int(parts[1])
            plan_name = parts[2].lower()
            days = int(parts[3]) if len(parts) >= 4 and parts[3].isdigit() else 30
            exp_txt = await set_subscription(target_uid, plan_name, None if plan_name == "free" else days)
            await msg.reply_text(f"User `{target_uid}` -> Plan: **{plan_name.upper()}** | Expiry: `{exp_txt}`")
            return
        await msg.reply_text("Usage: `/plan <user_id> <vip|pro|free> <days>` (eg: `/plan 123456789 vip 30`)")
        return
    sub = await get_subscription(uid)
    active = await has_access(uid)
    await msg.reply_text(
        f"**Your Plan**\nPlan: **{(sub.get('plan') or 'free').upper()}**\n"
        f"Active: `{'Yes' if active else 'Locked'}`\nExpires: `{sub.get('expires_at') or 'N/A'}`"
    )


@bot.on_message(filters.command("newclone") & filters.private)
async def newclone_cmd(_: Client, msg: Message) -> None:
    if await is_admin(msg.chat.id):
        await msg.reply_text("Run a separate instance with a separate BotFather token and database.")

@bot.on_message(filters.command("allow") & filters.private)
async def allow_cmd(_: Client, msg: Message) -> None:
    if not await is_admin(msg.chat.id):
        return
    parts = (msg.text or "").split()
    if len(parts) >= 2 and parts[1].isdigit():
        await set_user_allowed(int(parts[1]), 1)
        await msg.reply_text(f"User `{parts[1]}`-ku Access kodukkappattathu.")


@bot.on_message(filters.command("ban") & filters.private)
async def ban_cmd(_: Client, msg: Message) -> None:
    if not await is_admin(msg.chat.id):
        return
    parts = (msg.text or "").split()
    if len(parts) >= 2 and parts[1].isdigit():
        await set_user_allowed(int(parts[1]), 0)
        await msg.reply_text(f"User `{parts[1]}` access remove seiyappattathu.")


@bot.on_message(
    (filters.document | filters.audio | filters.voice | filters.video | filters.photo | filters.animation | filters.sticker)
    & filters.private
)
async def media_share_handler(client: Client, msg: Message) -> None:
    if not msg.from_user:
        return
    user_id = msg.chat.id
    if not await has_access(user_id):
        await msg.reply_text(f"VIP Subscription required. Your ID: `{user_id}`")
        return
    file_path = await download_with_sem(asyncio.Semaphore(1), client, f"u_{user_id}", msg, folder="downloads")
    if file_path:
        ok = await upload_file(client, user_id, msg, file_path, delete_after=True)
        if not ok:
            await msg.reply_text("Media share panna mudiyala.")
    else:
        await msg.reply_text("Media download panna mudiyala.")


@bot.on_callback_query(~filters.regex(r"^cm:"))
async def callback_router(client: Client, q: CallbackQuery) -> None:
    if not q.from_user or not q.message or q.message.chat.id != q.from_user.id:
        return
    try:
        await q.answer()
    except RPCError:
        pass
    user_id = q.from_user.id
    data = q.data or ""
    if data == "noop":
        return
    if not await has_access(user_id):
        await client.send_message(user_id, f"Access denied. Your ID: `{user_id}`")
        return
    try:
        if data == "act:home":
            USER_STATES.pop(user_id, None)
            MENU_SEARCH.pop(user_id, None)
            await q.message.edit_text("📚 All Stories", reply_markup=await build_home_markup(user_id))
        elif data.startswith("pg:"):
            USER_STATES.pop(user_id, None)
            await q.message.edit_reply_markup(reply_markup=await build_home_markup(user_id, int(data.split(":", 1)[1]), search=MENU_SEARCH.get(user_id)))
        elif data.startswith("st:"):
            story = await get_story_by_id(int(data.split(":", 1)[1]))
            if story:
                await send_story_card(client, user_id, story)
            else:
                await client.send_message(user_id, "Story not found. Open /start again.")
        elif data == "act:search":
            USER_STATES[user_id] = {"step": "SEARCH_STORY"}
            MENU_SEARCH.pop(user_id, None)
            await q.message.edit_text("🔍 Theda vendiya story peyarai type panni anuppunga:", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Home", callback_data="act:home")]]))
        elif data == "login:phone" and await is_admin(user_id):
            await client.send_message(user_id, "Configure MASTER_SESSION locally. Never send OTP or passwords in chat.")
        elif data == "adm:clone" and await is_admin(user_id):
            USER_STATES.pop(user_id, None)
            src = await get_config("source_bot", "Not set")
            await q.message.edit_text(f"🔄 Source setup\nCurrent source: {src}\nSend @sourceusername or its t.me link to save the source. For an owned source, use local setup-source for media access. Full catalog cloning is not implemented.", parse_mode=enums.ParseMode.DISABLED, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⚙️ Admin Panel", callback_data="adm:panel"), InlineKeyboardButton("🏠 Home", callback_data="act:home")]]))
        elif data == "adm:panel" and await is_admin(user_id):
            USER_STATES.pop(user_id, None)
            await q.message.edit_text("**Admin Control Panel:**", reply_markup=await build_admin_markup())
        elif data == "adm:toggle_access" and await is_admin(user_id):
            cur = await get_config("access_mode", "public")
            await set_config("access_mode", "private" if cur == "public" else "public")
            await q.message.edit_reply_markup(reply_markup=await build_admin_markup())
        elif data == "adm:plan" and await is_admin(user_id):
        
            USER_STATES[user_id] = {"step": "SET_USER_PLAN"}
            await client.send_message(user_id, "Anuppunga: `<user_id> <vip|pro|free> <days>` (eg: `123456789 vip 30`)")
        elif data == "adm:newclone" and await is_admin(user_id):
            await client.send_message(user_id, "Use a separate local deployment for another bot you own.")
        elif data == "adm:stats" and await is_admin(user_id):
            async with aiosqlite.connect(DB_PATH, timeout=30) as db:
                u_cnt = (await (await db.execute("SELECT COUNT(*) FROM users")).fetchone())[0]
                s_cnt = (await (await db.execute("SELECT COUNT(*) FROM stories")).fetchone())[0]
                b_cnt = (await (await db.execute("SELECT COUNT(*) FROM cloned_bots")).fetchone())[0]
            src = await get_config("source_bot", "Not set")
            await client.send_message(
                user_id,
                f"**Bot Stats**\nSource: `{src}`\nStories: `{s_cnt}`\nUsers: `{u_cnt}`\nClone Bots: `{b_cnt}`",
                reply_markup=await build_admin_markup(),
            )
        elif data == "adm:broadcast" and await is_admin(user_id):
            USER_STATES[user_id] = {"step": "BROADCAST_MSG"}
            await client.send_message(user_id, "Ellaa users-ukkum anuppa vendiya message-ai type pannunga:")
    except Exception as exc:
        log.exception("Callback error")
        await client.send_message(user_id, "Button error. Open /start and retry.")


@bot.on_message(filters.command("addstory") & filters.private, group=-1)
async def addstory_cmd(client: Client, msg: Message):
    if not await is_admin(msg.chat.id):
        return
    parts = (msg.text or "").split(maxsplit=1)
    source = await get_config("source_bot")
    if len(parts) != 2 or not source or not await verify_owned_source(source):
        await msg.reply_text("Set a verified source first, then /addstory Story Name.")
        return
    title = parts[1].strip()
    await upsert_story(source, title, title, None)
    await msg.reply_text("Story registered.", reply_markup=await build_home_markup(msg.chat.id))

@bot.on_message(filters.text & filters.private)
async def text_handler(client: Client, msg: Message) -> None:
    if not msg.from_user:
        return
    user_id = msg.chat.id
    text = (msg.text or "").strip()
    if not text or text.startswith("/"):
        return



    if not await has_access(user_id):
        await msg.reply_text(f"VIP Subscription required. Your ID: `{user_id}`")
        return

    state = USER_STATES.get(user_id)
    if state:
        step = state.get("step")


        if step == "SET_USER_PLAN" and await is_admin(user_id):
            USER_STATES.pop(user_id, None)
            parts = text.split()
            if len(parts) >= 2 and parts[0].isdigit():
                uid_t, pln = int(parts[0]), parts[1].lower()
                dys = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 30
                exp_t = await set_subscription(uid_t, pln, None if pln == "free" else dys)
                await msg.reply_text(f"Updated User `{uid_t}` -> **{pln.upper()}** (`{exp_t}`)")
            else:
                await msg.reply_text("Format: `<user_id> <vip|pro|free> <days>`")
            return
        if step == "BROADCAST_MSG" and await is_admin(user_id):
            USER_STATES.pop(user_id, None)
            async with aiosqlite.connect(DB_PATH, timeout=30) as db:
                rows = await (await db.execute("SELECT user_id FROM users")).fetchall()
            ok = 0
            for (uid,) in rows:
                try:
                    await client.send_message(uid, text)
                    ok += 1
                    await asyncio.sleep(0.1)
                except Exception:
                    pass
            await msg.reply_text(f"Broadcast sent to `{ok}/{len(rows)}` users.")
            return
        if step == "SEARCH_STORY":
            USER_STATES.pop(user_id, None)
            matches = await get_all_stories(text)
            if not matches:
                MENU_SEARCH.pop(user_id, None)
                await msg.reply_text(f"`{text}` peyaril story kidaikkala.", reply_markup=await build_home_markup(user_id, 0))
            else:
                MENU_SEARCH[user_id] = text
                await msg.reply_text(f"Search results for **{text}** (`{len(matches)}`):", reply_markup=await build_home_markup(user_id, 0, search=text))
            return
        if step == "WAITING_RANGE":
            m = re.match(r"^\s*(\d+)\s*-\s*(\d+)\s*$", text)
            if not m:
                await msg.reply_text("Range thavaru! `1-10` nu anuppunga.")
                return
            start_ep, end_ep = int(m.group(1)), int(m.group(2))
            story = await get_story_by_id(state["story_id"])
            USER_STATES.pop(user_id, None)
            if story and start_ep <= end_ep:
                await execute_story_batch(client, msg, story, start_ep, end_ep)
            return

    rm = re.match(r"^\s*(\d+)\s*-\s*(\d+)\s*$", text)
    if rm:
        u = await register_user(user_id)
        last_sid = u.get("last_story_id")
        if last_sid:
            story = await get_story_by_id(int(last_sid))
            start_ep, end_ep = int(rm.group(1)), int(rm.group(2))
            if story and start_ep <= end_ep:
                await execute_story_batch(client, msg, story, start_ep, end_ep)
                return

    parsed = parse_tg_link(text)
    if parsed:
        if not await is_admin(user_id):
            await msg.reply_text("Only the administrator can import channel posts.")
            return
        src_chat, src_msg_id = parsed
        try:
            chat = await client.get_chat(src_chat)
            if chat.type != enums.ChatType.CHANNEL or getattr(chat, "has_protected_content", False):
                await msg.reply_text("Use a channel you administer without protected content.")
                return
            member = await client.get_chat_member(chat.id, user_id)
            me = await client.get_me()
            bot_member = await client.get_chat_member(chat.id, me.id)
            roles = (enums.ChatMemberStatus.OWNER, enums.ChatMemberStatus.ADMINISTRATOR)
            if member.status not in roles or bot_member.status not in roles:
                await msg.reply_text("Both you and this bot must administer the channel.")
                return
            source = await client.get_messages(chat.id, src_msg_id)
            if not source or source.empty or getattr(source, "has_protected_content", False) or getattr(source, "forward_date", None):
                await msg.reply_text("Post unavailable or protected.")
                return
            await client.copy_message(user_id, chat.id, src_msg_id)
        except (RPCError, ValueError):
            await msg.reply_text("Channel post unavailable.")
        return

    if text.startswith("@") or text.startswith("https://t.me/"):
        match = re.fullmatch(r"(?:@|https://t\.me/)([A-Za-z0-9_]{5,32})/?", text)
        if not match:
            await msg.reply_text("Send a valid @botusername or https://t.me/botusername.")
            return
        if not await is_admin(user_id):
            await msg.reply_text("Only admin can change the active source.")
            return
        source = "@" + match.group(1)
        if not source.lower().endswith("bot"):
            await msg.reply_text("Send a bot username.")
            return
        await set_config("source_bot", source)
        await msg.reply_text(
            f"Source saved: {source}\nThis registers the source name only; media access is not yet connected.",
            parse_mode=enums.ParseMode.DISABLED,
            reply_markup=await build_home_markup(user_id, 0),
        )
        return

    await msg.reply_text("Keela irukkura story button-ai select pannunga:", reply_markup=await build_home_markup(user_id, 0))


async def main() -> None:
    await init_db()
    await bot.start()
    me = await bot.get_me()
    log.info("Full Cloned Bot started as @%s", me.username)
    await idle()
    await bot.stop()



import asyncio as _aio
from pyrogram import Client as _Cli
_orig_send_photo = _Cli.send_photo
async def _safe_send_photo(self, chat_id, photo, *args, **kwargs):
    for attempt in range(3):
        try:
            return await _aio.wait_for(_orig_send_photo(self, chat_id, photo, *args, **kwargs), timeout=300)
        except Exception as exc:
            msg = str(exc)
            if "PHOTO_EXT_INVALID" in msg or "PHOTO_INVALID_DIMENSIONS" in msg:
                return await _aio.wait_for(self.send_document(chat_id, photo, caption=kwargs.get("caption"), reply_markup=kwargs.get("reply_markup")), timeout=300)
            if attempt < 2:
                await _aio.sleep(2.0 * (attempt + 1))
            else:
                raise
_Cli.send_photo = _safe_send_photo

_orig_save_file = _Cli.save_file
async def _safe_save_file(self, path, *args, **kwargs):
    for attempt in range(4):
        try:
            return await _aio.wait_for(_orig_save_file(self, path, *args, **kwargs), timeout=300)
        except Exception:
            if attempt < 3:
                await _aio.sleep(2.5 * (attempt + 1))
            else:
                raise
_Cli.save_file = _safe_save_file


from pyrogram import filters as _flt
from pyrogram.types import InlineKeyboardButton as _Btn, InlineKeyboardMarkup as _Markup

def _classic_dashboard_kb():
    return _Markup([
        [_Btn("🔍 Search Story", callback_data="cm:search"), _Btn("📦 Batch Guide", callback_data="cm:batch")],
        [_Btn("💎 My Plan", callback_data="cm:plan"), _Btn("⚙️ Settings", callback_data="cm:settings")],
        [_Btn("❓ Help", callback_data="cm:help"), _Btn("🛡️ Admin Panel", callback_data="cm:admin")],
        [_Btn("🏠 All Stories (/start)", callback_data="cm:home")],
    ])

@bot.on_message(_flt.command(["menu", "dashboard"]) & _flt.private, group=-1)
async def _classic_menu_cmd(client, msg):
    if not msg.from_user or not await has_access(msg.from_user.id):
        return
    await msg.reply_text(
        "✨ **Classic Dashboard**\n\nKeela irukkura buttons-ai use panni fast-ah access pannunga:",
        reply_markup=_classic_dashboard_kb(),
    )

@bot.on_callback_query(_flt.regex(r"^cm:"), group=-1)
async def _classic_menu_cb(client, q):
    if not q.from_user or not q.message or q.message.chat.id != q.from_user.id:
        return
    uid = q.from_user.id
    if not await has_access(uid):
        await q.answer("Access denied", show_alert=True)
        return
    try:
        await q.answer()
    except RPCError:
        pass
    act = q.data.split(":", 1)[1]
    if act == "menu":
        USER_STATES.pop(uid, None)
        MENU_SEARCH.pop(uid, None)
        await q.message.edit_text("✨ **Classic Dashboard**", reply_markup=_classic_dashboard_kb())
    elif act == "search":
        USER_STATES[uid] = {"step": "SEARCH_STORY"}
        MENU_SEARCH.pop(uid, None)
        await q.message.edit_text("🔍 Story peyarai type panni anuppunga:", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="cm:menu")]]))
    elif act == "batch":
        USER_STATES.pop(uid, None)
        MENU_SEARCH.pop(uid, None)
        await q.message.edit_text("📦 **Batch Download:**\nSelect a story, then send an episode range.", reply_markup=await build_home_markup(uid))
    elif act == "plan":
        sub = await get_subscription(uid)
        await q.message.reply_text(f"💎 **My Plan**\nYour ID: `{uid}`\nPlan: {sub.get('plan', 'free')}\nExpires: {sub.get('expires_at') or 'N/A'}")
    elif act == "settings":
        access = await get_config("access_mode", "public")
        await q.message.edit_text(f"⚙️ **Settings**\nAccess: {access}\nAuto Retry: ON", reply_markup=_classic_dashboard_kb())
    elif act == "help":
        await q.message.reply_text("❓ **Help**\n• `/start` - Stories list\n• `/menu` - Classic Dashboard\n• `/admin` - Admin Panel\n• `t.me/...` link - Direct Copy")
    elif act == "admin":
        if await is_admin(uid):
            USER_STATES.pop(uid, None)
            await q.message.edit_text("⚙️ **Admin Control Panel**", reply_markup=await build_admin_markup())
        else:
            await q.message.reply_text("Admin only.")
    elif act == "home":
        USER_STATES.pop(uid, None)
        MENU_SEARCH.pop(uid, None)
        await q.message.edit_text("📚 All Stories", reply_markup=await build_home_markup(uid))


from pyrogram.types import Message as _SafeMsg
_orig_erm = _SafeMsg.edit_reply_markup
async def _safe_erm(self, *a, **kw):
    try:
        return await _orig_erm(self, *a, **kw)
    except Exception as e:
        if "MESSAGE_NOT_MODIFIED" in str(e):
            return self
        raise
_SafeMsg.edit_reply_markup = _safe_erm

_orig_etx = _SafeMsg.edit_text
async def _safe_etx(self, *a, **kw):
    try:
        return await _orig_etx(self, *a, **kw)
    except Exception as e:
        if "MESSAGE_NOT_MODIFIED" in str(e):
            return self
        raise
_SafeMsg.edit_text = _safe_etx

if __name__ == "__main__":
    loop.run_until_complete(main())
