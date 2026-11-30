"""Standalone Telegram media library for content you own or may distribute.
Install: pip install pyrogram tgcrypto
Set BOT_TOKEN, API_ID, API_HASH, ADMIN_ID in the environment.
Run: python bot.py
"""
import os
import sqlite3
import logging
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardButton as B, InlineKeyboardMarkup as K
from pyrogram.enums import ParseMode

logging.basicConfig(level=logging.INFO)
admin = int(os.environ["ADMIN_ID"])
if admin <= 0:
    raise ValueError("ADMIN_ID must be positive")
app = Client("story_library", api_id=int(os.environ["API_ID"]),
             api_hash=os.environ["API_HASH"], bot_token=os.environ["BOT_TOKEN"],
             in_memory=True, parse_mode=ParseMode.DISABLED)
db = sqlite3.connect(os.environ.get("LIBRARY_DB", "story_library.db"))
db.execute("CREATE TABLE IF NOT EXISTS episodes (title TEXT, episode INTEGER, file_id TEXT, PRIMARY KEY(title, episode))")
db.commit()
states = {}

def menu(uid, classic=False):
    rows = [[B("📚 Stories", callback_data="stories:0"), B("🔍 Search", callback_data="search")],
            [B("📦 Episode guide", callback_data="guide"), B("❓ Help", callback_data="help")],
            [B("🏠 Main menu" if classic else "✨ Classic dashboard", callback_data="home" if classic else "classic")]]
    if uid == admin:
        rows.append([B("⚙️ Admin panel", callback_data="admin")])
    return K(rows)

@app.on_message(filters.private & filters.command(["start", "menu", "dashboard", "cancel"]))
async def start(client, msg):
    uid = msg.from_user.id
    states.pop(uid, None)
    classic = msg.command[0] in ("menu", "dashboard")
    await msg.reply_text("✨ Classic Dashboard" if classic else "📚 Story Library • Main Menu", reply_markup=menu(uid, classic))

async def show_stories(msg, uid, page=0, query=""):
    titles = db.execute("SELECT DISTINCT title FROM episodes WHERE instr(lower(title), lower(?)) > 0 ORDER BY title", (query,)).fetchall()
    page = max(0, min(page, max(0, (len(titles)-1)//8)))
    rows = [[B(title[:60], callback_data=f"story:{i}")] for i, (title,) in enumerate(titles[page*8:page*8+8])]
    states[uid] = {"titles": [r[0] for r in titles[page*8:page*8+8]], "query": query}
    nav = []
    if page: nav.append(B("⬅ Prev", callback_data=f"stories:{page-1}"))
    if (page+1)*8 < len(titles): nav.append(B("Next ➡", callback_data=f"stories:{page+1}"))
    if nav: rows.append(nav)
    rows.append([B("🏠 Home", callback_data="home")])
    await msg.reply_text("Select a story" if titles else "No stories found.", reply_markup=K(rows))

@app.on_callback_query()
async def callback(client, q):
    uid = q.from_user.id
    if not q.message or q.message.chat.id != uid:
        await q.answer("Private chat only", show_alert=True)
        return
    await q.answer()
    action = q.data or ""
    if action in ("home", "classic"):
        states.pop(uid, None)
        await q.message.reply_text("Main Menu" if action == "home" else "Classic Dashboard", reply_markup=menu(uid, action == "classic"))
    elif action.startswith("stories:"):
        await show_stories(q.message, uid, int(action.split(":")[1]), states.get(uid, {}).get("query", ""))
    elif action == "search":
        states[uid] = {"search": True}
        await q.message.reply_text("Type a story name. /cancel to return.")
    elif action.startswith("story:"):
        titles = states.get(uid, {}).get("titles", [])
        i = int(action.split(":")[1])
        if not 0 <= i < len(titles):
            await q.message.reply_text("Menu expired. Open Stories again.")
            return
        title = titles[i]
        states[uid] = {"title": title}
        await q.message.reply_text(f"{title}\nEnter episode number or range (1-10).")
    elif action == "admin" and uid == admin:
        count = db.execute("SELECT count(*) FROM episodes").fetchone()[0]
        await q.message.reply_text(f"Admin panel\nEpisodes: {count}\nUpload your authorized audio with caption: Story name | 1", reply_markup=menu(uid))
    elif action in ("guide", "help"):
        await q.message.reply_text("Select a story, then enter an episode or range (max 20). /cancel returns home.", reply_markup=menu(uid))

@app.on_message(filters.private & filters.audio)
async def add_audio(client, msg):
    if msg.from_user.id != admin:
        return
    try:
        title, ep = (msg.caption or "").rsplit("|", 1)
        title, ep = title.strip(), int(ep.strip())
        if not title or ep < 1: raise ValueError()
    except ValueError:
        await msg.reply_text("Caption format: Story name | 1")
        return
    db.execute("INSERT OR REPLACE INTO episodes VALUES (?, ?, ?)", (title, ep, msg.audio.file_id))
    db.commit()
    await msg.reply_text(f"Saved {title} • Episode {ep}")

@app.on_message(filters.private & filters.text)
async def text_handler(client, msg):
    uid = msg.from_user.id
    state = states.get(uid, {})
    if msg.text.startswith("/"): return
    if state.get("search"):
        await show_stories(msg, uid, query=msg.text.strip())
    elif state.get("title"):
        try:
            parts = msg.text.strip().split("-")
            if len(parts) not in (1, 2): raise ValueError()
            first, last = int(parts[0]), int(parts[-1])
            if not 1 <= first <= last or last-first >= 20: raise ValueError()
        except ValueError:
            await msg.reply_text("Enter a valid range of up to 20 episodes.")
            return
        rows = db.execute("SELECT episode, file_id FROM episodes WHERE title=? AND episode BETWEEN ? AND ? ORDER BY episode", (state["title"], first, last)).fetchall()
        sent = 0
        for ep, file_id in rows:
            try:
                await client.send_audio(uid, file_id, caption=f"{state['title']} • Episode {ep}")
                sent += 1
            except Exception:
                logging.exception("Episode delivery failed")
        await msg.reply_text(f"Delivered {sent}/{last-first+1} requested episodes.", reply_markup=menu(uid))
    else:
        await msg.reply_text("Choose a menu option.", reply_markup=menu(uid))

if __name__ == "__main__":
    app.run()
