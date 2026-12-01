"""Telegram library for media owned by or licensed to the operator."""
import asyncio
import hashlib
import logging
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from pyrogram import Client, filters
from pyrogram.enums import ParseMode, ChatType, ChatMemberStatus
from pyrogram.errors import FloodWait, MessageNotModified, RPCError
from pyrogram.types import InlineKeyboardButton as B, InlineKeyboardMarkup as K

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("library")
admin = int(os.environ["ADMIN_ID"])
if admin <= 0:
    raise ValueError("ADMIN_ID must be a positive Telegram user ID")
app = Client("story_library", api_id=int(os.environ["API_ID"]),
             api_hash=os.environ["API_HASH"], bot_token=os.environ["BOT_TOKEN"],
             in_memory=True, parse_mode=ParseMode.DISABLED)
db = sqlite3.connect(os.environ.get("LIBRARY_DB", "story_library.db"), timeout=15)
db.execute("PRAGMA journal_mode=WAL")
db.execute("CREATE TABLE IF NOT EXISTS episodes (title TEXT, episode INTEGER, file_id TEXT, PRIMARY KEY(title, episode))")
if "kind" not in {row[1] for row in db.execute("PRAGMA table_info(episodes)")}:
    db.execute("ALTER TABLE episodes ADD COLUMN kind TEXT NOT NULL DEFAULT 'audio'")
db.execute("CREATE TABLE IF NOT EXISTS users (uid INTEGER PRIMARY KEY, blocked INTEGER DEFAULT 0, expires TEXT)")
db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
db.execute("CREATE TABLE IF NOT EXISTS progress (uid INTEGER PRIMARY KEY, title TEXT NOT NULL)")
db.execute("CREATE TABLE IF NOT EXISTS sources (chat_id INTEGER PRIMARY KEY, label TEXT NOT NULL)")
for name in ("source_chat", "source_message"):
    if name not in {row[1] for row in db.execute("PRAGMA table_info(episodes)")}:
        db.execute(f"ALTER TABLE episodes ADD COLUMN {name} INTEGER")
db.commit()
states = {}
busy = set()
PAGE = 8
MAX_BATCH = 20

def mode():
    row = db.execute("SELECT value FROM settings WHERE key='mode'").fetchone()
    return row[0] if row else "public"

def allowed(uid):
    if uid == admin:
        return True
    row = db.execute("SELECT blocked, expires FROM users WHERE uid=?", (uid,)).fetchone()
    if row and row[0]:
        return False
    if mode() == "public":
        return True
    try:
        return bool(row and row[1] and datetime.fromisoformat(row[1]) > datetime.now(timezone.utc))
    except ValueError:
        return False

def register(uid):
    db.execute("INSERT OR IGNORE INTO users(uid) VALUES (?)", (uid,))
    db.commit()

def menu(uid, classic=False):
    rows = [[B("📚 All stories", callback_data="all"), B("🔍 Search", callback_data="search")],
            [B("▶ Continue reading", callback_data="continue"), B("💎 My access", callback_data="plan")],
            [B("📦 Episode guide", callback_data="guide"), B("❓ Help", callback_data="help")],
            [B("🏠 Main menu" if classic else "✨ Classic dashboard", callback_data="home" if classic else "classic")]]
    if uid == admin:
        rows.append([B("⚙ Admin panel", callback_data="admin")])
    return K(rows)

def back():
    return K([[B("📚 Stories", callback_data="all"), B("🏠 Home", callback_data="home")]])

def admin_menu():
    return K([[B("📊 Statistics", callback_data="stats"), B("🔐 Access: " + mode(), callback_data="toggle")],
              [B("➕ Add episode", callback_data="add"), B("👥 Manage users", callback_data="users")],
              [B("🔄 Source / Sync", callback_data="sources"), B("🔗 Link import", callback_data="import_help")],
              [B("🔐 Master access", callback_data="master_info"), B("🏠 Home", callback_data="home")]])

def story_key(title):
    return hashlib.sha256(title.encode("utf-8")).hexdigest()[:32]

def all_titles(query=""):
    q = query.casefold()
    return [r[0] for r in db.execute("SELECT DISTINCT title FROM episodes ORDER BY title") if q in r[0].casefold()]

async def screen(msg, text, markup, edit=False):
    if edit:
        try:
            await msg.edit_text(text, reply_markup=markup)
            return
        except MessageNotModified:
            return
        except RPCError:
            pass
    await msg.reply_text(text, reply_markup=markup)

async def show_stories(msg, uid, page=0, query="", edit=False):
    titles = all_titles(query)
    page = max(0, min(page, max(0, (len(titles)-1)//PAGE)))
    state = states.setdefault(uid, {})
    state.update(query=query, search=False)
    rows = [[B(t[:60], callback_data="s:"+story_key(t))] for t in titles[page*PAGE:(page+1)*PAGE]]
    nav = []
    if page:
        nav.append(B("⬅ Previous", callback_data=f"p:{page-1}"))
    nav.append(B(f"{page+1}/{max(1,(len(titles)+PAGE-1)//PAGE)}", callback_data="noop"))
    if (page+1)*PAGE < len(titles):
        nav.append(B("Next ➡", callback_data=f"p:{page+1}"))
    rows.extend([nav, [B("🔍 Search", callback_data="search"), B("🏠 Home", callback_data="home")]])
    await screen(msg, f"📚 Stories: {len(titles)}\nChoose a story." if titles else "No stories found.", K(rows), edit)

async def open_story(msg, uid, title, edit=False):
    episodes = [r[0] for r in db.execute("SELECT episode FROM episodes WHERE title=? ORDER BY episode", (title,))]
    if not episodes:
        await screen(msg, "Story no longer available.", back(), edit)
        return
    states.setdefault(uid, {}).update(title=title, search=False)
    db.execute("INSERT OR REPLACE INTO progress VALUES (?,?)", (uid,title))
    db.commit()
    await screen(msg, f"📖 {title}\nAvailable episodes: {len(episodes)}\nFirst: {episodes[0]} | Latest: {episodes[-1]}\n\nType an episode number or range (1-10).",
                 K([[B("▶ First episode", callback_data=f"ep:{story_key(title)}:{episodes[0]}"), B("🆕 Latest", callback_data=f"ep:{story_key(title)}:{episodes[-1]}")],
                    [B("📚 Stories", callback_data="all"), B("🏠 Home", callback_data="home")]]), edit)

async def deliver(client, msg, uid, title, first, last):
    if not allowed(uid):
        await msg.reply_text("Access unavailable.")
        return
    if uid in busy:
        await msg.reply_text("An episode request is already running.")
        return
    if not 1 <= first <= last <= 2147483647 or last-first >= MAX_BATCH:
        await msg.reply_text(f"Enter a valid range of up to {MAX_BATCH} episodes.")
        return
    busy.add(uid)
    sent = 0
    try:
        rows = db.execute("SELECT episode,file_id,kind,source_chat FROM episodes WHERE title=? AND episode BETWEEN ? AND ? ORDER BY episode", (title, first, last)).fetchall()
        source_checks = {}
        for ep, file_id, kind, source_chat in rows:
            if source_chat is not None:
                if source_chat not in source_checks:
                    try:
                        await authorized_source(client, source_chat)
                        source_checks[source_chat] = True
                    except (RPCError, ValueError):
                        source_checks[source_chat] = False
                if not source_checks[source_chat]:
                    continue
            if not allowed(uid):
                break
            method = getattr(client, "send_"+kind, None) if kind in ("audio","video","document","photo","voice") else None
            if method is None:
                continue
            for attempt in range(2):
                try:
                    await method(uid, file_id, caption=f"{title} • Episode {ep}")
                    sent += 1
                    break
                except FloodWait as exc:
                    if attempt or exc.value > 60:
                        break
                    await asyncio.sleep(exc.value + 1)
                except RPCError:
                    log.warning("Delivery failed for episode %s", ep)
                    break
        await msg.reply_text(f"✅ Delivered: {sent}/{last-first+1}\nMissing or unsuccessful: {last-first+1-sent}", reply_markup=back())
    finally:
        busy.discard(uid)

@app.on_message(filters.private & filters.command(["start","menu","dashboard","cancel"]))
async def start(client, msg):
    uid = msg.from_user.id
    register(uid)
    states.pop(uid, None)
    classic = msg.command[0].lower() in ("menu","dashboard")
    await msg.reply_text(("✨ Classic Dashboard" if classic else "📚 Story Library • Main Menu") if allowed(uid) else f"Access restricted. Your ID: {uid}", reply_markup=menu(uid,classic))

@app.on_message(filters.private & filters.command(["admin","allow","ban","plan"]))
async def admin_cmd(client, msg):
    uid = msg.from_user.id
    register(uid)
    cmd = msg.command[0].lower()
    if cmd == "plan":
        await msg.reply_text(f"Your ID: {uid}\nAccess: {'Active' if allowed(uid) else 'Restricted'}")
        return
    if uid != admin:
        return
    if cmd == "admin":
        await msg.reply_text("⚙ Admin panel", reply_markup=admin_menu())
        return
    try:
        target = int(msg.command[1])
        if not 0 < target <= 2**63-1 or target == admin:
            raise ValueError()
        if cmd == "ban":
            register(target)
            db.execute("UPDATE users SET blocked=1 WHERE uid=?", (target,))
        elif cmd == "allow":
            days = int(msg.command[2]) if len(msg.command)>2 else 30
            if not 1 <= days <= 3650:
                raise ValueError()
            register(target)
            expiry = (datetime.now(timezone.utc)+timedelta(days=days)).isoformat()
            db.execute("UPDATE users SET blocked=0, expires=? WHERE uid=?", (expiry,target))
        else:
            raise ValueError()
        db.commit()
        await msg.reply_text("User access updated.")
    except (ValueError, IndexError):
        await msg.reply_text("Usage: /allow USER_ID 30 or /ban USER_ID")

@app.on_callback_query()
async def callback(client, q):
    uid = q.from_user.id
    if not q.message or q.message.chat.id != uid:
        await q.answer("Private chat only", show_alert=True)
        return
    register(uid)
    action = q.data or ""
    if action not in ("home","classic","plan","help","noop") and not allowed(uid):
        await q.answer("Access restricted", show_alert=True)
        return
    if action in ("admin","stats","toggle","add","users","sources","import_help","master_info") and uid != admin:
        await q.answer("Admin only", show_alert=True)
        return
    await q.answer()
    msg = q.message
    state = states.setdefault(uid,{})
    try:
        if action in ("home","classic"):
            states.pop(uid,None)
            await screen(msg,"✨ Classic Dashboard" if action=="classic" else "📚 Main Menu",menu(uid,action=="classic"),True)
        elif action == "all":
            await show_stories(msg,uid,edit=True)
        elif action.startswith("p:"):
            await show_stories(msg,uid,int(action[2:]),state.get("query",""),True)
        elif action=="search":
            state["search"]=True
            await screen(msg,"🔍 Type a story name. /cancel to exit.",back(),True)
        elif action.startswith("s:"):
            title=next((t for t in all_titles() if story_key(t)==action[2:]),None)
            if title:
                await open_story(msg,uid,title,True)
            else:
                await screen(msg,"Story not found.",back(),True)
        elif action=="continue":
            row=db.execute("SELECT title FROM progress WHERE uid=?", (uid,)).fetchone()
            if row:
                await open_story(msg,uid,row[0],True)
            else:
                await show_stories(msg,uid,edit=True)
        elif action.startswith("ep:"):
            _, key, number=action.split(":")
            title=next((t for t in all_titles() if story_key(t)==key),None)
            if title:
                await deliver(client,msg,uid,title,int(number),int(number))
            else:
                await msg.reply_text("Story not found. Send /start.")
        elif action=="plan":
            row=db.execute("SELECT expires FROM users WHERE uid=?", (uid,)).fetchone()
            await screen(msg,f"💎 My access\nID: {uid}\nStatus: {'Active' if allowed(uid) else 'Restricted'}\nPass expiry: {row[0] if row and row[0] else 'Not set'}",menu(uid),True)
        elif action=="admin":
            await screen(msg,"⚙ Admin panel",admin_menu(),True)
        elif action=="sources":
            count = db.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
            await screen(msg, f"🔄 Authorized source sync\nSources: {count}\n/source @your_channel — register\n/sources — list\n/unsource CHANNEL_ID — remove\n/sync @your_channel 1-20 — import known message IDs\nNew eligible posts auto-import while bot runs.",admin_menu(),True)
        elif action=="import_help":
            await screen(msg,"🔗 Import from a registered channel\n/import https://t.me/your_channel/123\nCaption must be Story Name | 1. Protected posts are skipped.",admin_menu(),True)
        elif action=="master_info":
            await screen(msg,f"🔐 Master access\nAdmin ID: {admin}\nAuthenticated via configured bot token and Telegram user ID. Never send OTP or account passwords here.",admin_menu(),True)
        elif action=="stats":
            n=db.execute("SELECT COUNT(*),COUNT(DISTINCT title) FROM episodes").fetchone()
            u=db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            await screen(msg,f"📊 Statistics\nStories: {n[1]}\nEpisodes: {n[0]}\nUsers: {u}",admin_menu(),True)
        elif action=="toggle":
            new="private" if mode()=="public" else "public"
            db.execute("INSERT OR REPLACE INTO settings VALUES ('mode',?)",(new,))
            db.commit()
            await screen(msg,f"Access mode: {new}",admin_menu(),True)
        elif action=="add":
            await screen(msg,"Upload your authorized audio, video, document, photo or voice with caption: Story Name | 1",admin_menu(),True)
        elif action=="users":
            await screen(msg,"/allow USER_ID 30 — grant 30 days\n/ban USER_ID — block user",admin_menu(),True)
        elif action in ("guide","help"):
            await screen(msg,"Select a story, then enter an episode or range (1-10).\n/start Main Menu\n/menu Classic Dashboard\n/cancel Cancel selection",menu(uid),True)
    except (ValueError, RPCError):
        log.warning("Menu operation failed")
        await msg.reply_text("Menu unavailable. Send /start to retry.")

@app.on_message(filters.private & (filters.audio | filters.video | filters.document | filters.photo | filters.voice))
async def add_media(client,msg):
    if msg.from_user.id != admin:
        return
    try:
        title, ep=(msg.caption or "").rsplit("|",1)
        title, ep=title.strip(),int(ep.strip())
        if not title or len(title)>200 or not 1<=ep<=2147483647:
            raise ValueError()
    except ValueError:
        await msg.reply_text("Caption format: Story Name | 1")
        return
    for kind in ("audio","video","document","photo","voice"):
        media=getattr(msg,kind,None)
        if media:
            db.execute("INSERT OR REPLACE INTO episodes(title,episode,file_id,kind) VALUES (?,?,?,?)",(title,ep,media.file_id,kind))
            db.commit()
            await msg.reply_text(f"✅ Saved {title} • Episode {ep}",reply_markup=admin_menu())
            return

@app.on_message(filters.private & filters.text)
async def text_handler(client,msg):
    uid=msg.from_user.id
    if msg.text.startswith("/"):
        return
    if not allowed(uid):
        await msg.reply_text(f"Access restricted. Your ID: {uid}")
        return
    state=states.get(uid,{})
    if state.get("search"):
        await show_stories(msg,uid,query=msg.text.strip())
    elif state.get("title"):
        match=re.fullmatch(r"\s*(\d{1,10})(?:\s*-\s*(\d{1,10}))?\s*",msg.text)
        if not match:
            await msg.reply_text("Enter an episode number or range (1-10).")
            return
        await deliver(client,msg,uid,state["title"],int(match[1]),int(match[2] or match[1]))
    else:
        await msg.reply_text("Choose a menu option.",reply_markup=menu(uid))


# Imports are limited to operator-administered channels explicitly registered
# for distribution. No user-account sessions or protected-content workarounds.
async def authorized_source(client, peer, registered=True):
    chat = await client.get_chat(peer)
    if chat.type != ChatType.CHANNEL or getattr(chat, "has_protected_content", False):
        raise ValueError("Choose an unprotected channel that you administer.")
    if registered and not db.execute("SELECT 1 FROM sources WHERE chat_id=?", (chat.id,)).fetchone():
        raise ValueError("Register your channel with /source first.")
    me = await client.get_me()
    roles = (ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR)
    operator = await client.get_chat_member(chat.id, admin)
    member = await client.get_chat_member(chat.id, me.id)
    if operator.status not in roles or member.status not in roles:
        raise ValueError("Both you and this bot must be channel administrators.")
    return chat

def import_episode(msg):
    if not msg or msg.empty or getattr(msg, "has_protected_content", False):
        return False
    if getattr(msg, "forward_date", None) or getattr(msg, "forward_from_chat", None) or getattr(msg, "forward_from", None):
        return False
    try:
        title, number = (msg.caption or "").rsplit("|", 1)
        title, number = title.strip(), int(number.strip())
        if not title or len(title)>200 or not 1<=number<=2147483647:
            return False
    except ValueError:
        return False
    for kind in ("audio","video","document","photo","voice"):
        media = getattr(msg, kind, None)
        if media:
            cur = db.execute("INSERT OR IGNORE INTO episodes(title,episode,file_id,kind,source_chat,source_message) VALUES (?,?,?,?,?,?)",
                             (title, number, media.file_id, kind, msg.chat.id, msg.id))
            db.commit()
            return cur.rowcount == 1
    return False

def source_peer(value):
    if re.fullmatch(r"-100[0-9]{1,15}", value):
        return int(value)
    if re.fullmatch(r"@[A-Za-z0-9_]{5,32}", value):
        return value
    raise ValueError("Use @channel_username or its -100 channel ID.")

def message_link(value):
    private = re.fullmatch(r"https://t\.me/c/([0-9]{1,15})/([0-9]{1,10})", value)
    if private:
        return int("-100"+private[1]), int(private[2])
    public = re.fullmatch(r"https://t\.me/([A-Za-z0-9_]{5,32})/([0-9]{1,10})", value)
    if public:
        return "@"+public[1], int(public[2])
    raise ValueError("Use a Telegram channel message link.")

@app.on_message(filters.private & filters.command(["source","sources","unsource","import","sync"]), group=-1)
async def source_commands(client, msg):
    if not msg.from_user or msg.from_user.id != admin:
        return
    args = msg.command
    command = args[0].lower()
    try:
        if command == "sources":
            rows = db.execute("SELECT chat_id,label FROM sources ORDER BY label").fetchall()
            await msg.reply_text(("Registered sources:\n"+"\n".join(f"{label} | {cid}" for cid,label in rows))[:3900] if rows else "No sources registered.",reply_markup=admin_menu())
            return
        if command == "unsource":
            peer = source_peer(args[1])
            if not isinstance(peer,int):
                raise ValueError("Use the numeric channel ID from /sources.")
            db.execute("DELETE FROM episodes WHERE source_chat=?", (peer,))
            db.execute("DELETE FROM sources WHERE chat_id=?", (peer,))
            db.commit()
            await msg.reply_text("Source removed along with its imported episodes.",reply_markup=admin_menu())
            return
        if command == "source":
            chat = await authorized_source(client, source_peer(args[1]), registered=False)
            db.execute("INSERT OR REPLACE INTO sources VALUES (?,?)", (chat.id, chat.title or str(chat.id)))
            db.commit()
            await msg.reply_text(f"✅ Registered: {chat.title}\nChannel ID: {chat.id}\nAuto-import is enabled for new eligible posts.",reply_markup=admin_menu())
            return
        if command == "import":
            peer, first = message_link(args[1])
            last = first
        else:
            peer = source_peer(args[1])
            match = re.fullmatch(r"([0-9]{1,10})-([0-9]{1,10})", args[2])
            if not match:
                raise ValueError("Use /sync @channel 1-20 (message IDs).")
            first, last = map(int, match.groups())
        if not 1<=first<=last<=2147483647 or last-first>=50:
            raise ValueError("Choose up to 50 message IDs per sync.")
        chat = await authorized_source(client, peer)
        messages = await client.get_messages(chat.id, list(range(first,last+1)), replies=0)
        saved = sum(import_episode(item) for item in messages)
        await msg.reply_text(f"✅ Imported: {saved}/{last-first+1}\nSkipped (duplicate, unavailable, protected or invalid caption): {last-first+1-saved}",reply_markup=admin_menu())
    except (IndexError, ValueError) as exc:
        await msg.reply_text(str(exc) if not isinstance(exc,IndexError) else "Usage: /source @channel, /sources, /import LINK, /sync @channel 1-20",reply_markup=admin_menu())
    except FloodWait as exc:
        await msg.reply_text(f"Telegram rate limit. Retry after {exc.value} seconds.")
    except RPCError:
        await msg.reply_text("Telegram denied access or the source is unavailable. Check channel permissions.")

@app.on_message(filters.channel & (filters.audio | filters.video | filters.document | filters.photo | filters.voice))
async def source_post(client, msg):
    if not db.execute("SELECT 1 FROM sources WHERE chat_id=?", (msg.chat.id,)).fetchone():
        return
    try:
        await authorized_source(client, msg.chat.id)
        if import_episode(msg):
            log.info("Imported channel post %s from %s", msg.id, msg.chat.id)
    except (RPCError, ValueError):
        log.warning("Source unavailable or no longer authorized; skipped post.")


if __name__=="__main__":
    app.run()
