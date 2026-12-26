#!/usr/bin/env python3
"""
Telegram Mini Games Bot — stdlib only (no pip dependencies).

Games (group, private solo, or 1v1 duel between two private chats):
  /maze     🌀 maze race          /snail  🐌 snail tap race
  /react    🎯 reaction          /snake  🐍 snake arena
  /ttt      ⭕ tic-tac-toe        /ascii3d 🕹 3D Тоннель
  /race     🏎 3D Гонка           /maze3d 👁 3D Лабиринт
Run:  BOT_TOKEN=xxxx python3 bot.py   (see README.md for hosting)
"""

import ast
import asyncio
import base64
import datetime
import hashlib
import html
import http.client
import json
import math
import operator
import os
import random
import re
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
API = "https://api.telegram.org/bot%s/" % TOKEN if TOKEN else ""
BOT_USERNAME = os.environ.get("BOT_USERNAME", "").strip().lstrip("@")
BOT_ID = None
# Developer (owner) Telegram id: enables /users, /connect, /say, /disconnect.
DEV_ID = int(os.environ["DEV_ID"]) if os.environ.get("DEV_ID", "").strip().isdigit() else None
dev_target = None         # user the developer is currently talking to
dev_target_by = None      # which developer connected to dev_target
dev_ids = set()           # extra developers (added by the owner)
dev_label = "Разработчик"  # sender name used when the developer writes to a user
prank_text = None         # when set, every inline button shows this text
pending_dev = {}          # (chat_id, dev_id) -> "label" | "prank": waiting for new text
user_names = {}           # user_id -> first name (last seen)
user_usernames = {}       # user_id -> @username (lowercase, last seen)
user_last = {}            # user_id -> last activity timestamp
known_chats = {}          # chat_id -> {"title", "type", "ts"}: groups the bot was added to
relay_ids = {}            # message_id -> chat_id of messages the developer relayed

MAX_PLAYERS = 8
MAZE_W, MAZE_H = 13, 13
M3D_W, M3D_H = 21, 15
SNAIL_TRACK = 18
TUNNEL_TIME = 75
TUNNEL_HEARTS = 3
RACE_TIME = 75
SNAKE_TIME = 90
SNAKE_W, SNAKE_H = 17, 11
REACT_TIMEOUT = 8

sessions = {}             # chat_id -> session (duel: BOTH chats map to one session)
pending_duels = {}        # invite code -> creator chat_id
muted = {}                # (chat_id, user_id) -> until timestamp ("super mute": messages are deleted)
antispam = {}             # chat_id -> True when anti-spam is on
recent_msgs = {}          # (chat_id, user_id) -> [(ts, text)]
antispam_warned = {}       # (chat_id, user_id) -> ts of last warning
mat_filter = {}           # chat_id -> True when bad words are deleted
matnice = {}              # chat_id -> True when bad words are answered nicely
mat_warned = {}           # (chat_id, user_id) -> ts of last warning
antimute = {}             # chat_id -> set(user_ids) that get auto-unmuted
shield_disabled = set()   # business chat_ids where the owner shield is turned off
shield_muted = set()      # hard supermutes (shield/nuke): restore-mode must not spare them
banned = {}               # key -> until ts (0 = forever); groups + automation chats
autoantimute_disabled = set()  # chat_ids where automatic owner anti-mute is off
smerte_chats = set()      # chat_ids where ☠️ С.М.Е.Р.Т. (absolute owner protection) is on
lockdown_state = {}       # chat_id -> until timestamp (chat closed: only admins can write)
lockdown_timers = {}      # chat_id -> threading.Timer for auto-unlock
mod_log = {}               # chat_id -> [(ts, text)]: moderation audit log (ephemeral)
punish_targets = {}       # (chat_id, user_id) -> display name for the /punish buttons
MAX_MUTE_MIN = 43200      # 30 days max for a mute/supermute/blackhole
warns = {}                # (chat_id, user_id) -> count (3 = auto-mute)
link_filter = set()       # chat_ids deleting links from non-admins
captcha_on = set()        # chat_ids with new-member captcha
captcha_pending = set()   # (chat_id, user_id) waiting for the captcha button
rules_map = {}            # chat_id -> rules text
triggers = {}             # chat_id -> {word: reply}
trigger_last = {}         # chat_id -> ts
away_map = {}             # chat_id -> auto-reply text (business chats)
away_last = {}            # chat_id -> ts
greeting_map = {}         # chat_id -> greeting text (business chats)
welcome_map = {}          # chat_id -> welcome text for new group members ({name}, {chat})
quiz_state = {}           # chat_id -> current quiz question/answer state
seen_business = set()     # (chat_id, user_id) already greeted/seen


def trigger_reply(chat_id, text):
    now = time.time()
    if now - trigger_last.get(chat_id, 0) < 5:
        return None
    low = (text or "").lower()
    for word, reply in (triggers.get(chat_id) or {}).items():
        if word and word in low:
            trigger_last[chat_id] = now
            return reply
    return None
spam_flags = {}           # chat_id -> threading.Event to stop a running /spam
pending_effects = {}      # (chat_id, user_id) -> (effect cmd, ts): waiting for the text
pending_prompts = {}      # chat_id -> (kind, ts): waiting for a prompt/photo from menu buttons
button_mode = set()       # (chat_id, user_id) with the persistent button panel on
business_conns = {}       # user_id -> business connection id (chat automation)
business_cache = {}       # (chat_id, message_id) -> (sender name, text, ts, sender id): for restore
recent_media = {}         # chat_id -> (media dict, ts): last video seen, for /shakal without reply
pending_shakal = {}       # chat_id -> {"media", "level", "ts", "started"}: interactive /shakal flow
pending_shakalimg = {}    # chat_id -> {"media", "level", "ts", "started"}: interactive /shakalimg flow
SHK_PATH = os.environ.get("SHK_PATH", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "shakal_state.json"))


def save_shakal_state():
    try:
        data = {"pending": {str(k): v for k, v in pending_shakal.items()},
                "recent": {str(k): [v[0], v[1]] for k, v in recent_media.items()},
                "recent_photo": {str(k): [v[0], v[1]] for k, v in recent_photo.items()}}
        with open(SHK_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception as e:
        print("[shakal-state]", e)


def load_shakal_state():
    try:
        with open(SHK_PATH, encoding="utf-8") as f:
            data = json.load(f)
        for k, v in (data.get("pending") or {}).items():
            pending_shakal[int(k)] = v
        for k, v in (data.get("recent") or {}).items():
            recent_media[int(k)] = (v[0], v[1])
        for k, v in (data.get("recent_photo") or {}).items():
            recent_photo[int(k)] = (v[0], v[1])
    except Exception:
        pass
restore_mode = {}         # chat_id -> True: bring back deleted messages
lock = threading.Lock()   # guards sessions + edits
START_TS = time.time()

# ---- usage stats (shown on the website at https://mysupergame2026-bot.onrender.com)
STATS_PATH = os.environ.get("STATS_PATH", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "stats.json"))
stats = {"users": set(), "games": 0}


def load_stats():
    try:
        with open(STATS_PATH, encoding="utf-8") as f:
            d = json.load(f)
        stats["users"] = set(int(x) for x in d.get("users", []))
        stats["games"] = int(d.get("games", 0))
    except Exception:
        pass


def save_stats():
    try:
        with open(STATS_PATH, "w", encoding="utf-8") as f:
            json.dump({"users": sorted(stats["users"]), "games": stats["games"]}, f)
    except Exception as e:
        print("[stats]", e)


# ---- muted list kept on disk so super-mute survives restarts (where the disk survives)
MUTED_PATH = os.environ.get("MUTED_PATH", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "muted.json"))


BANNED_PATH = os.environ.get("BANNED_PATH", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "banned.json"))


def _load_state(path, store, keep_forever=False, skip_user=None):
    """Load a {key: until-ts} store. Keys are (chat_id, user_id) for groups /
    private chats or ('biz', user_id) for chat-automation conversations."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        now = time.time()
        if isinstance(data, dict):  # legacy {"chat:user": until}
            pairs = [(k.split(":"), until) for k, until in data.items()]
        else:
            pairs = [(list(k), until) for k, until in data]
        for parts, until in pairs:
            if len(parts) != 2:
                continue
            key = ("biz", int(parts[1])) if str(parts[0]) == "biz" else (int(parts[0]), int(parts[1]))
            if skip_user is not None and key[1] == skip_user:
                continue  # the owner is never muted or banned
            if until and until <= now:
                continue
            if not until and not keep_forever:
                continue
            store[key] = until
    except Exception:
        pass


def _save_state(path, store):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump([[list(k), v] for k, v in store.items()], f)
    except Exception as e:
        print("[state]", e)


def load_muted():
    _load_state(MUTED_PATH, muted, skip_user=DEV_ID)


def save_muted():
    _save_state(MUTED_PATH, muted)


def load_banned():
    _load_state(BANNED_PATH, banned, keep_forever=True, skip_user=DEV_ID)


def save_banned():
    _save_state(BANNED_PATH, banned)


def _mkey(chat_id, user_id, business=None):
    """Key for mutes/bans. Business (automation) chats are keyed by the
    contact's user id, NOT chat_id: so deleting/restarting the chat cannot
    reset a mute, and it never collides with the bot's own private chat."""
    if business:
        return ("biz", user_id)
    return (chat_id, user_id)


def _ban_until(arg):
    """(until_ts, label) for /ban: empty / 'навсегда' -> forever (0)."""
    raw = (arg or "").strip().lower()
    if not raw or raw in ("навсегда", "вечно", "forever", "0", "off", "выкл"):
        return 0, "навсегда"
    mins = parse_duration(raw, default=1440, hi=MAX_MUTE_MIN)
    return int(time.time()) + mins * 60, "на " + format_duration(mins)


def touch_stats(uid=None, game=False):
    changed = False
    if uid and uid not in stats["users"]:
        stats["users"].add(uid)
        changed = True
    if game:
        stats["games"] += 1
        changed = True
    if changed:
        save_stats()


# ---- XP / wins / daily bonus (in memory only, like the user list)
xp_map = {}               # user_id -> xp
wins_map = {}             # user_id -> wins
last_daily = {}           # user_id -> ts
ACHIEVEMENTS = [(1, "🏅 Первая победа"), (10, "🏆 10 побед"),
                ("xp100", "⭐ 100 XP"), ("xp500", "🌟 500 XP"), ("xp1000", "💎 1000 XP")]


def award_xp(chat_id, uid, name, amount, win=False, business=None):
    before_xp, before_wins = xp_map.get(uid, 0), wins_map.get(uid, 0)
    xp_map[uid] = before_xp + amount
    if win:
        wins_map[uid] = before_wins + 1
    earned = []
    for key, label in ACHIEVEMENTS:
        if key == "xp100" and before_xp < 100 <= xp_map[uid]:
            earned.append(label)
        elif key == "xp500" and before_xp < 500 <= xp_map[uid]:
            earned.append(label)
        elif key == "xp1000" and before_xp < 1000 <= xp_map[uid]:
            earned.append(label)
        elif isinstance(key, int) and before_wins < key <= wins_map.get(uid, 0):
            earned.append(label)
    for label in earned:
        send_message(chat_id, "🎖 Достижение у <b>%s</b>: %s" % (html.escape(name), label),
                     business=business)
    return earned


guess_state = {}          # (chat_id, uid) -> {"secret", "tries"}
riddle_state = {}         # chat_id -> (question, answer)


def guess_try(chat_id, uid, value, business=None):
    st = guess_state.get((chat_id, uid))
    if not st:
        return None
    st["tries"] += 1
    if value == st["secret"]:
        tries = st["tries"]
        guess_state.pop((chat_id, uid), None)
        award_xp(chat_id, uid, user_names.get(uid, "Игрок"), 20, win=True, business=business)
        return "🎉 Угадал число %d с %d попытки! +20 XP" % (value, tries)
    return "🔢 Загадал больше. Попыток: %d" % st["tries"] if value < st["secret"] else \
        "🔢 Загадал меньше. Попыток: %d" % st["tries"]


def daily_reply(chat_id, uid, name, business=None):
    now = time.time()
    left = 86400 - (now - last_daily.get(uid, 0))
    if left > 0:
        return "🎁 Бонус уже получен. Следующий через %d ч." % int(left // 3600 + 1)
    last_daily[uid] = now
    award_xp(chat_id, uid, name, 50, business=business)
    return "🎁 Ежедневный бонус: +50 XP!"


def top_text():
    if not xp_map:
        return "🏆 Рейтинг пуст. Сыграй в игру: /games"
    rows = sorted(xp_map.items(), key=lambda kv: -kv[1])[:10]
    lines = ["🏆 <b>Топ игроков</b>"]
    medals = ["🥇", "🥈", "🥉"]
    for i, (uid, xp) in enumerate(rows, 1):
        medal = medals[i - 1] if i <= len(medals) else "%d." % i
        lines.append("%s %s — %d XP, побед: %d" %
                     (medal, html.escape(user_names.get(uid, "Игрок %s" % uid)), xp, wins_map.get(uid, 0)))
    return "\n".join(lines)

def erase_user_data(uid):
    """Wipe everything the bot stored about this user (stats, XP, mutes, pending flows)."""
    stats["users"].discard(uid)
    save_stats()
    xp_map.pop(uid, None)
    wins_map.pop(uid, None)
    last_daily.pop(uid, None)
    user_names.pop(uid, None)
    user_usernames.pop(uid, None)
    user_last.pop(uid, None)
    known_chats.pop(uid, None)
    recent_media.pop(uid, None)
    recent_photo.pop(uid, None)
    recent_audio.pop(uid, None)
    pending_shakal.pop(uid, None)
    for store in (muted, banned, warns, guess_state):
        for key in [k for k in store if k[1] == uid]:
            store.pop(key, None)
    for key in [k for k in shield_muted if k[1] == uid]:
        shield_muted.discard(key)
    save_muted()
    save_banned()
    for key in [k for k in pending_effects if k[1] == uid]:
        pending_effects.pop(key, None)
    pending_audio.pop(uid, None)      # keyed by chat_id (== uid in private chats)
    pending_prompts.pop(uid, None)    # keyed by chat_id
    pending_shakal.pop(uid, None)     # keyed by chat_id
    pending_shakalimg.pop(uid, None)  # keyed by chat_id
    for s in antimute.values():
        s.discard(uid)
    for key in [k for k in seen_business if k[1] == uid]:
        seen_business.discard(key)
    if uid != DEV_ID:
        dev_ids.discard(uid)
        save_dev_ids()


PLAYER_EMOJI = ["🔴", "🔵", "🟢", "🟠", "🟣", "🟡", "⚫", "⚪"]
PLAYER_LETTER = "ABCDEFGH"

DIRS = [(1, 0), (0, 1), (-1, 0), (0, -1)]   # east, south, west, north

TICK_GAMES = ("tunnel", "race", "snake")


# ---------------------------------------------------------------- Bot API

class _TelegramClient:
    """One persistent HTTPS connection to api.telegram.org (keep-alive).

    Opening a fresh TLS connection per request was the main lag on the phone.
    The polling client is separate so its 30s long-poll never blocks actions.
    Returns: result | False (HTTP error, logged) | None (no network).
    """

    def __init__(self, timeout):
        self.timeout = timeout
        self.conn = None
        self.lock = threading.Lock()

    def _drop(self):
        try:
            if self.conn:
                self.conn.close()
        except Exception:
            pass
        self.conn = None

    def call(self, method, payload=None):
        if not API:
            return None
        body = json.dumps(payload or {}).encode("utf-8")
        with self.lock:
            for attempt in range(2):
                try:
                    if self.conn is None:
                        self.conn = http.client.HTTPSConnection(
                            "api.telegram.org", 443, timeout=self.timeout)
                    self.conn.request(
                        "POST", "/bot%s/%s" % (TOKEN, method), body=body,
                        headers={"Content-Type": "application/json",
                                 "Connection": "keep-alive"})
                    resp = self.conn.getresponse()
                    data = resp.read()
                    try:
                        parsed = json.loads(data.decode("utf-8"))
                    except Exception:
                        parsed = {}
                    if resp.status == 429:
                        wait = parsed.get("parameters", {}).get("retry_after", "?")
                        print("[api] %s -> 429 flood wait %ss (skipped)" % (method, wait))
                        return False
                    if resp.status >= 400:
                        if resp.status == 409:
                            print("[warn] 409 Conflict — another copy of the bot is already running")
                        else:
                            print("[api] %s -> HTTP %s %s" % (method, resp.status, parsed.get("description", "")))
                        return False
                    return parsed.get("result")
                except (http.client.HTTPException, OSError, ssl.SSLError) as e:
                    self._drop()
                    if attempt == 1:
                        print("[net] %s: %s" % (method, e))
            return None


_api_client = _TelegramClient(timeout=15)
_poll_client = _TelegramClient(timeout=45)


def api_call(method, payload=None, timeout=35):
    if method == "getUpdates":
        return _poll_client.call(method, payload)
    return _api_client.call(method, payload)


recent_ids = {}           # chat_id -> recent message ids (for /clear)


def record_id(chat_id, mid):
    if not mid:
        return
    lst = recent_ids.setdefault(chat_id, [])
    lst.append(mid)
    del lst[:-200]


def clear_chat(chat_id, business=None):
    """Delete the bot's recent messages (and the user's commands) in this chat."""
    ids = list(reversed(recent_ids.get(chat_id, [])[-60:]))
    deleted = 0
    if business and ids:
        if api_call("deleteBusinessMessages",
                    {"business_connection_id": business, "message_ids": ids}):
            deleted = len(ids)
    else:
        for mid in ids:
            if api_call("deleteMessage", {"chat_id": chat_id, "message_id": mid}):
                deleted += 1
    recent_ids[chat_id] = []
    return deleted


def send_message(chat_id, text, kb=None, business=None):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
               "disable_web_page_preview": True}
    if kb:
        payload["reply_markup"] = kb
    if business:  # replying on behalf of a business account (chat automation)
        payload["business_connection_id"] = business
    res = api_call("sendMessage", payload)
    if res and res.get("message_id"):
        record_id(chat_id, res["message_id"])
    return res


def edit_message(chat_id, msg_id, text, kb=None, business=None):
    payload = {"chat_id": chat_id, "message_id": msg_id, "text": text,
               "parse_mode": "HTML", "disable_web_page_preview": True}
    if kb:
        payload["reply_markup"] = kb
    if business:
        payload["business_connection_id"] = business
    return api_call("editMessageText", payload)


def answer_callback(cb_id, text=None, alert=False):
    payload = {"callback_query_id": cb_id, "show_alert": alert}
    if text:
        payload["text"] = text[:200]
    api_call("answerCallbackQuery", payload)


def delete_message(chat_id, msg_id):
    api_call("deleteMessage", {"chat_id": chat_id, "message_id": msg_id})


def btn(text, data):
    return {"text": text, "callback_data": data}


def btn_url(text, url):
    return {"text": text, "url": url}


def kb(rows):
    if prank_text:  # 😈 prank mode: every button says the prank text
        rows = [[dict(b, text=prank_text[:64])
                 if ("callback_data" in b and b["callback_data"] != "noop"
                     and not b["callback_data"].startswith(("dev", "captcha:", "shakal_lvl:")))
                 else b for b in row] for row in rows]
    return {"inline_keyboard": rows}


# ---------------------------------------------------------------- players

def make_player(user_id, name, idx):
    return {
        "id": user_id, "name": (name or "Игрок")[:20], "idx": idx,
        "emoji": PLAYER_EMOJI[idx], "letter": PLAYER_LETTER[idx],
        # maze / 3D maze
        "x": 1, "y": 1, "moves": 0, "dir": 1,
        # snail
        "pos": 0, "taps": 0, "last_tap": 0.0,
        # tunnel / race
        "px": 0, "py": 0, "hearts": TUNNEL_HEARTS, "alive": True,
        "death_tick": None, "survived": 0,
        # race
        "rx": 0, "dist": 0,
        # snake
        "body": [], "sdir": (1, 0), "score": 0,
        # reaction
        "react": None, "early": False,
        "seen": set(),
        # pac-man
        "spawn": (1, 1), "collected": "", "has_key": False,
    }


def add_player(sess, user_id, name):
    if user_id in sess["players"]:
        return sess["players"][user_id]
    if len(sess["players"]) >= MAX_PLAYERS:
        return None
    p = make_player(user_id, name, len(sess["players"]))
    sess["players"][user_id] = p
    return p


def player_list_text(sess):
    if not sess["players"]:
        return "Пока никого нет. Нажми «✅ Я играю»!"
    lines = []
    for p in sess["players"].values():
        lines.append("%s <b>%s</b> %s" % (p["emoji"], html.escape(p["name"]), p["letter"]))
    return "\n".join(lines)


GAME_TITLES = {
    "maze": ("🌀 Лабиринт-гонка", "Кто первый нажмёт кнопки и дойдёт до ★ — тот выиграл!"),
    "snail": ("🐌 Гонки улиток", "Жми «ШЛЁП!» как можно быстрее — улитка дойдёт первой."),
    "react": ("🎯 Реакция", "Появится «ЖМИ!» — кто нажмёт быстрее всех, тот выиграл. Нажал раньше сигнала — фальстарт!"),
    "snake": ("🐍 Змейка-арена", "Собирай ✦, расти и не врезайся в стены и чужие хвосты. Последний живой выигрывает!"),
    "ttt": ("⭕ Крестики-нолики", "3×3, ходы по очереди. В группе играют первые двое, в личке соло — против бота."),
    "pacman": ("🎮 Пакман", "Ходи по карте стрелками, собирай буквы своего текста и убегай от призрака G. Кто съест больше букв?"),
    "hangman": ("🔤 Виселица", "Угадывайте слово по буквам кнопками. 6 ошибок — и слово прячется."),
    "mines": ("💣 Сапёр", "Открывай клетки кнопками и не попади на мину. Все безопасные клетки — победа!"),
    "spyfall": ("🕵️ Шпион", "У всех своя роль и место — у шпиона нет. Роль видна только тебе (кнопка «Моя роль»). Минимум 3 игрока!"),
    "g2048": ("2️⃣2️⃣ 2048", "Стрелками сливай одинаковые числа. Дойди до 2048!"),
    "tunnel": ("🕹 3D Тоннель", "Уклоняйся от блоков, летящих навстречу. У каждого 3 ❤️. Живучий выигрывает!"),
    "race": ("🏎 3D Гонка", "Дорога уходит вдаль: меняй полосу ⬅➡ и уклоняйся от препятствий. 3 ❤️. Кто продержится дольше?"),
    "maze3d": ("👁 3D Лабиринт", "Вид от первого лица: ⬆ вперёд, ⬇ назад, ⬅➡ повернуться. Собирай монеты 🪙, найди ключ 🔑 от выхода и убегай от призрака 👻!"),
}

GAME_ORDER = ["maze", "snail", "react", "snake", "ttt", "pacman", "hangman", "mines", "g2048",
              "spyfall", "tunnel", "race", "maze3d"]
THREE_D_GAMES = ("tunnel", "race", "maze3d")


# ---------------------------------------------------------------- lobby

def invite_url(sess):
    if sess.get("duel_code") and BOT_USERNAME:
        return "https://t.me/%s?start=%s" % (BOT_USERNAME, sess["duel_code"])
    return None


def lobby_keyboard(sess):
    if sess.get("duel_code"):  # 1v1 in private chats: friend joins by link
        rows = []
        url = invite_url(sess)
        if url and not sess.get("peer_chat"):
            rows.append([btn_url("👥 Пригласить друга", url)])
        rows.append([btn("▶️ Старт", "start"), btn("❌ Отмена", "cancel")])
        return kb(rows)
    return kb([
        [btn("✅ Я играю (%d/%d)" % (len(sess["players"]), MAX_PLAYERS), "join"),
         btn("▶️ Старт", "start")],
        [btn("❌ Отмена", "cancel")],
    ])


def render_lobby(sess):
    title, desc = GAME_TITLES[sess["game"]]
    if sess.get("duel_code"):
        if sess.get("peer_chat"):
            extra = "\n\n👥 <b>Дуэль в личке:</b> друг подключился! 🎉\nЛюбой из вас жмёт «▶️ Старт» — игра пойдёт одновременно в обоих чатах."
        else:
            extra = ("\n\n👥 <b>Дуэль в личке:</b> отправь другу ссылку кнопкой ниже.\n"
                     "Как друг зайдёт — любой жмёт «▶️ Старт».")
    else:
        extra = "\n\nВ группе могут играть все! В личке — соло или 👥 /duo с другом."
    text = ("<b>%s</b>\n%s\n\n<b>Игроки:</b>\n%s%s" %
            (title, desc, player_list_text(sess), extra))
    return text, lobby_keyboard(sess)


# ---------------------------------------------------------------- keyboards

def arrows_kb(prefix, extra_rows=None):
    rows = [
        [btn("·", "noop"), btn("⬆️", prefix + ":up"), btn("·", "noop")],
        [btn("⬅️", prefix + ":left"), btn("⬇️", prefix + ":down"), btn("➡️", prefix + ":right")],
    ]
    if extra_rows:
        rows += extra_rows
    rows.append([btn("❌ Отмена", "cancel")])
    return kb(rows)


def ttt_keyboard(sess):
    board = sess.get("board") or ["·"] * 9
    rows = []
    for r in range(3):
        rows.append([btn(board[r * 3 + c], "ttt:%d" % (r * 3 + c)) for c in range(3)])
    rows.append([btn("❌ Отмена", "cancel")])
    return kb(rows)


def playing_keyboard(sess):
    g = sess["game"]
    if g == "maze":
        return kb([
            [btn("·", "noop"), btn("⬆️ Вверх", "maze:up"), btn("·", "noop")],
            [btn("⬅️ Влево", "maze:left"), btn("⬇️ Вниз", "maze:down"), btn("➡️ Вправо", "maze:right")],
        ])
    if g == "snail":
        return kb([[btn("👆 ШЛЁП!", "snail:tap")], [btn("❌ Отмена", "cancel")]])
    if g == "tunnel":
        return arrows_kb("tun")
    if g == "race":
        return kb([
            [btn("⬅️ Полоса", "race:left"), btn("➡️ Полоса", "race:right")],
            [btn("❌ Отмена", "cancel")],
        ])
    if g == "maze3d":
        return kb([
            [btn("·", "noop"), btn("⬆️ Вперёд", "m3d:fwd"), btn("·", "noop")],
            [btn("⬇️ Назад", "m3d:back")],
            [btn("⬅️ Поворот", "m3d:left"), btn("➡️ Поворот", "m3d:right")],
            [btn("❌ Отмена", "cancel")],
        ])
    if g == "snake":
        return arrows_kb("snake")
    if g == "pacman":
        return arrows_kb("pm")
    if g == "hangman":
        rows = []
        letters = list(ALPHABET)
        for i in range(0, len(letters), 6):
            rows.append([btn(ch if ch not in (sess.get("hg_guessed") or set()) else "·",
                             "hg:" + ch) for ch in letters[i:i + 6]])
        rows.append([btn("❌ Отмена", "cancel")])
        return kb(rows)
    if g == "mines":
        return mines_keyboard(sess)
    if g == "g2048":
        return arrows_kb("g2048")
    if g == "spyfall":
        if sess.get("spy_phase") == "vote":
            players = list(sess["players"].values())
            rows = []
            for i in range(0, len(players), 2):
                rows.append([btn("🗳 %s" % p["name"][:18], "spyballot:%d" % p["id"])
                             for p in players[i:i + 2]])
            rows.append([btn("❌ Отмена", "cancel")])
            return kb(rows)
        return kb([
            [btn("👀 Моя роль", "spyrole"), btn("🗳 Голосование", "spyvote")],
            [btn("❌ Отмена", "cancel")],
        ])
    if g == "react":
        return kb([[btn("⚡ ЖМИ!", "react:tap")], [btn("❌ Отмена", "cancel")]])
    return ttt_keyboard(sess)


# ---------------------------------------------------------------- MAZE

def gen_maze(w=MAZE_W, h=MAZE_H):
    """walls[y][x] = True if wall. Recursive-backtracker, odd sizes."""
    walls = [[True] * w for _ in range(h)]
    stack = [(1, 1)]
    walls[1][1] = False
    seen = {(1, 1)}
    while stack:
        x, y = stack[-1]
        neigh = [(x + dx, y + dy) for dx, dy in ((2, 0), (-2, 0), (0, 2), (0, -2))
                 if 0 < x + dx < w - 1 and 0 < y + dy < h - 1 and (x + dx, y + dy) not in seen]
        if not neigh:
            stack.pop()
            continue
        nx, ny = random.choice(neigh)
        walls[(y + ny) // 2][(x + nx) // 2] = False
        walls[ny][nx] = False
        seen.add((nx, ny))
        stack.append((nx, ny))
    return walls


def maze_distances(walls, w, h, fx, fy):
    """BFS distance from every cell to the finish (for ranking)."""
    dist = [[10 ** 9] * w for _ in range(h)]
    dist[fy][fx] = 0
    q = deque([(fx, fy)])
    while q:
        x, y = q.popleft()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if 0 <= nx < w and 0 <= ny < h and not walls[ny][nx] and dist[ny][nx] > dist[y][x] + 1:
                dist[ny][nx] = dist[y][x] + 1
                q.append((nx, ny))
    return dist


def render_maze(sess):
    walls, w, h = sess["walls"], sess["w"], sess["h"]
    grid = []
    for y in range(h):
        row = []
        for x in range(w):
            if walls[y][x]:
                row.append("█")
            elif x == sess["fx"] and y == sess["fy"]:
                row.append("★")
            else:
                row.append("·")
        grid.append(row)
    for p in sess["players"].values():
        if 0 <= p["y"] < h and 0 <= p["x"] < w:
            grid[p["y"]][p["x"]] = p["letter"]
    board = "\n".join("".join(r) for r in grid)
    elapsed = time.time() - sess["start_time"] if sess["start_time"] else 0
    legend = "\n".join("%s %s = %s" % (p["letter"], p["emoji"], html.escape(p["name"]))
                       for p in sess["players"].values())
    return ("<b>🌀 Лабиринт</b>  ⏱ %.0f c\n<pre>%s</pre>\nДобеги до <b>★</b>!\n%s" %
            (elapsed, html.escape(board), legend))


# ---------------------------------------------------------------- 3D MAZE (first person)

M3D_ITEM_EMOJI = {"coin": "🪙", "gem": "💎", "key": "🔑"}


def m3d_view(sess, p):
    walls, w, h = sess["walls"], sess["w"], sess["h"]
    cols, rows = 31, 13
    canvas = [[" "] * cols for _ in range(rows)]
    cy = rows // 2
    angle = p["dir"] * (math.pi / 2)
    fov = math.pi / 2.2
    shades = "█▓▒░"
    items = sess.get("m3d_items") or {}
    torches = sess.get("m3d_torches") or set()
    ghost = tuple(sess.get("m3d_ghost") or ())
    for col in range(cols):
        a = angle + (col - cols / 2) * fov / cols
        dx, dy = math.cos(a), math.sin(a)
        x, y = p["x"] + 0.5, p["y"] + 0.5
        dist = 0.0
        hit = False
        billboard = None
        while dist < 9.0:
            x += dx * 0.1
            y += dy * 0.1
            dist += 0.1
            ix, iy = int(x), int(y)
            if ix < 0 or iy < 0 or ix >= w or iy >= h or walls[iy][ix]:
                hit = True
                if 0 <= ix < w and 0 <= iy < h and (ix, iy) in torches and billboard is None:
                    billboard = ("🔥", dist)
                break
            if billboard is None:
                if (ix, iy) == ghost:
                    billboard = ("👻", dist)
                elif (ix, iy) in items:
                    billboard = (M3D_ITEM_EMOJI.get(items[(ix, iy)], "★"), dist)
        if billboard is not None and billboard[1] < dist and 0 <= col < cols:
            canvas[cy][col] = billboard[0]
        if not hit:
            continue
        hgt = max(1, min(rows, int(8.0 / (dist + 0.4))))
        shade = shades[0] if dist < 1.5 else shades[1] if dist < 3.5 else shades[2] if dist < 6 else shades[3]
        top = cy - hgt // 2
        for row in range(top, top + hgt):
            if 0 <= row < rows and canvas[row][col] == " ":
                canvas[row][col] = shade
    # ceiling dust + floor speckles so the depth reads better
    for row in range(rows):
        for col in range(cols):
            if canvas[row][col] != " ":
                continue
            if row < cy and (col * 3 + row * 7) % 11 == 0:
                canvas[row][col] = "·"
            elif row > cy and (col + row) % 3 == 0:
                canvas[row][col] = "·"
    return "\n".join("".join(r) for r in canvas)


M3D_ARROWS = ["▶", "▼", "◀", "▲"]


def m3d_minimap(sess, p):
    """Explored-only locator map: where you are and which way you face."""
    walls, w, h = sess["walls"], sess["w"], sess["h"]
    seen = p.get("seen") or {(p["x"], p["y"])}
    items = sess.get("m3d_items") or {}
    grid = []
    for y in range(h):
        row = []
        for x in range(w):
            known = (x, y) in seen or any((x + dx, y + dy) in seen for dx, dy in DIRS)
            if not known:
                row.append(" ")
            elif walls[y][x]:
                row.append("█")
            elif (x, y) in items:
                row.append({"key": "K", "coin": "o", "gem": "*"}.get(items[(x, y)], "·"))
            else:
                row.append("·")
        grid.append(row)
    ghost = sess.get("m3d_ghost") or []
    if len(ghost) == 2 and (ghost[0], ghost[1]) in seen:
        grid[ghost[1]][ghost[0]] = "G"
    for q in sess["players"].values():
        if q is not p and (q["x"], q["y"]) in seen:
            grid[q["y"]][q["x"]] = q["letter"]
    grid[p["y"]][p["x"]] = M3D_ARROWS[p["dir"] % 4]
    return "\n".join("".join(r).rstrip() for r in grid)


def m3d_ghost_step(sess):
    """The ghost takes one step toward the nearest player after each move."""
    ghost = sess.get("m3d_ghost")
    if not ghost:
        return []
    alive = [p for p in sess["players"].values() if p["alive"]]
    if not alive:
        return []
    gx, gy = ghost
    options = [(gx, gy)] + [(gx + dx, gy + dy) for dx, dy in DIRS
                            if not sess["walls"][gy + dy][gx + dx]]
    random.shuffle(options)
    dist_maps = [maze_distances(sess["walls"], sess["w"], sess["h"], p["x"], p["y"]) for p in alive]
    best = min(options, key=lambda c: min(dm[c[1]][c[0]] for dm in dist_maps))
    ghost[0], ghost[1] = best
    caught = []
    for p in alive:
        if p["x"] == ghost[0] and p["y"] == ghost[1]:
            p["hearts"] -= 1
            if p["hearts"] <= 0:
                p["alive"] = False
                p["death_tick"] = p["moves"]
            else:
                p["x"], p["y"], p["dir"] = 1, 1, 0
            caught.append(p)
    return caught


def render_maze3d(sess):
    players = list(sess["players"].values())
    viewer = sess["players"].get(sess.get("viewer")) or players[0]
    view = m3d_view(sess, viewer)
    minimap = m3d_minimap(sess, viewer)
    elapsed = time.time() - sess["start_time"] if sess["start_time"] else 0
    ranked = sorted(players, key=lambda p: (not p.get("has_key"), sess["dist"][p["y"]][p["x"]],
                                            -p["score"], p["moves"]))
    items = sess.get("m3d_items") or {}
    leftovers = "🪙×%d 💎×%d %s" % (list(items.values()).count("coin"),
                                   list(items.values()).count("gem"),
                                   "🔑 на месте" if "key" in items.values() else "🔑 у кого-то из вас")
    rank_lines = []
    for p in ranked:
        d = sess["dist"][p["y"]][p["x"]]
        hearts = "❤️" * max(0, p["hearts"]) if p["alive"] else "💀"
        rank_lines.append("%s %s %s — до выхода: %s, очков: %d %s %s" %
                          (p["emoji"], html.escape(p["name"]), p["letter"],
                           d if d < 10 ** 9 else "?", p["score"],
                           "🔑" if p.get("has_key") else "", hearts))
    return ("<b>👁 3D Лабиринт</b>  ⏱ %.0f c\n"
            "<b>Мини-карта</b> (ты — стрелка):\n<pre>%s</pre>\n"
            "Вид от %s %s:\n<pre>%s</pre>\nОсталось: %s\n%s" %
            (elapsed, html.escape(minimap),
             viewer["emoji"], html.escape(viewer["name"]),
             html.escape(view), leftovers, "\n".join(rank_lines)))


# ---------------------------------------------------------------- SNAIL

# Hidden path across the map; each snail is placed on it by race position.
SNAIL_PATH = ([(x, 1) for x in range(1, 16)] + [(15, 2)] +
              [(x, 3) for x in range(15, 0, -1)] + [(1, 4)] +
              [(x, 5) for x in range(1, 16)] + [(15, 6)])
SNAIL_DECOR = {(4, 2): "🌳", (7, 2): "🟫", (10, 2): "💎", (12, 2): "🌳",
               (4, 4): "💧", (7, 4): "🌳", (10, 4): "🟫", (13, 4): "🌳",
               (5, 6): "🌳", (9, 6): "💧", (12, 6): "🟫"}


def render_snail(sess):
    W, H = 17, 8
    grid = [["🟩" if (x in (0, W - 1) or y in (0, H - 1)) else "⬛"
             for x in range(W)] for y in range(H)]
    for (x, y), e in SNAIL_DECOR.items():
        grid[y][x] = e
    finish_idx = len(SNAIL_PATH) - 1
    fx, fy = SNAIL_PATH[finish_idx]
    grid[fy][fx] = "🏁"
    sx, sy = SNAIL_PATH[0]
    grid[sy][sx] = "🚩"
    used = set()
    for p in sorted(sess["players"].values(), key=lambda p: p["pos"]):
        if p["pos"] >= SNAIL_TRACK:
            idx = finish_idx
        else:
            idx = int(p["pos"] / SNAIL_TRACK * (finish_idx - 1))
        while idx in used and idx < finish_idx:
            idx += 1
        used.add(idx)
        x, y = SNAIL_PATH[idx]
        grid[y][x] = p["emoji"]
    board = "\n".join("".join(r) for r in grid)
    lines = ["<b>🐌 Гонки улиток</b>  🟢 старт → 🏁 финиш\n<pre>%s</pre>" % html.escape(board)]
    for p in sorted(sess["players"].values(), key=lambda p: -p["pos"]):
        lines.append("%s🐌 %s — %d/%d, тапов: %d" %
                     (p["emoji"], html.escape(p["name"]),
                      min(p["pos"], SNAIL_TRACK), SNAIL_TRACK, p["taps"]))
    return "\n".join(lines)


# ---------------------------------------------------------------- ASCII 3D TUNNEL

def render_tunnel_canvas(sess):
    rows_n, cols_n = 17, 33
    cx, cy = 16, 8
    canvas = [[" "] * cols_n for _ in range(rows_n)]

    def put(x, y, ch):
        if 0 <= x < cols_n and 0 <= y < rows_n:
            canvas[y][x] = ch

    for half_w, half_h in ((4, 2), (7, 3), (10, 5), (13, 6), (16, 8)):
        for x in range(cx - half_w, cx + half_w + 1):
            put(x, cy - half_h, "-")
            put(x, cy + half_h, "-")
        for y in range(cy - half_h, cy + half_h + 1):
            put(cx - half_w, y, "|")
            put(cx + half_w, y, "|")
        put(cx - half_w, cy - half_h, "+")
        put(cx + half_w, cy - half_h, "+")
        put(cx - half_w, cy + half_h, "+")
        put(cx + half_w, cy + half_h, "+")

    for ob in sorted(sess["obstacles"], key=lambda o: -o[2]):
        ox, oy, z = ob
        f = (10 - z) / 9.0
        sx = cx + int(ox * (1 + f * 5))
        sy = cy + int(oy * (1 + f * 3))
        bw = 1 + int(f * 2)
        bh = 1 + int(f * 1)
        for yy in range(sy - bh // 2, sy - bh // 2 + bh):
            for xx in range(sx - bw // 2, sx - bw // 2 + bw):
                put(xx, yy, "▓")

    for p in sess["players"].values():
        put(cx + p["px"] * 6, cy + p["py"] * 3, p["letter"])
    return "\n".join("".join(r).rstrip() for r in canvas)


def advance_tunnel(sess):
    sess["tick"] += 1
    for p in sess["players"].values():
        if p["alive"]:
            p["survived"] += 1
    survivors = []
    for ob in sess["obstacles"]:
        ob[2] -= 1
        if ob[2] <= 0:
            ox, oy = ob[0], ob[1]
            for p in sess["players"].values():
                if p["alive"] and p["px"] == ox and p["py"] == oy:
                    p["hearts"] -= 1
                    if p["hearts"] <= 0:
                        p["alive"] = False
                        p["death_tick"] = sess["tick"]
        else:
            survivors.append(ob)
    sess["obstacles"] = survivors
    if random.random() < 0.45 and len(sess["obstacles"]) < 6:
        sess["obstacles"].append([random.randint(-2, 2), random.randint(-1, 1), 10])
    alive_left = sum(1 for p in sess["players"].values() if p["alive"])
    elapsed = time.time() - sess["start_time"] if sess["start_time"] else 0
    return alive_left == 0 or elapsed > TUNNEL_TIME


def render_tunnel(sess):
    board = render_tunnel_canvas(sess)
    elapsed = int(time.time() - sess["start_time"]) if sess["start_time"] else 0
    lines = []
    for p in sess["players"].values():
        hearts = "❤️" * max(0, p["hearts"]) if p["alive"] else "💥 выбыл"
        lines.append("%s %s %s — %s" % (p["emoji"], html.escape(p["name"]), p["letter"], hearts))
    return ("<b>🕹 3D Тоннель</b>  ⏱ %d c\n<pre>%s</pre>\n%s" %
            (elapsed, html.escape(board), "\n".join(lines)))


def tunnel_ranking(sess):
    return sorted(sess["players"].values(),
                  key=lambda p: (p["alive"], p["death_tick"] or 10 ** 9, p["survived"]),
                  reverse=True)


# ---------------------------------------------------------------- 3D RACE (pseudo-3D road)

def render_race(sess):
    rows_n, cols_n = 13, 31
    cx = cols_n // 2
    canvas = [[" "] * cols_n for _ in range(rows_n)]

    def half_at(row):
        f = row / (rows_n - 1)
        return int(3 + f ** 1.7 * 13)

    for row in range(rows_n):
        half = half_at(row)
        canvas[row][max(0, cx - half)] = "/"
        canvas[row][min(cols_n - 1, cx + half)] = "\\"
        if row % 2 == 0:
            canvas[row][cx] = "·"

    for lane, z in sorted(sess["obstacles"], key=lambda o: -o[1]):
        row = rows_n - 1 - int(z / 10 * (rows_n - 2))
        row = max(0, min(rows_n - 1, row))
        half = half_at(row)
        x = cx + int(lane * half * 0.5)
        for xx in (x, x + 1):
            if 0 <= xx < cols_n:
                canvas[row][xx] = "▓"

    for i, p in enumerate(sorted(sess["players"].values(), key=lambda p: p["idx"])):
        if not p["alive"]:
            continue
        row = rows_n - 1 - (i % 5)
        half = half_at(row)
        x = cx + int(p["rx"] * half * 0.5)
        canvas[row][max(0, min(cols_n - 1, x))] = p["letter"]

    board = "\n".join("".join(r).rstrip() for r in canvas)
    elapsed = int(time.time() - sess["start_time"]) if sess["start_time"] else 0
    lines = []
    for p in sess["players"].values():
        hearts = "❤️" * max(0, p["hearts"]) if p["alive"] else "💥 выбыл"
        lines.append("%s %s %s — %s" % (p["emoji"], html.escape(p["name"]), p["letter"], hearts))
    return ("<b>🏎 3D Гонка</b>  ⏱ %d c\n<pre>%s</pre>\n%s" %
            (elapsed, html.escape(board), "\n".join(lines)))


def advance_race(sess):
    sess["tick"] += 1
    for p in sess["players"].values():
        if p["alive"]:
            p["dist"] += 1
            p["survived"] += 1
    survivors = []
    for ob in sess["obstacles"]:
        ob[1] -= 1
        if ob[1] <= 0:
            lane = ob[0]
            for p in sess["players"].values():
                if p["alive"] and p["rx"] == lane:
                    p["hearts"] -= 1
                    if p["hearts"] <= 0:
                        p["alive"] = False
                        p["death_tick"] = sess["tick"]
        else:
            survivors.append(ob)
    sess["obstacles"] = survivors
    if random.random() < 0.5 and len(sess["obstacles"]) < 5:
        sess["obstacles"].append([random.choice([-1, 0, 1]), 10])
    alive_left = sum(1 for p in sess["players"].values() if p["alive"])
    elapsed = time.time() - sess["start_time"] if sess["start_time"] else 0
    return alive_left == 0 or elapsed > RACE_TIME


# ---------------------------------------------------------------- SNAKE ARENA

def spawn_food(sess):
    occupied = set()
    for p in sess["players"].values():
        occupied.update(p["body"])
    free = [(x, y) for y in range(1, SNAKE_H - 1) for x in range(1, SNAKE_W - 1)
            if (x, y) not in occupied]
    return random.choice(free) if free else None


def advance_snake(sess):
    sess["tick"] += 1
    occupied = set()
    for p in sess["players"].values():
        if p["alive"]:
            occupied.update(p["body"])
    targets = {}
    for p in sess["players"].values():
        if not p["alive"]:
            continue
        dx, dy = p["sdir"]
        hx, hy = p["body"][0]
        nx, ny = hx + dx, hy + dy
        if not (1 <= nx < SNAKE_W - 1 and 1 <= ny < SNAKE_H - 1) or (nx, ny) in occupied:
            p["alive"] = False
            p["death_tick"] = sess["tick"]
            continue
        targets[p["id"]] = (nx, ny)
    clash = {}
    for tid, cell in targets.items():
        clash.setdefault(cell, []).append(tid)
    for cell, ids in clash.items():
        if len(ids) > 1:  # head-on: everyone in the pile dies
            for tid in ids:
                p = sess["players"][tid]
                p["alive"] = False
                p["death_tick"] = sess["tick"]
            for tid in ids:
                targets.pop(tid, None)
    ate = False
    for p in sess["players"].values():
        if p["id"] not in targets:
            continue
        nx, ny = targets[p["id"]]
        grows = sess["food"] == (nx, ny)
        p["body"].insert(0, (nx, ny))
        if grows:
            p["score"] += 1
            ate = True
        else:
            p["body"].pop()
        p["survived"] += 1
    if ate:
        sess["food"] = spawn_food(sess)
    alive_left = sum(1 for p in sess["players"].values() if p["alive"])
    elapsed = time.time() - sess["start_time"] if sess["start_time"] else 0
    return alive_left == 0 or elapsed > SNAKE_TIME


def render_snake(sess):
    w, h = SNAKE_W, SNAKE_H
    canvas = [[" "] * w for _ in range(h)]
    for x in range(w):
        canvas[0][x] = "█"
        canvas[h - 1][x] = "█"
    for y in range(h):
        canvas[y][0] = "█"
        canvas[y][w - 1] = "█"
    if sess.get("food"):
        fx, fy = sess["food"]
        canvas[fy][fx] = "✦"
    for p in sess["players"].values():
        for i, (x, y) in enumerate(p["body"]):
            if 0 <= y < h and 0 <= x < w:
                if not p["alive"]:
                    canvas[y][x] = "x"
                else:
                    canvas[y][x] = p["letter"] if i == 0 else p["letter"].lower()
    board = "\n".join("".join(r) for r in canvas)
    elapsed = int(time.time() - sess["start_time"]) if sess["start_time"] else 0
    lines = []
    for p in sess["players"].values():
        status = ("очки: %d" % p["score"]) if p["alive"] else "💀 выбыл (%d)" % p["score"]
        lines.append("%s %s %s — %s" % (p["emoji"], html.escape(p["name"]), p["letter"], status))
    return ("<b>🐍 Змейка-арена</b>  ⏱ %d c\n<pre>%s</pre>\n%s" %
            (elapsed, html.escape(board), "\n".join(lines)))


def snake_ranking(sess):
    return sorted(sess["players"].values(),
                  key=lambda p: (p["alive"], p["score"], p["survived"]), reverse=True)


# ---------------------------------------------------------------- PAC-MAN (playable)

PM_W, PM_H = 15, 9


def pm_new_maze():
    walls = gen_maze(PM_W, PM_H)
    for _ in range(14):  # loops: a perfect maze is a death trap for pac-man
        x, y = random.randrange(1, PM_W - 1), random.randrange(1, PM_H - 1)
        walls[y][x] = False
    return walls


def pm_move_ghosts(sess):
    alive = [p for p in sess["players"].values() if p["alive"]]
    for g in sess["pm_ghosts"]:
        gx, gy = g
        options = [(gx + dx, gy + dy) for dx, dy in DIRS
                   if 0 <= gx + dx < PM_W and 0 <= gy + dy < PM_H
                   and not sess["walls"][gy + dy][gx + dx]]
        if not options:
            continue
        if alive and random.random() < 0.65:  # chase the nearest player
            target = min(alive, key=lambda p: abs(p["x"] - gx) + abs(p["y"] - gy))
            options.sort(key=lambda c: abs(c[0] - target["x"]) + abs(c[1] - target["y"]))
            g[0], g[1] = options[0]
        else:
            g[0], g[1] = random.choice(options)


def render_pacman(sess):
    walls, w, h = sess["walls"], sess["w"], sess["h"]
    grid = [["█" if walls[y][x] else " " for x in range(w)] for y in range(h)]
    for (x, y), ch in sess["pm_pellets"].items():
        grid[y][x] = html.escape(ch)
    for gx, gy in sess["pm_ghosts"]:
        grid[gy][gx] = "G"
    for p in sess["players"].values():
        if p["alive"]:
            grid[p["y"]][p["x"]] = p["letter"]
    board = "\n".join("".join(r) for r in grid)
    elapsed = int(time.time() - sess["start_time"]) if sess["start_time"] else 0
    lines = []
    for p in sess["players"].values():
        hearts = "❤️" * max(0, p["hearts"]) if p["alive"] else "💀"
        lines.append("%s %s %s — %s  съел: %s" %
                     (p["emoji"], html.escape(p["name"]), p["letter"], hearts,
                      html.escape(p.get("collected") or "…")))
    return ("<b>🎮 Пакман</b>  ⏱ %d c\n<pre>%s</pre>\n"
            "Собирай буквы, G — призрак!\n%s" % (elapsed, html.escape(board), "\n".join(lines)))


# ---------------------------------------------------------------- HANGMAN

HANGMAN_WORDS = ["СНЕЖИНКА", "АНАНАС", "БАНАН", "КОСМОНАВТ", "ТЕЛЕГРАМ", "ПИЦЦА",
                 "ДРАКОН", "ЗИМА", "ЛЕТО", "ГРОМ", "РАДУГА", "САМОЛЁТ", "ПОЕЗД",
                 "КОШКА", "МЫШЬ", "ФУТБОЛ", "ШАХМАТЫ", "КНИГА", "ОКЕАН", "ГОРА"]
GALLOWS = [
    "  ____\n  |  |\n     |\n     |\n     |\n  ___|___",
    "  ____\n  |  |\n  O  |\n     |\n     |\n  ___|___",
    "  ____\n  |  |\n  O  |\n  |  |\n     |\n  ___|___",
    "  ____\n  |  |\n  O  |\n /|  |\n     |\n  ___|___",
    "  ____\n  |  |\n  O  |\n /|\\ |\n     |\n  ___|___",
    "  ____\n  |  |\n  O  |\n /|\\ |\n /   |\n  ___|___",
    "  ____\n  |  |\n  O  |\n /|\\ |\n / \\ |\n  ___|___",
]
ALPHABET = "АБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЭЮЯ"


def render_hangman(sess):
    word = sess.get("hg_word") or ""
    guessed = sess.get("hg_guessed") or set()
    pattern = " ".join(ch if ch in guessed else "·" for ch in word)
    missed = " ".join(sorted(c for c in guessed if c not in word))
    return ("<b>🔤 Виселица</b>  ошибок: %d/6\n<pre>%s</pre>\n"
            "<b>%s</b>\nНеверно: %s" %
            (sess.get("hg_wrong", 0), html.escape(GALLOWS[min(sess.get("hg_wrong", 0), 6)]),
             html.escape(pattern), html.escape(missed or "—")))


# ---------------------------------------------------------------- MINESWEEPER

MS_W, MS_H, MS_MINES = 5, 5, 5


def ms_number(sess, x, y):
    return sum(1 for dx in (-1, 0, 1) for dy in (-1, 0, 1)
               if (x + dx, y + dy) in (sess.get("ms_mines") or set()))


DIGIT_EMOJI = ["0️⃣", "1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣"]


def ms_cell_face(sess, x, y):
    """What a minesweeper cell looks like: emoji digits instead of plain numbers."""
    opened = sess.get("ms_opened") or set()
    mines = sess.get("ms_mines") or set()
    if (x, y) in opened:
        if (x, y) in mines:
            return "💥"
        n = ms_number(sess, x, y)
        return DIGIT_EMOJI[n] if n else "⬜"
    if sess["stage"] == "finished" and (x, y) in mines:
        return "💣"
    return "⬛"


def render_mines(sess):
    opened = sess.get("ms_opened") or set()
    rows = []
    for y in range(MS_H):
        rows.append(" ".join(ms_cell_face(sess, x, y) for x in range(MS_W)))
    left = MS_W * MS_H - MS_MINES - len(opened - (sess.get("ms_mines") or set()))
    return ("<b>💣 Сапёр</b>  осталось клеток: %d\n%s\n"
            "Жми клетки кнопками ниже." % (max(left, 0), "\n".join(rows)))


def mines_keyboard(sess):
    rows = []
    for y in range(MS_H):
        row = []
        for x in range(MS_W):
            row.append(btn(ms_cell_face(sess, x, y), "ms:%d" % (y * MS_W + x)))
        rows.append(row)
    rows.append([btn("❌ Отмена", "cancel")])
    return kb(rows)


# ---------------------------------------------------------------- 2048

def _slide2048(line):
    tiles = [v for v in line if v]
    out, gained = [], 0
    i = 0
    while i < len(tiles):
        if i + 1 < len(tiles) and tiles[i] == tiles[i + 1]:
            out.append(tiles[i] * 2)
            gained += tiles[i] * 2
            i += 2
        else:
            out.append(tiles[i])
            i += 1
    return out + [0] * (len(line) - len(out)), gained


def move2048(board, direction):
    def lines():
        if direction == "left":
            return [row[:] for row in board], lambda ls: ls
        if direction == "right":
            return [row[::-1] for row in board], lambda ls: [r[::-1] for r in ls]
        if direction == "up":
            return [[board[y][x] for y in range(4)] for x in range(4)], \
                   lambda ls: [[ls[x][y] for x in range(4)] for y in range(4)]
        return [[board[y][x] for y in range(3, -1, -1)] for x in range(4)], \
               lambda ls: [[ls[x][3 - y] for x in range(4)] for y in range(4)]

    src, restore = lines()
    gained, moved_lines = 0, []
    for line in src:
        nl, g = _slide2048(line)
        gained += g
        moved_lines.append(nl)
    new_board = restore(moved_lines)
    return new_board, gained, new_board != board


def spawn2048(board):
    empty = [(x, y) for y in range(4) for x in range(4) if not board[y][x]]
    if empty:
        x, y = random.choice(empty)
        board[y][x] = 2 if random.random() < 0.9 else 4
    return board


def has_moves2048(board):
    for y in range(4):
        for x in range(4):
            if not board[y][x]:
                return True
            if x < 3 and board[y][x] == board[y][x + 1]:
                return True
            if y < 3 and board[y][x] == board[y + 1][x]:
                return True
    return False


def render_g2048(sess):
    board = sess.get("board2048") or [[0] * 4 for _ in range(4)]
    rows = [" ".join("%4d" % v if v else "   ·" for v in row) for row in board]
    lines = []
    for p in sorted(sess["players"].values(), key=lambda p: -p["score"]):
        lines.append("%s %s — очков: %d" % (p["emoji"], html.escape(p["name"]), p["score"]))
    return ("<b>2️⃣2️⃣ 2048</b>\n<pre>%s</pre>\n%s" %
            (html.escape("\n".join(rows)), "\n".join(lines)))


# ---------------------------------------------------------------- SPYFALL

SPY_LOCATIONS = {
    "Пляж": ["Спасатель", "Турист", "Продавец мороженого", "Сёрфингист", "Фотограф", "Ребёнок с ведёрком"],
    "Школа": ["Учитель", "Ученик", "Директор", "Повар столовой", "Библиотекарь", "Уборщица"],
    "Самолёт": ["Пилот", "Стюардесса", "Пассажир у окна", "Пассажир с книжкой", "Бортинженер"],
    "Больница": ["Врач", "Медсестра", "Пациент", "Хирург", "Регистратор", "Санитар"],
    "Космическая станция": ["Командир", "Пилот", "Инженер", "Врач", "Учёный", "Повар"],
    "Ресторан": ["Официант", "Шеф-повар", "Посетитель", "Бармен", "Метрдотель", "Посудомойщик"],
    "Поезд": ["Машинист", "Проводник", "Пассажир", "Контролёр", "Продавец чая"],
    "Полицейский участок": ["Сыщик", "Начальник", "Дежурный", "Адвокат", "Свидетель"],
    "Театр": ["Актёр", "Режиссёр", "Звуковик", "Костюмер", "Зритель"],
    "Ферма": ["Фермер", "Ветеринар", "Доярка", "Тракторист", "Пчеловод"],
}


def render_spyfall(sess):
    players = list(sess["players"].values())
    lines = ["<b>🕵️ Шпион</b>"]
    if sess["stage"] == "finished":
        roles = sess.get("spy_roles") or {}
        for p in players:
            r = roles.get(p["id"]) or {}
            tag = "ШПИОН" if r.get("spy") else "%s — %s" % (r.get("loc", "?"), r.get("role", "?"))
            lines.append("%s %s %s — <b>%s</b>" % (p["emoji"], html.escape(p["name"]), p["letter"], html.escape(tag)))
        return "\n".join(lines)
    if sess.get("spy_phase") == "vote":
        voted = len(sess.get("spy_votes") or {})
        lines.append("🗳 Голосование идёт: проголосовало %d/%d" % (voted, len(players)))
        lines.append("Нажимай на имя того, кто шпион!")
    else:
        lines.append("💬 Обсуждайте и задавайте вопросы. Шпион не знает, где вы!")
        lines.append("👀 Свою роль видишь только ты — кнопкой ниже.")
    lines.append("\nИгроки: " + ", ".join("%s %s" % (p["emoji"], html.escape(p["name"])) for p in players))
    return "\n".join(lines)


def spy_resolve(sess):
    votes = sess.get("spy_votes") or {}
    tally = {}
    for target in votes.values():
        tally[target] = tally.get(target, 0) + 1
    accused = max(tally, key=lambda u: tally[u]) if tally else None
    spy_uid = sess.get("spy_spy")
    players = sess["players"]
    spy_p = players.get(spy_uid)
    if accused == spy_uid:
        sess["winner"] = next((p for p in players.values() if p["id"] != spy_uid), None)
        sess["spy_result"] = "🏆 Шпиона поймали! Им был %s %s! Место: <b>%s</b>" % (
            spy_p["emoji"] if spy_p else "", html.escape(spy_p["name"]) if spy_p else "?", sess.get("spy_location", "?"))
    else:
        sess["winner"] = spy_p
        accused_p = players.get(accused)
        sess["spy_result"] = "🕵️ Шпион %s %s не пойман! Вы обвинили %s. Место: <b>%s</b>" % (
            spy_p["emoji"] if spy_p else "", html.escape(spy_p["name"]) if spy_p else "?",
            html.escape(accused_p["name"]) if accused_p else "никого", sess.get("spy_location", "?"))


# ---------------------------------------------------------------- REACTION

def render_react(sess):
    if sess.get("react_ready"):
        head = "⚡ <b>ЖМИ!!!</b>"
    else:
        head = "⏳ Приготовься..."
    lines = [head, ""]
    for p in sess["players"].values():
        if p["early"]:
            status = "❌ фальстарт"
        elif p["react"] is None:
            status = "⏳ ждёт"
        else:
            status = "⏱ %.2f с" % p["react"]
        lines.append("%s %s — %s" % (p["emoji"], html.escape(p["name"]), status))
    return "\n".join(lines)


def react_ranking(sess):
    def key(p):
        valid = p["react"] is not None and p["react"] > 0
        return (not valid, p["react"] if valid else 10 ** 9)
    return sorted(sess["players"].values(), key=key)


def react_loop(chat_id):
    time.sleep(random.uniform(1.5, 4.0))
    with lock:
        sess = sessions.get(chat_id)
        if not sess or sess["game"] != "react" or sess["stage"] != "playing":
            return
        sess["react_ready"] = True
        sess["react_signal_ts"] = time.time()
        update_message(sess, force=True)
    time.sleep(REACT_TIMEOUT)
    with lock:
        sess = sessions.get(chat_id)
        if sess and sess["game"] == "react" and sess["stage"] == "playing":
            finish_game(sess)


# ---------------------------------------------------------------- TIC-TAC-TOE

TTT_LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6),
             (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]


def ttt_winner(board):
    for a, b, c in TTT_LINES:
        if board[a] != "·" and board[a] == board[b] == board[c]:
            return board[a]
    if "·" not in board:
        return "draw"
    return None


def render_ttt(sess):
    board = sess.get("board") or ["·"] * 9
    marks = sess.get("ttt_marks") or {}
    names = {p["id"]: "%s %s" % (p["emoji"], html.escape(p["name"])) for p in sess["players"].values()}
    names[-1] = "🤖 Бот"
    rows = ["%s %s %s" % (board[0], board[1], board[2]),
            "%s %s %s" % (board[3], board[4], board[5]),
            "%s %s %s" % (board[6], board[7], board[8])]
    if sess["stage"] == "finished":
        head = sess.get("ttt_result") or "🏁 Финиш!"
    else:
        turn = sess.get("ttt_turn")
        who = names.get(turn, "?")
        mark = marks.get(turn, "?")
        head = "Ход: %s (%s)" % (who, mark)
    legend = "  ".join("%s = %s" % (m, names.get(uid, "?")) for uid, m in marks.items())
    return ("<b>⭕ Крестики-нолики</b>\n%s\n<pre>%s</pre>\n%s" %
            (head, html.escape("\n".join(rows)), legend))


def ttt_flip(sess):
    a, b = sess["ttt_order"]
    sess["ttt_turn"] = b if sess["ttt_turn"] == a else a


def ttt_place(sess, idx, mark):
    sess["board"][idx] = mark
    ttt_flip(sess)


def ttt_check(sess):
    res = ttt_winner(sess["board"])
    if res is None:
        return False
    sess["stage"] = "finished"
    if res == "draw":
        sess["ttt_result"] = "🤝 Ничья!"
        sess["winner"] = None
    else:
        owner = None
        for uid, m in sess["ttt_marks"].items():
            if m == res:
                owner = uid
        if owner == -1:
            sess["ttt_result"] = "🤖 Бот победил!"
            sess["winner"] = None
        else:
            sess["winner"] = sess["players"].get(owner)
            sess["ttt_result"] = "🏆 Победил %s %s!" % (sess["winner"]["emoji"],
                                                        html.escape(sess["winner"]["name"]))
    update_message(sess, force=True)
    return True


def ttt_bot_move(sess):
    board = sess["board"]
    mark = sess["ttt_marks"][-1]
    other = "X" if mark == "O" else "O"
    free = [i for i, c in enumerate(board) if c == "·"]
    if not free:
        return
    choice = None
    for m in (mark, other):  # win first, then block
        for i in free:
            b = board[:]
            b[i] = m
            if ttt_winner(b) == m:
                choice = i
                break
        if choice is not None:
            break
    if choice is None and 4 in free:
        choice = 4
    if choice is None:
        corners = [i for i in (0, 2, 6, 8) if i in free]
        choice = random.choice(corners) if corners else random.choice(free)
    ttt_place(sess, choice, mark)
    if not ttt_check(sess):
        update_message(sess, force=True)


# ---------------------------------------------------------------- render dispatch

RANKING = {
    "maze": lambda s: sorted(s["players"].values(), key=lambda p: (s["dist"][p["y"]][p["x"]], p["moves"])),
    "maze3d": lambda s: sorted(s["players"].values(),
                               key=lambda p: (not p.get("has_key"), s["dist"][p["y"]][p["x"]],
                                              -p["score"], p["moves"])),
    "snail": lambda s: sorted(s["players"].values(), key=lambda p: (-p["pos"], -p["taps"])),
    "tunnel": tunnel_ranking,
    "race": lambda s: sorted(s["players"].values(),
                             key=lambda p: (p["alive"], p["death_tick"] or 10 ** 9, p["dist"]), reverse=True),
    "snake": snake_ranking,
    "pacman": lambda s: sorted(s["players"].values(),
                               key=lambda p: (p["alive"], p["score"]), reverse=True),
    "hangman": lambda s: list(s["players"].values()),
    "mines": lambda s: list(s["players"].values()),
    "g2048": lambda s: sorted(s["players"].values(), key=lambda p: -p["score"]),
    "spyfall": lambda s: list(s["players"].values()),
    "react": react_ranking,
    "ttt": lambda s: list(s["players"].values()),
}


def render_playing(sess):
    g = sess["game"]
    if g == "maze":
        return render_maze(sess), playing_keyboard(sess)
    if g == "snail":
        return render_snail(sess), playing_keyboard(sess)
    if g == "tunnel":
        return render_tunnel(sess), playing_keyboard(sess)
    if g == "race":
        return render_race(sess), playing_keyboard(sess)
    if g == "maze3d":
        return render_maze3d(sess), playing_keyboard(sess)
    if g == "snake":
        return render_snake(sess), playing_keyboard(sess)
    if g == "pacman":
        return render_pacman(sess), playing_keyboard(sess)
    if g == "hangman":
        return render_hangman(sess), playing_keyboard(sess)
    if g == "mines":
        return render_mines(sess), playing_keyboard(sess)
    if g == "g2048":
        return render_g2048(sess), playing_keyboard(sess)
    if g == "spyfall":
        return render_spyfall(sess), playing_keyboard(sess)
    if g == "react":
        return render_react(sess), playing_keyboard(sess)
    return render_ttt(sess), playing_keyboard(sess)


def render_finished(sess, winner):
    text, _ = render_playing(sess)
    if sess.get("spy_result"):
        head = sess["spy_result"]
    elif sess.get("hg_result") or sess.get("ms_result"):
        head = sess.get("hg_result") or sess.get("ms_result")
    elif sess["game"] == "ttt" and sess.get("ttt_result"):
        head = sess["ttt_result"]
    elif winner:
        head = "🏆 <b>Победил %s %s!</b>" % (winner["emoji"], html.escape(winner["name"]))
    else:
        head = "🏁 <b>Финиш!</b>"
    rows = []
    if sess.get("duel_code"):
        rows.append([btn("🔄 Реванш", "rematch")])
    rows.append([btn("🎮 Новые игры — /games", "menu")])
    return head + "\n\n" + text, kb(rows)


def session_targets(sess):
    """[(chat_id, msg_id)] — one entry, or two for a private-chat duel."""
    targets = [(sess["chat_id"], sess.get("msg_id"))]
    if sess.get("peer_chat") and sess.get("peer_msg_id"):
        targets.append((sess["peer_chat"], sess["peer_msg_id"]))
    return targets


def update_message(sess, force=False):
    """Edit the game message(s) if the text changed (Telegram rate-limits edits).

    For a duel the same board is edited in BOTH private chats."""
    if sess["stage"] == "finished":
        text, k = render_finished(sess, sess.get("winner"))
    elif sess["stage"] == "playing":
        text, k = render_playing(sess)
    else:
        text, k = render_lobby(sess)
    if sess["game"] in TICK_GAMES and sess["stage"] == "playing" and not force:
        if time.monotonic() - sess.get("_last_edit_ts", 0.0) < 0.9:
            return
    last = sess.setdefault("last_texts", {})
    for chat_id, msg_id in session_targets(sess):
        if not msg_id:
            continue
        if force or text != last.get(chat_id):
            business = sess.get("business") if chat_id == sess["chat_id"] else None
            edit_message(chat_id, msg_id, text, k, business=business)
            sess["_last_edit_ts"] = time.monotonic()
            last[chat_id] = text
    sess["last_text"] = text


def close_session(sess):
    for chat_id, _ in session_targets(sess):
        sessions.pop(chat_id, None)
    if sess.get("peer_chat"):
        sessions.pop(sess["peer_chat"], None)
    if sess.get("duel_code"):
        pending_duels.pop(sess["duel_code"], None)


def finish_game(sess):
    if sess["stage"] == "finished":
        return
    sess["stage"] = "finished"
    ranked = RANKING[sess["game"]](sess) if sess["game"] in RANKING else []
    explicit = sess.get("winner")
    if sess.get("hg_result") or sess.get("ms_result"):
        sess["winner"] = None
    elif explicit is None:
        sess["winner"] = ranked[0] if ranked else None
    winner = sess.get("winner")
    business = sess.get("business")
    for p in sess["players"].values():
        award_xp(sess["chat_id"], p["id"], p["name"], 10,
                 win=(winner is not None and p["id"] == winner["id"]), business=business)
    if winner is not None and sess["game"] != "ttt":
        award_xp(sess["chat_id"], winner["id"], winner["name"], 15, business=business)
    update_message(sess, force=True)


# ---------------------------------------------------------------- tick loop (tunnel / race / snake)

ADVANCE = {"tunnel": advance_tunnel, "race": advance_race, "snake": advance_snake}
TIME_LIMIT = {"tunnel": TUNNEL_TIME, "race": RACE_TIME, "snake": SNAKE_TIME}


def tick_interval(game, elapsed):
    if game == "tunnel":
        return max(0.32, 0.6 - elapsed * 0.004)
    if game == "race":
        return max(0.35, 0.7 - elapsed * 0.004)
    return 0.5


def tick_loop(chat_id):
    while True:
        with lock:
            sess = sessions.get(chat_id)
            if not sess or sess["stage"] != "playing" or sess["game"] not in TICK_GAMES:
                return
            elapsed = time.time() - sess["start_time"] if sess["start_time"] else 0
            interval = tick_interval(sess["game"], elapsed)
            if ADVANCE[sess["game"]](sess):
                finish_game(sess)
                return
            update_message(sess)
        time.sleep(interval)


# ---------------------------------------------------------------- create / start

def make_session(chat_id, game, user_id, name):
    sess = {
        "game": game, "stage": "lobby", "chat_id": chat_id, "msg_id": None,
        "creator_id": user_id, "players": {}, "start_time": None,
        "winner": None, "last_text": "", "last_texts": {}, "tick": 0,
        "obstacles": [], "food": None, "board": None, "ttt_turn": None,
        "ttt_marks": {}, "ttt_order": [], "ttt_solo_bot": False,
        "ttt_result": None, "react_ready": False, "react_signal_ts": 0.0,
        "viewer": None, "pm_text": None, "pm_pellets": {}, "pm_ghosts": [],
        "business": None,
        # duel fields
        "duel_code": None, "peer_chat": None, "peer_msg_id": None, "peer_id": None,
        "created_ts": time.time(),
    }
    add_player(sess, user_id, name)
    return sess


def prepare_game(sess):
    """Per-game setup when a match starts (also re-run on rematch)."""
    g = sess["game"]
    sess["tick"] = 0
    sess["obstacles"] = []
    sess["winner"] = None
    sess["viewer"] = None
    sess["react_ready"] = False
    sess["react_signal_ts"] = 0.0
    sess["ttt_result"] = None
    sess["hg_result"] = None
    sess["ms_result"] = None
    for p in sess["players"].values():
        p["x"], p["y"], p["moves"], p["dir"] = 1, 1, 0, 0
        p["pos"], p["taps"], p["last_tap"] = 0, 0, 0.0
        p["px"], p["py"] = 0, 0
        p["hearts"], p["alive"], p["death_tick"], p["survived"] = TUNNEL_HEARTS, True, None, 0
        p["rx"], p["dist"] = 0, 0
        p["body"], p["sdir"], p["score"] = [], (1, 0), 0
        p["react"], p["early"] = None, False
        p["collected"] = ""
        p["seen"] = {(1, 1)}
        p["has_key"] = False
    if g in ("maze", "maze3d"):
        w, h = (MAZE_W, MAZE_H) if g == "maze" else (M3D_W, M3D_H)
        sess["walls"] = gen_maze(w, h)
        sess["w"], sess["h"] = w, h
        sess["fx"], sess["fy"] = w - 2, h - 2
        sess["dist"] = maze_distances(sess["walls"], w, h, sess["fx"], sess["fy"])
        if g == "maze3d":
            open_cells = [(x, y) for y in range(1, h - 1) for x in range(1, w - 1)
                          if not sess["walls"][y][x] and (x, y) not in ((1, 1), (w - 2, h - 2))]
            from_start = maze_distances(sess["walls"], w, h, 1, 1)
            key_cell = max(open_cells, key=lambda c: from_start[c[1]][c[0]])
            pool = [c for c in open_cells if c != key_cell]
            random.shuffle(pool)
            items = {key_cell: "key"}
            for c in pool[:6]:
                items[c] = "coin"
            for c in pool[6:8]:
                items[c] = "gem"
            sess["m3d_items"] = items
            ghost_cell = max(open_cells, key=lambda c: from_start[c[1]][c[0]] + random.random())
            sess["m3d_ghost"] = [ghost_cell[0], ghost_cell[1]]
            torch_pool = [(x, y) for y in range(1, h - 1) for x in range(1, w - 1)
                          if sess["walls"][y][x] and any(
                              not sess["walls"][y + dy][x + dx] for dx, dy in DIRS)]
            sess["m3d_torches"] = set(random.sample(torch_pool, min(14, len(torch_pool))))
    elif g == "pacman":
        sess["walls"] = pm_new_maze()
        sess["w"], sess["h"] = PM_W, PM_H
        spawns = [(1, 1), (PM_W - 2, 1), (1, PM_H - 2), (PM_W - 2, PM_H - 2),
                  (PM_W // 2, 1), (1, PM_H // 2), (PM_W - 2, PM_H // 2), (PM_W // 2, PM_H - 2)]
        for x, y in spawns:
            sess["walls"][y][x] = False
        content = (sess.get("pm_text") or "ПРИВЕТ")[:40]
        cells = [(x, y) for y in range(1, PM_H - 1) for x in range(1, PM_W - 1)
                 if not sess["walls"][y][x]]
        random.shuffle(cells)
        pellets = {(x, y): content[i % len(content)]
                   for i, (x, y) in enumerate(cells[:max(12, len(cells) * 3 // 4)])}
        for p in sess["players"].values():
            p["x"], p["y"] = spawns[p["idx"] % len(spawns)]
            p["spawn"] = (p["x"], p["y"])
            p["collected"] = ""
            pellets.pop((p["x"], p["y"]), None)
        cx, cy = PM_W // 2, PM_H // 2
        sess["walls"][cy][cx] = False
        sess["pm_ghosts"] = [[cx, cy]]
        sess["pm_pellets"] = pellets
    elif g == "hangman":
        sess["hg_word"] = random.choice(HANGMAN_WORDS)
        sess["hg_guessed"] = set()
        sess["hg_wrong"] = 0
    elif g == "mines":
        cells = [(x, y) for y in range(MS_H) for x in range(MS_W) if (x, y) != (2, 2)]
        sess["ms_mines"] = set(random.sample(cells, MS_MINES))
        sess["ms_opened"] = set()
    elif g == "g2048":
        sess["board2048"] = [[0] * 4 for _ in range(4)]
        spawn2048(sess["board2048"])
        spawn2048(sess["board2048"])
    elif g == "spyfall":
        loc_name, loc_roles = random.choice(list(SPY_LOCATIONS.items()))
        plist = list(sess["players"].values())
        spy_p = random.choice(plist)
        shuffled = loc_roles[:]
        random.shuffle(shuffled)
        sess["spy_location"] = loc_name
        sess["spy_spy"] = spy_p["id"]
        sess["spy_phase"] = "discuss"
        sess["spy_votes"] = {}
        sess["spy_result"] = None
        sess["spy_roles"] = {}
        ri = 0
        for p in plist:
            if p["id"] == spy_p["id"]:
                sess["spy_roles"][p["id"]] = {"loc": loc_name, "role": "Шпион", "spy": True}
            else:
                sess["spy_roles"][p["id"]] = {"loc": loc_name,
                                              "role": shuffled[ri % len(shuffled)], "spy": False}
                ri += 1
    elif g == "snake":
        occupied = set()
        for p in sess["players"].values():
            while True:
                x = random.randrange(2, SNAKE_W - 2)
                y = random.randrange(2, SNAKE_H - 2)
                if (x, y) not in occupied:
                    break
            occupied.add((x, y))
            dx, dy = p["sdir"] = random.choice([(1, 0), (-1, 0), (0, 1), (0, -1)])
            p["body"] = [(x, y), (x - dx, y - dy), (x - 2 * dx, y - 2 * dy)]
        sess["food"] = spawn_food(sess)
    elif g == "ttt":
        sess["board"] = ["·"] * 9
        players = list(sess["players"].values())
        if len(players) == 1 and sess["chat_id"] > 0:  # private chat: vs bot
            sess["ttt_solo_bot"] = True
            sess["ttt_marks"] = {players[0]["id"]: "X", -1: "O"}
            sess["ttt_order"] = [players[0]["id"], -1]
        else:
            sess["ttt_solo_bot"] = False
            two = players[:2]
            sess["ttt_marks"] = {two[0]["id"]: "X", two[1]["id"]: "O"}
            sess["ttt_order"] = [two[0]["id"], two[1]["id"]]
        sess["ttt_turn"] = sess["ttt_order"][0]


def create_session(chat_id, game, user_id, name, business=None):
    """Returns (sess, error_text). business = chat-automation connection id."""
    old = sessions.get(chat_id)
    if old and old["stage"] in ("lobby", "playing"):
        return old, "⚠️ В этом чате уже идёт игра. Закончи её или нажми «Отмена»."
    sess = make_session(chat_id, game, user_id, name)
    if business:
        sess["business"] = business
    sessions[chat_id] = sess
    text, k = render_lobby(sess)
    res = send_message(chat_id, text, k, business=business)
    if res and res.get("message_id"):
        sess["msg_id"] = res["message_id"]
        sess["last_text"] = text
        sess["last_texts"][chat_id] = text
    return sess, None


def create_duel(chat_id, game, user_id, name):
    """1v1 duel lobby in the creator's private chat; friend joins via ?start=CODE link."""
    old = sessions.get(chat_id)
    if old and old["stage"] in ("lobby", "playing"):
        return old, "⚠️ У тебя уже идёт игра. Закончи её или жми «Отмена»."
    sess = make_session(chat_id, game, user_id, name)
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    code = "D" + "".join(random.choice(alphabet) for _ in range(8))
    sess["duel_code"] = code
    sessions[chat_id] = sess
    pending_duels[code] = chat_id
    text, k = render_lobby(sess)
    res = send_message(chat_id, text, k)
    if res and res.get("message_id"):
        sess["msg_id"] = res["message_id"]
        sess["last_text"] = text
        sess["last_texts"][chat_id] = text
    return sess, None


def accept_duel(code, chat_id, user_id, name):
    """Friend opened t.me/<bot>?start=CODE — pair his private chat with the creator's."""
    with lock:
        creator_chat = pending_duels.get(code)
        if creator_chat is None:
            send_message(chat_id, "⚠️ Вызов не найден или уже принят.\nПопроси друга создать новый: /duo")
            return
        sess = sessions.get(creator_chat)
        if not sess or sess["stage"] != "lobby" or sess.get("duel_code") != code:
            pending_duels.pop(code, None)
            send_message(chat_id, "⚠️ Вызов уже неактуален. Попроси друга создать новый: /duo")
            return
        if user_id == sess["creator_id"] or chat_id == creator_chat:
            send_message(chat_id, "😄 Это твоя же ссылка — отправь её другу, он нажмёт и зайдёт в игру.")
            return
        if time.time() - sess.get("created_ts", 0) > 600:  # invite lives 10 minutes
            close_session(sess)
            if sess.get("msg_id"):
                edit_message(creator_chat, sess["msg_id"], "⌛ Вызов истёк. Создай новый: /duo")
            send_message(chat_id, "⌛ Вызов истёк (10 минут). Попроси друга создать новый: /duo")
            return
        mine = sessions.get(chat_id)
        if mine and mine is not sess and mine["stage"] in ("lobby", "playing"):
            send_message(chat_id, "⚠️ У тебя уже есть активная игра. Закончи её (/stop) и прими вызов снова.")
            return
        if add_player(sess, user_id, name) is None:
            send_message(chat_id, "Лобби дуэли полно.")
            return
        pending_duels.pop(code, None)
        sess["peer_chat"] = chat_id
        sess["peer_id"] = user_id
        sessions[chat_id] = sess
        text, k = render_lobby(sess)
        res = send_message(chat_id, text, k)
        if res and res.get("message_id"):
            sess["peer_msg_id"] = res["message_id"]
            sess["last_texts"][chat_id] = text
        if sess.get("msg_id"):
            edit_message(sess["chat_id"], sess["msg_id"], text, k)
            sess["last_texts"][sess["chat_id"]] = text
        sess["last_text"] = text


def reset_for_rematch(sess):
    roster = [(p["id"], p["name"]) for p in sess["players"].values()]
    sess["players"] = {}
    for uid_, nm in roster:
        add_player(sess, uid_, nm)
    sess["stage"] = "lobby"
    sess["start_time"] = None
    sess["winner"] = None
    sess["tick"] = 0
    sess["obstacles"] = []


def start_game(sess):
    prepare_game(sess)
    sess["stage"] = "playing"
    sess["start_time"] = time.time()
    touch_stats(game=True)
    update_message(sess, force=True)
    if sess["game"] in TICK_GAMES:
        threading.Thread(target=tick_loop, args=(sess["chat_id"],), daemon=True).start()
    elif sess["game"] == "react":
        threading.Thread(target=react_loop, args=(sess["chat_id"],), daemon=True).start()


# ---------------------------------------------------------------- commands

def secretary_text():
    uname = BOT_USERNAME or "MySuperGame2026_bot"
    return (
        "<b>🤖 Как использовать бота в переписках</b>\n\n"
        "1. В Telegram открой Настройки → Аккаунт → <b>Автоматизация чатов</b>\n"
        "2. Нажми <b>Добавить бота</b> и введи <b>@%s</b>\n"
        "3. Разреши доступ к нужным чатам (все личные или только выбранные)\n"
        "4. Готово: в этих чатах работают команды бота\n\n"
        "<b>Что умеет в переписках:</b>\n"
        "/ping /id /coin /dice /roll /8ball /choose /rps\n"
        "/anim /type /heart /rainbow /backrooms /hack /magic /walk\n"
        "/mat on|off /matnice on|off /mute /unmute /muted\n\n"
        "⚠️ Если бота нельзя добавить: в BotFather должен быть включён <b>Secretary Mode</b>.\n"
        "Бот отвечает владельцу аккаунта и на команды вида /ping@%s, чужие чаты не читает."
    ) % (uname, uname)


HELP_TEXT = (
    "<b>🎮 Мини-игры</b>\n\n"
    "🌀 <b>/maze</b> — лабиринт-гонка\n"
    "🐌 <b>/snail</b> — гонки улиток\n"
    "🎯 <b>/react</b> — реакция\n"
    "🐍 <b>/snake</b> — змейка-арена\n"
    "⭕ <b>/ttt</b> — крестики-нолики\n"
    "🕹 <b>/ascii3d</b> — 3D Тоннель\n"
    "🏎 <b>/race</b> — 3D Гонка\n"
    "👁 <b>/maze3d</b> — 3D Лабиринт\n\n"
    "🛠 <b>/tools</b> — инструменты чата: мут, супер-мут, бан, закреп, анимированный текст\n"
    "🤖 <b>/secretary</b> — как подключить бота к своим перепискам\n\n"
    "<b>Как играть в группе:</b>\n"
    "1) Добавь бота в группу и сделай его <b>админом</b> (или открой ему все сообщения в @BotFather → /setprivacy → Disable)\n"
    "2) Напиши /games, выбери игру\n"
    "3) Все жмут «✅ Я играю», потом кто-то жмёт «▶️ Старт»\n"
    "В личке те же игры работают соло.\n\n"
    "<b>👥 Игра с другом в личке (1 на 1):</b>\n"
    "/duo — создать дуэль и получить ссылку-приглашение\n"
    "Отправь ссылку другу → он нажмёт → вы оба в игре, каждый жмёт кнопки в своём чате"
)

ALL_COMMANDS_TEXT = (
    "<b>📜 Все команды</b>\n\n"
    "<b>🎮 Игры (группа или личка):</b>\n"
    "/games — меню игр\n"
    "/maze /snail /react /snake /ttt /pacman /hangman /mines /g2048 /ascii3d /race /maze3d\n"
    "/guess /riddle /answer /truth /dare /daily /top\n"
    "/stop — отменить текущую игру\n\n"
    "<b>👥 Дуэль с другом в личке (1 на 1):</b>\n"
    "/duo или /duel — выбрать игру и получить ссылку-приглашение\n"
    "/duo_maze /duo_snail /duo_react /duo_snake /duo_ttt /duo_tunnel /duo_race /duo_maze3d /duo_pacman\n\n"
    "<b>🛠 Инструменты (в группе, где бот админ):</b>\n"
    "/mute 10 или /mute — мут + удаление сообщений\n"
    "/supermute — мут на сутки\n"
    "/ban — 🚫 забанить ответом на сообщение: навсегда или на время (/ban 2ч, /ban 1д, /бан)\n"
    "/unban — разбанить ответом на сообщение или /unban 12345678 (в переписках тоже работает)\n"
    "/unmute /kick /muted\n"
    "/punish — панель наказаний кнопками (мут 10 мин/1 час/1 день, чёрная дыра, ядерка, кик, размутить)\n"
    "/del /pin /unpin\n"
    "/antispam on|off — автоудаление спама\n"
    "/mat on|off — удалять мат\n"
    "/matnice on|off — добрая замена мата\n"
    "/antimute — защита от мута (ответь на сообщение)\n"
    "/s_m_e_r_t — ☠️ С.М.Е.Р.Т.: абсолютная защита владельца в этом чате\n"
    "/slow 10 или /slow off — медленный режим\n"
    "/blackhole 7д — 🕳 Чёрная дыра: анимация + супермут на неделю (/дыра)\n"
    "/lockdown 10 /unlock — 🔒 закрыть чат для всех, кроме админов (/muteall)\n"
    "/mutelog 10 — 📜 журнал модерации этого чата\n"
    "⏱ /mute /supermute /nuke /blackhole понимают 30с / 30м / 2ч / 1ч30м / 1д / 1н\n\n"
    "<b>💣 Спам:</b>\n"
    "/spam 5 текст (1–100) /spamstop\n\n"
    "<b>✨ Эффекты:</b>\n"
    "/anim /type /heart /rainbow /hack /magic /loading\n"
    "/wave /spoiler /magnet /pacmanfx /roulette /weather /glitch /typo /selfdestruct /walk /3dwalk /backrooms\n"
    "/fire /matrix /rocket /spinner\n\n"
    "<b>🎲 Развлечения:</b>\n"
    "/coin /dice /roll 100 /8ball вопрос\n"
    "/choose a | b | c /rps камень /reverse текст /color текст\n"
    "/joke /fact /quote /slot /rate текст /love Аня Боря /split A B C D\n"
    "/quiz — викторина с кнопками (+10 XP за верный ответ)\n\n"
    "<b>🔤 Текст-трансформеры:</b>\n"
    "/morse текст /unmorse код — азбука Морзе\n"
    "/roman 2026 /unroman XXI — римские числа\n"
    "/binary текст /unbinary 0100... — двоичный код\n"
    "/leet текст /mock текст /clap текст /flip текст /spread текст\n"
    "/md5 текст /time Москва\n\n"
    "<b>🧰 Полезное:</b>\n"
    "/calc 2+2*10 /password 16 /uuid /sha256 текст\n"
    "/base64 текст /unbase64 ...\n"
    "/poll Вопрос | a | b /remind 5 купить хлеб /countdown 3\n"
    "/ai вопрос /aiimage картинка\n"
    "/gif 5 /speed 2 /rvideo /sticker /shakalimg /asciiimg /meme top|bottom\n\n"
    "<b>ℹ️ Инфо:</b>\n"
    "/id /ping /uptime /tools /commands /help\n"
    "/dev — консоль разработчика (только для владельца бота)\n"
    "/cancel — отменить ожидание текста для эффекта\n\n"
    "💡 Всё то же есть кнопками: /games → «Эффекты», «Развлечения», «Инструменты».\n\n"
    "🌐 Сайт со счётчиком: https://mysupergame2026-bot.onrender.com"
)

MENU_TEXT = "🎮 <b>Выбери игру:</b>\nЕсть и 2D, и 3D!"


def menu_keyboard():
    return kb([
        [btn("🌀 Лабиринт", "game:maze"), btn("🐌 Улитки", "game:snail")],
        [btn("🎯 Реакция", "game:react"), btn("🐍 Змейка", "game:snake")],
        [btn("⭕ Крестики-нолики", "game:ttt"), btn("🎮 Пакман", "game:pacman")],
        [btn("🔤 Виселица", "game:hangman"), btn("💣 Сапёр", "game:mines"), btn("2️⃣ 2048", "game:g2048")],
        [btn("🕵️ Шпион", "game:spyfall")],
        [btn("🌍 360° Угадай страну", "geostart")],
        [btn("── 3D игры ──", "noop")],
        [btn("🕹 3D Тоннель", "game:tunnel"), btn("🏎 3D Гонка", "game:race")],
        [btn("👁 3D Лабиринт", "game:maze3d")],
        [btn("✨ Эффекты", "effectsmenu"), btn("🎲 Развлечения", "funmenu")],
        [btn("👥 Дуэль с другом в личке (1 на 1)", "duelmenu")],
        [btn("🛠 Инструменты чата", "toolsmenu"), btn("📜 Все команды", "allcmds")],
        [btn("⌨️ Кнопочный режим", "btnmode")],
    ])


def effects_keyboard():
    return kb([
        [btn("❤️ Сердце", "fx:heart"), btn("🔥 Огонь", "fx:fire"), btn("🔢 Матрица", "fx:matrix")],
        [btn("🚀 Ракета", "fx:rocket"), btn("⏳ Спиннер", "fx:spinner")],
        [btn("✨ Анимация", "fxp:anim"), btn("🖨 Печать", "fxp:type"), btn("💥 Взлом", "fxp:hack")],
        [btn("🌈 Радуга", "fxp:rainbow"), btn("🎰 Рулетка", "fxp:roulette"), btn("💣 Бум", "fxp:selfdestruct")],
        [btn("🔊 Озвучить текст", "fxp:voice"), btn("🎤 Своим голосом", "myvoicemenu")],
        [btn("🧱 Блочный текст", "fxp:blocktext"), btn("✨ Зачарованный", "fxp:enchant"),
         btn("🧊 3D-текст", "fxp:3dtext")],
        [btn("⛏️ Шрифт Майнкрафт", "fxp:mcfont")],
        [btn("🦧 Шакал видео", "shakalmenu"), btn("🖼 Шакал фото", "shakalimgmenu")],
        [btn("🔉 Шакал аудио", "audiomenu")],
        [btn("☢️ Ядерка", "fx:nuke")],
        [btn("🎬 Видео из фото с озвучкой", "slideshowmenu")],
        [btn("🤖 Сгенерировать видео", "aivideomenu"), btn("🖼 Оживить фото", "animatemenu")],
        [btn("◀️ В меню", "menu")],
    ])


def fun_keyboard():
    return kb([
        [btn("🪙 Монетка", "fun:coin"), btn("🎲 Кубик", "fun:dice"), btn("🎯 1–100", "fun:roll")],
        [btn("🎰 Слот", "fun:slot"), btn("😂 Шутка", "fun:joke"), btn("🧠 Факт", "fun:fact")],
        [btn("💬 Цитата", "fun:quote"), btn("🏓 Пинг", "fun:ping")],
        [btn("🤫 Правда", "fun:truth"), btn("😈 Действие", "fun:dare"), btn("🧩 Загадка", "fun:riddle")],
        [btn("🏆 Топ игроков", "fun:top"), btn("🎁 Ежедневно", "fun:daily")],
        [btn("🧠 Викторина", "fun:quiz")],
        [btn("🧭 Квест от нейросети", "fun:quest")],
        [btn("🤖 Нейросеть", "fxp:ai"), btn("🎨 Картинка (ИИ)", "fxp:aiimage")],
        [btn("◀️ В меню", "menu")],
    ])


BTN_GAMES, BTN_EFFECTS, BTN_FUN, BTN_TOOLS = "🎮 Игры", "✨ Эффекты", "🎲 Развлечения", "🛠 Инструменты"
BTN_CMDS, BTN_DUEL, BTN_DEV, BTN_OFF = "📜 Все команды", "👥 Дуэль", "👨‍💻 Разработчик", "🔕 Выключить кнопки"
BUTTON_LABELS = {BTN_GAMES, BTN_EFFECTS, BTN_FUN, BTN_TOOLS, BTN_CMDS, BTN_DUEL, BTN_DEV, BTN_OFF}


def main_reply_keyboard(uid):
    rows = [[{"text": BTN_GAMES}, {"text": BTN_EFFECTS}],
            [{"text": BTN_FUN}, {"text": BTN_TOOLS}],
            [{"text": BTN_DUEL}, {"text": BTN_CMDS}]]
    if is_dev(uid):
        rows.append([{"text": BTN_DEV}])
    rows.append([{"text": BTN_OFF}])
    return {"keyboard": rows, "resize_keyboard": True, "is_persistent": True}


def send_button_mode(chat_id, uid, business=None):
    button_mode.add((chat_id, uid))
    return send_message(chat_id, "⌨️ Кнопочный режим включён: всё меню — кнопками внизу, команды не нужны.",
                        kb=main_reply_keyboard(uid), business=business)


def turn_off_buttons(chat_id, uid, business=None):
    button_mode.discard((chat_id, uid))
    return send_message(chat_id, "🔕 Кнопочный режим выключен. Вернуть: /buttons",
                        kb={"remove_keyboard": True}, business=business)


def handle_button_text(text, chat_id, uid, name, business=None):
    """Persistent-keyboard taps (and the same words typed) open the same menus."""
    if text not in BUTTON_LABELS:
        return False
    if text == BTN_OFF:
        turn_off_buttons(chat_id, uid, business=business)
    elif text == BTN_GAMES:
        send_message(chat_id, MENU_TEXT, menu_keyboard(), business=business)
    elif text == BTN_EFFECTS:
        send_message(chat_id, "✨ <b>Эффекты</b>", effects_keyboard(), business=business)
    elif text == BTN_FUN:
        send_message(chat_id, "🎲 <b>Развлечения</b>", fun_keyboard(), business=business)
    elif text == BTN_TOOLS:
        send_message(chat_id, TOOLS_TEXT, tools_keyboard(), business=business)
    elif text == BTN_CMDS:
        send_message(chat_id, ALL_COMMANDS_TEXT, business=business)
    elif text == BTN_DUEL:
        if business or chat_id > 0:
            send_message(chat_id, DUEL_TEXT, duel_menu_keyboard(), business=business)
        else:
            send_message(chat_id, "👥 Дуэль — только в личке с ботом: открой его и нажми /duo")
    elif text == BTN_DEV:
        if business:  # the dev panel belongs in the bot's own private chat
            return True
        if is_dev(uid):
            handle_dev_command("dev", "", "/dev", chat_id, uid, name)
    return True


def tools_keyboard():
    return kb([
        [btn("ℹ️ Мой ID", "tool:id"), btn("🏓 Пинг", "tool:ping"), btn("⏱ Аптайм", "tool:uptime")],
        [btn("🔊 Озвучить текст", "fxp:voice")],
        [btn("🧹 Антиспам вкл/выкл", "tool:antispam"), btn("🤬 Мат вкл/выкл", "tool:mat")],
        [btn("🧹 Очистить чат", "tool:clear"), btn("👊 Наказания кнопками", "tool:punish")],
        [btn("🤖 Подключить в переписках", "tool:secretary")],
        [btn("📜 Все команды", "allcmds")],
    ])


TOOLS_TEXT = (
    "<b>🛠 Инструменты чата</b>\n\n"
    "<b>🛡 Модерация</b> (в группе, где бот админ):\n"
    "<code>/mute 10</code> — мут на 10 мин (ответь на сообщение; без числа = 10)\n"
    "<code>/supermute</code> — супер-мут на сутки: каждое слово удаляется\n"
    "<code>/unmute</code> — снять мут\n"
    "<code>/muted</code> — кто сейчас в муте\n"
    "<code>/blackhole 7д</code> (или /дыра) — 🕳 ЧЁРНАЯ ДЫРА: эпичная анимация + супермут на неделю (длительность: 30м, 2ч, 1д, 1н)\n"
    "<code>/lockdown 10</code> / <code>/unlock</code> (или /muteall) — 🔒 закрыть чат: писать смогут только админы, автооткрытие через N мин\n"
    "<code>/mutelog 10</code> — 📜 журнал модерации: кто кого мутил, ядерки, отражения\n"
    "⏱ Длительности везде: <code>10</code> (мин), <code>30с</code>, <code>30м</code>, <code>2ч</code>, <code>1ч30м</code>, <code>1д</code>, <code>1н</code> — в /mute, /supermute, /nuke, /blackhole\n"
    "<code>/ban</code> — 🚫 забанить ответом: навсегда (<code>/ban</code>) или на время (<code>/ban 2ч</code>, <code>/ban 1д</code>); в переписках бан <b>удаляет все сообщения</b> нарушителя\n"
    "<code>/unban</code> — разбанить ответом на сообщение или <code>/unban 123456789</code> (в переписках тоже)\n"
    "<code>/kick</code> — кик из группы\n"
    "<code>/punish</code> — 👊 панель наказаний кнопками: мут 10 мин / 1 час / 1 день, чёрная дыра, ядерка, кик, размутить (ответь на сообщение)\n"
    "<code>/del</code> — удалить сообщение\n"
    "<code>/pin</code> / <code>/unpin</code>\n\n"
    "<b>💣 Спам и порядок:</b>\n"
    "<code>/spam 5 текст</code> — повторить 1–100 раз (или ответь на сообщение)\n"
    "<code>/spamstop</code> — остановить спам\n"
    "<code>/antispam on|off</code> — автоудаление спама в группе\n"
    "<code>/mat on|off</code> — удалять мат\n"
    "<code>/matnice on|off</code> — добрая замена мата\n"
    "<code>/antimute</code> / <code>/antimute off</code> / <code>/antimute list</code> — защита от мута\n"
    "<code>/s_m_e_r_t</code> — ☠️ С.М.Е.Р.Т.: щит + автоантимут + возврат удалённых сообщений владельца (также /с.м.е.р.т)\n"
    "<code>/slow 10</code> / <code>/slow off</code> — медленный режим группы\n"
    "<code>/welcome Привет, {name}! Добро пожаловать в {chat}</code> / <code>/welcome off</code> — приветствие новичков в группе\n\n"
    "<b>✨ Эффекты:</b>\n"
    "<code>/anim текст</code> — анимированный текст\n"
    "<code>/voice текст</code> — озвучить текст (10 голосов: /voices)\n"
    "<code>/voice_spongebob /voice_patrick /voice_squidward</code>\n"
    "<code>/voice_robot /voice_grandpa /voice_kid</code> — голоса персонажей\n"
    "<code>/myvoice deep</code> — обработать своё голосовое (deep/chipmunk/robot/echo)\n"
    "<code>/shakal</code> — «шакал» для видео: пришли видео и выбери уровень кнопкой (1–10)\n"
    "<code>/shakalimg 10</code> — «шакал» для фото, уровень 1–10 (10 — полная каша ☢️)\n"
    "<code>/nuke</code> — ядерная анимация + автоматический супермут (по умолчанию 10 мин)\n"
    "💥 Обычный ответ разработчика на чужое сообщение — тоже автоматически ядерка + супермут автору\n"
    "<code>/hack текст</code> — «взлом»: символы превращаются в текст\n"
    "<code>/magic текст</code> — магия из сердца\n"
    "<code>/loading текст</code> — загрузка с прогресс-баром\n"
    "<code>/wave текст</code> <code>/spoiler текст</code> <code>/magnet текст</code>\n"
    "<code>/pacmanfx текст</code> <code>/roulette текст</code> <code>/weather текст</code>\n"
    "<code>/glitch текст</code> <code>/typo текст</code> <code>/selfdestruct текст</code>\n"
    "<code>/walk текст</code> / <code>/3dwalk текст</code> — прогулка туда-сюда\n"
    "<code>/backrooms текст</code> — прогулка в бэкрумсе\n"
    "<code>/type текст</code> — анимация печатания\n"
    "<code>/heart</code> — разноцветное сердце\n"
    "<code>/rainbow текст</code> — радужный текст\n\n"
    "<b>🎲 Развлечения:</b>\n"
    "<code>/coin</code> <code>/dice</code> <code>/roll 100</code> <code>/8ball вопрос</code>\n"
    "<code>/choose a | b | c</code> <code>/rps камень</code> <code>/reverse текст</code> <code>/color текст</code>\n"
    "<code>/joke</code> <code>/fact</code> <code>/quote</code> <code>/slot</code>\n"
    "<code>/rate текст</code> <code>/love Аня Боря</code> <code>/split A B C D</code>\n"
    "<code>/quiz</code> — викторина с кнопками (+10 XP за верный ответ)\n"
    "<code>/morse текст</code> <code>/unmorse код</code> <code>/roman 2026</code> <code>/unroman XXI</code>\n"
    "<code>/binary текст</code> <code>/unbinary 0100...</code> <code>/leet текст</code> <code>/mock текст</code>\n"
    "<code>/clap текст</code> <code>/flip текст</code> <code>/spread текст</code> <code>/md5 текст</code> <code>/time Москва</code>\n\n"
    "<b>🧰 Полезное:</b>\n"
    "<code>/calc 2+2*10</code> <code>/password 16</code> <code>/uuid</code>\n"
    "<code>/sha256 текст</code> <code>/base64 текст</code> <code>/unbase64 ...</code>\n"
    "<code>/poll Вопрос | a | b</code> <code>/remind 5 купить хлеб</code>\n"
    "<code>/ai вопрос</code> <code>/aiimage картинка</code>\n"
    "<code>/gif 5</code> <code>/speed 2</code> <code>/rvideo</code> <code>/sticker</code> <code>/meme top|bottom</code>\n"
    "<code>/countdown 3</code>\n\n"
    "<b>ℹ️ Инфо:</b>\n"
    "<code>/id</code> <code>/ping</code> <code>/uptime</code>\n\n"
    "Про чат-автоматизацию: Syntra работает через настройку Telegram «Автоматизация чатов», "
    "где ты сам даёшь боту доступ к перепискам. Наш бот чужие чаты не читает: "
    "модерация работает в группах, где он админ."
)


DUEL_TEXT = ("👥 <b>Дуэль с другом в личке:</b>\nВыбери игру — бот даст ссылку. "
             "Отправь её другу: он нажмёт, зайдёт в бот, и игра начнётся одновременно в обоих чатах. "
             "Кнопки каждый жмёт у себя!")


def duel_menu_keyboard():
    return kb([
        [btn("🌀 Лабиринт 1 на 1", "duelgame:maze"), btn("🐌 Улитки 1 на 1", "duelgame:snail")],
        [btn("🎯 Реакция 1 на 1", "duelgame:react"), btn("🐍 Змейка 1 на 1", "duelgame:snake")],
        [btn("⭕ Крестики-нолики 1 на 1", "duelgame:ttt"), btn("🎮 Пакман 1 на 1", "duelgame:pacman")],
        [btn("🔤 Виселица 1 на 1", "duelgame:hangman"), btn("💣 Сапёр 1 на 1", "duelgame:mines"),
         btn("2048: 1 на 1", "duelgame:g2048")],
        [btn("🕹 3D Тоннель 1 на 1", "duelgame:tunnel"), btn("🏎 3D Гонка 1 на 1", "duelgame:race")],
        [btn("👁 3D Лабиринт 1 на 1", "duelgame:maze3d")],
    ])


CMD_TO_GAME = {
    "maze": "maze", "snail": "snail", "react": "react", "snake": "snake",
    "ttt": "ttt", "pacman": "pacman", "hangman": "hangman", "mines": "mines", "spyfall": "spyfall",
    "g2048": "g2048", "ascii3d": "tunnel", "tunnel": "tunnel",
    "race": "race", "maze3d": "maze3d",
}


# ---------------------------------------------------------------- chat tools

FULL_PERMS = {"can_send_messages": True, "can_send_media_messages": True,
              "can_send_polls": True, "can_send_other_messages": True,
              "can_add_web_page_previews": True, "can_invite_users": True}


_anon_owner_cache = {}  # chat_id -> (bool, expires_at)


def anonymous_is_owner(chat_id):
    """True when this chat's creator is the bot owner posting anonymously."""
    if not DEV_ID or not chat_id or chat_id > 0:
        return False
    cached = _anon_owner_cache.get(chat_id)
    if cached and cached[1] > time.time():
        return cached[0]
    res = False
    for a in api_call("getChatAdministrators", {"chat_id": chat_id}) or []:
        if (a.get("status") == "creator" and a.get("is_anonymous")
                and (a.get("user") or {}).get("id") == DEV_ID):
            res = True
            break
    _anon_owner_cache[chat_id] = (res, time.time() + 300)
    return res


def reply_target(msg):
    rt = msg.get("reply_to_message") or {}
    who = rt.get("from") or {}
    if who.get("id") == 1087968824 and anonymous_is_owner((msg.get("chat") or {}).get("id")):
        return DEV_ID, "👑 Владелец"
    if who.get("username"):
        return who.get("id"), "@" + who["username"]
    return who.get("id"), (who.get("first_name") or "пользователь")


def is_chat_admin(chat_id, uid):
    if chat_id > 0:  # private chat: you own it
        return True
    if uid == DEV_ID:  # bot owner is always admin (creator) of its chats
        return True
    if uid == 1087968824:  # anonymous admin of this group
        return True
    m = api_call("getChatMember", {"chat_id": chat_id, "user_id": uid})
    return bool(m) and m.get("status") in ("administrator", "creator")


def bot_rights_problem(chat_id):
    """Why mute/delete would fail for the bot in this chat (None = all good)."""
    if not BOT_ID or chat_id > 0:
        return None
    me = api_call("getChatMember", {"chat_id": chat_id, "user_id": BOT_ID})
    if not me:
        return "не могу проверить свои права в этой группе"
    if me.get("status") not in ("administrator", "creator"):
        return "бот не админ в этой группе"
    problems = []
    if not me.get("can_restrict_members"):
        problems.append("нет права «Ограничивать участников»")
    if not me.get("can_delete_messages"):
        problems.append("нет права «Удалять сообщения»")
    return ", ".join(problems) or None


def clamp_count(value, default=5, lo=1, hi=100):
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(n, hi))


def spam_worker(chat_id, n, content, stop, delay, business=None, pack=1):
    """Send n copies; groups allow ~20 bot messages/min so there they are
    packed several copies per message instead of one message each."""
    sent = 0
    body_one = html.escape(content)
    while sent < n:
        if stop.is_set():
            break
        chunk = min(pack, n - sent)
        body = "\n".join([body_one] * chunk)
        res = send_message(chat_id, body, business=business)
        if res is False:  # flood control: slow down and retry once
            time.sleep(3)
            if stop.is_set():
                break
            send_message(chat_id, body, business=business)
        sent += chunk
        time.sleep(delay)


def antispam_check(msg, chat_id, uid, name, text):
    """Delete spam when anti-spam is on. Returns True if the message was handled."""
    if not antispam.get(chat_id) or not text or text.startswith("/"):
        return False
    now = time.time()
    key = (chat_id, uid)
    hist = recent_msgs.setdefault(key, [])
    hist.append((now, text))
    hist[:] = [(t, tx) for t, tx in hist if now - t < 8]
    same = sum(1 for _, tx in hist if tx == text)
    if len(hist) < 6 and same < 3:
        return False
    if is_chat_admin(chat_id, uid):  # never touch admins' messages
        hist.clear()
        return False
    api_call("deleteMessage", {"chat_id": chat_id, "message_id": msg.get("message_id")})
    if now - antispam_warned.get(key, 0) > 30:
        antispam_warned[key] = now
        send_message(chat_id, "🧹 Антиспам: %s, хватит спамить." % html.escape(name))
    return True


MAT_PATTERNS = ["ху[йяеё]", "пизд", "залуп", "мудак", "мудил", "пидор", "шлюх",
                "долбо[её]б", "бля", "сук[аи]",
                r"(?<![а-яё])еб[аеиу]", r"(?<![а-яё])ебл"]
LEET = {"0": "о", "1": "и", "3": "з", "4": "а", "@": "а", "$": "с", "ё": "е"}


def has_mat(text):
    t = text.lower()
    for ch, rep in LEET.items():
        t = t.replace(ch, rep)
    return any(re.search(p, t) for p in MAT_PATTERNS)


NICE_PHRASES = ["твоя мама хорошая", "солнышко", "ромашка", "обнимаю",
                "ты классный", "мир и любовь", "конфетка"]


def nice_text(text):
    """Same text with every bad word swapped for something kind."""
    out = []
    for part in re.split(r"(\s+)", text):
        if part.strip() and has_mat(part):
            m = re.match(r"^(.*?)([.,!?;:…]*)$", part)
            tail = m.group(2) if m else ""
            out.append(random.choice(NICE_PHRASES) + tail)
        else:
            out.append(part)
    return "".join(out)


def mat_check(msg, chat_id, uid, name, text):
    """Delete messages with profanity when the chat's mat filter is on."""
    if not mat_filter.get(chat_id) or not text or text.startswith("/"):
        return False
    if not has_mat(text):
        return False
    if chat_id < 0 and is_chat_admin(chat_id, uid):  # group admins are exempt
        return False
    api_call("deleteMessage", {"chat_id": chat_id, "message_id": msg.get("message_id")})
    now = time.time()
    if now - mat_warned.get((chat_id, uid), 0) > 30:
        mat_warned[(chat_id, uid)] = now
        send_message(chat_id, "🤬 %s, мат здесь под запретом." % html.escape(name))
    return True


def anim_frames(text):
    """Frames for the animated-text effect: a bold window sweeps the text."""
    n = len(text)
    width = max(2, min(4, n))
    frames = []
    for i in range(width, n + width + 1):
        start = i - width
        out = []
        for j, ch in enumerate(text):
            esc = html.escape(ch)
            out.append("<b>%s</b>" % esc if start <= j < i else esc)
        frames.append("".join(out))
    return frames


def play_animation(chat_id, text, business=None):
    frames = anim_frames(text)
    if len(frames) > 10:
        step = len(frames) / 10.0
        frames = [frames[int(k * step)] for k in range(10)]
    res = send_message(chat_id, frames[0], business=business)
    if not res or not res.get("message_id"):
        return
    mid = res["message_id"]
    for f in frames[1:]:
        time.sleep(0.9)
        edit_message(chat_id, mid, f, business=business)


def typing_frames(text, max_frames=12):
    """Typewriter effect: growing prefix of the text + a block cursor ▒."""
    n = len(text)
    step = max(1, n // max_frames)
    frames = [html.escape(text[:i]) + "▒" for i in range(step, n, step)]
    frames.append(html.escape(text))
    return frames


def play_typing(chat_id, text, business=None):
    frames = typing_frames(text)
    res = send_message(chat_id, frames[0], business=business)
    if not res or not res.get("message_id"):
        return
    mid = res["message_id"]
    for f in frames[1:]:
        time.sleep(0.6)
        edit_message(chat_id, mid, f, business=business)


def ffmpeg_exe():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def replied_video(msg):
    rt = msg.get("reply_to_message") or {}
    for key in ("video", "video_note", "animation", "document"):
        obj = rt.get(key) or {}
        if obj.get("file_id"):
            return obj
    return None


def message_media(msg):
    """Video attached to this very message (e.g. /shakal in the caption)."""
    for key in ("video", "video_note", "animation", "document"):
        obj = msg.get(key) or {}
        if obj.get("file_id"):
            return obj
    return None


def remember_media(chat_id, msg):
    media = message_media(msg)
    if media and chat_id:
        recent_media[chat_id] = (dict(media), time.time())
        save_shakal_state()
    sizes = msg.get("photo") or []
    if sizes and chat_id:
        recent_photo[chat_id] = (dict(sizes[-1]), time.time())
    aud = message_audio(msg)
    if aud and chat_id:
        recent_audio[chat_id] = (dict(aud), time.time())
    return media


def _audio_from(src):
    for key in ("voice", "audio"):
        obj = src.get(key) or {}
        if obj.get("file_id"):
            return obj
    doc = src.get("document") or {}
    name = (doc.get("file_name") or "").lower()
    if doc.get("file_id") and ((doc.get("mime_type") or "").startswith("audio/")
                               or name.endswith((".mp3", ".ogg", ".opus", ".wav", ".m4a"))):
        return doc
    return None


def message_audio(msg):
    return _audio_from(msg)


def find_audio(msg, chat_id):
    media = _audio_from(msg.get("reply_to_message") or {}) or _audio_from(msg)
    if media:
        return media
    item = recent_audio.get(chat_id)
    return item[0] if item and time.time() - item[1] < 600 else None


def audio_params(level):
    level = max(1, min(int(level), 6))
    return {1: (64, 3000, 16000), 2: (48, 2400, 11025), 3: (32, 1800, 8000),
            4: (24, 1400, 8000), 5: (16, 1000, 8000), 6: (12, 800, 8000)}[level]


def audio_shakal_filter(level):
    _br, lowpass, sr = audio_params(level)
    chain = ""
    if level >= 5:  # pitch down for extra mush
        chain += "asetrate=%d,aresample=%d," % (int(sr * 0.9), sr)
    return chain + "lowpass=f=%d,aresample=%d" % (lowpass, sr)


def audio_keyboard():
    return kb([
        [btn("1 😀", "audiolvl:1"), btn("2 🙂", "audiolvl:2"), btn("3 🦧", "audiolvl:3")],
        [btn("4 😵", "audiolvl:4"), btn("5 ☠️", "audiolvl:5"), btn("6 🏚 Бункер", "audiolvl:6")],
    ])


def pending_audio_fresh(chat_id):
    item = pending_audio.get(chat_id)
    if item and time.time() - item["ts"] < 600:
        return item
    pending_audio.pop(chat_id, None)
    return None


def launch_audio(chat_id, media, level, business=None):
    pending_audio[chat_id] = {"media": media, "level": level, "ts": time.time(), "started": level}
    threading.Thread(target=process_audio_shakal, args=(chat_id, media, level, business),
                     daemon=True).start()


def start_audio_command(chat_id, msg, arg, business=None):
    level = clamp_count(arg, default=3, lo=1, hi=6) if (arg or "").isdigit() else None
    media = find_audio(msg, chat_id)
    if media and level is not None:
        launch_audio(chat_id, media, level, business)
        return
    pending_audio[chat_id] = {"media": media, "level": level, "ts": time.time(), "started": None}
    if media:
        send_message(chat_id, "🔊 Аудио нашёл. Выбери уровень шакала:", audio_keyboard(),
                     business=business)
    else:
        hint = " (уровень %d выбран)" % level if level else ""
        send_message(chat_id, "🔊 Пришли аудио или голосовое следующим сообщением%s." % hint,
                     business=business)


def take_pending_audio(chat_id, msg, business=None):
    item = pending_audio_fresh(chat_id)
    media = message_audio(msg)
    if not item or not media:
        return False
    item["media"] = media
    item["ts"] = time.time()
    item["started"] = None
    if item.get("level") is not None:
        launch_audio(chat_id, media, item["level"], business)
    else:
        send_message(chat_id, "🔊 Аудио получил. Выбери уровень шакала:", audio_keyboard(),
                     business=business)
    return True


def process_audio_shakal(chat_id, media, level, business=None):
    exe = ffmpeg_exe()
    if not exe:
        send_message(chat_id, "🔊 ffmpeg не найден на сервере.", business=business)
        return
    if (media.get("file_size") or 0) > 20_000_000:
        send_message(chat_id, "🔊 Файл больше 20 МБ — бот такое не скачает.", business=business)
        return
    status = send_message(chat_id, "🔊 Шакалю аудио…", business=business)
    status_mid = status.get("message_id") if status else None

    def fail(text):
        if status_mid:
            edit_message(chat_id, status_mid, text, business=business)
        else:
            send_message(chat_id, text, business=business)

    tmp = tempfile.mkdtemp(prefix="audshak_")
    try:
        inp = download_telegram_media(media, tmp, "in.audio")
        if not inp:
            fail("🔊 Не смог скачать аудио.")
            return
        bitrate, _lp, _sr = audio_params(level)
        outp = os.path.join(tmp, "shakal.mp3")
        proc = subprocess.run(
            [exe, "-y", "-i", inp, "-vn", "-filter:a", audio_shakal_filter(level),
             "-ac", "1", "-c:a", "libmp3lame", "-b:a", "%dk" % bitrate, outp],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
        if proc.returncode != 0 or not os.path.exists(outp):
            print("[audshak] ffmpeg:", proc.stderr.decode(errors="ignore")[-500:])
            fail("🔊 Не вышло обработать это аудио.")
            return
        if send_audio_file(chat_id, outp, title="🦧 Шакал аудио x%d" % level, business=business):
            if status_mid:
                if business:
                    api_call("deleteBusinessMessages",
                             {"business_connection_id": business, "message_ids": [status_mid]})
                else:
                    delete_message(chat_id, status_mid)
        else:
            fail("🔊 Не смог отправить готовое аудио.")
    except Exception as e:
        print("[audshak]", e)
        fail("🔊 Ошибка обработки аудио.")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def launch_shakal(chat_id, media, level, business=None):
    pending_shakal[chat_id] = {"media": media, "level": level,
                               "ts": time.time(), "started": level}
    save_shakal_state()
    threading.Thread(target=process_shakal, args=(chat_id, media, level, business),
                     daemon=True).start()


def shakal_media(msg, chat_id):
    """Reply first, then the video itself, then the last video seen here."""
    media = replied_video(msg) or message_media(msg)
    if media:
        return media
    item = recent_media.get(chat_id)
    if item and time.time() - item[1] < 600:
        return item[0]
    return None


def shakal_keyboard():
    return kb([
        [btn("1 😀", "shakal_lvl:1"), btn("2 🙂", "shakal_lvl:2"), btn("3 🦧", "shakal_lvl:3")],
        [btn("4 😵", "shakal_lvl:4"), btn("5 ☠️", "shakal_lvl:5"),
         btn("6 🏚 Бункер", "shakal_lvl:6")],
        [btn("7 😱", "shakal_lvl:7"), btn("8 💀", "shakal_lvl:8"),
         btn("9 🦠", "shakal_lvl:9")],
        [btn("10 ☢️ Апокалипсис", "shakal_lvl:10")],
    ])


def pending_shakal_fresh(chat_id):
    item = pending_shakal.get(chat_id)
    if item and time.time() - item["ts"] < 600:
        return item
    pending_shakal.pop(chat_id, None)
    return None


def start_shakal_command(chat_id, msg, arg, business=None):
    """Interactive flow: /shakal -> send a video -> pick a level with buttons
    (a level given right away, e.g. /shakal 5 on a reply, skips the buttons)."""
    level = clamp_count(arg, default=3, lo=1, hi=10) if (arg or "").isdigit() else None
    media = shakal_media(msg, chat_id)
    if media and level is not None:
        launch_shakal(chat_id, media, level, business)
        return
    pending_shakal[chat_id] = {"media": media, "level": level, "ts": time.time(), "started": None}
    save_shakal_state()
    if media:
        send_message(chat_id, "🦧 Видео нашёл. Выбери уровень шакала:", shakal_keyboard(),
                     business=business)
    else:
        hint = " (уровень %d выбран)" % level if level else ""
        send_message(chat_id, "🦧 Пришли видео следующим сообщением%s." % hint, business=business)


def take_shakal_video(chat_id, msg, business=None):
    """A video arrived while /shakal is waiting for one."""
    item = pending_shakal_fresh(chat_id)
    media = message_media(msg)
    if not item or not media:
        return False
    item["media"] = media
    item["ts"] = time.time()
    item["started"] = None
    save_shakal_state()
    if item.get("level") is not None:
        launch_shakal(chat_id, media, item["level"], business)
    else:
        send_message(chat_id, "🦧 Видео получил. Выбери уровень шакала:", shakal_keyboard(),
                     business=business)
    return True


def shakalimg_keyboard():
    return kb([
        [btn("1 😀", "shakalimg_lvl:1"), btn("2 🙂", "shakalimg_lvl:2"), btn("3 🦧", "shakalimg_lvl:3")],
        [btn("4 😵", "shakalimg_lvl:4"), btn("5 ☠️", "shakalimg_lvl:5"),
         btn("6 🏚 Бункер", "shakalimg_lvl:6")],
        [btn("7 😱", "shakalimg_lvl:7"), btn("8 💀", "shakalimg_lvl:8"),
         btn("9 🦠", "shakalimg_lvl:9")],
        [btn("10 ☢️ Апокалипсис", "shakalimg_lvl:10")],
    ])


def message_photo(msg):
    """The photo attached to this very message (or a photo sent as a file)."""
    sizes = msg.get("photo") or []
    if sizes:
        return sizes[-1]
    doc = msg.get("document") or {}
    return doc if _is_image_doc(doc) else None


def pending_shakalimg_fresh(chat_id):
    item = pending_shakalimg.get(chat_id)
    if item and time.time() - item["ts"] < 600:
        return item
    pending_shakalimg.pop(chat_id, None)
    return None


def launch_shakalimg(chat_id, msg, media, level, business=None):
    pending_shakalimg[chat_id] = {"media": media, "level": level,
                                  "ts": time.time(), "started": True}
    if media:
        recent_photo[chat_id] = (media, time.time())
    threading.Thread(target=process_media_transform,
                     args=(chat_id, msg, "shakalimg", str(level), business),
                     daemon=True).start()


def start_shakalimg_command(chat_id, msg, arg, business=None):
    """Interactive flow: /shakalimg -> photo -> pick a level with buttons
    (a level given right away, e.g. /shakalimg 10 on a reply, skips the buttons)."""
    level = clamp_count(arg, default=3, lo=1, hi=10) if (arg or "").isdigit() else None
    media = find_media(msg, chat_id, want_photo=True)
    if media and level is not None:
        launch_shakalimg(chat_id, msg, media, level, business)
        return
    pending_shakalimg[chat_id] = {"media": media, "level": level,
                                  "ts": time.time(), "started": False}
    if media:
        send_message(chat_id, "🦧 Фото нашёл. Выбери уровень шакала:", shakalimg_keyboard(),
                     business=business)
    else:
        hint = " (уровень %d выбран)" % level if level else ""
        send_message(chat_id, "🦧 Пришли фото следующим сообщением%s." % hint, business=business)


def take_shakal_photo(chat_id, msg, business=None):
    """A photo arrived while /shakalimg is waiting for one."""
    item = pending_shakalimg_fresh(chat_id)
    media = message_photo(msg)
    if not item or not media or item.get("started"):
        return False
    item["media"] = media
    item["ts"] = time.time()
    if item.get("level") is not None:
        launch_shakalimg(chat_id, msg, media, item["level"], business)
    else:
        send_message(chat_id, "🦧 Фото получил. Выбери уровень шакала:", shakalimg_keyboard(),
                     business=business)
    return True


def shakal_params(level):
    level = max(1, min(int(level), 10))
    return {1: (320, 12, 38), 2: (256, 10, 42), 3: (192, 8, 45),
            4: (128, 6, 48), 5: (96, 5, 51), 6: (80, 4, 51),
            7: (64, 3, 51), 8: (48, 2, 51), 9: (32, 2, 51),
            10: (24, 1, 51)}[level]  # ☢️ beyond bunker: total mush


def shakal_filter(level):
    level = max(1, min(int(level), 10))
    width, fps, _crf = shakal_params(level)
    base = ("fps=%d,scale=%d:-2:flags=neighbor,scale=iw*4:ih*4:flags=neighbor,"
            "eq=contrast=1.25:saturation=1.7:brightness=-0.03,"
            "noise=alls=45:allf=t" % (fps, width))
    extra = ""
    if level >= 6:  # 🏚 "bunker": sepia, dark vignette, extra mushy
        extra += ",hue=h=35:s=0.45,eq=brightness=-0.06:saturation=0.35,vignette=PI/4.5"
    if level >= 7:  # 😱 blur the pixel blocks into mush
        extra += ",gblur=sigma=1.5"
    if level >= 8:  # 💀 harsher colors + second noise pass
        extra += ",eq=contrast=1.6:saturation=2.2:brightness=-0.08,noise=alls=80:allf=t"
    if level >= 9:  # 🦠 pixelate again, even chunkier
        extra += ",scale=iw/2:ih/2:flags=neighbor,scale=iw*2:ih*2:flags=neighbor"
    if level >= 10:  # ☢️ apocalypse: alien hues, washed out, maximum mud
        extra += ",hue=h=120:s=0.8,eq=brightness=0.08:saturation=0.2,gblur=sigma=2"
    return base + extra + ",format=yuv420p"


def shakal_status(pct, label):
    pct = max(0, min(int(pct), 100))
    filled = int(pct / 10)
    bar = "█" * filled + "░" * (10 - filled)
    return "🦧 [%s] %d%%\n%s" % (bar, pct, label)


def encode_shakal(exe, inp, outp, level, simple=False):
    _w, _fps, crf = shakal_params(level)
    if simple:  # fallback: smaller, no upscale, no audio
        vfilter = "fps=8,scale=320:-2:flags=neighbor,noise=alls=30:allf=t,format=yuv420p"
        args = [exe, "-y", "-i", inp, "-vf", vfilter, "-an",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "42", outp]
    else:
        args = [exe, "-y", "-i", inp, "-vf", shakal_filter(level),
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", str(crf),
                "-c:a", "aac", "-b:a", "32k", "-movflags", "+faststart", outp]
    proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
    if proc.returncode != 0:
        print("[shakal] ffmpeg:", proc.stderr.decode(errors="ignore")[-500:])
        return False
    return os.path.exists(outp) and os.path.getsize(outp) > 0


def send_media_file(chat_id, path, field, caption="", business=None,
                    mime="video/mp4", filename="file.mp4", title=None, kb=None):
    """Multipart upload for sendVideo/sendAudio/sendPhoto/etc.

    Returns the new message_id on success, False on failure."""
    boundary = "----bot" + uuid.uuid4().hex
    parts = []
    fields = {"chat_id": str(chat_id)}
    if caption:
        fields["caption"] = caption
    if title:
        fields["title"] = title
    if business:
        fields["business_connection_id"] = business
    if kb:
        fields["reply_markup"] = json.dumps(kb)
    for k, v in fields.items():
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                      % (boundary, k, v)).encode())
    with open(path, "rb") as f:
        data = f.read()
    file_header = ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; "
                   "filename=\"%s\"\r\nContent-Type: %s\r\n\r\n"
                   % (boundary, field, filename, mime)).encode()
    parts.append(file_header + data + b"\r\n")
    parts.append(("--%s--\r\n" % boundary).encode())
    method = {"video": "sendVideo", "audio": "sendAudio", "photo": "sendPhoto",
              "animation": "sendAnimation", "sticker": "sendSticker"}.get(field, "sendVideo")
    req = urllib.request.Request(API + method, data=b"".join(parts), method="POST",
                                 headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            body = r.read().decode(errors="ignore")
            ok = r.status == 200 and '"ok":true' in body.replace(" ", "")
            if not ok:
                print("[media] %s rejected: %s" % (method, body[:400]))
                return False
            try:
                return json.loads(body)["result"]["message_id"]
            except Exception:
                return True
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode(errors="ignore")
        except Exception:
            detail = ""
        print("[media] %s HTTP %s: %s" % (method, e.code, detail[:400]))
        return False
    except Exception as e:
        print("[media] %s:" % method, e)
        return False


def send_video_file(chat_id, path, caption, business=None):
    return send_media_file(chat_id, path, "video", caption=caption, business=business,
                           mime="video/mp4", filename="shakal.mp4")


def send_audio_file(chat_id, path, title="", business=None):
    return send_media_file(chat_id, path, "audio", business=business,
                           mime="audio/mpeg", filename="voice.mp3", title=title or None)


VOICE_COMMANDS = ("voice", "tts", "ozvuchka", "voice_m", "voice_f", "voicem", "voicef",
                  "voice2", "voice3", "voice4", "voice5", "voice6", "voice7", "voice8", "voice9")

# cmd -> (edge voice, rate, pitch, label). Edge has only two native Russian
# voices, so the rest are timbre/tempo variants of them (+ Ukrainian ones).
VOICE_PRESETS = {
    "voice": ("ru-RU-SvetlanaNeural", "+0%", "+0Hz", "Светлана"),
    "voice_f": ("ru-RU-SvetlanaNeural", "+0%", "+0Hz", "Светлана"),
    "voice_m": ("ru-RU-DmitryNeural", "+0%", "+0Hz", "Дмитрий"),
    "voice2": ("ru-RU-SvetlanaNeural", "+10%", "+20Hz", "Светлана выше/быстрее"),
    "voice3": ("ru-RU-DmitryNeural", "-10%", "-5Hz", "Дмитрий глубокий"),
    "voice4": ("ru-RU-SvetlanaNeural", "-15%", "-5Hz", "Светлана спокойно"),
    "voice5": ("ru-RU-DmitryNeural", "+15%", "+10Hz", "Дмитрий бодрый"),
    "voice6": ("ru-RU-SvetlanaNeural", "+25%", "+25Hz", "Светлана писклявая"),
    "voice7": ("ru-RU-DmitryNeural", "-10%", "-10Hz", "Дмитрий эпичный"),
    "voice8": ("uk-UA-PolinaNeural", "+0%", "+0Hz", "Полина (укр.)"),
    "voice9": ("uk-UA-OstapNeural", "+0%", "+0Hz", "Остап (укр.)"),
}
VOICE_PRESETS["tts"] = VOICE_PRESETS["voice"]
VOICE_PRESETS["ozvuchka"] = VOICE_PRESETS["voice"]
VOICE_PRESETS["voicem"] = VOICE_PRESETS["voice_m"]
VOICE_PRESETS["voicef"] = VOICE_PRESETS["voice_f"]


def tts_params(cmd):
    return VOICE_PRESETS.get(cmd, VOICE_PRESETS["voice"])[:3]


def tts_voice_for(cmd):
    return tts_params(cmd)[0]


def voices_text():
    lines = ["🔊 <b>Голоса озвучки:</b>"]
    seen = set()
    for cmd in ("voice", "voice_m", "voice2", "voice3", "voice4", "voice5",
                "voice6", "voice7", "voice8", "voice9"):
        v, rate, pitch, label = VOICE_PRESETS[cmd]
        lines.append("• <code>/%s</code> %s (%s, %s, %s)" % (cmd, label, v, rate, pitch))
        seen.add(cmd)
    lines.append("\n🎭 <b>Персонажи</b> (похожие мультяшные голоса):")
    for c in CHAR_VOICES:
        lines.append("• <code>/voice_%s текст</code>" % c)
    lines.append("\n🎤 Своим голосом: ответь <code>/myvoice</code> на голосовое "
                 "(пресеты: deep, chipmunk, robot, echo).")
    return "\n".join(lines)


async def _edge_save(text, voice, path, rate="+0%", pitch="+0Hz"):
    import edge_tts
    await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).save(path)


def make_tts_audio(text, path, voice, rate="+0%", pitch="+0Hz"):
    """Edge TTS (neural voices), gTTS as fallback."""
    try:
        asyncio.run(_edge_save(text, voice, path, rate, pitch))
        if os.path.exists(path) and os.path.getsize(path) > 0:
            return True
    except Exception as e:
        print("[tts] edge-tts failed:", e)
    try:
        from gtts import gTTS
        gTTS(text=text, lang="ru").save(path)
        return os.path.exists(path) and os.path.getsize(path) > 0
    except Exception as e:
        print("[tts] gTTS failed:", e)
        return False


CHAR_VOICES = {  # character-style voices: base TTS + ffmpeg pitch/tempo shaping
    "spongebob": ("m", "aresample=44100,asetrate=44100*1.34,aresample=44100,atempo=0.75,"
                      "vibrato=f=5:d=0.22,highpass=f=120"),
    "patrick": ("m", "aresample=44100,asetrate=44100*0.78,aresample=44100,atempo=1.28,"
                    "lowpass=f=2800,acompressor=threshold=0.1:ratio=3"),
    "squidward": ("m", "aresample=44100,asetrate=44100*0.95,aresample=44100,atempo=1.05,"
                      "equalizer=f=1400:width_type=o:width=2:g=7,chorus=0.5:0.8:50:0.4:0.2:1"),
    "robot": ("m", "vibrato=f=22:d=0.5,chorus=0.5:0.9:55:0.4:0.25:2,lowpass=f=3000"),
    "grandpa": ("m", "aresample=44100,asetrate=44100*0.82,aresample=44100,atempo=1.22,"
                    "vibrato=f=6:d=0.5,lowpass=f=2800"),
    "kid": ("f", "aresample=44100,asetrate=44100*1.45,aresample=44100,atempo=0.69"),
    "wizard": ("f", "aresample=44100,asetrate=44100*1.18,aresample=44100,atempo=0.85,"
                   "equalizer=f=3000:width_type=o:width=2:g=4"),
    "hero": ("m", "aresample=44100,asetrate=44100*0.92,aresample=44100,atempo=1.09,"
                 "equalizer=f=200:width_type=o:width=1.5:g=5"),
    "villain": ("m", "aresample=44100,asetrate=44100*0.72,aresample=44100,atempo=1.39,"
                    "lowpass=f=2200,aecho=0.8:0.6:70:0.3"),
    "pirate": ("m", "aresample=44100,asetrate=44100*0.84,aresample=44100,atempo=1.19,"
                    "equalizer=f=150:width_type=o:width=2:g=6,lowpass=f=3200"),
    "princess": ("f", "aresample=44100,asetrate=44100*1.22,aresample=44100,atempo=0.82,"
                      "equalizer=f=4000:width_type=o:width=2:g=4"),
}
CHAR_NAMES = {"spongebob": "Спанч Боб", "patrick": "Патрик", "squidward": "Сквидвард",
              "robot": "робот", "grandpa": "дедушка", "kid": "ребёнок",
              "wizard": "юный волшебник", "hero": "герой", "villain": "злодей",
              "pirate": "пират", "princess": "принцесса"}
CHAR_KEYWORDS = [
    ("spongebob", ("спанч", "sponge", "губка боб")),
    ("patrick", ("патрик", "patrick")),
    ("squidward", ("сквидвард", "squidward")),
    ("robot", ("робот", "robot", "киборг", "терминатор")),
    ("grandpa", ("дед", "старик", "grandpa")),
    ("wizard", ("гарри", "harry", "поттер", "волшебник", "wizard", "маг", "чародей", "колдун")),
    ("hero", ("герой", "богатырь", "рыцарь", "супергерой", "hero")),
    ("villain", ("злодей", "злой", "voldemort", "волдеморт", "гоблин", "тролль", "монстр")),
    ("pirate", ("пират", "pirates", "капитан", "матрос", "корсар")),
    ("princess", ("принцесса", "королева", "фея", "русалка", "princess")),
    ("kid", ("ребёнок", "ребенок", "малыш", "kid", "мальчик", "девочка")),
]


def detect_character(text):
    """Pick a character voice from the description / narration text."""
    low = (text or "").lower()
    for key, words in CHAR_KEYWORDS:
        if any(w in low for w in words):
            return key
    return None


CHAR_VOICE_CMDS = {}
for _c in CHAR_VOICES:
    CHAR_VOICE_CMDS["voice_" + _c] = _c
    CHAR_VOICE_CMDS[_c] = _c


def make_character_tts(text, path, char):
    base, afilter = CHAR_VOICES[char]
    voice = "ru-RU-DmitryNeural" if base == "m" else "ru-RU-SvetlanaNeural"
    base_path = path + ".base.mp3"
    if not make_tts_audio(text, base_path, voice):
        return False
    exe = ffmpeg_exe()
    if not exe:
        return False
    proc = subprocess.run([exe, "-y", "-i", base_path, "-vn", "-filter:a", afilter,
                           "-c:a", "libmp3lame", "-b:a", "96k", path],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if proc.returncode != 0:
        print("[charvoice] ffmpeg:", proc.stderr.decode(errors="ignore")[-400:])
        return False
    return os.path.exists(path) and os.path.getsize(path) > 0


def make_any_tts(text, path, voice_key=None):
    if voice_key in CHAR_VOICES:
        return make_character_tts(text, path, voice_key)
    v, r, p = tts_params(voice_key or "voice")
    return make_tts_audio(text, path, v, r, p)


def parse_voice_prefix(text):
    """'voice:spongebob Привет' -> ('spongebob', 'Привет'); otherwise (None, text)."""
    m = re.match(r"voice:([a-z0-9_]+)\s+(.+)", (text or "").strip(), re.S)
    if m and (m.group(1) in CHAR_VOICES or m.group(1) in VOICE_PRESETS):
        return m.group(1), m.group(2).strip()
    return None, text


def process_voice(chat_id, text, voice="ru-RU-SvetlanaNeural", business=None,
                  rate="+0%", pitch="+0Hz", character=None):
    status = send_message(chat_id, "🔊 Озвучиваю текст…", business=business)
    tmp = tempfile.mkdtemp(prefix="tts_")
    path = os.path.join(tmp, "voice.mp3")
    try:
        ok = (make_character_tts(text, path, character) if character in CHAR_VOICES
              else make_tts_audio(text, path, voice, rate, pitch))
        if not ok:
            if status and status.get("message_id"):
                edit_message(chat_id, status["message_id"],
                             "🔊 Не смог озвучить текст.", business=business)
            else:
                send_message(chat_id, "🔊 Не смог озвучить текст.", business=business)
            return
        if send_audio_file(chat_id, path, title=text[:40], business=business):
            if status and status.get("message_id"):
                if business:
                    api_call("deleteBusinessMessages",
                             {"business_connection_id": business,
                              "message_ids": [status["message_id"]]})
                else:
                    delete_message(chat_id, status["message_id"])
        else:
            send_message(chat_id, "🔊 Не смог отправить аудио.", business=business)
    except Exception as e:
        print("[tts]", e)
        send_message(chat_id, "🔊 Ошибка озвучки.", business=business)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def ai_reply(prompt):
    """Free LLM via Pollinations (no key), DuckDuckGo instant answer as fallback."""
    payload = {"model": "openai", "messages": [
        {"role": "system", "content": "Ты дружелюбный помощник в Telegram-боте. Отвечай по-русски, кратко и по делу."},
        {"role": "user", "content": prompt}]}
    try:
        req = urllib.request.Request(
            "https://text.pollinations.ai/openai",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.loads(r.read().decode(errors="ignore"))
        content = data["choices"][0]["message"]["content"].strip()
        if content:
            return content
    except Exception as e:
        print("[ai] pollinations failed:", e)
    try:
        qs = urllib.parse.urlencode({"q": prompt, "format": "json", "no_html": 1})
        with urllib.request.urlopen("https://api.duckduckgo.com/?" + qs, timeout=30) as r:
            data = json.loads(r.read().decode(errors="ignore"))
        text = data.get("AbstractText") or data.get("Answer") or ""
        if not text and data.get("RelatedTopics"):
            text = data["RelatedTopics"][0].get("Text", "")
        if text:
            return text
    except Exception as e:
        print("[ai] duckduckgo failed:", e)
    return None


def process_ai(chat_id, prompt, business=None):
    status = send_message(chat_id, "🤖 Думаю…", business=business)
    mid = status.get("message_id") if status else None
    ans = ai_reply(prompt)
    if not ans:
        msg_text = "🤖 Не смог ответить. Попробуй ещё раз позже."
        if mid:
            edit_message(chat_id, mid, msg_text, business=business)
        else:
            send_message(chat_id, msg_text, business=business)
        return
    text = "🤖 " + ans[:3900]
    if mid:
        edit_message(chat_id, mid, html.escape(text), business=business)
    else:
        send_message(chat_id, html.escape(text), business=business)


def process_ai_image(chat_id, prompt, business=None):
    status = send_message(chat_id, "🎨 Рисую картинку…", business=business)
    mid = status.get("message_id") if status else None
    tmp = tempfile.mkdtemp(prefix="aiimg_")
    try:
        q = urllib.parse.quote(prompt, safe="")
        url = "https://image.pollinations.ai/prompt/%s?width=1024&height=1024&nologo=true&model=flux" % q
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=120) as r:
            data = r.read()
        if len(data) < 1000:
            raise RuntimeError("empty image")
        path = os.path.join(tmp, "ai.jpg")
        open(path, "wb").write(data)
        if send_media_file(chat_id, path, "photo", caption="🎨 " + prompt[:200],
                           business=business, mime="image/jpeg", filename="ai.jpg"):
            if mid:
                if business:
                    api_call("deleteBusinessMessages",
                             {"business_connection_id": business, "message_ids": [mid]})
                else:
                    delete_message(chat_id, mid)
        else:
            send_message(chat_id, "🎨 Не смог отправить картинку.", business=business)
    except Exception as e:
        print("[aiimage]", e)
        if mid:
            edit_message(chat_id, mid, "🎨 Не смог сгенерировать картинку.", business=business)
        else:
            send_message(chat_id, "🎨 Не смог сгенерировать картинку.", business=business)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


MYVOICE_PRESETS = {
    "deep": "aresample=44100,asetrate=44100*0.75,aresample=44100,atempo=1.33",
    "chipmunk": "aresample=44100,asetrate=44100*1.5,aresample=44100,atempo=0.67",
    "robot": "vibrato=f=25:d=0.6,chorus=0.5:0.9:55:0.4:0.25:2,lowpass=f=3000",
    "echo": "aecho=0.8:0.88:60:0.4",
    "normal": "aresample=44100",
}
MYVOICE_ALIASES = {"глубокий": "deep", "бас": "deep", "бурундук": "chipmunk",
                   "писклявый": "chipmunk", "робот": "robot", "эхо": "echo",
                   "обычный": "normal", "clean": "normal"}


def myvoice_filter(preset):
    key = (preset or "").strip().lower()
    key = MYVOICE_ALIASES.get(key, key)
    if key not in MYVOICE_PRESETS:
        key = "chipmunk"
    return MYVOICE_PRESETS[key]


def process_myvoice(chat_id, msg, arg, business=None):
    """Transform a recorded voice/audio (your own voice, as-is) with effects."""
    exe = ffmpeg_exe()
    if not exe:
        send_message(chat_id, "🎤 ffmpeg не найден на сервере.", business=business)
        return
    media = find_audio(msg, chat_id)
    if not media:
        send_message(chat_id, "🎤 Ответь на голосовое или аудио: <code>/myvoice chipmunk</code> "
                              "(пресеты: deep, chipmunk, robot, echo).", business=business)
        return
    if (media.get("file_size") or 0) > 20_000_000:
        send_message(chat_id, "🎤 Файл больше 20 МБ — бот такое не скачает.", business=business)
        return
    status = send_message(chat_id, "🎤 Обрабатываю ваш голос…", business=business)
    status_mid = status.get("message_id") if status else None

    def fail(text):
        if status_mid:
            edit_message(chat_id, status_mid, text, business=business)
        else:
            send_message(chat_id, text, business=business)

    preset = (arg or "").strip().lower()
    preset = MYVOICE_ALIASES.get(preset, preset if preset in MYVOICE_PRESETS else "chipmunk")
    tmp = tempfile.mkdtemp(prefix="myvoice_")
    try:
        inp = download_telegram_media(media, tmp, "in.audio")
        if not inp:
            fail("🎤 Не смог скачать аудио.")
            return
        outp = os.path.join(tmp, "myvoice.mp3")
        proc = subprocess.run(
            [exe, "-y", "-i", inp, "-vn", "-filter:a", myvoice_filter(preset),
             "-c:a", "libmp3lame", "-b:a", "96k", outp],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
        if proc.returncode != 0 or not os.path.exists(outp):
            print("[myvoice] ffmpeg:", proc.stderr.decode(errors="ignore")[-500:])
            fail("🎤 Не вышло обработать голос.")
            return
        if send_audio_file(chat_id, outp, title="Мой голос (%s)" % preset, business=business):
            if status_mid:
                if business:
                    api_call("deleteBusinessMessages",
                             {"business_connection_id": business, "message_ids": [status_mid]})
                else:
                    delete_message(chat_id, status_mid)
        else:
            fail("🎤 Не смог отправить аудио.")
    except Exception as e:
        print("[myvoice]", e)
        fail("🎤 Ошибка обработки голоса.")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


pending_slideshow = {}    # chat_id -> {"uid", "photos", "text", "ts"}


def attached_photo(msg):
    sizes = msg.get("photo") or []
    if sizes:
        return sizes[-1]
    doc = msg.get("document") or {}
    return doc if _is_image_doc(doc) else None


def attached_slideshow_media(msg):
    """A photo or a short video attached to this message (for /slideshow)."""
    photo = attached_photo(msg)
    if photo:
        return photo
    media = message_media(msg)
    if media:
        return media
    return None


def media_is_video(media):
    if "duration" in media:
        return True
    if (media.get("mime_type") or "").startswith("video/"):
        return True
    name = (media.get("file_name") or "").lower()
    return name.endswith((".mp4", ".webm", ".mov", ".mkv", ".gif"))


def slideshow_args(exe, images, audio_path, outp, per_dur, kinds=None):
    kinds = kinds or [False] * len(images)
    args = [exe, "-y"]
    for p, is_video in zip(images, kinds):
        if is_video:
            args += ["-t", "%.2f" % per_dur, "-i", p]
        else:
            args += ["-i", p]  # still image: zoompan below expands it into moving frames
    if audio_path:
        args += ["-i", audio_path]
    frames = max(1, int(per_dur * 30))
    filters = []
    for i, is_video in enumerate(kinds):
        label = "[outv]" if len(images) == 1 else "[v%d]" % i
        if is_video:
            filters.append("[%d:v]tpad=stop_mode=clone:stop_duration=%.2f,"
                           "scale=720:720:force_original_aspect_ratio=decrease,"
                           "pad=720:720:(ow-iw)/2:(oh-ih)/2,fps=30,setpts=PTS-STARTPTS%s"
                           % (i, per_dur, label))
        else:  # slow Ken Burns zoom so frames inside the scene actually change
            filters.append("[%d:v]scale=1280:1280:force_original_aspect_ratio=increase,"
                           "crop=1280:1280,"
                           "zoompan=z='min(zoom+0.002,1.45)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                           ":d=%d:s=720x720:fps=30,setpts=PTS-STARTPTS%s" % (i, frames, label))
    if len(images) > 1:
        concat_in = "".join("[v%d]" % i for i in range(len(images)))
        filters.append("%sconcat=n=%d:v=1:a=0[outv]" % (concat_in, len(images)))
    args += ["-filter_complex", ";".join(filters), "-map", "[outv]"]
    if audio_path:
        args += ["-map", "%d:a" % len(images), "-shortest", "-c:a", "aac", "-b:a", "96k"]
    else:
        args += ["-an"]
    args += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
             "-pix_fmt", "yuv420p", "-movflags", "+faststart", outp]
    return args


def parse_ffmpeg_duration(text):
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", text or "")
    if not m:
        return 0.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def probe_duration(exe, path):
    try:
        proc = subprocess.run([exe, "-i", path], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=30)
        return parse_ffmpeg_duration(proc.stderr.decode(errors="ignore"))
    except Exception:
        return 0.0


def finish_slideshow_media(chat_id, tmp, paths, kinds, text, business=None,
                           status_mid=None, caption_prefix="🎬 Слайдшоу", voice=None):
    """TTS + encode + send for already-downloaded media files."""
    exe = ffmpeg_exe()

    def fail(msg_text):
        if status_mid:
            edit_message(chat_id, status_mid, msg_text, business=business)
        else:
            send_message(chat_id, msg_text, business=business)

    if not exe:
        fail("🎬 ffmpeg не найден на сервере.")
        return False
    audio_path = None
    total = 0.0
    if text:
        if voice is None:  # auto-pick a character voice if the text is about one
            voice = detect_character(text)
        apath = os.path.join(tmp, "voice.mp3")
        if make_any_tts(text[:1000], apath, voice):
            audio_path = apath
            total = probe_duration(exe, apath)
    if not total:
        total = 3.0 * len(paths)
    per_dur = max(0.5, total / len(paths))
    outp = os.path.join(tmp, "slideshow.mp4")
    proc = subprocess.run(slideshow_args(exe, paths, audio_path, outp, per_dur, kinds),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
    if proc.returncode != 0 or not os.path.exists(outp):
        print("[slideshow] ffmpeg:", proc.stderr.decode(errors="ignore")[-500:])
        fail("🎬 Не вышло собрать видео.")
        return False
    caption = caption_prefix + ("" if audio_path else " (без озвучки)")
    if send_video_file(chat_id, outp, caption, business=business):
        if status_mid:
            if business:
                api_call("deleteBusinessMessages",
                         {"business_connection_id": business, "message_ids": [status_mid]})
            else:
                delete_message(chat_id, status_mid)
        return True
    fail("🎬 Не смог отправить готовое видео.")
    return False


def ai_video_scenes(prompt):
    sentences = [s.strip() for s in re.split(r"[.!?]+", prompt or "") if len(s.strip()) > 3]
    if len(sentences) >= 2:
        return [s + ", cinematic wide shot, very detailed" for s in sentences[:4]]
    return [prompt + ", wide establishing shot, cinematic",
            prompt + ", close-up detail, cinematic",
            prompt + ", dramatic lighting, cinematic"]


def download_ai_image(prompt, path):
    for attempt in range(2):
        try:
            q = urllib.parse.quote(prompt, safe="")
            seed = zlib.crc32(prompt.encode()) % 1000000  # different seed per scene: no repeated frames
            url = ("https://image.pollinations.ai/prompt/%s"
                   "?width=768&height=768&nologo=true&model=flux&seed=%d" % (q, seed))
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read()
            if len(data) > 1000:
                open(path, "wb").write(data)
                return True
        except Exception as e:
            print("[aivideo] image attempt", attempt, "failed:", e)
            time.sleep(12 if attempt == 0 else 0)
    return False


def _http_json(method, url, payload=None, key=None, timeout=60, extra_headers=None):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}
    if extra_headers:
        headers.update(extra_headers)
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode(errors="ignore") or "{}")


def _download_url(url, path, timeout=180):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(path, "wb") as f:
        shutil.copyfileobj(r, f, 1024 * 256)
    return os.path.exists(path) and os.path.getsize(path) > 1000


def split_video_prompt(prompt):
    visual, sep, narration = (prompt or "").partition("|")
    return visual.strip(), (narration.strip() or None) if sep else None


def _agnes_video(prompt, out_path, status_cb=None):
    key = os.environ.get("AGNES_API_KEY", "").strip()
    if not key:
        return False
    payload = {"model": "agnes-video-2.5-flash", "prompt": prompt[:2000],
               "seconds": "5", "mode": "text", "size": "720P", "aspect_ratio": "16:9"}
    created = None
    for attempt in range(8):  # free tier queue is often full: wait and retry
        try:
            created = _http_json("POST", "https://apihub.agnes-ai.com/v1/videos", payload, key=key)
            break
        except urllib.error.HTTPError as e:
            try:
                detail = e.read().decode(errors="ignore")
            except Exception:
                detail = ""
            print("[agnes] create HTTP %s: %s" % (e.code, detail[:200]))
            if e.code == 503 or "queue" in detail.lower():
                if status_cb:
                    status_cb("🎬 Бесплатная очередь переполнена, повторяю… (попытка %d/8)" % (attempt + 1))
                time.sleep(30)
                continue
            return False
        except Exception as e:
            print("[agnes] create failed:", e)
            time.sleep(10)
    if not created:
        return False
    video_id = created.get("video_id") or created.get("id") or created.get("task_id")
    if not video_id:
        print("[agnes] no video_id:", str(created)[:300])
        return False
    poll_url = ("https://apihub.agnes-ai.com/agnesapi?video_id=%s&model_name=agnes-video-2.5-flash"
                % urllib.parse.quote(str(video_id), safe=""))
    for _ in range(90):  # ~15 min max, usually 1-3 min
        time.sleep(5)
        data = _http_json("GET", poll_url, key=key)
        status = str(data.get("status") or "").lower()
        if status_cb and data.get("progress") is not None:
            status_cb("🎬 Генерация видео… %s%%" % data.get("progress"))
        if status == "completed" and data.get("url"):
            return _download_url(data["url"], out_path)
        if status in ("failed", "error", "canceled"):
            print("[agnes] failed:", str(data)[:400])
            return False
    print("[agnes] timeout")
    return False


def _zhipu_video(prompt, out_path, status_cb=None, image_b64=None):
    key = os.environ.get("ZHIPU_API_KEY", "").strip()
    if not key:
        return False
    base = os.environ.get("ZHIPU_BASE_URL", "https://open.bigmodel.cn/api/paas/v4").rstrip("/")
    payload = {"model": "cogvideox-flash", "prompt": prompt[:500], "size": "1280x720"}
    if image_b64:  # image-to-video: the user's character photo becomes the first frame
        payload["image_url"] = image_b64
    created = _http_json("POST", base + "/videos/generations", payload, key=key)
    task_id = created.get("id") or (created.get("data") or {}).get("id")
    if not task_id:
        print("[zhipu] no task id:", str(created)[:300])
        return False
    for _ in range(60):
        time.sleep(10)
        data = _http_json("GET", "%s/async-result/%s" % (base, task_id), key=key)
        d = data.get("data") or data
        status = str(d.get("task_status") or d.get("status") or "").upper()
        if status_cb:
            status_cb("🎬 Генерация видео (CogVideoX)…")
        if status in ("SUCCEED", "SUCCESS", "COMPLETED"):
            results = d.get("video_result") or []
            url = (results[0] or {}).get("url") if results else d.get("url")
            return bool(url) and _download_url(url, out_path)
        if status in ("FAILED", "FAIL", "ERROR"):
            print("[zhipu] failed:", str(d)[:400])
            return False
    print("[zhipu] timeout")
    return False


def _replicate_video(prompt, out_path, status_cb=None, image_data_uri=None):
    """MiniMax/Hailuo video-01 via Replicate (free test runs for new accounts)."""
    token = os.environ.get("REPLICATE_API_TOKEN", "").strip()
    if not token:
        return False
    payload = {"input": {"prompt": prompt[:2000]}}
    if image_data_uri:  # image-to-video: photo as the first frame
        payload["input"]["first_frame_image"] = image_data_uri
    created = _http_json("POST", "https://api.replicate.com/v1/models/minimax/video-01/predictions",
                         payload, key=token, extra_headers={"Prefer": "wait=20"})
    pred_id = created.get("id")
    if not pred_id:
        print("[replicate] no prediction id:", str(created)[:300])
        return False
    get_url = (created.get("urls") or {}).get("get") or \
        ("https://api.replicate.com/v1/predictions/%s" % pred_id)
    for _ in range(120):  # up to ~10 min
        time.sleep(5)
        data = _http_json("GET", get_url, key=token)
        status = str(data.get("status") or "").lower()
        if status_cb:
            status_cb("🎬 Генерация видео (Hailuo)…")
        if status == "succeeded":
            out = data.get("output")
            url = out[0] if isinstance(out, list) and out else out
            return bool(url) and _download_url(url, out_path)
        if status in ("failed", "canceled"):
            print("[replicate] failed:", str(data)[:400])
            return False
    print("[replicate] timeout")
    return False


def generate_real_video(prompt, out_path, status_cb=None, image_path=None):
    """Real text-to-video via a free provider key, if one is configured.

    With image_path the photo becomes the first frame (image-to-video):
    the character from the picture appears in the video.
    Zhipu CogVideoX-Flash first, then Replicate's Hailuo, then Agnes Flash."""
    image_b64 = image_data_uri = None
    if image_path and os.path.exists(image_path):
        try:
            raw = open(image_path, "rb").read()
            b64 = base64.b64encode(raw).decode()
            mime = "image/png" if image_path.lower().endswith(".png") else "image/jpeg"
            image_b64 = b64
            image_data_uri = "data:%s;base64,%s" % (mime, b64)
        except Exception as e:
            print("[image-to-video] encode failed:", e)
    if os.environ.get("ZHIPU_API_KEY", "").strip():
        try:
            if _zhipu_video(prompt, out_path, status_cb, image_b64=image_b64):
                return True
        except Exception as e:
            print("[zhipu]", e)
    if os.environ.get("REPLICATE_API_TOKEN", "").strip():
        try:
            if _replicate_video(prompt, out_path, status_cb, image_data_uri=image_data_uri):
                return True
        except Exception as e:
            print("[replicate]", e)
    if os.environ.get("AGNES_API_KEY", "").strip():
        try:
            if _agnes_video(prompt, out_path, status_cb):
                return True
        except Exception as e:
            print("[agnes]", e)
    return False


def auto_video_narration(visual_prompt, voice_key=None):
    """A short Russian voice-over line written by the neural net for the video."""
    persona = ""
    if voice_key in CHAR_NAMES:
        persona = " от лица персонажа — %s — весело и с характером" % CHAR_NAMES[voice_key]
    try:
        text = ai_reply("Напиши короткую озвучку на русском (1–2 предложения%s) для видео: %s. "
                        "Только текст озвучки, без кавычек." % (persona, visual_prompt))
        if text:
            return text.strip().strip('"').strip()[:300] or None
    except Exception as e:
        print("[auto-narration]", e)
    return None


quest_state = {}          # chat_id -> {"story", "options"}: text-quest progress


def parse_quest_options(text):
    lines = (text or "").strip().splitlines()
    options = []
    story_lines = lines
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].strip().lower().startswith("варианты:"):
            options = [o.strip() for o in lines[i].split(":", 1)[1].split("|") if o.strip()][:3]
            story_lines = lines[:i]
            break
    if not options:
        options = ["Идти вперёд", "Осмотреться вокруг", "Вернуться назад"]
    return "\n".join(story_lines).strip(), options


def process_quest_step(chat_id, story, choice, business=None, theme=None):
    status = send_message(chat_id, "🧭 История продолжается…", business=business)
    status_mid = status.get("message_id") if status else None
    if theme:
        prompt = ("Напиши начало интерактивной истории на русском (3–4 предложения) по теме: %s. "
                  "В конце отдельной строкой exactly: Варианты: действие 1 | действие 2 | действие 3 "
                  "(короткие варианты выбора игрока)." % theme)
    else:
        prompt = ("Продолжи интерактивную историю на русском (3–4 предложения). "
                  "История до этого момента:\n%s\nИгрок выбрал: %s\n"
                  "В конце отдельной строкой exactly: Варианты: действие 1 | действие 2 | действие 3 "
                  "(короткие варианты следующего выбора игрока)." % (story, choice))
    try:
        ans = ai_reply(prompt)
    except Exception as e:
        print("[quest]", e)
        ans = None
    if not ans:
        ans = "Ты стоишь перед развилкой в лесу. Тропинка петляет между деревьями.\nВарианты: Идти вперёд | Осмотреться вокруг | Вернуться назад"
    text, options = parse_quest_options(ans)
    full = (story + "\n\n" + text).strip() if story else text
    quest_state[chat_id] = {"story": full, "options": options}
    rows = [[btn(opt[:60], "quest:%d" % i)] for i, opt in enumerate(options)]
    rows.append([btn("⏹ Закончить квест", "queststop")])
    out = "🧭 <b>Квест</b>\n\n" + html.escape(text)
    if status_mid:
        edit_message(chat_id, status_mid, out, kb(rows), business=business)
    else:
        send_message(chat_id, out, kb(rows), business=business)


WEATHER_CODES = {0: "☀️ Ясно", 1: "🌤️ Малооблачно", 2: "⛅ Переменная облачность",
                 3: "☁️ Пасмурно", 45: "🌫️ Туман", 48: "🌫️ Туман с изморозью",
                 51: "🌦️ Морось", 53: "🌦️ Морось", 55: "🌦️ Сильная морось",
                 56: "🌧️ Ледяная морось", 57: "🌧️ Ледяная морось",
                 61: "🌧️ Дождь", 63: "🌧️ Дождь", 65: "🌧️ Сильный дождь",
                 66: "🌧️ Ледяной дождь", 67: "🌧️ Ледяной дождь",
                 71: "🌨️ Снег", 73: "🌨️ Снег", 75: "❄️ Сильный снег", 77: "🌨️ Снежная крупа",
                 80: "🌦️ Ливень", 81: "🌦️ Ливень", 82: "🌧️ Сильный ливень",
                 85: "🌨️ Снегопад", 86: "❄️ Снегопад", 95: "⛈️ Гроза",
                 96: "⛈️ Гроза с градом", 99: "⛈️ Гроза с градом"}


def fetch_weather(city):
    q = urllib.parse.urlencode({"name": city, "count": 1, "language": "ru", "format": "json"})
    with urllib.request.urlopen("https://geocoding-api.open-meteo.com/v1/search?" + q,
                                timeout=30) as r:
        geo = json.loads(r.read().decode())
    results = geo.get("results") or []
    if not results:
        raise ValueError("город не найден")
    place = results[0]
    qs = urllib.parse.urlencode({
        "latitude": place["latitude"], "longitude": place["longitude"],
        "current": "temperature_2m,weather_code,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min",
        "timezone": "auto", "forecast_days": 3})
    with urllib.request.urlopen("https://api.open-meteo.com/v1/forecast?" + qs, timeout=30) as r:
        wx = json.loads(r.read().decode())
    cur = wx.get("current") or {}
    lines = ["🌤 <b>%s</b>, %s" % (html.escape(place.get("name", city)),
                                  html.escape(place.get("country", ""))),
             "Сейчас: %s, %.1f°C, ветер %.0f м/с" % (
                 WEATHER_CODES.get(cur.get("weather_code"), "🌡"),
                 cur.get("temperature_2m", 0), cur.get("wind_speed_10m", 0))]
    daily = wx.get("daily") or {}
    for i, day in enumerate(daily.get("time", [])[:3]):
        lines.append("%s: %s, %.1f°…%.1f°C" % (
            day, WEATHER_CODES.get((daily.get("weather_code") or [0] * 3)[i], "🌡"),
            (daily.get("temperature_2m_min") or [0] * 3)[i],
            (daily.get("temperature_2m_max") or [0] * 3)[i]))
    return "\n".join(lines)


def process_weather(chat_id, city, business=None):
    status = send_message(chat_id, "🌤 Узнаю погоду…", business=business)
    mid = status.get("message_id") if status else None
    try:
        text = fetch_weather(city)
        if mid:
            edit_message(chat_id, mid, text, business=business)
        else:
            send_message(chat_id, text, business=business)
    except Exception as e:
        print("[weather]", e)
        msg_t = "🌤 Не нашёл такой город или погода недоступна."
        if mid:
            edit_message(chat_id, mid, msg_t, business=business)
        else:
            send_message(chat_id, msg_t, business=business)


def parse_convert(text):
    """'/convert 100 USD KZT' -> (100.0, 'USD', 'KZT'); defaults: 1 USD -> KZT."""
    tokens = (text or "").upper().split()
    amount, codes = 1.0, []
    for tok in tokens:
        try:
            amount = float(tok.replace(",", "."))
        except ValueError:
            if len(tok) == 3 and tok.isalpha():
                codes.append(tok)
    frm = codes[0] if codes else "USD"
    to = codes[1] if len(codes) > 1 else ("KZT" if frm != "KZT" else "USD")
    return amount, frm, to


def convert_amount(amount, rates, frm, to):
    return amount / rates[frm] * rates[to]


def process_convert(chat_id, text, business=None):
    status = send_message(chat_id, "💱 Считаю курс…", business=business)
    mid = status.get("message_id") if status else None

    def done(t):
        if mid:
            edit_message(chat_id, mid, t, business=business)
        else:
            send_message(chat_id, t, business=business)

    amount, frm, to = parse_convert(text)
    try:
        with urllib.request.urlopen("https://open.er-api.com/v6/latest/USD", timeout=30) as r:
            rates = json.loads(r.read().decode()).get("rates") or {}
        if frm not in rates or to not in rates:
            done("💱 Не знаю такую валюту. Пример: <code>/convert 100 USD KZT</code>")
            return
        done("💱 %.2f %s = <b>%.2f %s</b>" % (amount, frm, convert_amount(amount, rates, frm, to), to))
    except Exception as e:
        print("[convert]", e)
        done("💱 Курсы временно недоступны.")


GEO_LOCATIONS = [
    {"img": "https://thumb.wikimedia.org/wikipedia/commons/thumb/7/7c/Au_March%C3%A9_de_la_Butte%2C_Paris_April_2007.jpg/3840px-Au_March%C3%A9_de_la_Butte%2C_Paris_April_2007.jpg", "country": "Франция", "city": "Париж", "hint": "Рынок на холме Монмартр, французские вывески"},
    {"img": "https://thumb.wikimedia.org/wikipedia/commons/thumb/8/89/360_degree_panorama_-_Shinjuku_busta_and_Shinjuku_station_south_Dec16_2020.jpeg/3840px-360_degree_panorama_-_Shinjuku_busta_and_Shinjuku_station_south_Dec16_2020.jpeg", "country": "Япония", "city": "Токио", "hint": "Станция Синдзюку, японские таблички"},
    {"img": "https://thumb.wikimedia.org/wikipedia/commons/thumb/5/50/Alcazar_de_Toledo_y_Academia_de_Infanter%C3%ADa.jpg/3840px-Alcazar_de_Toledo_y_Academia_de_Infanter%C3%ADa.jpg", "country": "Испания", "city": "Толедо", "hint": "Крепость Алькасар в старом Толедо"},
    {"img": "https://thumb.wikimedia.org/wikipedia/commons/thumb/6/64/Potsdamer_Platz%2C_Berlin%2C_360x180%2C_160403%2C_ako.jpg/3840px-Potsdamer_Platz%2C_Berlin%2C_360x180%2C_160403%2C_ako.jpg", "country": "Германия", "city": "Берлин", "hint": "Площадь Потсдам-платц в Берлине"},
    {"img": "https://thumb.wikimedia.org/wikipedia/commons/thumb/9/9e/Basel_Martinsgasse_Panorama.jpg/3840px-Basel_Martinsgasse_Panorama.jpg", "country": "Швейцария", "city": "Базель", "hint": "Узкая улочка Мартинсгассе в Базеле"},
    {"img": "https://thumb.wikimedia.org/wikipedia/commons/thumb/6/6f/Kings_Cross_Railway_Station_Concourse_360x180%2C_London%2C_UK_-_Diliff.jpg/3840px-Kings_Cross_Railway_Station_Concourse_360x180%2C_London%2C_UK_-_Diliff.jpg", "country": "Великобритания", "city": "Лондон", "hint": "Станция Кингс-Кросс в Лондоне"},
    {"img": "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a3/St._Gertrude_Old_Church_%28Riga%29.jpg/3840px-St._Gertrude_Old_Church_%28Riga%29.jpg", "country": "Латвия", "city": "Рига", "hint": "Старая церковь Гертруды в Риге"},
    {"img": "https://thumb.wikimedia.org/wikipedia/commons/thumb/7/7d/Tallinn%2C_Estonia_%E2%80%93_Vanalinn%2C_Vene_%E2%80%93_2024-05-03_01.jpg/3840px-Tallinn%2C_Estonia_%E2%80%93_Vanalinn%2C_Vene_%E2%80%93_2024-05-03_01.jpg", "country": "Эстония", "city": "Таллин", "hint": "Старый город Таллина, улица Вене"},
]
GEO_COUNTRIES = [loc["country"] for loc in GEO_LOCATIONS] + ["США", "Италия", "Нидерланды", "Австрия"]
geo_state = {}            # (chat_id, uid) -> {"order", "round", "score", "angle", "hint_used", "msg_id"}
geo_pano_cache = {}       # img url -> local path


def ensure_geo_pano(loc):
    url = loc["img"].replace("/3840px-", "/2048px-")
    if url in geo_pano_cache:
        return geo_pano_cache[url]
    path = os.path.join(tempfile.gettempdir(), "geo360_%d.jpg" % (zlib.crc32(url.encode()) & 0xffffffff))
    if not os.path.exists(path):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=120) as r, open(path, "wb") as f:
            shutil.copyfileobj(r, f, 1024 * 256)
    geo_pano_cache[url] = path
    return path


def geo_view_bytes(pano_path, angle):
    """Crop a 90°x60° viewport from an equirectangular panorama (wraps around)."""
    import io
    from PIL import Image
    img = Image.open(pano_path).convert("RGB")
    W, H = img.size
    cw, ch = max(1, W // 4), max(1, H // 3)
    x0 = int(((angle % 360) / 360.0) * W)
    y0 = max(0, (H - ch) // 2)
    if x0 + cw <= W:
        view = img.crop((x0, y0, x0 + cw, y0 + ch))
    else:
        view = Image.new("RGB", (cw, ch))
        view.paste(img.crop((x0, y0, W, y0 + ch)), (0, 0))
        view.paste(img.crop((0, y0, x0 + cw - W, y0 + ch)), (W - x0, 0))
    out = io.BytesIO()
    view.save(out, "JPEG", quality=82)
    return out.getvalue()


def geo_keyboard(state):
    rows = [[btn("◀️ Крутить", "geo_rot:-45"), btn("🔄 Развернуть", "geo_rot:180"),
             btn("Крутить ▶️", "geo_rot:45")]]
    for i in range(0, len(GEO_COUNTRIES), 3):
        rows.append([btn(c, "geo_guess:" + c) for c in GEO_COUNTRIES[i:i + 3]])
    rows.append([btn("💡 Подсказка (-200)", "geo_hint")])
    return kb(rows)


def geo_send_current(chat_id, uid, business=None):
    st = geo_state.get((chat_id, uid))
    if not st:
        return
    loc = GEO_LOCATIONS[st["order"][st["round"]]]
    try:
        pano = ensure_geo_pano(loc)
        data = geo_view_bytes(pano, st["angle"])
    except Exception as e:
        print("[geo360]", e)
        send_message(chat_id, "🌍 Не смог загрузить панораму. Попробуй /geo360 ещё раз.", business=business)
        return
    if st.get("msg_id"):
        if business:
            api_call("deleteBusinessMessages",
                     {"business_connection_id": business, "message_ids": [st["msg_id"]]})
        else:
            delete_message(chat_id, st["msg_id"])
        st["msg_id"] = None
    tmp = tempfile.mkdtemp(prefix="geo_")
    try:
        path = os.path.join(tmp, "view.jpg")
        open(path, "wb").write(data)
        caption = "🌍 Раунд %d/5 · Очки: %d\nКрути панораму кнопками и угадай страну 👇" % (
            st["round"] + 1, st["score"])
        mid = send_media_file(chat_id, path, "photo", caption=caption,
                              business=business, mime="image/jpeg", filename="view.jpg",
                              kb=geo_keyboard(st))
        st["msg_id"] = mid if isinstance(mid, int) else None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def start_geo_game(chat_id, uid, business=None):
    order = list(range(len(GEO_LOCATIONS)))
    random.shuffle(order)
    geo_state[(chat_id, uid)] = {"order": order[:5], "round": 0, "score": 0,
                                 "angle": random.uniform(0, 360), "hint_used": False,
                                 "msg_id": None}
    threading.Thread(target=geo_send_current, args=(chat_id, uid, business),
                     daemon=True).start()


def process_ai_video(chat_id, msg, prompt, business=None):
    status = send_message(chat_id, "🎬 Генерирую видео…", business=business)
    status_mid = status.get("message_id") if status else None

    def set_status(text):
        if status_mid:
            edit_message(chat_id, status_mid, text, business=business)

    tmp = tempfile.mkdtemp(prefix="aivideo_")
    try:
        visual_prompt, narration_text = split_video_prompt(prompt)
        voice_key, narration_text = parse_voice_prefix(narration_text) if narration_text else (None, None)
        if voice_key is None:  # auto-pick the character's voice from the description
            voice_key = detect_character(visual_prompt)
        # photo of a character (attached / replied / last in chat) -> goes into the video
        first_media = find_media(msg, chat_id, want_photo=True)
        photo_path = download_telegram_media(first_media, tmp, "character.jpg") if first_media else None
        if not narration_text:  # no "| текст" given -> the neural net writes the voice-over
            set_status("✍️ Придумываю озвучку…"
                       + (" (%s)" % CHAR_NAMES[voice_key] if voice_key in CHAR_NAMES else ""))
            narration_text = auto_video_narration(visual_prompt, voice_key)
        if voice_key is None:
            voice_key = detect_character(narration_text)
        if any(os.environ.get(k, "").strip() for k in
               ("ZHIPU_API_KEY", "REPLICATE_API_TOKEN", "AGNES_API_KEY")):
            set_status("🎬 Генерирую настоящее видео (нейросеть)…"
                       + (" Фото персонажа — первый кадр." if photo_path else ""))
            real = os.path.join(tmp, "real.mp4")
            if generate_real_video(visual_prompt, real, status_cb=set_status,
                                   image_path=photo_path):
                final = real
                if narration_text:
                    apath = os.path.join(tmp, "voice.mp3")
                    if make_any_tts(narration_text[:1000], apath, voice_key):
                        muxed = os.path.join(tmp, "final.mp4")
                        exe = ffmpeg_exe()
                        proc = subprocess.run(
                            [exe, "-y", "-i", real, "-i", apath, "-map", "0:v", "-map", "1:a",
                             "-shortest", "-c:v", "copy", "-c:a", "aac", muxed],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
                        if proc.returncode == 0 and os.path.exists(muxed):
                            final = muxed
                if send_video_file(chat_id, final, "🎬 Видео сгенерировано", business=business):
                    if status_mid:
                        if business:
                            api_call("deleteBusinessMessages",
                                     {"business_connection_id": business, "message_ids": [status_mid]})
                        else:
                            delete_message(chat_id, status_mid)
                    return
            set_status("🎬 Настоящая генерация не вышла, собираю слайдшоу…")
        paths, kinds = [], []
        scenes = ai_video_scenes(visual_prompt)
        if photo_path:
            paths.append(photo_path)
            kinds.append(False)
            scenes = scenes[1:]  # user's photo covers the first scene
        for i, scene in enumerate(scenes):
            set_status("🎨 Рисую сцену %d/%d…" % (i + 1, len(scenes) + (1 if paths else 0)))
            p = os.path.join(tmp, "scene%d.jpg" % (i + 1))
            if download_ai_image(scene, p):
                paths.append(p)
                kinds.append(False)
            time.sleep(2)
        if not paths:
            set_status("🎬 Не смог сгенерировать картинки. Попробуй ещё раз позже.")
            return
        set_status("🎬 Собираю видео и озвучку…")
        finish_slideshow_media(chat_id, tmp, paths, kinds, narration_text or visual_prompt,
                               business=business, status_mid=status_mid,
                               caption_prefix="🎬 Видео сгенерировано", voice=voice_key)
    except Exception as e:
        print("[aivideo]", e)
        set_status("🎬 Ошибка генерации видео.")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def animate_args(exe, inp, audio_path, outp, dur):
    dur = max(1.0, min(float(dur or 5.0), 15.0))
    frames = int(dur * 30)
    vf = ("scale=1280:1280:force_original_aspect_ratio=increase,crop=1280:1280,"
          "zoompan=z='min(zoom+0.0012,1.45)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
          ":d=%d:s=720x720:fps=30,fade=t=in:st=0:d=0.5" % frames)
    if dur > 1.2:
        vf += ",fade=t=out:st=%.2f:d=0.5" % (dur - 0.5)
    args = [exe, "-y", "-i", inp]
    if audio_path:
        args += ["-i", audio_path]
    args += ["-filter:v", vf, "-map", "0:v"]
    if audio_path:
        args += ["-map", "1:a", "-shortest", "-c:a", "aac", "-b:a", "96k"]
    else:
        args += ["-an"]
    args += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
             "-pix_fmt", "yuv420p", "-movflags", "+faststart", outp]
    return args


def process_animate(chat_id, msg, text, business=None):
    exe = ffmpeg_exe()
    status = send_message(chat_id, "🎬 Оживляю фото…", business=business)
    status_mid = status.get("message_id") if status else None

    def fail(msg_text):
        if status_mid:
            edit_message(chat_id, status_mid, msg_text, business=business)
        else:
            send_message(chat_id, msg_text, business=business)

    if not exe:
        fail("🎬 ffmpeg не найден на сервере.")
        return
    media = find_media(msg, chat_id, want_photo=True)
    if not media:
        fail("🎬 Пришли фото или ответь на него: <code>/animate Текст озвучки</code>")
        return
    if (media.get("file_size") or 0) > 20_000_000:
        fail("🎬 Фото больше 20 МБ — бот такое не скачает.")
        return
    tmp = tempfile.mkdtemp(prefix="animate_")
    try:
        inp = download_telegram_media(media, tmp, "in.bin")
        if not inp:
            fail("🎬 Не смог скачать фото.")
            return
        audio_path, dur = None, 5.0
        if text:
            voice_key, text = parse_voice_prefix(text)
            if voice_key is None:
                voice_key = detect_character(text)
            apath = os.path.join(tmp, "voice.mp3")
            if make_any_tts(text[:1000], apath, voice_key):
                audio_path = apath
                dur = probe_duration(exe, apath) or 5.0
        outp = os.path.join(tmp, "animated.mp4")
        proc = subprocess.run(animate_args(exe, inp, audio_path, outp, dur),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
        if proc.returncode != 0 or not os.path.exists(outp):
            print("[animate] ffmpeg:", proc.stderr.decode(errors="ignore")[-500:])
            fail("🎬 Не вышло оживить фото.")
            return
        if send_video_file(chat_id, outp, "🎬 Ожившее фото", business=business):
            if status_mid:
                if business:
                    api_call("deleteBusinessMessages",
                             {"business_connection_id": business, "message_ids": [status_mid]})
                else:
                    delete_message(chat_id, status_mid)
        else:
            fail("🎬 Не смог отправить готовое видео.")
    except Exception as e:
        print("[animate]", e)
        fail("🎬 Ошибка обработки фото.")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def take_pending_prompt(chat_id, msg, text, business=None):
    """Menu-button flows: next text = video prompt, next photo = animate it."""
    item = pending_prompts.get(chat_id)
    if not item or time.time() - item[1] > 600:
        pending_prompts.pop(chat_id, None)
        return False
    kind = item[0]
    if kind == "aivideo" and text and not text.startswith("/"):
        pending_prompts.pop(chat_id, None)
        threading.Thread(target=process_ai_video, args=(chat_id, msg, text, business),
                         daemon=True).start()
        return True
    if kind == "animate" and attached_photo(msg):
        pending_prompts.pop(chat_id, None)
        caption = text if text and not text.startswith("/") else ""
        threading.Thread(target=process_animate, args=(chat_id, msg, caption, business),
                         daemon=True).start()
        return True
    return False


def process_slideshow(chat_id, photos, text, business=None, voice=None):
    exe = ffmpeg_exe()
    status = send_message(chat_id, "🎬 Собираю видео из фото…", business=business)
    status_mid = status.get("message_id") if status else None

    def fail(msg_text):
        if status_mid:
            edit_message(chat_id, status_mid, msg_text, business=business)
        else:
            send_message(chat_id, msg_text, business=business)

    if not exe:
        fail("🎬 ffmpeg не найден на сервере.")
        return
    tmp = tempfile.mkdtemp(prefix="slideshow_")
    try:
        paths, kinds = [], []
        for i, media in enumerate(photos[:10]):
            p = download_telegram_media(media, tmp, "in%d.bin" % i)
            if p:
                paths.append(p)
                kinds.append(media_is_video(media))
        if not paths:
            fail("🎬 Не смог скачать фото.")
            return
        finish_slideshow_media(chat_id, tmp, paths, kinds, text,
                               business=business, status_mid=status_mid, voice=voice)
    except Exception as e:
        print("[slideshow]", e)
        fail("🎬 Ошибка сборки видео.")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def pending_slideshow_fresh(chat_id):
    item = pending_slideshow.get(chat_id)
    if item and time.time() - item["ts"] < 600:
        return item
    pending_slideshow.pop(chat_id, None)
    return None


def start_slideshow_command(chat_id, msg, text_arg, business=None):
    text_arg = (text_arg or "").strip() or None
    media = find_media(msg, chat_id, want_photo=True) or shakal_media(msg, chat_id)
    if media and text_arg:  # one photo + narration in a single command
        pending_slideshow.pop(chat_id, None)
        threading.Thread(target=process_slideshow, args=(chat_id, [media], text_arg, business),
                         daemon=True).start()
        return
    photos = [media] if media else []
    pending_slideshow[chat_id] = {"photos": photos, "text": text_arg, "ts": time.time()}
    if media:
        send_message(chat_id, "🎬 Фото получил (%d). Пришли ещё или напиши текст озвучки "
                              "следующим сообщением (готово: /done)." % len(photos), business=business)
    else:
        send_message(chat_id, "🎬 Пришли фото следующим сообщением (можно альбомом, до 10 шт.). "
                              "Потом напиши текст озвучки или /done.", business=business)


def slideshow_voice_keyboard():
    return kb([
        [btn("👩 Светлана", "slvoice:voice"), btn("🧔 Дмитрий", "slvoice:voice_m")],
        [btn("🧽 Спанч Боб", "slvoice:spongebob"), btn("🟣 Патрик", "slvoice:patrick")],
        [btn("🤖 Робот", "slvoice:robot"), btn("🧒 Ребёнок", "slvoice:kid")],
    ])


def ask_slideshow_voice(chat_id, business=None):
    send_message(chat_id, "🔊 Выбери голос озвучки:", slideshow_voice_keyboard(),
                 business=business)


def take_slideshow_photo(chat_id, msg, text, business=None):
    item = pending_slideshow_fresh(chat_id)
    media = attached_slideshow_media(msg)
    if not item or not media:
        return False
    if all(p.get("file_id") != media.get("file_id") for p in item["photos"]):
        item["photos"].append(media)
    item["ts"] = time.time()
    caption = (text or "").strip()
    if not item.get("text") and caption and not caption.startswith("/"):
        item["text"] = caption
        ask_slideshow_voice(chat_id, business)
        return True
    send_message(chat_id, "📸 Фото %d/%d. Ещё фото или напиши текст озвучки (/done — без текста)." %
                 (len(item["photos"]), 10), business=business)
    return True


def take_slideshow_text(chat_id, text, business=None):
    item = pending_slideshow_fresh(chat_id)
    if not item or not item.get("photos") or not (text or "").strip() or text.startswith("/"):
        return False
    item["text"] = text.strip()
    item["ts"] = time.time()
    ask_slideshow_voice(chat_id, business)
    return True


def finish_slideshow(chat_id, business=None):
    item = pending_slideshow_fresh(chat_id)
    if not item:
        send_message(chat_id, "🎬 Нет активного сбора фото. Начни: /slideshow", business=business)
        return
    if not item["photos"]:
        send_message(chat_id, "🎬 Сначала пришли фото.", business=business)
        return
    if item.get("text"):
        photos, txt = list(item["photos"]), item["text"]
        pending_slideshow.pop(chat_id, None)
        threading.Thread(target=process_slideshow, args=(chat_id, photos, txt, business),
                         daemon=True).start()
    else:
        send_message(chat_id, "🎬 Теперь напиши текст озвучки следующим сообщением.", business=business)


def process_shakal(chat_id, media, level, business=None):
    exe = ffmpeg_exe()
    if not exe:
        send_message(chat_id, "🦧 ffmpeg не найден на сервере.", business=business)
        return
    if (media.get("file_size") or 0) > 20_000_000:
        send_message(chat_id, "🦧 Видео больше 20 МБ — бот такое не скачает.", business=business)
        return
    info = api_call("getFile", {"file_id": media["file_id"]})
    if not info or not info.get("file_path"):
        send_message(chat_id, "🦧 Не смог получить файл видео.", business=business)
        return

    status_mid = None
    last_edit = [0.0]

    def set_status(pct, label, force=False):
        nonlocal status_mid
        now = time.monotonic()
        if status_mid is None:
            res = send_message(chat_id, shakal_status(pct, label), business=business)
            if res and res.get("message_id"):
                status_mid = res["message_id"]
                last_edit[0] = now
            return
        if force or now - last_edit[0] >= 0.9:
            edit_message(chat_id, status_mid, shakal_status(pct, label), business=business)
            last_edit[0] = now

    def finish_status(text):
        if status_mid:
            edit_message(chat_id, status_mid, text, business=business)

    tmp = tempfile.mkdtemp(prefix="shakal_")
    inp = os.path.join(tmp, "in.mp4")
    outp = os.path.join(tmp, "shakal.mp4")
    try:
        set_status(0, "Скачиваю видео…", force=True)
        url = "https://api.telegram.org/file/bot%s/%s" % (TOKEN, info["file_path"])
        total = media.get("file_size") or 0
        done = 0
        with urllib.request.urlopen(url, timeout=90) as r, open(inp, "wb") as f:
            total = total or int(r.headers.get("Content-Length") or 0)
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if total:
                    set_status(int(done / total * 30), "Скачиваю видео…")
        set_status(35, "Шакалю…", force=True)
        if not encode_shakal(exe, inp, outp, level):
            finish_status("🦧 Не вышло обработать это видео.")
            return
        set_status(80, "Отправляю шакальное видео…", force=True)
        if not send_video_file(chat_id, outp, "🦧 Шакал x%d" % level, business=business):
            # one simpler retry: smaller, no upscale, no audio
            set_status(85, "Отправляю попроще…", force=True)
            out2 = os.path.join(tmp, "shakal2.mp4")
            if not (encode_shakal(exe, inp, out2, level, simple=True)
                    and send_video_file(chat_id, out2, "🦧 Шакал x%d" % level, business=business)):
                finish_status("🦧 Не смог отправить готовое видео.")
                return
        # success: drop the status message, the video speaks for itself
        if status_mid:
            if business:
                api_call("deleteBusinessMessages",
                         {"business_connection_id": business, "message_ids": [status_mid]})
            else:
                delete_message(chat_id, status_mid)
    except Exception as e:
        print("[shakal]", e)
        finish_status("🦧 Ошибка обработки видео.")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


recent_photo = {}         # chat_id -> (media dict, ts): last photo seen
recent_audio = {}         # chat_id -> (media dict, ts): last audio/voice seen
pending_audio = {}        # chat_id -> {"media", "level", "ts", "started"}: interactive /shakaaudio flow

MEDIA_CMDS = ("gif", "speed", "rvideo", "sticker", "shakalimg", "asciiimg", "meme")


def _is_image_doc(obj):
    if not obj or not obj.get("file_id"):
        return False
    name = (obj.get("file_name") or "").lower()
    return (obj.get("mime_type") or "").startswith("image/") or \
        name.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"))


def find_media(msg, chat_id, want_photo=False):
    rt = msg.get("reply_to_message") or {}
    if want_photo:
        for src in (rt, msg):
            sizes = src.get("photo") or []
            if sizes:
                return sizes[-1]
            doc = src.get("document") or {}
            if _is_image_doc(doc):  # photo sent "as file"
                return doc
        item = recent_photo.get(chat_id)
        if item and time.time() - item[1] < 600:
            return item[0]
        item = recent_media.get(chat_id)
        if item and time.time() - item[1] < 600 and _is_image_doc(item[0]):
            return item[0]
        return None
    return shakal_media(msg, chat_id)


def download_telegram_media(media, tmpdir, name):
    info = api_call("getFile", {"file_id": media["file_id"]})
    if not info or not info.get("file_path"):
        return None
    path = os.path.join(tmpdir, name)
    url = "https://api.telegram.org/file/bot%s/%s" % (TOKEN, info["file_path"])
    with urllib.request.urlopen(url, timeout=90) as r, open(path, "wb") as f:
        shutil.copyfileobj(r, f, 1024 * 256)
    return path


def photo_to_ascii(data, width=48):
    from PIL import Image
    img = Image.open(__import__("io").BytesIO(data)).convert("L")
    h = max(1, int(img.height / img.width * width * 0.5))
    img = img.resize((width, h))
    chars = " .:-=+*#%@"
    px = img.load()
    return "\n".join("".join(chars[min(px[x, y] * len(chars) // 256, len(chars) - 1)]
                             for x in range(width)) for y in range(h))


def _wrap_text(text, per_line):
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > per_line and cur:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    return lines


def make_meme(data, top, bottom):
    import io
    from PIL import Image, ImageDraw, ImageFont
    img = Image.open(io.BytesIO(data)).convert("RGB")
    if img.width > 1000:
        img = img.resize((1000, int(img.height * 1000 / img.width)))
    draw = ImageDraw.Draw(img)
    size = max(16, img.width // 14)
    try:
        font = ImageFont.load_default(size=size)
    except TypeError:
        font = ImageFont.load_default()

    def draw_block(text, at_top):
        if not text:
            return
        lines = _wrap_text(text.upper(), 22)
        y = 8 if at_top else img.height - 8
        for line in reversed(lines):
            bbox = draw.textbbox((0, 0), line, font=font, stroke_width=2)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            y = y - th if not at_top else y
            draw.text(((img.width - tw) // 2, y), line, font=font, fill="white",
                      stroke_width=2, stroke_fill="black")
            y = y + th + 6 if at_top else y - 6

    draw_block(top, True)
    draw_block(bottom, False)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88)
    return out.getvalue()


def process_media_transform(chat_id, msg, kind, arg, business=None):
    status = send_message(chat_id, "⏳ Обрабатываю…", business=business)
    status_mid = status.get("message_id") if status else None

    def fail(text):
        if status_mid:
            edit_message(chat_id, status_mid, text, business=business)
        else:
            send_message(chat_id, text, business=business)

    want_photo = kind in ("shakalimg", "asciiimg", "meme") or (
        kind == "sticker" and bool(find_media(msg, chat_id, want_photo=True))
        and not touched_video(msg, chat_id))
    media = find_media(msg, chat_id, want_photo=want_photo)
    if not media:
        what = "фото" if want_photo else "видео"
        fail("🦧 Не вижу %s. Пришли его или ответь командой <code>/%s</code> на %s." %
             (what, kind, what))
        return
    if (media.get("file_size") or 0) > 20_000_000:
        fail("🦧 Файл больше 20 МБ — бот такое не скачает.")
        return
    tmp = tempfile.mkdtemp(prefix="media_")
    try:
        inp = download_telegram_media(media, tmp, "in.bin")
        if not inp:
            raise RuntimeError("download failed")
        exe = ffmpeg_exe()
        outp = os.path.join(tmp, "out")
        sent = False
        if kind in ("gif", "speed", "rvideo"):
            secs = clamp_count(arg, default=5, lo=1, hi=15) if kind == "gif" else None
            if kind == "gif":
                outp += ".gif"
                args = [exe, "-y", "-t", str(secs), "-i", inp,
                        "-vf", "fps=10,scale=480:-2:flags=lanczos", "-loop", "0", outp]
            elif kind == "speed":
                try:
                    factor = float((arg or "2").replace(",", "."))
                except ValueError:
                    factor = 2.0
                factor = max(0.25, min(factor, 4.0))
                outp += ".mp4"
                args = [exe, "-y", "-i", inp, "-filter:v", "setpts=PTS/%.3f" % factor,
                        "-an", outp]
            else:
                outp += ".mp4"
                args = [exe, "-y", "-i", inp, "-filter:v", "reverse,setpts=PTS-STARTPTS",
                        "-an", outp]
            proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
            if proc.returncode == 0 and os.path.exists(outp):
                if kind == "gif":
                    sent = send_media_file(chat_id, outp, "animation", caption="🎬 GIF",
                                           business=business, mime="image/gif", filename="out.gif")
                else:
                    sent = send_video_file(chat_id, outp, "🎬 Готово", business=business)
        elif kind == "sticker":
            outp += ".webp"
            vf = ("fps=12,scale=512:512:force_original_aspect_ratio=decrease,"
                  "pad=512:512:(ow-iw)/2:(oh-ih)/2,format=bgra")
            proc = subprocess.run([exe, "-y", "-i", inp, "-vf", vf, "-loop", "0", outp],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
            if proc.returncode == 0 and os.path.exists(outp):
                sent = send_media_file(chat_id, outp, "sticker", business=business,
                                       mime="image/webp", filename="sticker.webp")
        elif kind == "shakalimg":
            level = clamp_count(arg, default=3, lo=1, hi=10)
            vf = ",".join(shakal_filter(level).split(",")[1:])  # drop fps= for stills
            jpeg_q = 18 if level <= 6 else min(31, 18 + (level - 6) * 3)  # worse JPEG on extreme levels
            outp += ".jpg"
            proc = subprocess.run([exe, "-y", "-i", inp, "-vf", vf, "-frames:v", "1",
                                   "-q:v", str(jpeg_q), outp],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
            if proc.returncode == 0 and os.path.exists(outp):
                sent = send_media_file(chat_id, outp, "photo", caption="🦧 Шакал x%d" % level,
                                       business=business, mime="image/jpeg", filename="shakal.jpg")
        elif kind == "asciiimg":
            art = photo_to_ascii(open(inp, "rb").read())
            send_message(chat_id, "<pre>%s</pre>" % html.escape(art), business=business)
            sent = True
        elif kind == "meme":
            pieces = [p.strip() for p in (arg or "").split("|")]
            top = pieces[0] if pieces else ""
            bottom = pieces[1] if len(pieces) > 1 else ""
            if len(pieces) == 1:
                bottom, top = pieces[0], ""
            data = make_meme(open(inp, "rb").read(), top, bottom)
            mpath = os.path.join(tmp, "meme.jpg")
            open(mpath, "wb").write(data)
            sent = send_media_file(chat_id, mpath, "photo", caption="🖼 Мем готов",
                                   business=business, mime="image/jpeg", filename="meme.jpg")
        if sent:
            if status_mid:
                if business:
                    api_call("deleteBusinessMessages",
                             {"business_connection_id": business, "message_ids": [status_mid]})
                else:
                    delete_message(chat_id, status_mid)
        else:
            if status_mid:
                edit_message(chat_id, status_mid, "🦧 Не вышло обработать.", business=business)
            else:
                send_message(chat_id, "🦧 Не вышло обработать.", business=business)
    except Exception as e:
        print("[media]", e)
        if status_mid:
            edit_message(chat_id, status_mid, "🦧 Ошибка обработки.", business=business)
        else:
            send_message(chat_id, "🦧 Ошибка обработки.", business=business)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def touched_video(msg, chat_id):
    return bool(shakal_media(msg, chat_id))


HEART_PATTERN = [
    "..XX...XX..",
    ".XXXX.XXXX.",
    "XXXXXXXXXXX",
    "XXXXXXXXXXX",
    "XXXXXXXXXXX",
    ".XXXXXXXXX.",
    "..XXXXXXX..",
    "...XXXXX...",
    "....XXX....",
    ".....X.....",
]
HEART_COLORS = ["❤️", "🧡", "💛", "💚", "💙", "💜", "💖", "💗"]
RAINBOW = ["🔴", "🟠", "🟡", "🟢", "🔵", "🟣"]


def heart_frames():
    """Pixel heart: ❤️ fill on 🤍 background, colour cycling, then it fades out."""
    frames = []
    for k in range(10):  # solid red first, then colour cycling
        color = HEART_COLORS[k % len(HEART_COLORS)]
        frames.append("\n".join("".join(color if ch == "X" else "🤍" for ch in row)
                                for row in HEART_PATTERN))
    fill = [(r, c) for r, row in enumerate(HEART_PATTERN)
            for c, ch in enumerate(row) if ch == "X"]
    random.shuffle(fill)
    for k in range(1, 5):  # the hearts run out
        gone = set(fill[: int(len(fill) * k / 4)])
        frames.append("\n".join(
            "".join("🤍" if ch != "X" or (r, c) in gone else random.choice(HEART_COLORS)
                    for c, ch in enumerate(row))
            for r, row in enumerate(HEART_PATTERN)))
    frames.append("💖")
    return frames


def fire_frames():
    base = ["   🔥   ", "  🔥🔥  ", " 🔥🔥🔥 ", "🔥🔥🔥🔥"]
    return ["\n".join(base[k % 4:] + base[:k % 4]) for k in range(8)]


def matrix_frames(n=8):
    return ["\n".join("".join(random.choice("01") for _ in range(12)) for _ in range(6))
            for _ in range(n)]


def rocket_frames():
    return ["🚀",
            "🚀\n💨",
            "🚀\n 💨",
            "🚀\n  💨\n  💨",
            "🚀\n   💨\n   💨",
            "🚀✨ Поехали!"]


def spinner_frames():
    spin = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
    return ["%s Загрузка..." % c for c in spin] + ["✅ Готово!"]


def nuke_frames():
    """Epic fake nuclear strike: countdown, launch, impact, mushroom cloud,
    shockwave, fallout (purely cosmetic — no real damage anywhere)."""
    frames = []
    for i in (5, 4, 3, 2, 1):
        frames.append("☢️ ЯДЕРНЫЙ УДАР ☢️\n🚨 %d..." % i)
    frames.append("🚀 Пуск!")
    for row in (4, 3, 2, 1, 0):  # missile climbs
        lines = [""] * 6
        lines[row] = "\t\t🚀"
        if row < 5:
            lines[row + 1] = "\t\t💨"
        frames.append("\n".join(lines))
    frames.append("💥💥💥")
    cloud = [
        "          ☁️☁️☁️          ",
        "       ☁️☁️☁️☁️☁️☁️       ",
        "     ☁️☁️🔥🔥🔥☁️☁️     ",
        "    ☁️🔥🔥🔥🔥🔥☁️    ",
        "     ☁️🔥🔥🔥☁️☁️     ",
        "       ☁️🔥☁️☁️       ",
        "         ☁️☁️         ",
    ]
    for i in range(1, len(cloud) + 1):  # cloud grows row by row
        frames.append("💥\n" + "\n".join(cloud[:i]))
    full = "\n".join(cloud)
    for w in (5, 9, 13):  # shockwave rings expand
        frames.append("🌊" * w + "\n" + full + "\n" + "🌊" * w)
    frames.append("💨" * 6 + "\n" + full + "\n" + "💨" * 6)  # dust settles
    frames.append("☁️" * 4 + "\n" + "\n".join(cloud[-4:]) + "\n" + "☁️" * 4)
    frames.append("💥 БУМ! 💥\n☢️ Телефон цел — это просто анимация 😄")
    return frames


ANIMATIONS = {"heart": heart_frames, "fire": fire_frames, "matrix": matrix_frames,
              "rocket": rocket_frames, "spinner": spinner_frames, "nuke": nuke_frames}

GLITCH_CHARS = "#$@%&*!?<>01"


def hack_frames(text, max_frames=10):
    """Random symbols resolve into the text, left to right."""
    n = len(text)
    steps = min(max_frames, max(3, n))
    frames = []
    for k in range(steps):
        revealed = int(n * (k + 1) / steps)
        out = []
        for i, ch in enumerate(text):
            if ch == " ":
                out.append(" ")
            elif i < revealed:
                out.append(html.escape(ch))
            else:
                out.append(random.choice(GLITCH_CHARS))
        frames.append("".join(out))
    frames.append(html.escape(text))
    return frames


def loading_frames(text, bars=10):
    frames = []
    for k in range(bars + 1):
        filled = "■" * k + "□" * (bars - k)
        frames.append("[%s] %d%%" % (filled, int(k / bars * 100)))
    frames.append(html.escape(text))
    return frames


def magic_frames(text):
    heart = [
        "🤍🤍❤️❤️🤍🤍🤍❤️❤️🤍🤍",
        "🤍❤️❤️❤️❤️🤍❤️❤️❤️❤️🤍",
        "❤️❤️❤️❤️❤️❤️❤️❤️❤️❤️❤️",
        "🤍❤️❤️❤️❤️❤️❤️❤️❤️❤️🤍",
        "🤍🤍❤️❤️❤️❤️❤️❤️❤️🤍🤍",
        "🤍🤍🤍❤️❤️❤️❤️❤️🤍🤍🤍",
        "🤍🤍🤍🤍❤️❤️❤️🤍🤍🤍🤍",
        "🤍🤍🤍🤍🤍❤️🤍🤍🤍🤍🤍",
    ]
    return ["✨",
            "\n".join(heart),
            "\n".join(heart[:4]) + "\n✨✨✨",
            "✨ " + html.escape(text) + " ✨",
            html.escape(text)]


def wave_frames(text):
    chars = list(text)
    frames = []
    for k in range(len(chars)):
        if chars[k].isspace():
            continue
        frames.append("".join(c.upper() if i == k else c for i, c in enumerate(chars)))
    frames.append(text)
    return frames


def spoiler_frames(text):
    n = len(text)
    step = max(1, n // 8)
    frames = []
    for i in range(0, n + 1, step):
        frames.append(html.escape(text[:i]) + "<tg-spoiler>" + html.escape(text[i:]) + "</tg-spoiler>")
    frames.append(html.escape(text))
    return frames


def magnet_frames(text):
    frames = [(" " * gap).join(text) for gap in (3, 2, 1)]
    frames.append(text)
    return frames


def pacman_frames(text):
    frames = ["·" * k + "ᗧ" + html.escape(text[k:]) for k in range(len(text) + 1)]
    frames.append("ᗧ 🍒 " + html.escape(text))
    return frames


def roulette_frames(text):
    reels = ["🍒", "🍋", "7️⃣", "💎", "⭐"]
    frames = ["%s | %s | %s" % (random.choice(reels), random.choice(reels), random.choice(reels))
              for _ in range(6)]
    frames.append("7️⃣ | 7️⃣ | 7️⃣  🎉")
    frames.append(html.escape(text))
    return frames


def weather_frames(text):
    frames = ["%s\n%s" % (s, html.escape(text)) for s in ("☀️", "⛅", "🌥️", "🌧️", "⚡")]
    frames.append("⚡\n<i>%s</i>" % html.escape(text))
    frames.append("🌈 %s" % html.escape(text))
    return frames


def glitch_frames(text, n=5):
    frames = []
    for _ in range(n):
        out = []
        for ch in text:
            if ch != " " and random.random() < 0.3:
                out.append(random.choice(GLITCH_CHARS))
            else:
                out.append(html.escape(ch))
        frames.append("".join(out))
    frames.append(html.escape(text))
    return frames


def typo_frames(text):
    wrong = "Я тебя ненави"
    frames = [wrong + "▒"]
    for i in range(len(wrong) - 1, -1, -1):
        frames.append(wrong[:i] + "▒")
    step = max(1, len(text) // 8)
    for i in range(step, len(text), step):
        frames.append(html.escape(text[:i]) + "▒")
    frames.append(html.escape(text))
    return frames


def selfdestruct_frames(text):
    return ["%s\n💣 Сообщение удалится через: %d..." % (html.escape(text), n)
            for n in (3, 2, 1)]


def walk_frames(text, span=8):
    """A walker carries the text: right, then left, then right again."""
    seq = list(range(span)) + list(range(span, -1, -1)) + list(range(span // 2))
    frames = []
    for i, off in enumerate(seq):
        step = "🏃" if i % 2 else "🚶"
        frames.append(" " * off + step + " " + html.escape(text))
    frames.append(html.escape(text))
    return frames


def backrooms_frames(text):
    """Yellow hallway with a flickering lamp; the walker paces right-left-right."""
    seq = list(range(0, 6)) + list(range(6, -1, -1)) + list(range(0, 4))
    frames = []
    for i, off in enumerate(seq):
        step = "🚶" if i % 2 else "🏃"
        lamp = "💡" if i % 3 else "⬜"   # light flickers
        frames.append("\n".join([
            "🟨🟨🟨🟨%s🟨🟨🟨🟨" % lamp,
            "🟨",
            "🟨%s%s %s" % (" " * off, step, html.escape(text)),
            "🟨",
            "🟫🟫🟫🟫🟫🟫🟫🟫🟫",
        ]))
    frames.append("🚪 " + html.escape(text))
    return frames


TEXT_EFFECTS = ("hack", "magic", "loading", "wave", "spoiler", "magnet",
                "roulette", "weather", "glitch", "typo", "selfdestruct", "walk", "3dwalk",
                "backrooms", "pacmanfx", "enchant", "3dtext")
# commands whose own message is removed afterwards, leaving only the animation
EFFECT_COMMANDS = (set(TEXT_EFFECTS) | set(ANIMATIONS)
                   | {"anim", "type", "typing", "rainbow", "shakal", "myvoice", "mcfont"}
                   | set(VOICE_COMMANDS) | set(CHAR_VOICE_CMDS))


PIXEL_FONT = {
    "А": ".##./#..#/####/#..#/#..#", "Б": "###./#..#/###./#.../###.",
    "В": "###./#..#/###./#..#/###.", "Г": "####/#.../#.../#.../#...",
    "Д": ".##./#..#/#..#/####/.##.", "Е": "####/#.../###./#.../####",
    "Ж": "#..#/#..#/.##./#..#/#..#", "З": "###./#..#/.##./#..#/###.",
    "И": "#..#/#..#/##.#/#.##/#..#", "К": "#..#/#..#/###./#..#/#..#",
    "Л": "#.../#.../#.../#.../####", "М": "#..#/####/####/#..#/#..#",
    "Н": "#..#/#..#/####/#..#/#..#", "О": ".##./#..#/#..#/#..#/.##.",
    "П": "####/#..#/#..#/#..#/#..#", "Р": "###./#..#/###./#..#/#...",
    "С": ".###/#.../#.../#.../.###", "Т": ".##./####/.##./.##./.##.",
    "У": "#..#/#..#/#..#/.###/..#.", "Ф": ".##./#..#/.##./#..#/.##.",
    "Х": "#..#/#..#/.##./#..#/#..#", "Ц": "#..#/#..#/#..#/#..#/.##.",
    "Ч": "#..#/#..#/####/..##/..##", "Ш": "#..#/#..#/#..#/####/#..#",
    "Щ": "#..#/#..#/#..#/####/..##", "Ъ": "###./#..#/###./#.../###.",
    "Ы": "#..#/#..#/###./#..#/###.", "Ь": "####/#.../####/#.../####",
    "Э": ".###/#.../###./#.../.###", "Ю": "#..#/#..#/#..#/####/..#.",
    "Я": ".##./#..#/.##./..#./..#.",
    "0": ".##./#..#/#..#/#..#/.##.", "1": "..#./.##./..#./..#./.###",
    "2": "###./...#/..#./.#../####", "3": "###./...#/.##./...#/###.",
    "4": "#..#/#..#/####/..#./..#.", "5": "####/#.../###./...#/###.",
    "6": ".##./#.../###./#..#/.##.", "7": "####/...#./..#./.#../.#..",
    "8": ".##./#..#/.##./#..#/.##.", "9": ".##./#..#/.###/...#/.##.",
}
PIXEL_LATIN = {"A": "А", "B": "В", "C": "С", "D": "Д", "E": "Е", "F": "Ф", "G": "Г",
               "H": "Н", "I": "І", "J": "Й", "K": "К", "L": "Л", "M": "М", "N": "Н",
               "O": "О", "P": "Р", "Q": "К", "R": "Р", "S": "С", "T": "Т", "U": "У",
               "V": "В", "W": "В", "X": "Х", "Y": "У", "Z": "З"}


def blocktext_render(text):
    """Big Minecraft-style block letters (5 rows), wrapped at 10 glyphs."""
    text = (text or "").upper().replace("Ё", "Е")[:60]
    glyphs = []
    for ch in text:
        g = PIXEL_FONT.get(ch)
        if g is None and ch in PIXEL_LATIN:
            g = PIXEL_FONT.get(PIXEL_LATIN[ch])
        if g is None:
            g = "    /    /    /    /    " if ch == " " else "####/#..#/####/#..#/####"
        glyphs.append(g.split("/"))
    lines = []
    for i in range(0, len(glyphs), 10):
        chunk = glyphs[i:i + 10]
        for r in range(5):
            lines.append(" ".join(g[r] for g in chunk).replace("#", "█").replace(".", " ").rstrip())
        lines.append("")
    return "<pre>%s</pre>" % html.escape("\n".join(lines).rstrip())


MC_FONT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "assets", "PressStart2P.ttf")
MC_COLORS = {"white": "#FFFFFF", "yellow": "#FFFF55", "gold": "#FFAA00",
             "aqua": "#55FFFF", "green": "#55FF55", "red": "#FF5555",
             "blue": "#5555FF", "purple": "#FF55FF", "gray": "#AAAAAA"}


def mcfont_parse(text):
    """'red Привет' -> ('#FF5555', 'Привет'); otherwise white."""
    bits = (text or "").strip().split(None, 1)
    if bits and bits[0].lower() in MC_COLORS and len(bits) == 2:
        return MC_COLORS[bits[0].lower()], bits[1]
    return "#FFFFFF", (text or "").strip()


def mcfont_gif(text, color="#FFFFFF"):
    """Animated GIF: text typed out in a Minecraft-style pixel font (Press Start 2P, OFL)."""
    import io
    from PIL import Image, ImageDraw, ImageFont
    text = " ".join((text or "").split())[:80]
    if not text or not os.path.exists(MC_FONT_PATH):
        return None
    size = 24
    try:
        font = ImageFont.truetype(MC_FONT_PATH, size)
    except Exception:
        return None
    max_w = 640
    lines, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if font.getlength(trial) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    line_h = int(size * 1.6)
    pad = 16
    width = int(max(font.getlength(l) for l in lines)) + pad * 2 + 24
    height = pad * 2 + line_h * len(lines)

    def frame(reveal):
        img = Image.new("RGB", (width, height), (24, 24, 24))
        draw = ImageDraw.Draw(img)
        left = reveal
        for li, line in enumerate(lines):
            part = line[:max(left, 0)]
            left -= len(line) + 1
            x, y = pad, pad + li * line_h
            if part:
                draw.text((x + 3, y + 3), part, font=font, fill=(64, 64, 64))
                draw.text((x, y), part, font=font, fill=color)
            if left < 0:  # cursor right after the last drawn character
                cx = x + int(font.getlength(part)) + 2
                draw.text((cx, y), "_", font=font, fill=color)
        return img

    total = len(text)
    step = max(1, total // 20)
    frames = [frame(i) for i in range(step, total + 1, step)]
    if not frames or len(frames[-1].getbbox()) == 0:
        frames.append(frame(total))
    if frames[-1] is not frame(total):
        frames.append(frame(total))
    buf = io.BytesIO()
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:],
                   duration=110, loop=0, optimize=False)
    return buf.getvalue()


def process_mcfont(chat_id, text, business=None):
    color, clean = mcfont_parse(text)
    data = mcfont_gif(clean, color)
    if not data:
        send_message(chat_id, blocktext_render(clean), business=business)
        return
    tmp = tempfile.mkdtemp(prefix="mcfont_")
    try:
        path = os.path.join(tmp, "mcfont.gif")
        open(path, "wb").write(data)
        if not send_media_file(chat_id, path, "animation", caption="⛏️ Minecraft font",
                               business=business, mime="image/gif", filename="mcfont.gif"):
            send_message(chat_id, blocktext_render(clean), business=business)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def text3d_frames(text):
    frames = []
    for k in range(5):
        frames.append(" " * k + "░" * len(text) + "\n" + " " * (k // 2) + html.escape(text))
    frames.append(html.escape(text))
    return frames


def enchant_frames(text):
    frames = ["✨ " + f + " ✨" for f in hack_frames(text)]
    frames.append("✨ " + html.escape(text) + " ✨")
    return frames


def text_effect(cmd, content):
    """(frames, delay, delete_at_end) for text effects, None if not one of them."""
    table = {"hack": (hack_frames, 0.6), "magic": (magic_frames, 0.8),
             "loading": (loading_frames, 0.35), "wave": (wave_frames, 0.5),
             "spoiler": (spoiler_frames, 0.6), "magnet": (magnet_frames, 0.6),
             "pacmanfx": (pacman_frames, 0.5), "roulette": (roulette_frames, 0.4),
             "weather": (weather_frames, 0.8), "glitch": (glitch_frames, 0.5),
             "typo": (typo_frames, 0.4), "walk": (walk_frames, 0.4),
             "3dwalk": (walk_frames, 0.4), "backrooms": (backrooms_frames, 0.5),
             "enchant": (enchant_frames, 0.5), "3dtext": (text3d_frames, 0.5)}
    if cmd == "selfdestruct":
        return selfdestruct_frames(content), 1.0, True
    if cmd in table:
        fn, delay = table[cmd]
        return fn(content), delay, False
    return None


def rainbow_frames(text, max_frames=6):
    chars = [c for c in text if not c.isspace()][:20]
    if not chars:
        return []
    return [" ".join("%s%s" % (RAINBOW[(i + k) % len(RAINBOW)], html.escape(c))
                     for i, c in enumerate(chars))
            for k in range(max_frames)]


def play_frames(chat_id, frames, delay=0.8, business=None, final_delete=False):
    if not frames:
        return
    res = send_message(chat_id, frames[0], business=business)
    if not res or not res.get("message_id"):
        return
    mid = res["message_id"]
    for f in frames[1:]:
        time.sleep(delay)
        edit_message(chat_id, mid, f, business=business)
    if final_delete:
        time.sleep(delay)
        if business:
            api_call("deleteBusinessMessages",
                     {"business_connection_id": business, "message_ids": [mid]})
        else:
            delete_message(chat_id, mid)


def apply_supermute(chat_id, target_id, target_name, mins=10, business=None):
    """Super-mute after a nuke: Telegram restriction in groups + auto-delete list."""
    protected = business_owner(business) if business else DEV_ID
    if protected is not None and target_id == protected:
        # the owner can never be supermuted (not by others, not by himself)
        send_message(chat_id, "🛡 Владельца замутить нельзя.", business=business)
        return False
    if chat_id < 0 and not business:
        member = api_call("getChatMember", {"chat_id": chat_id, "user_id": target_id})
        if member and member.get("status") in ("administrator", "creator"):
            send_message(chat_id, "🛡 Админа ядеркой не замутить.", business=business)
            return False
    key = _mkey(chat_id, target_id, business)
    until = int(time.time()) + max(1, int(mins)) * 60
    muted[key] = until
    shield_muted.add(key)  # nuke supermute sticks even in restore mode
    save_muted()
    log_mod(chat_id, "🤐 Супермут: %s на %s" % (target_name, format_duration(mins)))
    if chat_id < 0 and not business:
        api_call("restrictChatMember", {"chat_id": chat_id, "user_id": target_id,
                                        "permissions": {"can_send_messages": False},
                                        "until_date": until})
    send_message(chat_id, "🤐 СУПЕРМУТ! %s, нахуй мут на %d мин после ядерки. "
                         "Каждое сообщение удаляется. И нахуй взорвётся! 💥"
                 % (html.escape(target_name), max(1, int(mins))), business=business)
    return True


def shield_enabled(chat_id):
    return chat_id not in shield_disabled


def normalize_cmd(raw):
    """Canonical command name: '/с.м.е.р.т@bot' -> 'smert', '/мут' -> 'mute'."""
    c = (raw or "").strip().split("@")[0].lower().lstrip("/")
    compact = c.replace(".", "").replace("_", "")
    if compact in ("смерт", "смёрт", "smert", "smerte"):
        return "smert"
    aliases = {"мут": "mute", "супермут": "supermute", "ядерка": "nuke",
               "дыра": "blackhole", "чёрнаядыра": "blackhole", "чернаядыра": "blackhole",
               "закрыть": "lockdown", "локдаун": "lockdown",
               "открыть": "unlock", "журнал": "mutelog", "лог": "mutelog",
               "бан": "ban", "забанить": "ban", "разбан": "unban",
               "разбанить": "unban"}
    return aliases.get(c) or aliases.get(compact) or c


SMERTE_ON_TEXT = (
    "☠️ <b>С.М.Е.Р.Т. АКТИВИРОВАН</b> ☠️\n"
    "<i>Смертельный Механизм Эпичного Реагирования и Триггера</i>\n\n"
    "🛡 Щит владельца: <b>включён</b>\n"
    "♻️ Автоантимут: <b>включён</b> — удалённые сообщения владельца вернутся сами\n"
    "💥 Попытка мута/ядерки по владельцу отразится супермутом на 30 мин на атакующего\n"
    "Выключить: <code>/s_m_e_r_t off</code>")


def activate_smerte(chat_id, protected_id=None, business=None):
    """☠️ С.М.Е.Р.Т.: absolute owner protection in this chat — shield and
    auto-antimute on, deleted owner messages auto-return, owner mute lifted."""
    protected = protected_id if protected_id is not None else DEV_ID
    smerte_chats.add(chat_id)
    shield_disabled.discard(chat_id)
    autoantimute_disabled.discard(chat_id)
    restore_mode[chat_id] = True
    if protected is not None:
        key = _mkey(chat_id, protected, business)
        had = muted.pop(key, None)
        shield_muted.discard(key)
        if had:
            save_muted()
    send_message(chat_id, SMERTE_ON_TEXT, business=business)
    return True


def deactivate_smerte(chat_id, business=None):
    smerte_chats.discard(chat_id)
    shield_disabled.add(chat_id)
    autoantimute_disabled.add(chat_id)
    restore_mode[chat_id] = False
    send_message(chat_id, "☠️ С.М.Е.Р.Т. деактивирован: щит и автоантимут в этом чате выключены.",
                 business=business)


def parse_duration(arg, default=10, hi=10080):
    """Mute duration in minutes: '10' = 10 min, '30с', '30м', '2ч', '1ч30м',
    '1д', '1н' (week), '2h', '1d'. Anything unparseable -> default."""
    s = (arg or "").strip().lower().replace(" ", "")
    if not s:
        return max(1, min(default, hi))
    if s.isdigit():
        return max(1, min(int(s), hi))
    units = {"с": 1 / 60, "s": 1 / 60, "мин": 1, "м": 1, "m": 1, "ч": 60, "h": 60,
             "д": 1440, "d": 1440, "н": 10080, "w": 10080}
    total = 0.0
    for num, unit in re.findall(r"(\d+)(мин|м|m|ч|h|д|d|н|w|с|s)", s):
        total += int(num) * units[unit]
    if total <= 0:
        return max(1, min(default, hi))
    return max(1, min(int(round(total)), hi))


def format_duration(mins):
    mins = max(1, int(mins))
    if mins < 60:
        return "%d мин" % mins
    days, rem = divmod(mins, 1440)
    hours, minutes = divmod(rem, 60)
    parts = []
    if days:
        parts.append("%d д" % days)
    if hours:
        parts.append("%d ч" % hours)
    if minutes and not days:
        parts.append("%d мин" % minutes)
    return " ".join(parts)


MAX_MOD_LOG = 100


def log_mod(chat_id, text):
    """Remember a moderation action for /mutelog (ephemeral, per chat)."""
    items = mod_log.setdefault(chat_id, [])
    items.append((time.time(), text))
    del items[:-MAX_MOD_LOG]


def mod_log_text(chat_id, arg=""):
    n = clamp_count(arg, default=10, lo=1, hi=50)
    items = mod_log.get(chat_id) or []
    if not items:
        return "📜 Журнал модерации пуст."
    lines = ["📜 <b>Журнал модерации</b> (последние %d):" % min(n, len(items))]
    for ts, entry in items[-n:]:
        stamp = datetime.datetime.fromtimestamp(ts).strftime("%d.%m %H:%M")
        lines.append("• %s — %s" % (stamp, html.escape(entry)))
    return "\n".join(lines)


def blackhole_frames():
    chars = ["🕳", "🌀", "⚫", "✨", "🌌"]
    frames = ["🕳 <b>ЧЁРНАЯ ДЫРА ОТКРЫВАЕТСЯ…</b>"]
    for k in range(5):
        rows = []
        for y in range(5):
            row = []
            for x in range(5):
                d = abs(x - 2) + abs(y - 2)
                row.append("🕳" if d == 0 else chars[(k + d) % len(chars)])
            rows.append("".join(row))
        frames.append("\n".join(rows))
    frames.append("💫 <b>ВСЁ ЗАСАСЫВАЕТ В ЧЁРНУЮ ДЫРУ!</b> 💫")
    frames.append("🕳 <b>ЧЁРНАЯ ДЫРА ЗАКРЫТА.</b>")
    return frames


def play_blackhole(chat_id, launcher_id, launcher_name, target_id, target_name,
                    mins=10080, business=None):
    """Epic black-hole animation, then a long supermute of the target."""
    play_frames(chat_id, blackhole_frames(), 0.55, business=business)
    protected = business_owner(business) if business else DEV_ID
    if protected is not None and target_id == protected and launcher_id != protected:
        if business and not shield_enabled(chat_id):
            send_message(chat_id, "🛡 Владельца чёрной дырой не замутить.", business=business)
            return
        shield_reflect(chat_id, launcher_id, launcher_name, kind="blackhole",
                       mins=10080, business=business)
        return
    if apply_supermute(chat_id, target_id, target_name, mins=mins, business=business):
        log_mod(chat_id, "🕳 Чёрная дыра: %s на %s" % (target_name, format_duration(mins)))
        send_message(chat_id, "🕳 <b>ЧЁРНАЯ ДЫРА</b>: %s поглощён на <b>%s</b>. "
                             "Каждое сообщение исчезает. Выйти досрочно: /antimuteme "
                             "(в группе — /unmute ответом)." %
                     (html.escape(target_name), format_duration(mins)), business=business)


def start_lockdown(chat_id, mins, by="админ", business=None):
    """Close a group: only admins can write until /unlock or the timer ends."""
    old = lockdown_timers.pop(chat_id, None)
    if old:
        old.cancel()
    res = api_call("setChatPermissions", {"chat_id": chat_id,
                                          "permissions": {"can_send_messages": False}})
    if not res:
        send_message(chat_id, "🔒 Не вышло: боту нужно быть админом с правом «Ограничивать участников».",
                     business=business)
        return False
    until = time.time() + mins * 60
    lockdown_state[chat_id] = until
    timer = threading.Timer(mins * 60, _auto_unlock, args=(chat_id, until))
    timer.daemon = True
    timer.start()
    lockdown_timers[chat_id] = timer
    log_mod(chat_id, "🔒 Чат закрыт на %s (%s)" % (format_duration(mins), by))
    send_message(chat_id, "🔒 <b>ЧАТ ЗАКРЫТ</b> на <b>%s</b>. Писать могут только админы.\n"
                          "Разблокировать досрочно: /unlock" % format_duration(mins))
    return True


def _auto_unlock(chat_id, until):
    if lockdown_state.get(chat_id) != until:  # already unlocked or renewed
        return
    lift_lockdown(chat_id, automatic=True)


def lift_lockdown(chat_id, by="админ", automatic=False):
    timer = lockdown_timers.pop(chat_id, None)
    if timer:
        timer.cancel()
    lockdown_state.pop(chat_id, None)
    res = api_call("setChatPermissions", {"chat_id": chat_id, "permissions": FULL_PERMS})
    if res:
        log_mod(chat_id, "🔓 Чат открыт (%s)" % ("автоматически" if automatic else by))
        send_message(chat_id, "🔓 Чат снова открыт." if automatic
                     else "🔓 Чат открыт (%s)." % html.escape(by))
    else:
        send_message(chat_id, "🔓 Не вышло открыть: нужны права админа.")
    return True


def handle_mod_extra(cmd, arg, text, msg, chat_id, uid, name, is_private=False,
                      business=None, owner=None):
    """Mute-family extras for both groups and chat-automation conversations:
    /blackhole, /lockdown, /unlock, /mutelog."""
    if cmd == "mutelog":
        if business and owner is not None and uid != owner:
            return True
        if not business and not is_private and not is_chat_admin(chat_id, uid):
            send_message(chat_id, "🛡 Журнал модерации — только админам чата.")
            return True
        send_message(chat_id, mod_log_text(chat_id, arg), business=business)
        return True
    if cmd in ("lockdown", "unlock"):
        if business or is_private:
            send_message(chat_id, "🔒 /lockdown и /unlock работают в группах: чат закрывается, "
                                  "писать могут только админы.", business=business)
            return True
        if not is_chat_admin(chat_id, uid):
            send_message(chat_id, "🛡 Только админ чата может это делать.")
            return True
        if cmd == "unlock" or (arg or "").lower() in ("off", "выкл", "0"):
            lift_lockdown(chat_id, by=name)
        else:
            start_lockdown(chat_id, parse_duration(arg, default=10, hi=1440), by=name)
        return True
    if cmd == "blackhole":
        tid, tname = reply_target(msg)
        if business:
            if owner is not None and uid != owner:
                if shield_enabled(chat_id):
                    shield_reflect(chat_id, uid, name, kind="blackhole", mins=10080,
                                    business=business)
                else:
                    send_message(chat_id, "🛡 Мут может ставить только владелец аккаунта.",
                                 business=business)
                return True
            if not tid:
                tid, tname = uid, name
            if owner is not None and tid == owner:
                send_message(chat_id, "Себя мутить нельзя 🙂", business=business)
                return True
        else:
            if is_private:
                send_message(chat_id, "🛠 В личке со мной мутить некого. Чёрная дыра работает "
                                      "в группах и в переписках.")
                return True
            if DEV_ID is not None and tid == DEV_ID and uid != DEV_ID:
                shield_reflect(chat_id, uid, name, kind="blackhole", mins=10080)
                return True
            if not is_chat_admin(chat_id, uid):
                send_message(chat_id, "🛡 Только админ чата может это делать.")
                return True
            if not tid:
                tid, tname = uid, name
        mins = parse_duration(arg, default=10080, hi=MAX_MUTE_MIN)
        threading.Thread(target=play_blackhole,
                         args=(chat_id, uid, name, tid, tname, mins, business),
                         daemon=True).start()
        return True
    return False


PUNISH_ACTIONS = {
    "m10": ("mute", 10, "🤐 Мут 10 мин"),
    "m60": ("mute", 60, "🤐 Мут 1 час"),
    "m1440": ("mute", 1440, "🤐 Мут 1 день"),
    "hole": ("blackhole", 10080, "🕳 Чёрная дыра (7 дн)"),
    "nuke": ("nuke", 10, "☢️ Ядерка (10 мин)"),
    "ban": ("ban", 0, "🚫 Бан навсегда"),
    "ban1440": ("ban", 1440, "🚫 Бан на 1 день"),
    "unban": ("unban", 0, "🔓 Разбанить"),
    "kick": ("kick", 0, "👢 Кик"),
    "un": ("unmute", 0, "🔊 Размутить"),
}


def punish_keyboard(target_id, group=True):
    rows = [[btn("🤐 10 мин", "pun:m10:%d" % target_id),
             btn("🤐 1 час", "pun:m60:%d" % target_id),
             btn("🤐 1 день", "pun:m1440:%d" % target_id)],
            [btn("🕳 Чёрная дыра", "pun:hole:%d" % target_id),
             btn("☢️ Ядерка", "pun:nuke:%d" % target_id)],
            [btn("🚫 Бан навсегда", "pun:ban:%d" % target_id),
             btn("🚫 Бан 1 день", "pun:ban1440:%d" % target_id)]]
    if group:
        rows.append([btn("👢 Кик", "pun:kick:%d" % target_id),
                     btn("🔓 Разбанить", "pun:unban:%d" % target_id),
                     btn("🔊 Размутить", "pun:un:%d" % target_id)])
    else:
        rows.append([btn("🔓 Разбанить", "pun:unban:%d" % target_id),
                     btn("🔊 Размутить", "pun:un:%d" % target_id)])
    return kb(rows)


def punish_target_name(chat_id, target):
    return punish_targets.get((chat_id, target)) or user_names.get(target) or "участник"


def handle_punish_callback(data, cb_id, chat_id, uid, name, cq):
    """Buttons of the /punish panel: mute 10m/1h/1d, blackhole, nuke, kick, unmute."""
    parts = data.split(":")
    action = parts[1] if len(parts) > 2 else ""
    try:
        target = int(parts[2])
    except (IndexError, ValueError):
        answer_callback(cb_id, "Ошибка кнопки")
        return
    info = PUNISH_ACTIONS.get(action)
    if not info:
        answer_callback(cb_id, "Неизвестное действие")
        return
    kind, mins, label = info
    conn = cq.get("business_connection_id")
    owner = business_owner(conn) if conn else None
    if conn:
        if owner is not None and uid != owner:
            answer_callback(cb_id, "🛡 Только владелец аккаунта", alert=True)
            return
    else:
        if chat_id > 0 or not is_chat_admin(chat_id, uid):
            answer_callback(cb_id, "🛡 Только админ чата", alert=True)
            return
        if target == DEV_ID and uid != DEV_ID:
            answer_callback(cb_id, "🛡 Владельца наказать нельзя", alert=True)
            return
    if target == uid or (owner is not None and target == owner):
        answer_callback(cb_id, "Себя наказать нельзя 🙂", alert=True)
        return
    tname = punish_target_name(chat_id, target)
    now = int(time.time())
    mkey = _mkey(chat_id, target, conn)
    if kind == "mute":
        if conn:
            muted[mkey] = now + mins * 60
            save_muted()
            log_mod(chat_id, "🤐 Мут: %s на %s (%s)" % (tname, format_duration(mins), name))
            send_message(chat_id, "🤐 Мут на %s: его сообщения в этом чате будут удаляться." %
                         format_duration(mins),
                         kb=[[btn("🔊 Снять мут", "unmute:%d" % target)]], business=conn)
        else:
            prob = bot_rights_problem(chat_id)
            if prob:
                answer_callback(cb_id, "🛡 Мут не сработает: %s" % prob, alert=True)
                return
            member = api_call("getChatMember", {"chat_id": chat_id, "user_id": target})
            if member and member.get("status") in ("administrator", "creator"):
                answer_callback(cb_id, "🛡 Нельзя замутить админа или владельца чата", alert=True)
                return
            until = now + mins * 60
            res = api_call("restrictChatMember",
                            {"chat_id": chat_id, "user_id": target,
                             "permissions": {"can_send_messages": False}, "until_date": until})
            if not res:
                answer_callback(cb_id, "Не вышло: нужны права админа", alert=True)
                return
            muted[mkey] = until
            save_muted()
            log_mod(chat_id, "🤐 Мут: %s на %s (%s)" % (tname, format_duration(mins), name))
            send_message(chat_id, "🤐 %s в муте на %s. Каждое сообщение удаляется." %
                         (html.escape(tname), format_duration(mins)),
                         kb=[[btn("🔊 Снять мут", "unmute:%d" % target)]])
    elif kind == "ban":
        until = 0 if not mins else now + mins * 60
        label = "навсегда" if not until else "на " + format_duration(mins)
        if conn:
            banned[mkey] = until
            save_banned()
            if muted.pop(mkey, None) is not None:
                save_muted()
            shield_muted.discard(mkey)
            log_mod(chat_id, "🚫 Бан: %s %s (%s)" % (tname, label, name))
            send_message(chat_id, "🚫 <b>%s</b> забанен %s. Его сообщения удаляются." %
                         (html.escape(tname), label),
                         kb=[[btn("🔓 Разбанить", "unban:%d" % target)]], business=conn)
        else:
            payload = {"chat_id": chat_id, "user_id": target}
            if until:
                payload["until_date"] = until
            res = api_call("banChatMember", payload)
            if not res:
                answer_callback(cb_id, "Не вышло: нужны права админа", alert=True)
                return
            banned[(chat_id, target)] = until
            save_banned()
            log_mod(chat_id, "🚫 Бан: %s %s (%s)" % (tname, label, name))
            send_message(chat_id, "🚫 %s забанен %s." % (html.escape(tname), label),
                         kb=[[btn("🔓 Разбанить", "unban:%d" % target)]])
    elif kind == "unban":
        had = banned.pop(mkey, None)
        save_banned()
        if not conn and had is not None:
            api_call("unbanChatMember", {"chat_id": chat_id, "user_id": target})
        log_mod(chat_id, "🔓 Разбан: %s (%s)" % (tname, name))
        send_message(chat_id, ("🔓 %s разбанен." % html.escape(tname)) if had is not None
                     else "Он не в бане.", business=conn)
    elif kind == "nuke":
        threading.Thread(target=play_nuke,
                         args=(chat_id, uid, name, target, tname, mins, conn),
                         daemon=True).start()
    elif kind == "blackhole":
        threading.Thread(target=play_blackhole,
                         args=(chat_id, uid, name, target, tname, mins, conn),
                         daemon=True).start()
    elif kind == "kick":
        if conn:
            answer_callback(cb_id, "👢 Кик работает только в группах", alert=True)
            return
        res = api_call("banChatMember", {"chat_id": chat_id, "user_id": target})
        if res:
            api_call("unbanChatMember", {"chat_id": chat_id, "user_id": target})
            log_mod(chat_id, "👢 Кик: %s (%s)" % (tname, name))
            send_message(chat_id, "👢 %s кикнут из чата." % html.escape(tname))
        else:
            answer_callback(cb_id, "Не вышло: нужны права админа", alert=True)
            return
    elif kind == "unmute":
        muted.pop(mkey, None)
        shield_muted.discard(mkey)
        save_muted()
        if not conn:
            api_call("restrictChatMember", {"chat_id": chat_id, "user_id": target,
                                             "permissions": FULL_PERMS})
        log_mod(chat_id, "🔊 Размут: %s (%s)" % (tname, name))
        send_message(chat_id, "🔊 Мут снят: %s" % html.escape(tname), business=conn)
    answer_callback(cb_id, "✅ " + label)


def shield_reflect(chat_id, attacker_id, attacker_name, kind="mute", mins=10,
                   business=None, counter_nuke=False):
    """Reflected attack: the attacker's own words, the shield flare-up, then
    the same kind of strike lands back on the attacker."""
    if chat_id in smerte_chats:  # ☠️ С.М.Е.Р.Т. active: counter-strike hits harder
        mins = max(int(mins), 30)
    send_message(chat_id, "💬 «Это моё владение. У него слишком много ауры для мута, "
                          "но я попытаюсь…» — %s" % html.escape(attacker_name), business=business)
    send_message(chat_id, "🛡 Владелец отразил атаку!", business=business)
    if counter_nuke:
        play_frames(chat_id, nuke_frames(), 0.65, business=business)
    apply_supermute(chat_id, attacker_id, attacker_name, mins=mins, business=business)
    shield_muted.add(_mkey(chat_id, attacker_id, business))
    log_mod(chat_id, "🛡 Отражение атаки (%s): %s — супермут на %s" %
            (kind, attacker_name, format_duration(mins)))


def play_nuke(chat_id, launcher_id, launcher_name, target_id, target_name,
              mins=10, business=None):
    """Play the explosion, then automatically super-mute the target.

    Shield: nuking the owner (business owner / bot developer) backfires —
    the launcher gets the supermute instead. The owner can never be muted,
    even by his own nuke (e.g. a reply to an already-deleted message)."""
    play_frames(chat_id, nuke_frames(), 0.65, business=business)
    if target_id is None:
        send_message(chat_id, "☢️ Ядерка взорвалась вхолостую — цель не найдена. "
                              "Ответь на сообщение того, кого хочешь накрыть.", business=business)
        return
    protected = business_owner(business) if business else DEV_ID
    if protected is not None and target_id == protected:
        if launcher_id != protected:
            if business and not shield_enabled(chat_id):
                send_message(chat_id, "🛡 Владельца ядеркой не замутить.", business=business)
                return
            shield_reflect(chat_id, launcher_id, launcher_name, kind="nuke", mins=mins,
                           business=business, counter_nuke=True)
            return
        # owner's own nuke landed on himself (e.g. the replied message was deleted):
        # never mute the owner — his messages must not be deleted
        send_message(chat_id, "😎 Ядерка рванула, но владельца не замутить. "
                              "Ответь на сообщение цели в следующий раз.", business=business)
        log_mod(chat_id, "☢️ Ядерка владельца по себе — без мута")
        return
    log_mod(chat_id, "☢️ Ядерка: %s → %s на %s" % (launcher_name, target_name, format_duration(mins)))
    apply_supermute(chat_id, target_id, target_name, mins=mins, business=business)


def nuke_target(chat_id, uid, name, msg):
    """Who gets super-muted: the replied-to author, or the launcher themselves.
    If the command was a reply but its author is gone (deleted message), return
    None — never fall back to self-muting the launcher in that case."""
    rt = msg.get("reply_to_message") or {}
    if rt:
        tid, tname = reply_target(msg)
        return (tid, tname) if tid else (None, None)
    uname = (msg.get("from") or {}).get("username")
    return uid, ("@" + uname) if uname else name


def maybe_auto_reply_nuke(chat_id, uid, name, msg, business=None):
    """Automatic reply strike: the owner's plain reply to somebody's message
    nukes that author (explosion + supermute) — no command needed. Callers gate
    this to the owner/developer; already-muted, self and bot authors are skipped."""
    rt = msg.get("reply_to_message") or {}
    author = rt.get("from") or {}
    tid = author.get("id")
    if not tid or tid == uid or author.get("is_bot"):
        return False
    key = _mkey(chat_id, tid, business)
    until = muted.get(key)
    if until and until > time.time():
        return False
    tname = ("@" + author["username"]) if author.get("username") else (author.get("first_name") or "цель")
    shield_muted.add(key)  # sticks even in restore mode
    threading.Thread(target=play_nuke, args=(chat_id, uid, name, tid, tname, 10, business),
                     daemon=True).start()
    return True


def take_pending_effect(chat_id, uid):
    item = pending_effects.pop((chat_id, uid), None)
    if not item:
        return None
    eff, ts = item
    return eff if time.time() - ts < 120 else None


def run_effect(chat_id, cmd, content, business=None):
    """Run any text effect by name (used by commands, buttons and pending text)."""
    if cmd == "mcfont":
        threading.Thread(target=process_mcfont, args=(chat_id, content, business),
                         daemon=True).start()
        return
    if cmd in ("blocktext", "pixeltext", "mcblock"):
        send_message(chat_id, blocktext_render(content), business=business)
        return
    if cmd in CHAR_VOICE_CMDS:
        threading.Thread(target=process_voice,
                         args=(chat_id, content, "ru-RU-DmitryNeural", business),
                         kwargs={"character": CHAR_VOICE_CMDS[cmd]}, daemon=True).start()
        return
    if cmd in VOICE_COMMANDS:
        _v, _r, _p = tts_params(cmd)
        threading.Thread(target=process_voice, args=(chat_id, content, _v, business), kwargs={"rate": _r, "pitch": _p},
                         daemon=True).start()
        return
    if cmd in ("ai", "neuro", "askai"):
        threading.Thread(target=process_ai, args=(chat_id, content, business), daemon=True).start()
        return
    if cmd in ("aiimage", "aipic"):
        threading.Thread(target=process_ai_image, args=(chat_id, content, business),
                         daemon=True).start()
        return
    if cmd == "anim":
        threading.Thread(target=play_animation, args=(chat_id, content, business), daemon=True).start()
        return
    if cmd in ("type", "typing"):
        threading.Thread(target=play_typing, args=(chat_id, content, business), daemon=True).start()
        return
    if cmd == "rainbow":
        threading.Thread(target=play_frames,
                         args=(chat_id, rainbow_frames(content), 0.5, business), daemon=True).start()
        return
    eff = text_effect(cmd, content)
    if eff:
        threading.Thread(target=play_frames, args=(chat_id, eff[0], eff[1], business),
                         kwargs={"final_delete": eff[2]}, daemon=True).start()


def play_countdown(chat_id, n):
    res = send_message(chat_id, "⏳ <b>%d</b>" % n)
    if not res or not res.get("message_id"):
        return
    mid = res["message_id"]
    for i in range(n - 1, 0, -1):
        time.sleep(1)
        edit_message(chat_id, mid, "⏳ <b>%d</b>" % i)
    time.sleep(1)
    edit_message(chat_id, mid, "🚀 Поехали!")


TRUTHS = ["Какая твоя самая смешная история за прошлый год?",
          "Что ты скрываешь от друзей?", "Какой твой самый большой страх?",
          "Что бы ты сделал, если бы мог летать один день?"]
DARES = ["Напиши предыдущему собеседнику «ты классный»",
         "Отправь голосовое, где поёшь припев любимой песни",
         "Сделай 10 приседаний и напиши «готово»",
         "Напиши своё имя наоборот"]
RIDDLES = [("Зимой и летом одним цветом.", "ёлка"),
           ("Висит — не качается, язык — не разговаривает.", "язык"),
           ("Не куст, а с листочками, не рубашка, а сшита.", "книга"),
           ("Что идёт, а ног нет?", "время"),
           ("Чем больше из неё берёшь, тем больше становится.", "яма")]

JOKES = [
    "Почему программисты путают Хэллоуин и Рождество? Потому что Oct 31 == Dec 25.",
    "Оптимист: стакан наполовину полон. Пессимист: наполовину пуст. Программист: стакан в два раза больше, чем нужно.",
    "Я не ленивый, я в энергосберегающем режиме.",
    "Улитка опоздала на работу — у неё был медленный интернет.",
    "Змейка съела яблоко и задумалась о смысле жизни.",
]
FACTS = [
    "У осьминога три сердца.",
    "Мёд не портится: находили съедобный мёд возрастом 3000 лет.",
    "Свет от Солнца летит до Земли около 8 минут.",
    "В Python есть модуль antigravity: import antigravity открывает комикс.",
    "У улиток тысячи мелких зубов на языке-тёрке.",
]
QUOTES = [
    "«Не откладывай на завтра то, что можно отложить на послезавтра.»",
    "«Работает? Не трогай!»",
    "«Простота лучше сложности.»",
    "«Играй, пока играется.»",
]


CALC_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
            ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
            ast.Mod: operator.mod, ast.Pow: operator.pow,
            ast.USub: operator.neg, ast.UAdd: operator.pos}


def safe_calc(expr):
    """Calculator without eval(): only numbers and arithmetic."""
    if len(expr) > 100:
        raise ValueError("слишком длинное выражение")

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in CALC_OPS:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and (abs(b) > 100 or abs(a) > 10 ** 6):
                raise ValueError("слишком большое число")
            return CALC_OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and type(n.op) in CALC_OPS:
            return CALC_OPS[type(n.op)](ev(n.operand))
        raise ValueError("можно только числа и + - * / // % **")

    return ev(ast.parse(expr, mode="eval"))


# ---------------------------------------------------------------- text transforms

MORSE = {
    # Cyrillic
    "а": ".-", "б": "-...", "в": ".--", "г": "--.", "д": "-..", "е": ".", "ж": "...-",
    "з": "--..", "и": "..", "й": ".---", "к": "-.-", "л": ".-..", "м": "--", "н": "-.",
    "о": "---", "п": ".--.", "р": ".-.", "с": "...", "т": "-", "у": "..-", "ф": "..-.",
    "х": "....", "ц": "-.-.", "ч": "---.", "ш": "----", "щ": "--.-", "ъ": "--.--",
    "ы": "-.--", "ь": "-..-", "э": "..-..", "ю": "..--", "я": ".-.-",
    # Latin
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..", "e": ".", "f": "..-.", "g": "--.",
    "h": "....", "i": "..", "j": ".---", "k": "-.-", "l": ".-..", "m": "--", "n": "-.",
    "o": "---", "p": ".--.", "q": "--.-", "r": ".-.", "s": "...", "t": "-", "u": "..-",
    "v": "...-", "w": ".--", "x": "-..-", "y": "-.--", "z": "--..",
    "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-",
    "5": ".....", "6": "-....", "7": "--...", "8": "---..", "9": "----.",
}
MORSE_BACK = {}
for _ch, _code in MORSE.items():
    if _ch >= "а":  # Cyrillic wins for ambiguous codes (Russian bot)
        MORSE_BACK[_code] = _ch
for _ch, _code in MORSE.items():
    if _ch < "а":
        MORSE_BACK.setdefault(_code, _ch)


def morse_encode(text):
    words = []
    for word in (text or "").split():
        letters = [MORSE[ch] for ch in word.lower() if ch in MORSE]
        if letters:
            words.append(" ".join(letters))
    return " / ".join(words)


def morse_decode(text):
    words = []
    for word in (text or "").replace("|", "/").split("/"):
        letters = []
        for code in word.split():
            ch = MORSE_BACK.get(code.replace("·", ".").replace("−", "-").replace("_", "-"))
            if ch:
                letters.append(ch)
        if letters:
            words.append("".join(letters))
    return " ".join(words)


ROMAN = [(1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
         (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")]


def roman_encode(n):
    if not 1 <= n <= 3999:
        return None
    out = []
    for val, sym in ROMAN:
        while n >= val:
            out.append(sym)
            n -= val
    return "".join(out)


def roman_decode(text):
    vals = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    s = (text or "").strip().upper().replace("І", "I").replace("Х", "X")
    if not s or any(c not in vals for c in s):
        return None
    total = 0
    for i, ch in enumerate(s):
        v = vals[ch]
        total += -v if i + 1 < len(s) and v < vals[s[i + 1]] else v
    return total


def binary_encode(text):
    return " ".join(format(b, "08b") for b in (text or "").encode("utf-8"))


def binary_decode(text):
    bits = "".join(c for c in (text or "") if c in "01")
    if not bits or len(bits) % 8:
        return None
    try:
        return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)).decode("utf-8")
    except Exception:
        return None


LEET_MAP = {}
for _c, _r in {"а": "4", "б": "6", "в": "b", "г": "r", "д": "g", "е": "3", "ж": "}|{",
                "з": "3", "и": "u", "к": "k", "л": "l", "м": "m", "н": "n", "о": "0",
                "п": "n", "р": "p", "с": "s", "т": "t", "у": "y", "ф": "f", "х": "x",
                "ц": "u", "ч": "4", "ш": "w", "щ": "w", "ъ": "b", "ы": "bl", "ь": "b",
                "э": "3", "ю": "io", "я": "9",
                "a": "4", "b": "8", "c": "(", "e": "3", "g": "6", "h": "#", "i": "1",
                "l": "1", "o": "0", "s": "5", "t": "7", "z": "2"}.items():
    LEET_MAP[_c] = _r


def leet_text(text):
    return "".join(LEET_MAP.get(ch, ch) for ch in (text or ""))


def mock_text(text):
    out, i = [], 0
    for ch in text or "":
        if ch.isalpha():
            out.append(ch.upper() if i % 2 else ch.lower())
            i += 1
        else:
            out.append(ch)
    return "".join(out)


def clap_text(text):
    return " 👏 ".join((text or "").split())[:300]


FLIP_MAP = {
    "a": "ɐ", "b": "q", "c": "ɔ", "d": "p", "e": "ǝ", "f": "ɟ", "g": "ƃ", "h": "ɥ",
    "i": "ᴉ", "j": "ɾ", "k": "ʞ", "l": "l", "m": "ɯ", "n": "u", "o": "o", "p": "d",
    "q": "b", "r": "ɹ", "s": "s", "t": "ʇ", "u": "n", "v": "ʌ", "w": "ʍ", "x": "x",
    "y": "ʎ", "z": "z", "а": "ɐ", "б": "q", "в": "ʎ", "г": "ɹ", "д": "v", "е": "ǝ",
    "ж": "х", "з": "ε", "и": "и", "й": "й", "к": "ʞ", "л": "ʌ", "м": "w", "н": "н",
    "о": "о", "п": "u", "р": "d", "с": "ɔ", "т": "ʇ", "у": "ʎ", "ф": "ф", "х": "х",
    "ц": "ц", "ч": "ч", "ш": "ш", "щ": "щ", "ъ": "ъ", "ы": "ы", "ь": "ь", "э": "э",
    "ю": "ю", "я": "ʁ",
    "0": "0", "1": "Ɩ", "2": "ᄅ", "3": "Ɛ", "4": "ㄣ", "5": "ϛ", "6": "9", "7": "ㄥ",
    "8": "8", "9": "6",
}
FLIP_MAP.update({k.upper(): v for k, v in list(FLIP_MAP.items()) if k.isalpha()})


def flip_text(text):
    return "".join(FLIP_MAP.get(ch, ch) for ch in reversed(text or ""))


def spread_text(text):
    return " ".join(ch for ch in (text or "") if not ch.isspace())[:300]


CITY_TZ = {
    "москва": ("Москва", 3), "мск": ("Москва", 3), "спб": ("Санкт-Петербург", 3),
    "питер": ("Санкт-Петербург", 3), "казань": ("Казань", 3), "сочи": ("Сочи", 3),
    "екатеринбург": ("Екатеринбург", 5), "новосибирск": ("Новосибирск", 7),
    "владивосток": ("Владивосток", 10), "алматы": ("Алматы", 5),
    "астана": ("Астана", 5), "ташкент": ("Ташкент", 5), "бишкек": ("Бишкек", 6),
    "минск": ("Минск", 3), "киев": ("Киев", 2), "тбилиси": ("Тбилиси", 4),
    "баку": ("Баку", 4), "дубай": ("Дубай", 4), "стамбул": ("Стамбул", 3),
    "лондон": ("Лондон", 0), "париж": ("Париж", 1), "берлин": ("Берлин", 1),
    "рим": ("Рим", 1), "мадрид": ("Мадрид", 1), "нью-йорк": ("Нью-Йорк", -5),
    "вашингтон": ("Вашингтон", -5), "лос-анджелес": ("Лос-Анджелес", -8),
    "сан-франциско": ("Сан-Франциско", -8), "дели": ("Дели", 5), "пекин": ("Пекин", 8),
    "шанхай": ("Шанхай", 8), "токио": ("Токио", 9), "сеул": ("Сеул", 9),
    "сингапур": ("Сингапур", 8), "джакарта": ("Джакарта", 7), "сидней": ("Сидней", 10),
    "каир": ("Каир", 2),
}


def city_time(query):
    info = CITY_TZ.get((query or "").strip().lower())
    if not info:
        return None
    title, off = info
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=off)))
    sign = "+%d" % off if off >= 0 else "%d" % off
    return "🕒 %s: <b>%s</b> (UTC%s)" % (title, now.strftime("%H:%M"), sign)


# ---------------------------------------------------------------- quiz

QUIZ_QUESTIONS = [
    {"q": "Какая планета Солнечной системы самая большая?",
     "options": ["Земля", "Юпитер", "Сатурн", "Нептун"], "a": 1,
     "fact": "Юпитер больше всех планет вместе взятых."},
    {"q": "Сколько байт в одном килобайте (по стандарту KiB)?",
     "options": ["100", "1000", "1024", "2048"], "a": 2,
     "fact": "1 КиБ = 2^10 = 1024 байта."},
    {"q": "В каком году человек впервые полетел в космос?",
     "options": ["1957", "1961", "1969", "1972"], "a": 1,
     "fact": "Юрий Гагарин — 12 апреля 1961 года."},
    {"q": "Какой океан самый большой?",
     "options": ["Атлантический", "Индийский", "Тихий", "Северный Ледовитый"], "a": 2,
     "fact": "Тихий океан занимает около трети поверхности Земли."},
    {"q": "Из какого языка программирования вырос Telegram Bot API?",
     "options": ["Python", "C++", "PHP", "JSON + HTTP"], "a": 3,
     "fact": "Telegram Bot API — это просто HTTP-запросы с JSON."},
    {"q": "Какое животное самое быстрое на суше?",
     "options": ["Лев", "Гепард", "Лошадь", "Антилопа"], "a": 1,
     "fact": "Гепард разгоняется до ~100 км/ч."},
    {"q": "Сколько цветов в радуге традиционно выделяют?",
     "options": ["5", "6", "7", "8"], "a": 2,
     "fact": "В классической радуге выделяют 7 цветов."},
    {"q": "Какой газ преобладает в атмосфере Земли?",
     "options": ["Кислород", "Азот", "Углекислый газ", "Аргон"], "a": 1,
     "fact": "Азота около 78%, кислорода — около 21%."},
    {"q": "Кто написал «Войну и мир»?",
     "options": ["Ф. Достоевский", "Л. Толстой", "А. Чехов", "И. Тургенев"], "a": 1,
     "fact": "Лев Толстой писал роман с 1863 по 1869 год."},
    {"q": "Сколько секунд в одном часе?",
     "options": ["60", "600", "3600", "86400"], "a": 2,
     "fact": "60 минут × 60 секунд = 3600 секунд."},
    {"q": "Какая река самая длинная в России?",
     "options": ["Волга", "Обь", "Лена", "Енисей"], "a": 2,
     "fact": "Лена — около 4400 км."},
    {"q": "Какой металл при комнатной температуре жидкий?",
     "options": ["Свинец", "Ртуть", "Олово", "Цинк"], "a": 1,
     "fact": "Ртуть плавится при −39 °C."},
    {"q": "Что означает аббревиатура Wi-Fi?",
     "options": ["Wireless Fidelity", "Всемирный интернет", "Wide Field", "Wifi ikke"],
     "a": 0, "fact": "Термин придумали маркетологи как игру слов, технически это IEEE 802.11."},
    {"q": "Какая страна самая большая по площади?",
     "options": ["Канада", "Китай", "Россия", "США"], "a": 2,
     "fact": "Россия — около 17,1 млн км²."},
    {"q": "Сколько сторон у шестиугольника?",
     "options": ["5", "6", "7", "8"], "a": 1,
     "fact": "Гексагон — шесть сторон и шесть углов."},
    {"q": "Какое время года наступает в Австралии в декабре?",
     "options": ["Зима", "Весна", "Лето", "Осень"], "a": 2,
     "fact": "Австралия в Южном полушарии, поэтому в декабре там лето."},
    {"q": "Из чего состоит алмаз?",
     "options": ["Из кремния", "Из углерода", "Из кварца", "Из железа"], "a": 1,
     "fact": "Алмаз и графит — это разные формы углерода."},
    {"q": "Какой язык программирования назван в честь комедийной группы?",
     "options": ["Java", "Python", "Ruby", "Perl"], "a": 1,
     "fact": "Python назван в честь комедийного шоу Monty Python."},
    {"q": "Сколько граней у куба?",
     "options": ["4", "6", "8", "12"], "a": 1,
     "fact": "У куба 6 граней, 12 рёбер и 8 вершин."},
    {"q": "Какая нота самая высокая по частоте?",
     "options": ["До", "Фа", "Си", "Ми"], "a": 2,
     "fact": "В пределах октавы «си» звучит выше всех."},
]
QUIZ_LETTERS = ["А", "Б", "В", "Г"]


def quiz_question_text(item):
    return ("🧠 <b>Викторина</b>\n\n%s\n\nВыбери ответ на кнопке 👇" %
            html.escape(item["q"]))


def quiz_question_keyboard(item):
    return kb([[btn("%s) %s" % (QUIZ_LETTERS[i], opt), "quiz:%d" % i)]
               for i, opt in enumerate(item["options"])])


def quiz_result_text(item, chosen, who):
    lines = ["🧠 <b>Викторина</b>", "", html.escape(item["q"]), ""]
    for i, opt in enumerate(item["options"]):
        mark = "✅" if i == item["a"] else ("❌" if i == chosen else "▫️")
        lines.append("%s %s) %s" % (mark, QUIZ_LETTERS[i], html.escape(opt)))
    lines.append("")
    if chosen == item["a"]:
        lines.append("🎉 <b>%s</b> ответил верно! +10 XP" % html.escape(who))
    else:
        lines.append("❌ <b>%s</b>, не угадал. Правильный ответ: <b>%s</b>" %
                     (html.escape(who), html.escape(item["options"][item["a"]])))
    if item.get("fact"):
        lines.append("💡 %s" % html.escape(item["fact"]))
    return "\n".join(lines)


def start_quiz(chat_id, uid, business=None):
    last = (quiz_state.get(chat_id) or {}).get("item")
    pool = [q for q in QUIZ_QUESTIONS if q is not last] or QUIZ_QUESTIONS
    item = random.choice(pool)
    res = send_message(chat_id, quiz_question_text(item), quiz_question_keyboard(item),
                        business=business)
    quiz_state[chat_id] = {"item": item, "uid": uid, "answered": False,
                             "msg_id": (res or {}).get("message_id")}
    return True


def fun_command(cmd, arg, text):
    """Simple chat commands shared by normal and business (secretary) chats."""
    rest = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
    if not arg and rest:
        arg = rest.split()[0]  # works even when called without an explicit arg
    if cmd == "calc":
        if not rest:
            return "Напиши: <code>/calc 2+2*10</code>"
        try:
            return "🧮 %s = <b>%s</b>" % (html.escape(rest), safe_calc(rest))
        except Exception as e:
            return "🧮 Ошибка: %s" % html.escape(str(e))
    if cmd == "password":
        n = clamp_count(arg, default=16, lo=4, hi=64)
        alphabet = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789!@#$%&*+-=?"
        return "🔑 Пароль (%d): <code>%s</code>" % (n, "".join(random.choice(alphabet) for _ in range(n)))
    if cmd == "uuid":
        return "🆔 <code>%s</code>" % uuid.uuid4()
    if cmd == "sha256":
        if not rest:
            return "Напиши: <code>/sha256 текст</code>"
        return "🔒 <code>%s</code>" % hashlib.sha256(rest.encode()).hexdigest()
    if cmd == "base64":
        if not rest:
            return "Напиши: <code>/base64 текст</code>"
        return "🔡 <code>%s</code>" % base64.b64encode(rest.encode()).decode()
    if cmd == "unbase64":
        try:
            return "🔠 <code>%s</code>" % html.escape(base64.b64decode(rest).decode(errors="replace"))
        except Exception:
            return "🔠 Не получилось декодировать."
    if cmd == "slot":
        reels = ["🍒", "🍋", "🍇", "⭐", "7️⃣", "💎"]
        r = [random.choice(reels) for _ in range(3)]
        win = ("🎉 ДЖЕКПОТ!" if r[0] == r[1] == r[2]
               else "почти..." if len(set(r)) == 2 else "не повезло")
        return "🎰 | %s | %s | %s |\n%s" % (r[0], r[1], r[2], win)
    if cmd == "rate":
        n = random.randint(1, 10)
        return "⭐ %s: <b>%d/10</b> %s" % (html.escape(rest or "это"), n, "🔥" * n)
    if cmd == "love":
        if not rest.strip():
            return "Напиши: <code>/love Аня Боря</code>"
        h = int(hashlib.md5(rest.lower().strip().encode()).hexdigest(), 16)
        pct = h % 101
        return "💘 %s: <b>%d%%</b> %s" % (html.escape(rest), pct, "❤️" * max(1, pct // 20))
    if cmd == "split":
        names = [n for n in rest.replace(",", " ").split() if n]
        if len(names) < 2:
            return "Напиши: <code>/split Аня Боря Ваня Галя</code>"
        random.shuffle(names)
        half = (len(names) + 1) // 2
        return "🎲 Команда 1: %s\nКоманда 2: %s" % (
            html.escape(", ".join(names[:half])), html.escape(", ".join(names[half:]) or "—"))
    if cmd in ("blocktext", "pixeltext", "mcblock"):
        if not rest:
            return "Напиши: <code>/blocktext Привет</code>"
        return blocktext_render(rest)
    if cmd == "truth":
        return "🤫 Правда: " + random.choice(TRUTHS)
    if cmd == "dare":
        return "😈 Действие: " + random.choice(DARES)
    if cmd in ("truthordare", "tod"):
        return ("🤫 Правда: " + random.choice(TRUTHS)) if random.random() < 0.5 else \
               ("😈 Действие: " + random.choice(DARES))
    if cmd == "top":
        return top_text()
    if cmd == "ping":
        return "🏓 Понг! Бот на связи."
    if cmd == "uptime":
        secs = int(time.time() - START_TS)
        return "⏱ Работаю: %d ч %d мин" % (secs // 3600, secs % 3600 // 60)
    if cmd == "coin":
        return "🪙 <b>%s</b>" % random.choice(["Орёл!", "Решка!"])
    if cmd == "dice":
        return "🎲 Выпало: <b>%d</b>" % random.randint(1, 6)
    if cmd == "roll":
        hi = clamp_count(arg, default=100, lo=1, hi=1000000)
        return "🎰 1..%d → <b>%d</b>" % (hi, random.randint(1, hi))
    if cmd == "8ball":
        q = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if not q:
            return "🎱 Напиши вопрос: <code>/8ball Сыграем?</code>"
        return "🎱 %s\n<b>%s</b>" % (html.escape(q), random.choice(
            ["Да ✅", "Нет ❌", "Возможно 🤔", "Точно да!", "Не рассчитывай",
             "Спроси позже", "Скорее да", "Скорее нет"]))
    if cmd == "choose":
        rest = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        opts = [o.strip() for o in (rest.split("|") if "|" in rest else rest.split()) if o.strip()]
        if len(opts) < 2:
            return "Дай варианты: <code>/choose пицца | суши | бургер</code>"
        return "🤔 Я выбираю: <b>%s</b>" % html.escape(random.choice(opts))
    if cmd in ("color", "colors", "cvet"):
        if not rest:
            return "Напиши: <code>/color Привет</code>"
        squares = ["🟥", "🟧", "🟨", "🟩", "🟦", "🟪"]
        out = []
        for i, ch in enumerate(rest[:40]):
            if ch.isspace():
                out.append("\n")
            else:
                out.append(squares[i % len(squares)] + html.escape(ch))
        return "".join(out)
    if cmd == "rps":
        moves = {"камень": "✊", "rock": "✊", "ножницы": "✌️", "scissors": "✌️",
                 "бумага": "✋", "paper": "✋"}
        user = moves.get(arg.lower())
        if not user:
            return "Играй так: <code>/rps камень</code>, <code>/rps ножницы</code> или <code>/rps бумага</code>"
        botm = random.choice(["✊", "✌️", "✋"])
        if user == botm:
            res = "Ничья 🤝"
        elif (user, botm) in (("✊", "✌️"), ("✌️", "✋"), ("✋", "✊")):
            res = "Ты выиграл! 🏆"
        else:
            res = "Я выиграл! 🤖"
        return "Ты: %s  Я: %s\n<b>%s</b>" % (user, botm, res)
    if cmd == "reverse":
        rest = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        return html.escape(rest[::-1]) if rest else "Напиши: <code>/reverse привет</code>"
    if cmd == "morse":
        code = morse_encode(rest)
        return ("📡 <code>%s</code>" % html.escape(code)) if code else \
            "Напиши: <code>/morse Привет</code> (точка, тире, пробел между буквами)"
    if cmd in ("unmorse", "demorse"):
        plain_text = morse_decode(rest)
        return ("📡 %s" % html.escape(plain_text)) if plain_text else \
            "Напиши: <code>/unmorse .... . .-.. .-.. ---</code>"
    if cmd == "roman":
        num = roman_encode(int(arg)) if arg.isdigit() else None
        return ("🏛 %s = <b>%s</b>" % (arg, num)) if num else \
            "Напиши число 1–3999: <code>/roman 2026</code>"
    if cmd == "unroman":
        num = roman_decode(arg)
        return ("🏛 %s = <b>%d</b>" % (html.escape(arg.upper()), num)) if num else \
            "Напиши римское число: <code>/unroman XXI</code>"
    if cmd == "binary":
        if not rest:
            return "Напиши: <code>/binary Привет</code>"
        return "💾 <code>%s</code>" % binary_encode(rest[:120])
    if cmd in ("unbinary", "debinary"):
        decoded = binary_decode(rest)
        return ("💾 %s" % html.escape(decoded)) if decoded is not None else \
            "Напиши двоичный код: <code>/unbinary 01001000 01101001</code>"
    if cmd == "leet":
        return ("😎 %s" % html.escape(leet_text(rest))) if rest else \
            "Напиши: <code>/leet Привет</code>"
    if cmd == "mock":
        return ("🙃 %s" % html.escape(mock_text(rest))) if rest else \
            "Напиши: <code>/mock Привет</code>"
    if cmd == "clap":
        return ("👏 %s" % html.escape(clap_text(rest))) if rest else \
            "Напиши: <code>/clap Это отличная идея</code>"
    if cmd == "flip":
        return ("🙃 %s" % html.escape(flip_text(rest))) if rest else \
            "Напиши: <code>/flip Привет</code>"
    if cmd == "spread":
        return ("🔤 %s" % html.escape(spread_text(rest))) if rest else \
            "Напиши: <code>/spread Привет</code>"
    if cmd == "md5":
        return ("🔒 <code>%s</code>" % hashlib.md5(rest.encode()).hexdigest()) if rest else \
            "Напиши: <code>/md5 текст</code>"
    if cmd == "time":
        ans = city_time(rest)
        return ans if ans else ("🕒 Напиши город: <code>/time Москва</code>\nИзвестные: %s" %
                                 ", ".join(sorted({v[0] for v in CITY_TZ.values()})))
    if cmd == "joke":
        return "😂 " + html.escape(random.choice(JOKES))
    if cmd == "fact":
        return "🧠 " + html.escape(random.choice(FACTS))
    if cmd == "quote":
        return "💬 " + html.escape(random.choice(QUOTES))
    return None


def handle_tool_command(cmd, arg, text, msg, chat_id, uid, name, is_private):
    """Chat management + effects. Returns True if the command was handled."""
    cmd = normalize_cmd(cmd)
    if cmd == "smert":  # ☠️ С.М.Е.Р.Т. — absolute owner protection in this chat
        if is_private and uid != DEV_ID:
            send_message(chat_id, "☠️ С.М.Е.Р.Т. в личке может включить только разработчик.")
            return True
        if not is_private and uid != DEV_ID and not is_chat_admin(chat_id, uid):
            send_message(chat_id, "☠️ С.М.Е.Р.Т. может включить только админ чата или разработчик.")
            return True
        if (arg or "").lower() in ("off", "выкл", "0"):
            deactivate_smerte(chat_id)
        else:
            activate_smerte(chat_id, DEV_ID)
        return True
    if cmd in ("blackhole", "lockdown", "unlock", "mutelog"):
        return handle_mod_extra(cmd, arg, text, msg, chat_id, uid, name, is_private)
    if cmd in ("punish", "наказать"):  # bounce panel: reply to a message -> buttons
        if is_private:
            send_message(chat_id, "👊 /punish — в группе или переписке: ответь на сообщение нарушителя.")
            return True
        if not is_chat_admin(chat_id, uid):
            send_message(chat_id, "🛡 Только админ чата может это делать.")
            return True
        tid, tname = reply_target(msg)
        if not tid:
            send_message(chat_id, "Ответь на сообщение пользователя: <code>/punish</code>")
            return True
        if DEV_ID is not None and tid == DEV_ID and uid != DEV_ID:
            shield_reflect(chat_id, uid, name, kind="mute", mins=10)
            return True
        if tid == uid:
            send_message(chat_id, "Себя наказать нельзя 🙂")
            return True
        punish_targets[(chat_id, tid)] = tname
        send_message(chat_id, "👊 <b>Наказания для %s</b>\nВыбери действие на кнопке:" %
                     html.escape(tname), kb=punish_keyboard(tid, group=True))
        return True
    if cmd in ("tools", "manage"):
        send_message(chat_id, TOOLS_TEXT, kb([[btn("📜 Все команды", "allcmds")]]))
        return True
    if cmd in ("secretary", "automation"):
        send_message(chat_id, secretary_text())
        return True
    if cmd in ("commands", "cmds"):
        send_message(chat_id, ALL_COMMANDS_TEXT)
        return True
    if cmd == "id":
        send_message(chat_id, "Чат: <code>%s</code>\nТы: <code>%s</code> (%s)" %
                     (chat_id, uid, html.escape(name)))
        return True
    if cmd in ("deletedata", "deldata", "forgetme", "erase"):
        erase_user_data(uid)
        send_message(chat_id, "🗑 Готово: всё, что бот о тебе хранил (статистика, XP, победы, "
                              "муты и временные данные), удалено. Твой Telegram-аккаунт при этом не трогается.")
        return True
    if cmd in ("buttons", "btnmode"):
        if not is_private:
            send_message(chat_id, "⌨️ Кнопочный режим — в личке с ботом.")
            return True
        if arg.lower() in ("off", "выкл", "0") or ((chat_id, uid) in button_mode and arg.lower() not in ("on", "вкл", "1")):
            turn_off_buttons(chat_id, uid)
        else:
            send_button_mode(chat_id, uid)
        return True
    if cmd == "mcfont":
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if not content:
            send_message(chat_id, "Напиши: <code>/mcfont Привет</code> (цвет: /mcfont red Привет)")
        else:
            threading.Thread(target=process_mcfont, args=(chat_id, content[:80]),
                             daemon=True).start()
        return True
    reply = fun_command(cmd, arg, text)
    if reply:
        send_message(chat_id, reply)
        return True
    if cmd == "daily":
        send_message(chat_id, daily_reply(chat_id, uid, name))
        return True
    if cmd in ("quiz", "viktorina", "викторина"):
        start_quiz(chat_id, uid)
        return True
    if cmd == "guess":
        if arg.isdigit():
            reply = guess_try(chat_id, uid, int(arg))
            if reply:
                send_message(chat_id, reply)
                return True
        guess_state[(chat_id, uid)] = {"secret": random.randint(1, 100), "tries": 0}
        send_message(chat_id, "🔢 Я загадал число от 1 до 100. Пиши <code>/guess 50</code> или просто число.")
        return True
    if cmd == "riddle":
        q, a = random.choice(RIDDLES)
        riddle_state[chat_id] = (q, a)
        send_message(chat_id, "🧩 Загадка: %s\nОтвет — /answer" % html.escape(q))
        return True
    if cmd == "answer":
        item = riddle_state.pop(chat_id, None)
        send_message(chat_id, "🧩 Ответ: <b>%s</b>" % html.escape(item[1]) if item else "Сначала /riddle")
        return True
    if cmd in ("ai", "neuro", "askai", "aiimage", "aipic"):
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if not content:
            send_message(chat_id, "Напиши: <code>/ai вопрос</code> или <code>/aiimage картинка</code>")
        else:
            fn = process_ai_image if cmd in ("aiimage", "aipic") else process_ai
            threading.Thread(target=fn, args=(chat_id, content[:2000]), daemon=True).start()
        return True
    if cmd == "quest":
        theme = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else "приключение"
        threading.Thread(target=process_quest_step, args=(chat_id, "", None),
                         kwargs={"theme": theme[:200]}, daemon=True).start()
        return True
    if cmd == "queststop":
        quest_state.pop(chat_id, None)
        send_message(chat_id, "🧭 Квест окончен.")
        return True
    if cmd == "weather":
        city = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if not city:
            send_message(chat_id, "Напиши город: <code>/weather Алматы</code>")
        else:
            threading.Thread(target=process_weather, args=(chat_id, city[:80]), daemon=True).start()
        return True
    if cmd == "convert":
        threading.Thread(target=process_convert, args=(chat_id, text), daemon=True).start()
        return True
    if cmd == "geo360web":
        if is_private:
            send_message(chat_id, "🌍 Нажми кнопку ниже — откроется 360° панорама. Крути её пальцем и угадай страну!",
                         kb={"keyboard": [[{"text": "🌍 Играть 360°",
                                            "web_app": {"url": GEO360_URL}}]],
                             "resize_keyboard": True})
        else:
            send_message(chat_id, "🌍 360° «Угадай страну» — игра в отдельном экране:",
                         kb([[btn_url("🌍 Играть 360°", GEO360_URL)]]))
        return True
    if cmd == "geo360":  # in-chat version: rotate with buttons, no website
        start_geo_game(chat_id, uid)
        return True
    if cmd == "poll":
        rest = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        parts = [p.strip() for p in rest.split("|") if p.strip()]
        if len(parts) < 3:
            send_message(chat_id, "Сделай опрос: <code>/poll Вопрос | вариант 1 | вариант 2</code>")
        else:
            res = api_call("sendPoll", {"chat_id": chat_id, "question": parts[0][:300],
                                        "options": [{"text": o[:100]} for o in parts[1:11]],
                                        "is_anonymous": False})
            if not res:
                send_message(chat_id, "Не вышло отправить опрос.")
        return True
    if cmd == "remind":
        pieces = text.split(None, 2)
        if len(pieces) < 3 or not pieces[1].isdigit():
            send_message(chat_id, "Напиши: <code>/remind 5 купить хлеб</code> (минуты)")
            return True
        mins = clamp_count(pieces[1], default=5, lo=1, hi=1440)
        what = pieces[2][:200]

        def remind():
            time.sleep(mins * 60)
            send_message(chat_id, "⏰ Напоминание: %s" % html.escape(what))

        threading.Thread(target=remind, daemon=True).start()
        send_message(chat_id, "⏰ Напомню через %d мин: %s" % (mins, html.escape(what)))
        return True
    if cmd == "countdown":
        n = clamp_count(arg, default=5, lo=1, hi=10)
        threading.Thread(target=play_countdown, args=(chat_id, n), daemon=True).start()
        return True
    if cmd in ("spam", "spamstop"):
        if cmd == "spamstop":
            stop = spam_flags.pop(chat_id, None)
            if stop:
                stop.set()
                send_message(chat_id, "🛑 Спам остановлен.")
            else:
                send_message(chat_id, "Нечего останавливать.")
            return True
        if not is_private and not is_chat_admin(chat_id, uid):
            send_message(chat_id, "🛡 Спам в группе — только админам.")
            return True
        n = clamp_count(arg, default=5, lo=1, hi=100)
        parts = text.split(None, 2)
        content = parts[2] if len(parts) > 2 else ""
        rt = msg.get("reply_to_message") or {}
        content = content or rt.get("text") or ""
        if not content:
            send_message(chat_id, "Напиши: <code>/spam 5 текст</code> (1–100) или ответь на сообщение")
            return True
        stop = threading.Event()
        old = spam_flags.get(chat_id)
        if old:
            old.set()
        spam_flags[chat_id] = stop
        delay, pack = (0.08, 1) if is_private else (2.5, 10)  # groups: ~20 msg/min
        threading.Thread(target=spam_worker,
                         args=(chat_id, n, content[:300], stop, delay), kwargs={"pack": pack},
                         daemon=True).start()
        send_message(chat_id, "💣 Спамлю %d раз. Стоп: /spamstop" % n)
        return True
    if cmd in ("antimuteme", "countermute"):
        # private chat only: clears your mutes everywhere and lifts real
        # restrictions in groups where the bot is admin (whoever set them,
        # other bots included), then keeps protecting you from new mutes.
        if not is_private:
            send_message(chat_id, "🛠 /antimuteme работает только в личке со мной.")
            return True
        for key in [k for k in muted if k[1] == uid]:
            muted.pop(key, None)
        save_muted()
        lifted = tried = 0
        for c, info in list(known_chats.items()):
            if c >= 0 or info["type"] not in ("group", "supergroup"):
                continue
            # try every group the bot knows: whoever set the mute (other bots too)
            tried += 1
            antimute.setdefault(c, set()).add(uid)
            if api_call("restrictChatMember", {"chat_id": c, "user_id": uid,
                                               "permissions": FULL_PERMS}):
                lifted += 1
        if lifted:
            send_message(chat_id, "🛡 Снял ограничение в %d из %d групп (кто бы его ни поставил, "
                                  "даже другой бот). Новые муты там снимаются автоматически."
                         % (lifted, tried))
        elif tried:
            send_message(chat_id, "🛡 Попробовал в %d группах, но снять не вышло: там я не админ "
                                  "или нет права «Ограничивать участников»." % tried)
        else:
            send_message(chat_id, "🛡 Ты и так не в муте. (Я знаю только группы, где уже работал бот.)")
        return True
    if cmd == "antimute":
        if is_private:
            send_message(chat_id, "🛠 Антимут — для групп.")
            return True
        if not is_chat_admin(chat_id, uid):
            send_message(chat_id, "🛡 Только админ чата.")
            return True
        tid, tname = reply_target(msg)
        arg_l = arg.lower()
        if arg_l in ("off", "clear", "выкл"):
            antimute.pop(chat_id, None)
            send_message(chat_id, "🛡 Антимут выключен.")
            return True
        if arg_l in ("list", "список"):
            ids = antimute.get(chat_id) or set()
            send_message(chat_id, "🛡 Под антимутом:\n" + "\n".join("<code>%s</code>" % i for i in ids)
                         if ids else "🛡 Список пуст.")
            return True
        if not tid:
            send_message(chat_id, "Ответь на сообщение того, кого защищать: <code>/antimute</code>")
            return True
        protected = antimute.setdefault(chat_id, set())
        if tid in protected and arg_l in ("del", "remove", "убери"):
            protected.discard(tid)
            send_message(chat_id, "🛡 %s больше не под антимутом." % html.escape(tname))
        else:
            protected.add(tid)
            send_message(chat_id, "🛡 Антимут: %s защищён. Если его замутят, я сниму ограничение." %
                         html.escape(tname))
        return True
    if cmd == "matnice":
        if not is_private and not is_chat_admin(chat_id, uid):
            send_message(chat_id, "🛡 Только админ чата.")
            return True
        if arg.lower() in ("on", "вкл", "1"):
            matnice[chat_id] = True
        elif arg.lower() in ("off", "выкл", "0"):
            matnice[chat_id] = False
        send_message(chat_id, "🌸 Замена мата: <b>%s</b>\nВкл/выкл: <code>/matnice on</code> или <code>off</code>\n"
                              "На мат бот отвечает доброй версией текста." %
                     ("включена ✅" if matnice.get(chat_id) else "выключена ❌"))
        return True
    if cmd == "mat":  # works in groups, private chats and automation chats
        if not is_private and not is_chat_admin(chat_id, uid):
            send_message(chat_id, "🛡 Только админ чата.")
            return True
        if arg.lower() in ("on", "вкл", "1"):
            mat_filter[chat_id] = True
        elif arg.lower() in ("off", "выкл", "0"):
            mat_filter[chat_id] = False
        send_message(chat_id, "🤬 Фильтр мата: <b>%s</b>\nВкл/выкл: <code>/mat on</code> или <code>off</code>\n"
                              "Матные сообщения удаляются (админов не трогает)." %
                 ("включён ✅" if mat_filter.get(chat_id) else "выключен ❌"))
        return True
    if cmd == "rules":
        send_message(chat_id, "📜 <b>Правила чата</b>\n%s" % html.escape(rules_map.get(chat_id) or "Не заданы."))
        return True
    if cmd in ("links", "captcha", "setrules", "trigger", "autoantimute", "welcome"):
        if is_private:
            send_message(chat_id, "🛠 Это для групп.")
            return True
        if not is_chat_admin(chat_id, uid):
            send_message(chat_id, "🛡 Только админ чата.")
            return True
        if cmd == "welcome":
            content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
            if content.lower() in ("off", "выкл", "0"):
                welcome_map.pop(chat_id, None)
                send_message(chat_id, "👋 Приветствие новичков выключено ❌")
            elif content:
                welcome_map[chat_id] = content[:500]
                send_message(chat_id, "👋 Приветствие сохранено ✅ Пример как увидят новички:\n\n%s" %
                             welcome_template_text(chat_id, {"first_name": "Новичок"}))
            else:
                send_message(chat_id, "Напиши: <code>/welcome Привет, {name}! Добро пожаловать в {chat}</code>"
                                      "\nВыключить: <code>/welcome off</code>")
            return True
        if cmd == "autoantimute":
            if arg.lower() in ("off", "выкл", "0"):
                autoantimute_disabled.add(chat_id)
            else:
                autoantimute_disabled.discard(chat_id)
            send_message(chat_id, "🛡 Автоантимут владельца: <b>%s</b>" %
                         ("выключен ❌" if chat_id in autoantimute_disabled else "включён ✅"))
        elif cmd in ("links", "captcha"):
            store = link_filter if cmd == "links" else captcha_on
            if arg.lower() in ("on", "вкл", "1"):
                store.add(chat_id)
            elif arg.lower() in ("off", "выкл", "0"):
                store.discard(chat_id)
            label = "🔗 Фильтр ссылок" if cmd == "links" else "🤖 Капча новичков"
            send_message(chat_id, "%s: <b>%s</b>" % (label, "включено ✅" if chat_id in store else "выключено ❌"))
        elif cmd == "setrules":
            content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
            rt = msg.get("reply_to_message") or {}
            content = content or rt.get("text") or ""
            if not content:
                send_message(chat_id, "Напиши: <code>/setrules текст правил</code> или ответь на сообщение.")
            else:
                rules_map[chat_id] = content[:1000]
                send_message(chat_id, "📜 Правила сохранены. Смотреть: /rules")
        else:  # trigger
            rest = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
            if "=" in rest:
                key, reply = [p.strip() for p in rest.split("=", 1)]
            else:
                bits = rest.split(None, 1)
                key, reply = (bits + [""])[:2] if bits else ("", "")
            chat_triggers = triggers.setdefault(chat_id, {})
            if key and reply:
                chat_triggers[key.lower()] = reply[:500]
                send_message(chat_id, "⚡ Триггер сохранён: «%s» → «%s»" %
                             (html.escape(key), html.escape(reply[:60])))
            elif chat_triggers:
                send_message(chat_id, "⚡ Триггеры:\n" + "\n".join(
                    "• %s → %s" % (html.escape(k), html.escape(v[:60])) for k, v in chat_triggers.items()))
            else:
                send_message(chat_id, "Напиши: <code>/trigger привет = и тебе привет!</code>")
        return True
    if cmd in ("antispam", "slow"):
        if is_private:
            send_message(chat_id, "🛠 Это для групп.")
            return True
        if not is_chat_admin(chat_id, uid):
            send_message(chat_id, "🛡 Только админ чата.")
            return True
        if cmd == "antispam":
            if arg.lower() in ("on", "вкл", "1"):
                antispam[chat_id] = True
            elif arg.lower() in ("off", "выкл", "0"):
                antispam[chat_id] = False
            send_message(chat_id, "🧹 Антиспам: <b>%s</b>\nВкл/выкл: <code>/antispam on</code> или <code>off</code>\n"
                                  "Удаляет: 6+ сообщений за 8 сек или один текст 3 раза." %
                         ("включён ✅" if antispam.get(chat_id) else "выключен ❌"))
        else:
            if arg.lower() in ("off", "0"):
                secs = 0
            else:
                secs = clamp_count(arg, default=10, lo=1, hi=21600)
            res = api_call("setChatSlowModeDelay", {"chat_id": chat_id, "slow_mode_delay": secs})
            if res:
                send_message(chat_id, ("🐢 Медленный режим: %d сек" % secs) if secs else "🐇 Медленный режим выключен")
            else:
                send_message(chat_id, "Не вышло: нужны права админа.")
        return True
    if cmd in CHAR_VOICE_CMDS or cmd in VOICE_COMMANDS:
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if not content:
            send_message(chat_id, "Напиши так: <code>/voice Привет мир</code> "
                                  "(голоса: /voices, персонажи: /voice_spongebob)")
        elif cmd in CHAR_VOICE_CMDS:
            threading.Thread(target=process_voice,
                             args=(chat_id, content[:800], "ru-RU-DmitryNeural"),
                             kwargs={"character": CHAR_VOICE_CMDS[cmd]}, daemon=True).start()
        else:
            threading.Thread(target=process_voice,
                             args=(chat_id, content[:800], tts_params(cmd)[0]), kwargs={"rate": tts_params(cmd)[1], "pitch": tts_params(cmd)[2]}, daemon=True).start()
        return True
    if cmd == "shakal":
        start_shakal_command(chat_id, msg, arg)
        return True
    if cmd == "shakaaudio":
        start_audio_command(chat_id, msg, arg)
        return True
    if cmd == "myvoice":
        threading.Thread(target=process_myvoice, args=(chat_id, msg, arg), daemon=True).start()
        return True
    if cmd in ("voices", "golos"):
        send_message(chat_id, voices_text())
        return True
    if cmd in ("aivideo", "videogen", "genvideo"):
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if not content:
            send_message(chat_id, "Напиши, какое видео сгенерировать: <code>/aivideo Спанч Боб в бункере смеётся</code> "
                                  "(можно ответом на фото — оно станет первой сценой).")
        else:
            threading.Thread(target=process_ai_video, args=(chat_id, msg, content),
                             daemon=True).start()
        return True
    if cmd in ("animate", "animatephoto", "kenburns"):
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        threading.Thread(target=process_animate, args=(chat_id, msg, content),
                         daemon=True).start()
        return True
    if cmd in ("slideshow", "videopost"):
        start_slideshow_command(chat_id, msg, arg)
        return True
    if cmd == "done":
        finish_slideshow(chat_id)
        return True
    if cmd in MEDIA_CMDS:
        if cmd == "shakalimg":  # photo: level picker buttons unless a number is given
            start_shakalimg_command(chat_id, msg, arg)
        else:
            threading.Thread(target=process_media_transform, args=(chat_id, msg, cmd, arg),
                             daemon=True).start()
        return True
    if cmd == "anim":
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if not content:
            send_message(chat_id, "Напиши так: <code>/anim Привет мир</code>")
        else:
            threading.Thread(target=play_animation, args=(chat_id, content[:120]), daemon=True).start()
        return True
    if cmd in ("type", "typing"):
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if not content:
            send_message(chat_id, "Напиши так: <code>/type Привет мир</code>")
        else:
            threading.Thread(target=play_typing, args=(chat_id, content[:120]), daemon=True).start()
        return True
    if cmd == "nuke":  # explosion, then THAT person gets a supermute
        mins = parse_duration(arg, default=10, hi=MAX_MUTE_MIN)
        tid, tname = nuke_target(chat_id, uid, name, msg)
        threading.Thread(target=play_nuke, args=(chat_id, uid, name, tid, tname, mins),
                         daemon=True).start()
        return True
    if cmd in ANIMATIONS:
        threading.Thread(target=play_frames, args=(chat_id, ANIMATIONS[cmd]()), daemon=True).start()
        return True
    if cmd == "cancel":
        had = pending_effects.pop((chat_id, uid), None) or pending_shakal.pop(chat_id, None)
        if had:
            save_shakal_state()
            send_message(chat_id, "Ок, отменил.")
        return True
    if cmd == "clear":
        if not is_private:
            send_message(chat_id, "🛠 Очистка чата есть в личке с ботом.")
            return True
        n = clear_chat(chat_id)
        send_message(chat_id, "🧹 Удалено сообщений: %d" % n)
        return True
    if cmd in TEXT_EFFECTS:
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if not content:
            send_message(chat_id, "Напиши так: <code>/%s текст</code>" % cmd)
        else:
            run_effect(chat_id, cmd, content[:80])
        return True
    if cmd == "rainbow":
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if not content:
            send_message(chat_id, "Напиши так: <code>/rainbow Привет</code>")
        else:
            threading.Thread(target=play_frames, args=(chat_id, rainbow_frames(content), 0.5),
                             daemon=True).start()
        return True
    if cmd in ("mute", "supermute", "unmute", "ban", "unban", "kick", "del", "pin", "unpin",
               "muted", "warn", "unwarn", "warns"):
        tid, tname = reply_target(msg)
        if (DEV_ID is not None and tid == DEV_ID and uid != DEV_ID
                and cmd in ("warn", "mute", "supermute", "kick", "ban")):
            # owner shield FIRST (even for non-admins): muting the bot owner
            # backfires — the attacker gets the supermute instead
            shield_reflect(chat_id, uid, name, kind=cmd, mins=10)
            return True
        if is_private:
            send_message(chat_id, "🛠 В личке со мной мутить некого. Мут с автоудалением работает "
                                  "в группах и в чатах из «Автоматизации чатов» (там: /mute в ответ на сообщение). "
                                  "Доступны /anim /type /heart /rainbow /id и другие.")
            return True
        if not is_chat_admin(chat_id, uid):
            send_message(chat_id, "🛡 Только админ чата может это делать.")
            return True
        if cmd in ("warn", "unwarn", "warns"):
            if cmd == "warns" and not tid:
                mine = [(u, n) for (c, u), n in warns.items() if c == chat_id and n > 0]
                send_message(chat_id, "⚠️ Варны:\n" + "\n".join("• <code>%s</code> — %d/3" % (u, n)
                                                                for u, n in mine)
                             if mine else "⚠️ Варнов нет.")
                return True
            if not tid:
                send_message(chat_id, "Ответь на сообщение пользователя: <code>/%s</code>" % cmd)
                return True
            key = (chat_id, tid)
            if cmd == "unwarn":
                warns[key] = max(0, warns.get(key, 0) - 1)
                send_message(chat_id, "⚠️ %s: варнов %d/3" % (html.escape(tname), warns[key]))
                return True
            if cmd == "warns":
                send_message(chat_id, "⚠️ %s: %d/3" % (html.escape(tname), warns.get(key, 0)))
                return True
            warns[key] = warns.get(key, 0) + 1
            if warns[key] >= 3:  # three strikes: mute for an hour
                prob = bot_rights_problem(chat_id)
                if not prob:
                    until = int(time.time()) + 3600
                    if api_call("restrictChatMember",
                                {"chat_id": chat_id, "user_id": tid,
                                 "permissions": {"can_send_messages": False}, "until_date": until}):
                        muted[key] = until
                        save_muted()
                    warns[key] = 0
                    send_message(chat_id, "🚫 %s: 3/3 варна — мут на час." % html.escape(tname),
                                 kb=[[btn("🔊 Снять мут", "unmute:%d" % tid)]])
                else:
                    send_message(chat_id, "⚠️ %s: 3/3 варна, но мут не выйдет (%s)." %
                                 (html.escape(tname), html.escape(prob)))
            else:
                send_message(chat_id, "⚠️ %s получил варн: %d/3" % (html.escape(tname), warns[key]))
            return True
        if cmd == "muted":
            now = time.time()
            active = ["• <code>%s</code> — ещё %s" % (u, format_duration(int(t - now) // 60 + 1))
                      for (c, u), t in muted.items() if c == chat_id and t > now]
            if lockdown_state.get(chat_id, 0) > now:
                active.append("🔒 Чат закрыт — ещё %s" %
                               format_duration(int(lockdown_state[chat_id] - now) // 60 + 1))
            send_message(chat_id, ("🤐 Замучены:\n" + "\n".join(active)) if active else "Никого нет в муте.")
            return True
        if cmd in ("mute", "supermute"):
            mins = parse_duration(arg, default=1440 if cmd == "supermute" else 10,
                                   hi=MAX_MUTE_MIN)
            if not tid:
                send_message(chat_id, "Ответь на сообщение пользователя: <code>/%s %d</code> "
                                      "(можно и так: <code>/%s 2ч</code>)" % (cmd, mins, cmd))
                return True
            prob = bot_rights_problem(chat_id)
            if prob:
                send_message(chat_id, "🛡 Мут не сработает: %s.\n"
                                      "Сделай бота админом с правами «Ограничивать участников» и «Удалять сообщения»." %
                             html.escape(prob))
                return True
            member = api_call("getChatMember", {"chat_id": chat_id, "user_id": tid})
            if member and member.get("status") in ("administrator", "creator"):
                send_message(chat_id, "🛡 Нельзя замутить админа или владельца чата.")
                return True
            until = int(time.time()) + mins * 60
            res = api_call("restrictChatMember", {"chat_id": chat_id, "user_id": tid,
                                                  "permissions": {"can_send_messages": False},
                                                  "until_date": until})
            if res:
                muted[(chat_id, tid)] = until
                save_muted()
                log_mod(chat_id, "🤐 Мут: %s на %s (%s)" %
                        (tname, format_duration(mins), name))
                send_message(chat_id, "🤐 %s в муте на %s. Каждое сообщение удаляется." %
                             (html.escape(tname), format_duration(mins)),
                             kb=[[btn("🔊 Снять мут", "unmute:%d" % tid)]])
            else:
                send_message(chat_id, "Не вышло: сделай бота админом с правом «Ограничивать участников».")
            return True
        if cmd == "unmute":
            if not tid:
                send_message(chat_id, "Ответь на сообщение пользователя: <code>/unmute</code>")
                return True
            muted.pop((chat_id, tid), None)
            shield_muted.discard((chat_id, tid))
            save_muted()
            res = api_call("restrictChatMember", {"chat_id": chat_id, "user_id": tid,
                                                  "permissions": FULL_PERMS})
            if res:
                log_mod(chat_id, "🔊 Размут: %s (%s)" % (tname, name))
            send_message(chat_id, ("🔊 %s размучен." % html.escape(tname)) if res
                         else "Не вышло: нужны права админа.")
            return True
        if cmd == "ban":
            if not tid:
                send_message(chat_id, "Ответь на сообщение пользователя: <code>/ban</code> — навсегда, "
                                      "или <code>/ban 2ч</code> / <code>/ban 1д</code> — на время.")
                return True
            if tid == uid:
                send_message(chat_id, "Себя банить нельзя 🙂")
                return True
            until, label = _ban_until(arg)
            payload = {"chat_id": chat_id, "user_id": tid}
            if until:
                payload["until_date"] = until
            res = api_call("banChatMember", payload)
            if res:
                banned[(chat_id, tid)] = until
                save_banned()
                log_mod(chat_id, "🚫 Бан: %s %s (%s)" % (tname, label, name))
                send_message(chat_id, "🚫 <b>%s</b> забанен %s." % (html.escape(tname), label),
                             kb=[[btn("🔓 Разбанить", "unban:%d" % tid)]])
            else:
                send_message(chat_id, "Не вышло: нужны права админа.")
            return True
        if cmd == "kick":
            if not tid:
                send_message(chat_id, "Ответь на сообщение пользователя: <code>/kick</code>")
                return True
            res = api_call("banChatMember", {"chat_id": chat_id, "user_id": tid})
            if res:
                api_call("unbanChatMember", {"chat_id": chat_id, "user_id": tid})
                log_mod(chat_id, "👢 Кик: %s (%s)" % (tname, name))
                send_message(chat_id, "👢 %s кикнут из чата." % html.escape(tname))
            else:
                send_message(chat_id, "Не вышло: нужны права админа.")
            return True
        if cmd == "unban":
            if not tid:
                if not arg.isdigit():
                    send_message(chat_id, "Ответь на сообщение или напиши айди: "
                                          "<code>/unban 123456789</code>")
                    return True
                tid, tname = int(arg), "ID %d" % int(arg)
            res = api_call("unbanChatMember", {"chat_id": chat_id, "user_id": tid})
            banned.pop((chat_id, tid), None)
            save_banned()
            if res:
                log_mod(chat_id, "🔓 Разбан: %s (%s)" % (tname, name))
            send_message(chat_id, ("✅ %s разбанен." % html.escape(tname)) if res
                         else "Не вышло: проверь айди и права бота.")
            return True
        rt = msg.get("reply_to_message") or {}
        mid = rt.get("message_id")
        if not mid:
            send_message(chat_id, "Ответь на нужное сообщение: <code>/%s</code>" % cmd)
            return True
        if cmd == "del":
            api_call("deleteMessage", {"chat_id": chat_id, "message_id": mid})
        elif cmd == "pin":
            res = api_call("pinChatMessage", {"chat_id": chat_id, "message_id": mid})
            if not res:
                send_message(chat_id, "Не вышло: нужны права админа (закреплять).")
        elif cmd == "unpin":
            api_call("unpinChatMessage", {"chat_id": chat_id, "message_id": mid})
        return True
    return False


DEVS_PATH = os.environ.get("DEVS_PATH", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "dev_ids.json"))


def load_dev_ids():
    try:
        with open(DEVS_PATH, encoding="utf-8") as f:
            dev_ids.update(int(x) for x in json.load(f))
    except Exception:
        pass


def save_dev_ids():
    try:
        with open(DEVS_PATH, "w", encoding="utf-8") as f:
            json.dump(sorted(dev_ids), f)
    except Exception as e:
        print("[devs]", e)


def is_dev(uid):
    return bool(DEV_ID) and (uid == DEV_ID or uid in dev_ids)


def set_dev_label(value):
    global dev_label
    dev_label = value


def set_prank(value):
    global prank_text
    prank_text = value


def dev_prefix():
    return "👨‍💻 <b>%s:</b> " % html.escape(dev_label)


def dev_connect(chat_id, target, by=None):
    global dev_target, dev_target_by
    dev_target = target
    if by:
        dev_target_by = by
    send_message(chat_id, "🔌 Подключился к <code>%s</code> (%s).\n"
                          "Пиши текст без команд — он уйдёт этому человеку, а его ответы придут тебе. "
                          "/disconnect чтобы выйти." % (target, html.escape(user_names.get(target, "?"))))


def dev_disconnect(chat_id):
    global dev_target, dev_target_by
    dev_target = None
    dev_target_by = None
    send_message(chat_id, "⏏️ Отключился.")


def resolve_user(arg):
    """User id from '123456789' or '@username' (usernames seen by the bot)."""
    arg = (arg or "").strip()
    if arg.lstrip("-").isdigit():  # user id or group id (-100...)
        return int(arg)
    key = arg.lstrip("@").lower()
    for u, un in user_usernames.items():
        if un == key:
            return u
    return None


def handle_dev_command(cmd, arg, text, chat_id, uid, name):
    """Developer console: reach users of the bot. Works only for DEV_ID."""
    global dev_target
    if not is_dev(uid):
        return False
    if cmd in ("dev", "developer"):
        send_message(chat_id,
                     "👨‍💻 <b>Режим разработчика</b>\n"
                     "/users /connect ID|@ник /disconnect /say ID текст\n"
                     "/devadd ID|@ник /devremove ID (только владелец)\n\n"
                     "Сейчас: подпись «%s», кнопки %s\n"
                     "Разработчики: <code>%s</code>%s" %
                     (html.escape(dev_label),
                      "пранк: «%s»" % html.escape(prank_text) if prank_text else "обычные",
                      DEV_ID, ("" if not dev_ids else " + " + ", ".join(str(x) for x in sorted(dev_ids)))),
                     kb([
                         [btn("👥 Пользователи", "devusers")],
                         [btn("✏️ Имя отправителя", "devset:label"),
                          btn("😈 Пранк кнопок", "devset:prank")],
                         [btn("➕ Добавить разработчика", "devset:devadd")],
                         [btn("♻️ Сбросить пранки", "devreset")],
                         [btn("⏏️ Отключиться", "devdisconnect")],
                     ]))
        return True
    if cmd in ("devadd", "devremove"):
        if uid != DEV_ID:
            send_message(chat_id, "Только владелец бота может управлять разработчиками.")
            return True
        target = resolve_user(arg)
        if target is None:
            send_message(chat_id, "Напиши ID или @ник (ник виден, если человек писал боту): "
                                  "<code>/%s 123456789</code>" % cmd)
            return True
        if cmd == "devadd":
            dev_ids.add(target)
            save_dev_ids()
            send_message(chat_id, "➕ <code>%s</code> теперь тоже разработчик. Пусть напишет боту /dev." % target)
        else:
            dev_ids.discard(target)
            save_dev_ids()
            send_message(chat_id, "➖ <code>%s</code> больше не разработчик." % target)
        return True
    if cmd == "users":
        ids = sorted(stats["users"])
        rows = []
        for u in ids[:16]:
            nick = "@" + user_usernames[u] if u in user_usernames else str(u)
            mark = "✅ " if u == dev_target else ("⭐ " if u == DEV_ID else "")
            rows.append([btn((mark + "👤 " + user_names.get(u, "?") + " " + nick)[:60], "devconn:%d" % u)])
        groups = [(cid, info) for cid, info in known_chats.items()
                  if info["type"] in ("group", "supergroup", "channel")]
        groups.sort(key=lambda x: -x[1]["ts"])
        for cid, info in groups[:12]:
            mark = "✅ " if cid == dev_target else ""
            rows.append([btn((mark + "👥 " + info["title"])[:60], "devconn:%d" % cid)])
        rows.append([btn("⏏️ Отключиться", "devdisconnect")])
        send_message(chat_id, "👥 <b>Люди и группы (%d)</b> — нажми, чтобы подключиться:"
                     % (len(ids) + len(groups)), kb(rows))
        return True
    if cmd == "connect":
        if not arg:
            api_call("sendMessage", {
                "chat_id": chat_id,
                "text": "Выбери человека кнопкой ниже (из твоих контактов Telegram) "
                        "или напиши <code>/connect 123456789</code>.",
                "parse_mode": "HTML",
                "reply_markup": {"keyboard": [[{
                    "text": "👤 Выбрать человека",
                    "request_users": {"request_id": 1, "user_is_bot": False, "max_quantity": 1},
                }]], "resize_keyboard": True, "one_time_keyboard": True},
            })
            return True
        dev_target_new = resolve_user(arg)
        if dev_target_new is None:
            send_message(chat_id, "Не нашёл. Telegram не даёт ботам искать по нику: ник известен, только если "
                                  "человек уже писал боту.\nВарианты:\n"
                                  "• <code>/connect</code> без аргумента → выбери человека из контактов\n"
                                  "• <code>/connect 123456789</code> — по ID\n"
                                  "• пусть человек напишет боту хоть одно слово")
            return True
        if dev_target_new not in stats["users"]:
            send_message(chat_id, "⚠️ Такого пользователя не знаю, но попробую: пусть он хоть раз написал боту.")
        dev_connect(chat_id, dev_target_new, by=uid)
        return True
    if cmd == "disconnect":
        dev_disconnect(chat_id)
        return True
    if cmd == "say":
        parts = text.split(None, 2)
        target = resolve_user(parts[1]) if len(parts) > 1 else None
        if len(parts) < 3 or target is None:
            send_message(chat_id, "Напиши: <code>/say 123456789 текст</code> или <code>/say @ник текст</code>")
            return True
        res = send_message(target, dev_prefix() + html.escape(parts[2]))
        send_message(chat_id, "📨 Отправлено." if res else "❌ Не вышло: пользователь ещё не писал боту?")
        return True
    return False


def handle_message(msg):
    chat = msg.get("chat", {})
    chat_id = chat.get("id")
    user = msg.get("from", {})
    uid = user.get("id", 0)
    name = user.get("first_name") or "Игрок"

    # Telegram sends owner-as-anonymous-admin messages with from=GroupAnonymousBot (1087968824).
    # Remap to real owner id so DEV_ID-based protection and admin checks work correctly.
    if uid == 1087968824 and anonymous_is_owner(chat_id):
        uid = DEV_ID
        name = "👑 Владелец"
    record_id(chat_id, msg.get("message_id"))
    remember_media(chat_id, msg)
    if chat_id:
        known_chats[chat_id] = {"title": chat.get("title") or name,
                                "type": chat.get("type") or "private",
                                "ts": time.time()}
    if uid and not user.get("is_bot"):
        touch_stats(uid)
        user_names[uid] = name
        user_last[uid] = time.time()
        if user.get("username"):
            user_usernames[uid] = user["username"].lower()

    shared = msg.get("users_shared")  # developer picked a person from contacts
    if shared and is_dev(uid):
        for u in shared.get("users") or []:
            target = u.get("user_id")
            if target:
                user_names.setdefault(target, u.get("first_name") or "?")
                if u.get("username"):
                    user_usernames[target] = u["username"].lower()
                dev_connect(chat_id, target, by=uid)
        return

    text = (msg.get("text") or msg.get("caption") or "").strip()
    pd = pending_dev.get((chat_id, uid)) if is_dev(uid) else None
    if pd:  # dev panel asked for a new label / prank text
        del pending_dev[(chat_id, uid)]
        if text and not text.startswith("/"):
            if pd == "label":
                set_dev_label(text[:30])
                send_message(chat_id, "✅ Имя отправителя: <b>%s</b>" % html.escape(dev_label))
            elif pd == "prank":
                set_prank(text[:60])
                send_message(chat_id, "😈 Кнопки теперь: <b>%s</b>\nВот как выглядит меню:" %
                             html.escape(prank_text), menu_keyboard())
            elif pd == "devadd":
                if uid != DEV_ID:
                    send_message(chat_id, "Только владелец бота может добавлять разработчиков.")
                else:
                    target = resolve_user(text.strip())
                    if target is None:
                        send_message(chat_id, "Не нашёл. Пришли ID или @ник (ник виден, если человек писал боту).")
                    else:
                        dev_ids.add(target)
                        save_dev_ids()
                        send_message(chat_id, "➕ <code>%s</code> теперь тоже разработчик." % target)
            return
    counter_mute = text.lower().startswith(("/antimuteme", "/countermute")) or (
        text.startswith("/") and normalize_cmd(text.split(None, 1)[0]) == "smert")

    # the bot owner is NEVER muted or banned: always able to write (to the bot too)
    if DEV_ID is not None and uid == DEV_ID:
        if muted.pop((chat_id, uid), None) is not None:
            shield_muted.discard((chat_id, uid))
            save_muted()
        if banned.pop((chat_id, uid), None) is not None:
            save_banned()
    # super-mute: everything from a muted/banned user is deleted (counter-mute still gets through)
    until = muted.get((chat_id, uid))
    if until and not counter_mute:
        if time.time() >= until:
            muted.pop((chat_id, uid), None)
            save_muted()
        else:
            api_call("deleteMessage", {"chat_id": chat_id, "message_id": msg.get("message_id")})
            return
    bu = banned.get((chat_id, uid))
    if bu is not None and uid != DEV_ID:
        if bu and time.time() >= bu:
            banned.pop((chat_id, uid), None)
            save_banned()
        else:
            api_call("deleteMessage", {"chat_id": chat_id, "message_id": msg.get("message_id")})
            return
    if text in BUTTON_LABELS and (chat_id > 0 or (chat_id, uid) in button_mode):
        if handle_button_text(text, chat_id, uid, name):
            return
    if not user.get("is_bot") and not text.startswith("/"):
        if (chat_id in link_filter and re.search(r"https?://|www\.|t\.me/|telegram\.me/", text.lower())
                and not is_chat_admin(chat_id, uid)):
            api_call("deleteMessage", {"chat_id": chat_id, "message_id": msg.get("message_id")})
            if time.time() - antispam_warned.get((chat_id, uid), 0) > 30:
                antispam_warned[(chat_id, uid)] = time.time()
                send_message(chat_id, "🔗 %s, ссылки здесь запрещены." % html.escape(name))
            return
        if antispam_check(msg, chat_id, uid, name, text):
            return
        bad = has_mat(text)
        deleted = mat_check(msg, chat_id, uid, name, text) if bad else False
        if bad and matnice.get(chat_id):  # kind replacement
            send_message(chat_id, "🌸 %s: %s" % (html.escape(name), html.escape(nice_text(text))))
        reply = trigger_reply(chat_id, text)
        if reply:
            send_message(chat_id, html.escape(reply))
        if deleted:
            return
    if not text.startswith("/"):
        if guess_state.get((chat_id, uid)) and text.isdigit():
            send_message(chat_id, guess_try(chat_id, uid, int(text)))
            return
        if take_pending_prompt(chat_id, msg, text):  # menu-button flows (aivideo/animate)
            return
        if take_slideshow_photo(chat_id, msg, text):  # photos for /slideshow
            return
        if take_slideshow_text(chat_id, text):  # narration text for /slideshow
            return
        if take_pending_audio(chat_id, msg):  # audio sent after /shakaaudio
            return
        if take_shakal_video(chat_id, msg):  # video sent after /shakal
            return
        if take_shakal_photo(chat_id, msg):  # photo sent after /shakalimg
            return
        if is_dev(uid) and dev_target:  # developer writes into the chat
            res = send_message(dev_target, dev_prefix() + html.escape(text))
            if res and res.get("message_id") and dev_target < 0:
                relay_ids[res["message_id"]] = dev_target
                for key in list(relay_ids)[:-200]:
                    relay_ids.pop(key, None)
            return
        if dev_target == uid and not is_dev(uid):  # private user reply comes back to the developer
            send_message(dev_target_by or DEV_ID, "💬 <b>%s</b> (<code>%s</code>): %s" %
                         (html.escape(name), uid, html.escape(text)))
        elif dev_target == chat_id and dev_target < 0 and not is_dev(uid):
            rt = msg.get("reply_to_message") or {}
            if rt.get("message_id") in relay_ids:  # group reply to a message the dev relayed
                send_message(dev_target_by or DEV_ID, "💬 <b>%s</b> (<code>%s</code>): %s" %
                             (html.escape(name), uid, html.escape(text)))
        eff = take_pending_effect(chat_id, uid)  # text typed after pressing an effect button
        if eff:
            run_effect(chat_id, eff, text[:80])
            return
        # bare ☠️ С.М.Е.Р.Т (no slash, Russian or English) also activates — developer only
        if uid == DEV_ID and text and normalize_cmd(text.split(None, 1)[0]) == "smert":
            _a = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
            if _a.lower() in ("off", "выкл", "0"):
                deactivate_smerte(chat_id)
            else:
                activate_smerte(chat_id, DEV_ID)
            return
        # automatic reply strike: developer's plain reply nukes the author
        if uid == DEV_ID and text and maybe_auto_reply_nuke(chat_id, uid, name, msg):
            return
        return
    parts = text.split()
    cmd = normalize_cmd(parts[0])
    arg = parts[1] if len(parts) > 1 else ""
    is_private = chat.get("type") == "private"

    if handle_dev_command(cmd, arg, text, chat_id, uid, name):
        return
    if handle_tool_command(cmd, arg, text, msg, chat_id, uid, name, is_private):
        # keep only the animation, drop the command (never the source video itself)
        if cmd in EFFECT_COMMANDS and not (cmd == "shakal" and message_media(msg)
                                           and not replied_video(msg)):
            api_call("deleteMessage", {"chat_id": chat_id, "message_id": msg.get("message_id")})
        return
    if cmd == "start" and arg.startswith("D"):  # friend opened a duel invite link
        accept_duel(arg, chat_id, uid, name)
    elif cmd in ("start", "help"):
        send_message(chat_id, HELP_TEXT)
    elif cmd == "games":
        send_message(chat_id, MENU_TEXT, menu_keyboard())
    elif cmd in ("duo", "duel"):
        if not is_private:
            send_message(chat_id, "👥 Дуэль с другом — только в личке с ботом: открой его и напиши /duo")
        else:
            send_message(chat_id, DUEL_TEXT, duel_menu_keyboard())
    elif cmd.startswith(("duo_", "duel_")):
        suffix = cmd.split("_", 1)[1]
        game = CMD_TO_GAME.get(suffix)
        if not game:
            return
        if not is_private:
            send_message(chat_id, "👥 Дуэль с другом — только в личке с ботом. Открой его и напиши /duo")
            return
        with lock:
            _, err = create_duel(chat_id, game, uid, name)
        if err:
            send_message(chat_id, err)
    elif cmd in CMD_TO_GAME:
        with lock:
            sess, err = create_session(chat_id, CMD_TO_GAME[cmd], uid, name)
            if sess and not err and CMD_TO_GAME[cmd] == "pacman" and len(text.split(None, 1)) > 1:
                sess["pm_text"] = text.split(None, 1)[1][:40]
        if err:
            send_message(chat_id, err)
    elif cmd == "stop":
        with lock:
            sess = sessions.get(chat_id)
            targets = session_targets(sess) if sess else []
            if sess:
                close_session(sess)
        for cid, mid in targets:
            if mid:
                if sess.get("business") and cid == sess["chat_id"]:
                    api_call("deleteBusinessMessages",
                             {"business_connection_id": sess["business"], "message_ids": [mid]})
                else:
                    delete_message(cid, mid)
        if sess:
            send_message(chat_id, "❌ Игра отменена. /games — новая игра.")
            peer = sess.get("peer_chat")
            if peer and peer != chat_id:
                send_message(peer, "⚠️ Противник отменил дуэль. /duo — создать свою!")


# ---------------------------------------------------------------- callbacks

def handle_callback(cq):
    cb_id = cq.get("id")
    data = cq.get("data") or ""
    user = cq.get("from", {})
    uid = user.get("id", 0)
    name = user.get("first_name") or "Игрок"
    if uid and not user.get("is_bot"):
        touch_stats(uid)
        user_names[uid] = name
        user_last[uid] = time.time()
        if user.get("username"):
            user_usernames[uid] = user["username"].lower()
    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    if chat_id is None:
        answer_callback(cb_id)
        return
    # same remap as handle_message: owner posting anonymously arrives as 1087968824
    if uid == 1087968824 and anonymous_is_owner(chat_id):
        uid = DEV_ID
        if name and not name.startswith("👑"):
            name = "👑 Владелец"

    if data == "noop":
        answer_callback(cb_id)
        return
    if data == "menu":
        answer_callback(cb_id)
        send_message(chat_id, MENU_TEXT, menu_keyboard())
        return
    if data == "toolsmenu":
        answer_callback(cb_id)
        send_message(chat_id, TOOLS_TEXT, tools_keyboard())
        return
    if data == "allcmds":
        answer_callback(cb_id)
        send_message(chat_id, ALL_COMMANDS_TEXT)
        return
    if data == "devusers":
        if not is_dev(uid):
            answer_callback(cb_id, "Только для разработчика", alert=True)
            return
        answer_callback(cb_id)
        handle_dev_command("users", "", "/users", chat_id, uid, name)
        return
    if data.startswith("devset:"):
        if not is_dev(uid):
            answer_callback(cb_id, "Только для разработчика", alert=True)
            return
        kind = data.split(":", 1)[1]
        pending_dev[(chat_id, uid)] = kind
        answer_callback(cb_id, "Жду текст")
        prompts = {"label": "подписи отправителя", "prank": "всех кнопок",
                   "devadd": "нового разработчика (ID или @ник)"}
        send_message(chat_id, "Отправь текст для %s." % prompts.get(kind, kind))
        return
    if data == "devreset":
        if not is_dev(uid):
            answer_callback(cb_id, "Только для разработчика", alert=True)
            return
        set_dev_label("Разработчик")
        set_prank(None)
        answer_callback(cb_id, "Пранки сброшены")
        send_message(chat_id, "♻️ Сброшено: подпись «Разработчик», кнопки обычные.")
        return
    if data.startswith("devconn:"):
        if not is_dev(uid):
            answer_callback(cb_id, "Только для разработчика", alert=True)
            return
        answer_callback(cb_id, "Подключено")
        dev_connect(chat_id, int(data.split(":", 1)[1]), by=uid)
        return
    if data == "devdisconnect":
        if not is_dev(uid):
            answer_callback(cb_id, "Только для разработчика", alert=True)
            return
        answer_callback(cb_id)
        dev_disconnect(chat_id)
        return
    if data.startswith("shakal_lvl:"):
        level = clamp_count(data.split(":", 1)[1], default=3, lo=1, hi=10)
        item = pending_shakal_fresh(chat_id)
        if item and item.get("started"):
            answer_callback(cb_id, "🦧 Уже обрабатываю это видео…")
            return
        media = (item or {}).get("media")
        if not media:  # state lost (restart): fall back to the last video in this chat
            recent = recent_media.get(chat_id)
            if recent and time.time() - recent[1] < 900:
                media = recent[0]
        if not media:
            pending_shakal[chat_id] = {"media": None, "level": level,
                                       "ts": time.time(), "started": None}
            save_shakal_state()
            answer_callback(cb_id, "Видео не нашёл. Пришли его ещё раз следующим сообщением.", alert=True)
            return
        answer_callback(cb_id, "🦧 Шакал x%d" % level)
        launch_shakal(chat_id, media, level, cq.get("business_connection_id"))
        return
    if data.startswith("shakalimg_lvl:"):
        level = clamp_count(data.split(":", 1)[1], default=3, lo=1, hi=10)
        item = pending_shakalimg_fresh(chat_id)
        if item and item.get("started"):
            answer_callback(cb_id, "🦧 Уже обрабатываю это фото…")
            return
        media = (item or {}).get("media")
        if not media:  # state lost (restart): fall back to the last photo in this chat
            recent = recent_photo.get(chat_id)
            if recent and time.time() - recent[1] < 900:
                media = recent[0]
        if not media:
            pending_shakalimg[chat_id] = {"media": None, "level": level,
                                          "ts": time.time(), "started": False}
            answer_callback(cb_id, "Фото не нашёл. Пришли его ещё раз следующим сообщением.", alert=True)
            return
        answer_callback(cb_id, "🦧 Шакал фото x%d" % level)
        launch_shakalimg(chat_id, {}, media, level, cq.get("business_connection_id"))
        return
    if data.startswith("captcha:"):
        try:
            target = int(data.split(":", 1)[1])
        except ValueError:
            target = None
        if uid != target:
            answer_callback(cb_id, "Это не твой тест 🤖", alert=True)
            return
        captcha_pending.discard((chat_id, uid))
        res = api_call("restrictChatMember", {"chat_id": chat_id, "user_id": uid,
                                              "permissions": FULL_PERMS})
        answer_callback(cb_id, "✅ Готово, можно писать!")
        if (msg.get("message_id")):
            edit_message(chat_id, msg["message_id"], "✅ Проверка пройдена, %s может писать." %
                         html.escape(name), business=cq.get("business_connection_id"))
        return
    if data == "spyrole":  # only the clicker sees this popup — nobody else in the group
        sess0 = sessions.get(chat_id)
        role = (sess0.get("spy_roles") or {}).get(uid) if sess0 else None
        if not role:
            answer_callback(cb_id, "Ты не в игре «Шпион»", alert=True)
        elif role.get("spy"):
            answer_callback(cb_id, "🕵️ Ты ШПИОН! Все говорят, что они на локации «%s», "
                                   "а ты не знаешь её. Притворись!" % role["loc"], alert=True)
        else:
            answer_callback(cb_id, "📍 Локация: %s\nТвоя роль: %s\nНе дай шпионам себя раскрыть!"
                                   % (role["loc"], role["role"]), alert=True)
        return
    if data == "queststop":
        quest_state.pop(chat_id, None)
        answer_callback(cb_id, "🧭 Квест окончен")
        return
    if data.startswith("quest:"):
        st = quest_state.get(chat_id)
        try:
            choice = st["options"][int(data.split(":", 1)[1])] if st else None
        except Exception:
            choice = None
        if not choice:
            answer_callback(cb_id, "Нет активного квеста. Начни: /quest", alert=True)
            return
        answer_callback(cb_id)
        threading.Thread(target=process_quest_step,
                         args=(chat_id, st["story"], choice, cq.get("business_connection_id")),
                         daemon=True).start()
        return
    if data == "geostart":
        answer_callback(cb_id)
        start_geo_game(chat_id, uid, business=cq.get("business_connection_id"))
        return
    if data.startswith("geo_rot:"):
        st = geo_state.get((chat_id, uid))
        if not st:
            answer_callback(cb_id, "Игра не активна. Начни: /geo360", alert=True)
            return
        try:
            deg = int(float(data.split(":", 1)[1]))
        except ValueError:
            deg = 45
        st["angle"] = (st["angle"] + deg) % 360
        answer_callback(cb_id, "🔄")
        threading.Thread(target=geo_send_current,
                         args=(chat_id, uid, cq.get("business_connection_id")), daemon=True).start()
        return
    if data == "geo_hint":
        st = geo_state.get((chat_id, uid))
        if not st:
            answer_callback(cb_id, "Игра не активна. Начни: /geo360", alert=True)
            return
        loc = GEO_LOCATIONS[st["order"][st["round"]]]
        if not st.get("hint_used"):
            st["hint_used"] = True
            st["score"] = max(0, st["score"] - 200)
        answer_callback(cb_id, "💡 " + loc["hint"], alert=True)
        return
    if data.startswith("geo_guess:"):
        st = geo_state.get((chat_id, uid))
        if not st:
            answer_callback(cb_id, "Игра не активна. Начни: /geo360", alert=True)
            return
        guess = data.split(":", 1)[1]
        loc = GEO_LOCATIONS[st["order"][st["round"]]]
        correct = guess == loc["country"]
        if correct:
            st["score"] += 1000
        reveal = ("🎉 Верно! Это %s, %s. +1000" % (loc["city"], loc["country"])) if correct else \
                 ("❌ Не то. Это %s, %s." % (loc["city"], loc["country"]))
        answer_callback(cb_id, reveal, alert=True)
        st["round"] += 1
        st["hint_used"] = False
        st["angle"] = random.uniform(0, 360)
        biz = cq.get("business_connection_id")
        if st["round"] >= 5:
            final = st["score"]
            geo_state.pop((chat_id, uid), None)
            send_message(chat_id, "🏁 Игра окончена! Твой счёт: %d\nЕщё раз: /geo360" % final,
                         business=biz)
        else:
            threading.Thread(target=geo_send_current, args=(chat_id, uid, biz),
                             daemon=True).start()
        return
    if data.startswith("unmute:"):
        try:
            target = int(data.split(":", 1)[1])
        except ValueError:
            return
        biz = cq.get("business_connection_id")
        allowed = (business_owner(biz) == uid) if biz else is_chat_admin(chat_id, uid)
        if not allowed:
            answer_callback(cb_id, "🛡 Снять мут может только админ/владелец", alert=True)
            return
        key = _mkey(chat_id, target, biz)
        muted.pop(key, None)
        shield_muted.discard(key)
        save_muted()
        if not biz:
            api_call("restrictChatMember", {"chat_id": chat_id, "user_id": target,
                                             "permissions": FULL_PERMS})
        answer_callback(cb_id, "🔊 Мут снят")
        if msg.get("message_id"):
            edit_message(chat_id, msg["message_id"], "🔊 Мут снят.", business=biz)
        return
    if data.startswith("unban:"):
        try:
            target = int(data.split(":", 1)[1])
        except ValueError:
            return
        biz = cq.get("business_connection_id")
        allowed = (business_owner(biz) == uid) if biz else is_chat_admin(chat_id, uid)
        if not allowed:
            answer_callback(cb_id, "🛡 Разбанить может только админ/владелец", alert=True)
            return
        key = _mkey(chat_id, target, biz)
        had = banned.pop(key, None)
        save_banned()
        if not biz and had is not None:
            api_call("unbanChatMember", {"chat_id": chat_id, "user_id": target})
        answer_callback(cb_id, "🔓 Разбанен" if had is not None else "Он не в бане")
        if msg.get("message_id"):
            edit_message(chat_id, msg["message_id"], "🔓 Разбанен.", business=biz)
        return
    if data == "btnmode":
        if (msg.get("chat") or {}).get("type") != "private":
            answer_callback(cb_id, "⌨️ Кнопочный режим — в личке с ботом", alert=True)
            return
        answer_callback(cb_id)
        if (chat_id, uid) in button_mode:
            turn_off_buttons(chat_id, uid)
        else:
            send_button_mode(chat_id, uid)
        return
    if data == "shakalmenu":
        answer_callback(cb_id)
        start_shakal_command(chat_id, msg.get("message") or {}, "")
        return
    if data == "shakalimgmenu":
        answer_callback(cb_id)
        start_shakalimg_command(chat_id, msg.get("message") or {}, "",
                                business=cq.get("business_connection_id"))
        return
    if data == "audiomenu":
        answer_callback(cb_id)
        start_audio_command(chat_id, {}, "")
        return
    if data.startswith("audiolvl:"):
        level = clamp_count(data.split(":", 1)[1], default=3, lo=1, hi=6)
        item = pending_audio_fresh(chat_id)
        if item and item.get("started"):
            answer_callback(cb_id, "🔊 Уже обрабатываю это аудио…")
            return
        media = (item or {}).get("media")
        if not media:
            recent = recent_audio.get(chat_id)
            if recent and time.time() - recent[1] < 900:
                media = recent[0]
        if not media:
            pending_audio[chat_id] = {"media": None, "level": level,
                                       "ts": time.time(), "started": None}
            answer_callback(cb_id, "Аудио не нашёл. Пришли его ещё раз следующим сообщением.", alert=True)
            return
        answer_callback(cb_id, "🔊 Шакал аудио x%d" % level)
        launch_audio(chat_id, media, level, cq.get("business_connection_id"))
        return
    if data == "aivideomenu":
        answer_callback(cb_id)
        pending_prompts[chat_id] = ("aivideo", time.time())
        send_message(chat_id, "🤖 Напиши следующим сообщением, какое видео сгенерировать "
                              "(можно с фото ответом — оно станет первой сценой).",
                     business=cq.get("business_connection_id"))
        return
    if data == "animatemenu":
        answer_callback(cb_id)
        pending_prompts[chat_id] = ("animate", time.time())
        send_message(chat_id, "🖼 Пришли фото следующим сообщением — оживлю его в видео "
                              "(подпись к фото = текст озвучки).",
                     business=cq.get("business_connection_id"))
        return
    if data.startswith("slvoice:"):
        choice = data.split(":", 1)[1]
        item = pending_slideshow_fresh(chat_id)
        if not item or not item.get("photos") or not item.get("text"):
            answer_callback(cb_id, "Сначала пришли фото и текст озвучки", alert=True)
            return
        photos, txt = list(item["photos"]), item["text"]
        pending_slideshow.pop(chat_id, None)
        answer_callback(cb_id, "🔊 Голос выбран")
        threading.Thread(target=process_slideshow,
                         args=(chat_id, photos, txt, cq.get("business_connection_id")),
                         kwargs={"voice": choice}, daemon=True).start()
        return
    if data == "slideshowmenu":
        answer_callback(cb_id)
        start_slideshow_command(chat_id, msg.get("message") or {}, "",
                                business=cq.get("business_connection_id"))
        return
    if data == "myvoicemenu":
        answer_callback(cb_id)
        send_message(chat_id, "🎤 Ответь на своё голосовое или аудио командой "
                              "<code>/myvoice deep</code> (deep, chipmunk, robot, echo).",
                     business=cq.get("business_connection_id"))
        return
    if data == "effectsmenu":
        answer_callback(cb_id)
        send_message(chat_id, "✨ <b>Эффекты</b>\nБез текста — запускаются сразу. С текстом — нажми кнопку и отправь текст следующим сообщением.", effects_keyboard())
        return
    if data == "funmenu":
        answer_callback(cb_id)
        send_message(chat_id, "🎲 <b>Развлечения</b>", fun_keyboard())
        return
    if data.startswith("fx:"):  # no-text animations run immediately
        anim_name = data.split(":", 1)[1]
        anim = ANIMATIONS.get(anim_name)
        if anim:
            answer_callback(cb_id)
            if anim_name == "nuke":  # button nuke: launcher gets the supermute
                threading.Thread(target=play_nuke,
                                 args=(chat_id, uid, name, uid, name, 10,
                                       cq.get("business_connection_id")), daemon=True).start()
            else:
                threading.Thread(target=play_frames, args=(chat_id, anim()), daemon=True).start()
        else:
            answer_callback(cb_id, "Нет такой анимации")
        return
    if data.startswith("fxp:"):  # text effects: wait for the user's next message
        eff = data.split(":", 1)[1]
        pending_effects[(chat_id, uid)] = (eff, time.time())
        answer_callback(cb_id, "Жду текст сообщением")
        send_message(chat_id, "✏️ Напиши текст для эффекта <b>%s</b> следующим сообщением (отмена: /cancel)." %
                     html.escape(eff))
        return
    if data.startswith("pun:"):
        handle_punish_callback(data, cb_id, chat_id, uid, name, cq)
        return
    if data.startswith("quiz:"):
        choice = data.split(":", 1)[1]
        conn = cq.get("business_connection_id")
        st = quiz_state.get(chat_id)
        if choice == "next":
            answer_callback(cb_id)
            start_quiz(chat_id, uid, business=conn)
            return
        if not st:
            answer_callback(cb_id, "Викторина уже закончилась. Новая: /quiz", alert=True)
            return
        if st.get("answered"):
            answer_callback(cb_id, "Уже ответили ✅ Новая: /quiz", alert=True)
            return
        item = st["item"]
        try:
            idx = int(choice)
        except ValueError:
            idx = -1
        if not 0 <= idx < len(item["options"]):
            answer_callback(cb_id, "Нет такого варианта")
            return
        st["answered"] = True
        correct = idx == item["a"]
        if correct:
            award_xp(chat_id, uid, name, 10, win=True, business=conn)
        answer_callback(cb_id, "✅ Верно! +10 XP" if correct else
                         "❌ Неверно. Правильный ответ: %s" % item["options"][item["a"]])
        result_kb = kb([[btn("🔄 Ещё вопрос", "quiz:next")]])
        if st.get("msg_id"):
            edit_message(chat_id, st["msg_id"], quiz_result_text(item, idx, name),
                         result_kb, business=conn)
        else:
            send_message(chat_id, quiz_result_text(item, idx, name), result_kb, business=conn)
        return
    if data.startswith("fun:"):
        fcmd = data.split(":", 1)[1]
        if fcmd == "quiz":
            answer_callback(cb_id)
            start_quiz(chat_id, uid, business=cq.get("business_connection_id"))
            return
        if fcmd == "quest":
            answer_callback(cb_id)
            threading.Thread(target=process_quest_step,
                             args=(chat_id, "", None, cq.get("business_connection_id")),
                             kwargs={"theme": "приключение"}, daemon=True).start()
            return
        if fcmd == "daily":
            answer_callback(cb_id)
            send_message(chat_id, daily_reply(chat_id, uid, name))
            return
        if fcmd == "riddle":
            q, a = random.choice(RIDDLES)
            riddle_state[chat_id] = (q, a)
            answer_callback(cb_id)
            send_message(chat_id, "🧩 Загадка: %s\nОтвет — /answer" % html.escape(q))
            return
        reply = fun_command(fcmd, "", "")
        answer_callback(cb_id)
        if reply:
            send_message(chat_id, reply)
        return
    if data.startswith("tool:"):
        tcmd = data.split(":", 1)[1]
        if tcmd in ("antispam", "mat"):
            if chat_id > 0:
                answer_callback(cb_id, "Это работает в группах", alert=True)
            elif not is_chat_admin(chat_id, uid):
                answer_callback(cb_id, "Только админ чата", alert=True)
            else:
                store = antispam if tcmd == "antispam" else mat_filter
                store[chat_id] = not store.get(chat_id)
                answer_callback(cb_id, ("Антиспам " if tcmd == "antispam" else "Фильтр мата ") +
                                ("включён ✅" if store[chat_id] else "выключен ❌"))
        elif tcmd == "id":
            answer_callback(cb_id)
            send_message(chat_id, "Чат: <code>%s</code>\nТы: <code>%s</code> (%s)" %
                         (chat_id, uid, html.escape(name)))
        elif tcmd == "clear":
            answer_callback(cb_id)
            n = clear_chat(chat_id)
            send_message(chat_id, "🧹 Удалено сообщений: %d\nМеню вернуть: /games" % n)
        elif tcmd == "secretary":
            answer_callback(cb_id)
            send_message(chat_id, secretary_text())
        elif tcmd == "punish":
            answer_callback(cb_id)
            send_message(chat_id, "👊 <b>Кнопки наказаний</b>\nОтветь на сообщение нарушителя командой "
                                  "<code>/punish</code> — появятся кнопки: мут 10 мин / 1 час / 1 день, "
                                  "чёрная дыра, ядерка, кик, размутить.")
        else:
            reply = fun_command(tcmd, "", "")
            answer_callback(cb_id)
            if reply:
                send_message(chat_id, reply)
        return
    chat_type = (msg.get("chat") or {}).get("type")
    if data == "duelmenu":
        if chat_type != "private":
            answer_callback(cb_id, "👥 Дуэль — только в личке с ботом: открой его и нажми /duo", alert=True)
            return
        answer_callback(cb_id)
        send_message(chat_id, DUEL_TEXT, duel_menu_keyboard())
        return
    if data.startswith("duelgame:"):
        if chat_type != "private":
            answer_callback(cb_id, "👥 Дуэль — только в личке с ботом", alert=True)
            return
        game = data.split(":", 1)[1]
        with lock:
            _, err = create_duel(chat_id, game, uid, name)
        if err:
            answer_callback(cb_id, err, alert=True)
        else:
            answer_callback(cb_id, "Дуэль создана! Отправь другу ссылку 👇")
            delete_message(chat_id, msg.get("message_id"))
        return
    if data.startswith("game:"):
        game = data.split(":", 1)[1]
        with lock:
            _, err = create_session(chat_id, game, uid, name)
        if err:
            answer_callback(cb_id, err, alert=True)
        else:
            answer_callback(cb_id, "Лобби создано! 👇")
            delete_message(chat_id, msg.get("message_id"))
        return

    with lock:
        sess = sessions.get(chat_id)
        if not sess:
            answer_callback(cb_id, "Игра не найдена. Напиши /games", alert=True)
            return

        if data == "cancel":
            targets = session_targets(sess)
            close_session(sess)
            answer_callback(cb_id, "Отменено")
            for cid, mid in targets:
                if mid:
                    edit_message(cid, mid, "❌ Игра отменена. /games — новая.",
                                 business=sess.get("business") if cid == sess["chat_id"] else None)
            return

        if data == "rematch":
            if not sess.get("duel_code"):
                answer_callback(cb_id, "Реванш — только в дуэли. /duo — создать дуэль")
                return
            if sess["stage"] != "finished":
                answer_callback(cb_id, "Игра ещё идёт!")
                return
            reset_for_rematch(sess)
            answer_callback(cb_id, "🔄 Реванш! Любой жмёт «Старт»")
            update_message(sess, force=True)
            return

        if data == "join":
            if sess.get("duel_code"):
                answer_callback(cb_id, "👥 В дуэли друг заходит по ссылке-приглашению", alert=True)
                return
            if sess["stage"] != "lobby":
                answer_callback(cb_id, "Игра уже идёт! Смотри следующую /games", alert=True)
                return
            p = add_player(sess, uid, name)
            if p is None:
                answer_callback(cb_id, "Лобби полно (8 игроков)", alert=True)
                return
            answer_callback(cb_id, "Ты %s — успехов!" % p["letter"])
            update_message(sess, force=True)
            return

        if data == "start":
            if sess["stage"] != "lobby":
                answer_callback(cb_id, "Уже идёт!")
                return
            if not sess["players"]:
                answer_callback(cb_id, "Сначала нажми «Я играю»", alert=True)
                return
            if sess.get("duel_code") and len(sess["players"]) < 2:
                answer_callback(cb_id, "👥 Ждём друга! Отправь ему ссылку-приглашение выше.", alert=True)
                return
            if sess["game"] == "ttt" and len(sess["players"]) < 2 and sess["chat_id"] < 0:
                answer_callback(cb_id, "⭕ В группе нужно 2 игрока (в личке можно против бота)", alert=True)
                return
            if sess["game"] == "spyfall" and len(sess["players"]) < 3:
                answer_callback(cb_id, "🕵️ Для «Шпиона» нужно минимум 3 игрока", alert=True)
                return
            answer_callback(cb_id, "Старт! 🏁")
            start_game(sess)
            return

        if sess["stage"] != "playing":
            answer_callback(cb_id, "Игра ещё не стартовала. Нажми «Старт» в лобби.")
            return

        p = sess["players"].get(uid)
        if p is None:
            answer_callback(cb_id, "Ты не в игре. В лобби нажми «✅ Я играю»", alert=True)
            return

        if sess["game"] == "spyfall" and data == "spyvote":
            if sess.get("spy_phase") != "discuss":
                answer_callback(cb_id, "Голосование уже идёт")
                return
            sess["spy_phase"] = "vote"
            answer_callback(cb_id, "🗳 Голосование началось!")
            update_message(sess, force=True)

        elif sess["game"] == "spyfall" and data.startswith("spyballot:"):
            if sess.get("spy_phase") != "vote":
                answer_callback(cb_id, "Сначала нажми «Голосование»", alert=True)
                return
            try:
                target = int(data.split(":", 1)[1])
            except ValueError:
                return
            if target == uid:
                answer_callback(cb_id, "Себя нельзя!", alert=True)
                return
            sess.setdefault("spy_votes", {})[uid] = target
            alive_ids = [pl["id"] for pl in sess["players"].values() if pl["alive"]]
            if all(v in sess["spy_votes"] for v in alive_ids):
                spy_resolve(sess)
                finish_game(sess)
                answer_callback(cb_id, "🗳 Голоса подсчитаны!")
            else:
                answer_callback(cb_id, "🗳 Голос учтён")
                update_message(sess, force=True)

        elif sess["game"] == "maze" and data.startswith("maze:"):
            d = data.split(":", 1)[1]
            dx, dy = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}.get(d, (0, 0))
            nx, ny = p["x"] + dx, p["y"] + dy
            if not (0 <= nx < sess["w"] and 0 <= ny < sess["h"]) or sess["walls"][ny][nx]:
                answer_callback(cb_id, "🧱 Стена!")
                return
            p["x"], p["y"] = nx, ny
            p["moves"] += 1
            if nx == sess["fx"] and ny == sess["fy"]:
                sess["winner"] = p
                finish_game(sess)
                answer_callback(cb_id, "🏆 %s дошёл за %.0f с!" %
                                (p["name"], time.time() - sess["start_time"]))
            else:
                answer_callback(cb_id)
                update_message(sess)

        elif sess["game"] == "snail" and data == "snail:tap":
            now = time.monotonic()
            if now - p["last_tap"] < 0.07:
                answer_callback(cb_id)
                return
            p["last_tap"] = now
            p["pos"] = min(SNAIL_TRACK, p["pos"] + 1)
            p["taps"] += 1
            answer_callback(cb_id)
            if p["pos"] >= SNAIL_TRACK:
                sess["winner"] = p
                finish_game(sess)
            else:
                update_message(sess)

        elif sess["game"] == "tunnel" and data.startswith("tun:"):
            d = data.split(":", 1)[1]
            if not p["alive"]:
                answer_callback(cb_id, "💥 Ты выбыл! Смотри, кто доживёт.", alert=True)
                return
            if d == "left":
                p["px"] = max(-2, p["px"] - 1)
            elif d == "right":
                p["px"] = min(2, p["px"] + 1)
            elif d == "up":
                p["py"] = max(-1, p["py"] - 1)
            elif d == "down":
                p["py"] = min(1, p["py"] + 1)
            answer_callback(cb_id)
            update_message(sess)

        elif sess["game"] == "race" and data.startswith("race:"):
            d = data.split(":", 1)[1]
            if not p["alive"]:
                answer_callback(cb_id, "💥 Ты выбыл! Смотри, кто доживёт.", alert=True)
                return
            if d == "left":
                p["rx"] = max(-1, p["rx"] - 1)
            elif d == "right":
                p["rx"] = min(1, p["rx"] + 1)
            answer_callback(cb_id)
            update_message(sess)

        elif sess["game"] == "maze3d" and data.startswith("m3d:"):
            if not p["alive"]:
                answer_callback(cb_id, "💀 Ты выбыл", alert=True)
                return
            d = data.split(":", 1)[1]
            sess["viewer"] = uid
            p.setdefault("seen", set()).add((p["x"], p["y"]))
            if d == "left":
                p["dir"] = (p["dir"] - 1) % 4
                answer_callback(cb_id)
                update_message(sess)
            elif d == "right":
                p["dir"] = (p["dir"] + 1) % 4
                answer_callback(cb_id)
                update_message(sess)
            else:
                dx, dy = DIRS[p["dir"]]
                if d == "back":
                    dx, dy = -dx, -dy
                nx, ny = p["x"] + dx, p["y"] + dy
                if not (0 <= nx < sess["w"] and 0 <= ny < sess["h"]) or sess["walls"][ny][nx]:
                    answer_callback(cb_id, "🧱 Стена!")
                    return
                if (nx, ny) == (sess["fx"], sess["fy"]) and not p.get("has_key"):
                    answer_callback(cb_id, "🔒 Выход заперт! Найди ключ 🔑", alert=True)
                    return
                p["x"], p["y"] = nx, ny
                p["moves"] += 1
                p.setdefault("seen", set()).add((nx, ny))
                toast = None
                item = (sess.get("m3d_items") or {}).pop((nx, ny), None)
                if item == "coin":
                    p["score"] += 10
                    toast = "🪙 +10"
                elif item == "gem":
                    p["score"] += 50
                    toast = "💎 +50"
                elif item == "key":
                    p["has_key"] = True
                    toast = "🔑 Ключ от выхода!"
                if (nx, ny) == (sess["fx"], sess["fy"]):
                    sess["winner"] = p
                    finish_game(sess)
                    answer_callback(cb_id, "🏆 %s нашёл выход!" % p["name"])
                    return
                caught = m3d_ghost_step(sess)
                if caught and not any(pl["alive"] for pl in sess["players"].values()):
                    finish_game(sess)
                    answer_callback(cb_id, "👻 Призрак переловил всех!")
                    return
                if caught:
                    victim = p if p in caught else caught[0]
                    answer_callback(cb_id, "👻 Призрак поймал %s! ❤️ осталось: %d" %
                                    (victim["name"], max(0, victim["hearts"])), alert=True)
                    update_message(sess, force=True)
                elif toast:
                    answer_callback(cb_id, toast)
                    update_message(sess, force=True)
                else:
                    answer_callback(cb_id)
                    update_message(sess)

        elif sess["game"] == "pacman" and data.startswith("pm:"):
            if not p["alive"]:
                answer_callback(cb_id, "💀 Ты выбыл", alert=True)
                return
            d = data.split(":", 1)[1]
            dx, dy = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}.get(d, (0, 0))
            nx, ny = p["x"] + dx, p["y"] + dy
            if sess["walls"][ny][nx]:
                answer_callback(cb_id, "🧱 Стена!")
                return
            p["x"], p["y"] = nx, ny
            if (nx, ny) in sess["pm_pellets"]:
                ch = sess["pm_pellets"].pop((nx, ny))
                p["collected"] = (p.get("collected") or "") + ch
                p["score"] += 1
            pm_move_ghosts(sess)
            if (p["x"], p["y"]) in [tuple(g) for g in sess["pm_ghosts"]]:
                p["hearts"] -= 1
                if p["hearts"] <= 0:
                    p["alive"] = False
                    answer_callback(cb_id, "💀 Тебя съел призрак!")
                    if not any(pl["alive"] for pl in sess["players"].values()):
                        finish_game(sess)
                    else:
                        update_message(sess, force=True)
                    return
                p["x"], p["y"] = p["spawn"]
                answer_callback(cb_id, "👻 Призрак! Минус жизнь")
            else:
                answer_callback(cb_id)
            if not sess["pm_pellets"]:
                finish_game(sess)
            else:
                update_message(sess)

        elif sess["game"] == "hangman" and data.startswith("hg:"):
            letter = data.split(":", 1)[1]
            guessed = sess.setdefault("hg_guessed", set())
            if letter in guessed:
                answer_callback(cb_id, "Уже было")
                return
            guessed.add(letter)
            word = sess.get("hg_word") or ""
            if letter in word:
                if all(ch in guessed for ch in word):
                    sess["winner"] = p
                    sess["hg_result"] = "🏆 Слово угадано: <b>%s</b>!" % html.escape(word)
                    finish_game(sess)
                    answer_callback(cb_id, "🏆 Есть слово!")
                else:
                    answer_callback(cb_id)
                    update_message(sess, force=True)
            else:
                sess["hg_wrong"] = sess.get("hg_wrong", 0) + 1
                if sess["hg_wrong"] >= 6:
                    sess["hg_result"] = "💀 Не угадали! Слово было: <b>%s</b>" % html.escape(word)
                    finish_game(sess)
                    answer_callback(cb_id, "💀 Готово, виселица!")
                else:
                    answer_callback(cb_id, "❌ Мимо")
                    update_message(sess, force=True)

        elif sess["game"] == "mines" and data.startswith("ms:"):
            idx = int(data.split(":", 1)[1])
            cell = (idx % MS_W, idx // MS_W)
            opened = sess.setdefault("ms_opened", set())
            mines = sess.get("ms_mines") or set()
            if cell in opened:
                answer_callback(cb_id, "Уже открыто")
                return
            opened.add(cell)
            if cell in mines:
                sess["ms_result"] = "💥 Бум! %s %s попал на мину!" % (p["emoji"], html.escape(p["name"]))
                finish_game(sess)
                answer_callback(cb_id, "💥 Бум!")
            elif len(opened) >= MS_W * MS_H - len(mines):
                sess["ms_result"] = "🏆 %s %s открыл все безопасные клетки!" % (
                    p["emoji"], html.escape(p["name"]))
                finish_game(sess)
                answer_callback(cb_id, "🏆 Чисто!")
            else:
                answer_callback(cb_id)
                update_message(sess, force=True)

        elif sess["game"] == "g2048" and data.startswith("g2048:"):
            d = data.split(":", 1)[1]
            new_board, gained, moved = move2048(sess.get("board2048") or [[0] * 4 for _ in range(4)], d)
            if not moved:
                answer_callback(cb_id, "Туда не едет")
                return
            sess["board2048"] = spawn2048(new_board)
            p["score"] += gained
            if any(2048 in row for row in sess["board2048"]):
                sess["winner"] = p
                finish_game(sess)
                answer_callback(cb_id, "🎉 2048!")
            elif not has_moves2048(sess["board2048"]):
                finish_game(sess)
                answer_callback(cb_id, "Ходов больше нет")
            else:
                answer_callback(cb_id)
                update_message(sess)

        elif sess["game"] == "snake" and data.startswith("snake:"):
            if not p["alive"]:
                answer_callback(cb_id, "💀 Ты выбыл", alert=True)
                return
            d = data.split(":", 1)[1]
            nd = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}.get(d)
            if nd is None:
                answer_callback(cb_id)
                return
            if (nd[0], nd[1]) == (-p["sdir"][0], -p["sdir"][1]):
                answer_callback(cb_id, "Назад нельзя!")
                return
            p["sdir"] = nd
            answer_callback(cb_id)

        elif sess["game"] == "react" and data == "react:tap":
            if p["react"] is not None:
                answer_callback(cb_id, "Ты уже нажал")
                return
            if not sess.get("react_ready"):
                p["early"] = True
                p["react"] = -1
                answer_callback(cb_id, "❌ Рано! Фальстарт", alert=True)
            else:
                p["react"] = time.time() - sess["react_signal_ts"]
                answer_callback(cb_id, "⏱ %.2f с" % p["react"])
            if all(pl["react"] is not None for pl in sess["players"].values()):
                finish_game(sess)
            else:
                update_message(sess)

        elif sess["game"] == "ttt" and data.startswith("ttt:"):
            idx = int(data.split(":", 1)[1])
            if uid not in sess["ttt_marks"]:
                answer_callback(cb_id, "Ты зритель: играют двое 👀", alert=True)
                return
            if uid != sess.get("ttt_turn"):
                answer_callback(cb_id, "Сейчас не твой ход", alert=True)
                return
            if sess["board"][idx] != "·":
                answer_callback(cb_id, "Клетка занята")
                return
            ttt_place(sess, idx, sess["ttt_marks"][uid])
            answer_callback(cb_id)
            if not ttt_check(sess):
                if sess.get("ttt_solo_bot") and sess["ttt_turn"] == -1:
                    ttt_bot_move(sess)
                else:
                    update_message(sess, force=True)


# ---------------------------------------------------------------- business mode (chat automation)

BUSINESS_HELP = (
    "<b>🤖 Секретарь-режим</b>\n"
    "Я подключён к аккаунту через «Автоматизацию чатов» Telegram.\n\n"
    "Простые команды в чатах:\n"
    "/ping /id /uptime\n"
    "/coin /dice /roll 100 /8ball вопрос\n"
    "/choose a | b | c /rps камень /reverse текст\n"
    "/joke /fact /quote /slot /rate текст /love Аня Боря /split A B C D\n"
    "/calc 2+2 /password 16 /uuid /sha256 текст /base64 текст\n"
    "/anim /type /heart /rainbow /hack /magic /loading\n"
    "/wave /spoiler /magnet /pacmanfx /roulette /weather /glitch /typo /selfdestruct /walk /3dwalk /backrooms\n"
    "/fire /matrix /rocket /spinner\n\n"
    "<b>🛡 Модерация в чатах:</b>\n"
    "/mute 10 — ответь на сообщение: его сообщения удаляются (можно /mute 2ч)\n"
    "/ban — 🚫 забанить ответом на сообщение: навсегда или на время (/ban 2ч, /ban 1д); /unban — разбанить\n"
    "/punish — 👊 кнопки наказаний: мут 10 мин / 1 час / 1 день, бан, чёрная дыра, ядерка, разбанить/размутить\n"
    "/unmute /muted /antimuteme /matnice on|off\n"
    "/blackhole 7д — 🕳 Чёрная дыра: супермут на неделю; /mutelog — журнал модерации\n"
    "/antimute on|off — возвращать только ваши удалённые сообщения в этой переписке\n"
    "/quiz — викторина; /morse /roman /binary /leet /mock /clap /flip /spread /md5 /time — текст-трансформеры\n"
    "/s_m_e_r_t (или /с.м.е.р.т) — ☠️ С.М.Е.Р.Т.: абсолютная защита владельца; /s_m_e_r_t off — выключить\n"
    "/nuke ответом на сообщение — ядерка + супермут; обычный ответ владельца на сообщение собеседника — автоматически то же самое\n\n"
    "Игры с кнопками и модерация — в личке со мной (@MySuperGame2026_bot) или в группе.\n"
    "Отвечаю на команды владельца аккаунта или на команды вида <code>/ping@MySuperGame2026_bot</code>."
)


def welcome_template_text(chat_id, user):
    tpl = welcome_map.get(chat_id)
    if not tpl:
        return None
    return (tpl.replace("{name}", html.escape(user.get("first_name") or "друг"))
            .replace("{chat}", html.escape((known_chats.get(chat_id) or {}).get("title") or "чат")))


def handle_chat_member(cm):
    """Captcha for newcomers + anti-mute for protected members."""
    chat_id = (cm.get("chat") or {}).get("id")
    new = cm.get("new_chat_member") or {}
    old = cm.get("old_chat_member") or {}
    user = new.get("user") or {}
    uid = user.get("id")
    if (old.get("status") not in ("member", "restricted", "administrator", "creator")
            and new.get("status") in ("member", "restricted")
            and not user.get("is_bot")):
        wt = welcome_template_text(chat_id, user)
        if wt:
            send_message(chat_id, wt)
    if (chat_id in captcha_on and uid and uid != DEV_ID and not user.get("is_bot")
            and old.get("status") not in ("member", "restricted", "administrator", "creator")
            and new.get("status") in ("member", "restricted")):
        captcha_pending.add((chat_id, uid))
        api_call("restrictChatMember", {"chat_id": chat_id, "user_id": uid,
                                        "permissions": {"can_send_messages": False}})
        send_message(chat_id, "🤖 <b>%s</b>, нажми кнопку, чтобы писать в чате:" % html.escape(user.get("first_name") or "?"),
                     kb([[btn("✅ Я не бот", "captcha:%d" % uid)]]))
        return
    # automatic anti-mute: muting the bot owner never sticks; the attacker
    # (whoever restricted him — admin or another bot) gets a supermute instead
    if (DEV_ID is not None and uid == DEV_ID and chat_id not in autoantimute_disabled
            and new.get("status") == "restricted" and not new.get("can_send_messages", True)):
        muted.pop((chat_id, uid), None)
        save_muted()
        lifted = api_call("restrictChatMember", {"chat_id": chat_id, "user_id": uid,
                                                 "permissions": FULL_PERMS})
        actor = cm.get("from") or {}
        aid = actor.get("id")
        counter = ""
        if aid and aid not in (uid, BOT_ID, 777000):
            aname = ("@" + actor["username"]) if actor.get("username") else (actor.get("first_name") or "атакующий")
            muted[(chat_id, aid)] = int(time.time()) + 600
            save_muted()
            api_call("restrictChatMember", {"chat_id": chat_id, "user_id": aid,
                                            "permissions": {"can_send_messages": False},
                                            "until_date": int(time.time()) + 600})
            counter = " Атакующий %s сам в супермуте на 10 мин." % html.escape(aname)
        verdict = "ограничение снято автоматически" if lifted else \
            "снять не вышло: нашему боту нужен админ с правом «Ограничивать участников»"
        send_message(chat_id, "🛡 Автоантимут: владельца пытались замутить — %s.%s" % (verdict, counter))
        return
    if new.get("status") != "restricted" or new.get("can_send_messages", True):
        return
    if (chat_id, uid) in captcha_pending:  # our own captcha restriction, not a mute
        return
    if uid not in (antimute.get(chat_id) or set()):
        return
    res = api_call("restrictChatMember", {"chat_id": chat_id, "user_id": uid,
                                          "permissions": FULL_PERMS})
    if res:
        send_message(chat_id, "🛡 Антимут сработал: %s размучен." %
                     html.escape(user.get("first_name") or "пользователь"))
    muted.pop((chat_id, uid), None)
    save_muted()


def handle_business_connection(bc):
    uid = (bc.get("user") or {}).get("id")
    if bc.get("is_enabled"):
        business_conns[uid] = bc.get("id")
        print("[business] chat automation connected for user", uid)
    else:
        business_conns.pop(uid, None)


def business_owner(conn):
    """Who owns this business connection? Cached, re-learned after restarts.
    This is the developer's personal bot, so if Telegram doesn't answer the
    lookup the owner is DEV_ID — never None (None used to disable the shield)."""
    for oid, cid in business_conns.items():
        if cid == conn:
            return oid
    res = api_call("getBusinessConnection", {"business_connection_id": conn})
    if res:
        uid = (res.get("user") or {}).get("id")
        if uid:
            business_conns[uid] = res.get("id") or conn
            return uid
    return DEV_ID


def handle_deleted_business_messages(upd):
    """Auto anti-mute in conversations: YOUR deleted messages always come back
    (unless auto-antimute is switched off in this chat)."""
    conn = upd.get("business_connection_id")
    chat_id = (upd.get("chat") or {}).get("id")
    owner = business_owner(conn)
    auto_ok = restore_mode.get(chat_id) or chat_id not in autoantimute_disabled
    for mid in upd.get("message_ids") or []:
        if not auto_ok:
            continue
        item = business_cache.pop((chat_id, mid), None)
        if item:
            sender, text, ts, sender_id = item
            if time.time() - ts > 900:  # too old to bother
                continue
            if owner is None or sender_id != owner:  # only your own messages come back
                continue
            send_message(chat_id, "♻️ Возвращаю ваше удалённое сообщение:\n%s" %
                         html.escape(text), business=conn)
            continue
        # cache miss (e.g. bot restarted): try to fetch the message back via the API
        if owner is None:
            continue
        try:
            fetched = api_call("getBusinessMessages",
                               {"business_connection_id": conn, "chat_id": chat_id,
                                "message_ids": [mid]}) or {}
            for fm in fetched.get("messages") or []:
                ftext = fm.get("text") or fm.get("caption") or ""
                fid = (fm.get("from") or {}).get("id")
                if ftext and fid == owner:
                    send_message(chat_id, "♻️ Возвращаю ваше удалённое сообщение:\n%s" %
                                 html.escape(ftext), business=conn)
                    break
        except Exception as e:
            print("[restore] getBusinessMessages failed:", e)


def handle_business_message(msg):
    """Messages from chats connected via Telegram 'Автоматизация чатов'.

    We only answer commands sent by the account owner or addressed to us
    explicitly (@MySuperGame2026_bot), so contacts' commands stay untouched.
    """
    conn = msg.get("business_connection_id")
    chat_id = (msg.get("chat") or {}).get("id")
    text = (msg.get("text") or msg.get("caption") or "").strip()
    user = msg.get("from") or {}
    uid = user.get("id", 0)
    name = user.get("first_name") or "Игрок"
    owner = business_owner(conn)
    counter_mute = text.lower().startswith(("/antimuteme", "/countermute")) or (
        text.startswith("/") and normalize_cmd(text.split(None, 1)[0]) == "smert")
    if text:  # remember it so a deleted message can be brought back
        business_cache[(chat_id, msg.get("message_id"))] = (name, text, time.time(), uid)
        if len(business_cache) > 500:
            for k in list(business_cache)[:100]:
                business_cache.pop(k, None)
    remember_media(chat_id, msg)
    if owner is not None and uid != owner and (chat_id, uid) not in seen_business:
        seen_business.add((chat_id, uid))
        if greeting_map.get(chat_id):
            send_message(chat_id, greeting_map[chat_id], business=conn)

    # Mutes and bans in automation chats live in the ("biz", contact_id) key
    # space: deleting the chat / starting it anew cannot reset them, and they
    # never leak into the bot's own private chat with the same person.
    bkey = _mkey(chat_id, uid, conn)
    is_owner_here = owner is not None and uid == owner
    if is_owner_here:
        # the account owner is never muted: lift any stale entry right away
        if muted.pop(bkey, None) is not None or bkey in shield_muted:
            shield_muted.discard(bkey)
            save_muted()
    else:
        bu = banned.get(bkey)
        if bu is not None:
            if bu and time.time() >= bu:
                banned.pop(bkey, None)
                save_banned()
            else:  # banned contact: every message is removed, no replies
                api_call("deleteBusinessMessages",
                         {"business_connection_id": conn, "message_ids": [msg.get("message_id")]})
                return
    # mute in private chats = auto-delete: the restricted person's messages vanish
    # (the counter-mute command itself is always let through)
    until = muted.get(bkey)
    if until and not counter_mute:
        if time.time() >= until:
            muted.pop(bkey, None)
            shield_muted.discard(bkey)
            save_muted()
        elif not restore_mode.get(chat_id) or bkey in shield_muted:
            # restore mode on = the mute is countered, nothing is deleted —
            # EXCEPT a shield supermute on the attacker, which always sticks.
            api_call("deleteBusinessMessages",
                     {"business_connection_id": conn, "message_ids": [msg.get("message_id")]})
            return

    if not text.startswith("/"):
        if handle_button_text(text, chat_id, uid, name, business=conn):
            return
        if take_pending_prompt(chat_id, msg, text, conn):  # menu-button flows (aivideo/animate)
            return
        if take_slideshow_photo(chat_id, msg, text, conn):  # photos for /slideshow
            return
        if take_slideshow_text(chat_id, text, conn):  # narration text for /slideshow
            return
        if take_pending_audio(chat_id, msg, conn):  # audio sent after /shakaaudio
            return
        if take_shakal_video(chat_id, msg, conn):  # video sent after /shakal
            return
        if take_shakal_photo(chat_id, msg, conn):  # photo sent after /shakalimg
            return
        treply = trigger_reply(chat_id, text)
        if treply:
            send_message(chat_id, html.escape(treply), business=conn)
        elif away_map.get(chat_id) and owner is not None and uid != owner:
            if time.time() - away_last.get(chat_id, 0) > 300:
                away_last[chat_id] = time.time()
                send_message(chat_id, html.escape(away_map[chat_id]), business=conn)
        eff = take_pending_effect(chat_id, uid)
        if eff:
            run_effect(chat_id, eff, text[:80], conn)
            return
        # bare ☠️ С.М.Е.Р.Т (no slash, Russian or English) also activates — owner only
        if owner is not None and uid == owner and text and \
                normalize_cmd(text.split(None, 1)[0]) == "smert":
            _a = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
            if _a.lower() in ("off", "выкл", "0"):
                deactivate_smerte(chat_id, business=conn)
            else:
                activate_smerte(chat_id, owner, business=conn)
            return
        # automatic reply strike: owner's plain reply nukes the contact
        if owner is not None and uid == owner and text and \
                maybe_auto_reply_nuke(chat_id, uid, name, msg, business=conn):
            return
        if has_mat(text):
            if mat_filter.get(chat_id):  # delete in the conversation
                api_call("deleteBusinessMessages",
                         {"business_connection_id": conn, "message_ids": [msg.get("message_id")]})
            if matnice.get(chat_id):  # kind replacement
                send_message(chat_id, "🌸 %s: %s" % (html.escape(user.get("first_name") or "?"),
                                                     html.escape(nice_text(text))), business=conn)
        return
    parts = text.split()
    addressed = "@" in parts[0]
    cmd = normalize_cmd(parts[0])
    # mute/nuke/ban attempts on the owner always reach the shield, even unaddressed
    is_attack = cmd in ("mute", "supermute", "nuke", "blackhole", "ban")
    if owner is not None and uid != owner and not addressed and not counter_mute and not is_attack:
        return
    if uid and not user.get("is_bot"):
        touch_stats(uid)
    arg = parts[1] if len(parts) > 1 else ""
    if cmd in ("start", "help", "secretary", "commands"):
        send_message(chat_id, BUSINESS_HELP, business=conn)
        return
    if cmd == "id":
        send_message(chat_id, "Чат: <code>%s</code>\nТы: <code>%s</code>" % (chat_id, uid), business=conn)
        return
    if cmd in ("deletedata", "deldata", "forgetme", "erase"):
        erase_user_data(uid)
        send_message(chat_id, "🗑 Данные о тебе в боте удалены.", business=conn)
        return
    if cmd in ("antimuteme", "countermute"):
        k = _mkey(chat_id, uid, conn)
        had = muted.pop(k, None)
        shield_muted.discard(k)
        save_muted()
        send_message(chat_id, "🛡 Мут снят." if had else "🛡 Ты и так не в муте.", business=conn)
        return
    if cmd == "smert":  # ☠️ С.М.Е.Р.Т. — only the account owner turns it on
        if owner is not None and uid != owner:
            return
        if arg.lower() in ("off", "выкл", "0"):
            deactivate_smerte(chat_id, business=conn)
        else:
            activate_smerte(chat_id, owner, business=conn)
        return
    if cmd in ("blackhole", "lockdown", "unlock", "mutelog"):
        handle_mod_extra(cmd, arg, text, msg, chat_id, uid, name, False,
                          business=conn, owner=owner)
        return
    if cmd in ("punish", "наказать"):  # bounce panel: reply to a contact -> buttons
        if owner is not None and uid != owner:
            return
        tid, tname = reply_target(msg)
        if not tid:
            send_message(chat_id, "Ответь на сообщение собеседника: <code>/punish</code>",
                         business=conn)
            return
        if owner is not None and tid == owner:
            send_message(chat_id, "Себя наказать нельзя 🙂", business=conn)
            return
        punish_targets[(chat_id, tid)] = tname
        send_message(chat_id, "👊 <b>Наказания для %s</b>\nВыбери действие на кнопке:" %
                     html.escape(tname), kb=punish_keyboard(tid, group=False), business=conn)
        return
    if cmd in ("away", "greeting", "trigger", "rules", "setrules"):
        if cmd == "rules":
            send_message(chat_id, "📜 <b>Правила</b>\n%s" % html.escape(rules_map.get(chat_id) or "Не заданы."),
                         business=conn)
            return
        if owner is not None and uid != owner:
            return
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if cmd == "setrules":
            rt = msg.get("reply_to_message") or {}
            content = content or rt.get("text") or ""
            if content:
                rules_map[chat_id] = content[:1000]
                send_message(chat_id, "📜 Правила сохранены.", business=conn)
            return
        if cmd in ("away", "greeting"):
            store = away_map if cmd == "away" else greeting_map
            if content.lower() in ("off", "выкл"):
                store.pop(chat_id, None)
                send_message(chat_id, "Отключено.", business=conn)
            elif content:
                store[chat_id] = content[:300]
                send_message(chat_id, "✅ Сохранено.", business=conn)
            else:
                send_message(chat_id, "Напиши: <code>/%s текст</code> или <code>/%s off</code>" % (cmd, cmd),
                             business=conn)
            return
        # trigger
        if "=" in content:
            key, reply = [p.strip() for p in content.split("=", 1)]
        else:
            bits = content.split(None, 1)
            key, reply = (bits + [""])[:2] if bits else ("", "")
        if key and reply:
            triggers.setdefault(chat_id, {})[key.lower()] = reply[:500]
            send_message(chat_id, "⚡ Триггер сохранён.", business=conn)
        return
    if cmd == "antimute":
        if owner is not None and uid != owner:
            return
        if arg.lower() in ("on", "вкл", "1"):
            restore_mode[chat_id] = True
        elif arg.lower() in ("off", "выкл", "0"):
            restore_mode[chat_id] = False
        send_message(chat_id, "🛡 Антимут (возврат только ваших удалённых сообщений): <b>%s</b>\n"
                              "Вкл/выкл: <code>/antimute on</code> или <code>off</code>" %
                     ("включён ✅" if restore_mode.get(chat_id) else "выключен ❌"), business=conn)
        return
    if cmd in ("mat", "matnice"):
        if owner is not None and uid != owner:
            return
        store = mat_filter if cmd == "mat" else matnice
        if arg.lower() in ("on", "вкл", "1"):
            store[chat_id] = True
        elif arg.lower() in ("off", "выкл", "0"):
            store[chat_id] = False
        label = "🤬 Удаление мата" if cmd == "mat" else "🌸 Замена мата"
        send_message(chat_id, "%s: <b>%s</b>" %
                     (label, "включено ✅" if store.get(chat_id) else "выключено ❌"), business=conn)
        return
    if cmd in ("spam", "spamstop"):
        if owner is not None and uid != owner:
            return
        if cmd == "spamstop":
            stop = spam_flags.pop(chat_id, None)
            if stop:
                stop.set()
            send_message(chat_id, "🛑 Спам остановлен." if stop else "Нечего останавливать.", business=conn)
            return
        n = clamp_count(arg, default=5, lo=1, hi=100)
        pieces = text.split(None, 2)
        content = pieces[2] if len(pieces) > 2 else ""
        rt = msg.get("reply_to_message") or {}
        content = content or rt.get("text") or ""
        if not content:
            send_message(chat_id, "Напиши: <code>/spam 5 текст</code> (1–100)", business=conn)
            return
        stop = threading.Event()
        old = spam_flags.get(chat_id)
        if old:
            old.set()
        spam_flags[chat_id] = stop
        threading.Thread(target=spam_worker,
                         args=(chat_id, n, content[:300], stop, 0.08, conn), daemon=True).start()
        send_message(chat_id, "💣 Спамлю %d раз. Стоп: /spamstop" % n, business=conn)
        return
    if cmd == "autoantimute":
        if owner is not None and uid != owner:
            return
        if arg.lower() in ("off", "выкл", "0"):
            autoantimute_disabled.add(chat_id)
            send_message(chat_id, "🛡 Автоантимут выключен в этой переписке.", business=conn)
        else:
            autoantimute_disabled.discard(chat_id)
            send_message(chat_id, "🛡 Автоантимут включён: твои удалённые сообщения возвращаются "
                                  "автоматически.", business=conn)
        return
    if cmd == "shield":
        if owner is not None and uid != owner:
            return
        if arg.lower() in ("off", "выкл", "0"):
            shield_disabled.add(chat_id)
            send_message(chat_id, "🛡 Щит владельца выключен в этой переписке.", business=conn)
        else:
            shield_disabled.discard(chat_id)
            send_message(chat_id, "🛡 Щит владельца включён: кто попытается тебя замутить — "
                                  "получит супермут сам.", business=conn)
        return
    if cmd in ("ban", "unban", "разбан"):
        # ban works in automation chats (Telegram can't restrict a private
        # contact, so the bot deletes everything they send — forever or for a time)
        if owner is not None and uid != owner:
            if cmd == "ban" and shield_enabled(chat_id):
                shield_reflect(chat_id, uid, name, kind="ban", mins=10, business=conn)
            return
        rt = msg.get("reply_to_message") or {}
        author = rt.get("from") or {}
        target = author.get("id")
        target_name = ("@" + author["username"]) if author.get("username") else \
            (author.get("first_name") or "собеседник")
        if cmd in ("unban", "разбан"):
            if not target and arg.isdigit():
                target = int(arg)
                target_name = "ID %d" % target
            if not target:
                send_message(chat_id, "Ответь на сообщение или напиши ID: <code>/unban 123456789</code>",
                             business=conn)
                return
            had = banned.pop(_mkey(chat_id, target, conn), None)
            save_banned()
            log_mod(chat_id, "🔓 Разбан: %s" % target_name)
            send_message(chat_id, ("🔓 %s разбанен." % html.escape(target_name)) if had is not None
                         else "Этот человек не в бане.", business=conn)
            return
        if not target:
            send_message(chat_id, "Ответь на сообщение человека: <code>/ban</code> — навсегда, "
                                  "или <code>/ban 2ч</code> — на время.", business=conn)
            return
        if owner is not None and target == owner:
            send_message(chat_id, "Себя банить нельзя 🙂", business=conn)
            return
        until, label = _ban_until(arg)
        key = _mkey(chat_id, target, conn)
        banned[key] = until
        save_banned()
        if muted.pop(key, None) is not None:
            save_muted()
        shield_muted.discard(key)
        log_mod(chat_id, "🚫 Бан в переписке: %s %s (%s)" % (target_name, label, name))
        send_message(chat_id, "🚫 <b>%s</b> забанен %s. Все его сообщения удаляются автоматически.\n"
                              "Снять: /unban ответом на его сообщение." %
                     (html.escape(target_name), label),
                     kb=[[btn("🔓 Разбанить", "unban:%d" % target)]], business=conn)
        return
    if cmd in ("mute", "supermute", "unmute", "muted"):
        if owner is not None and uid != owner:
            if cmd in ("mute", "supermute") and shield_enabled(chat_id):
                # attack reflected: the would-be muter gets supermuted instead
                shield_reflect(chat_id, uid, name, kind=cmd, mins=10, business=conn)
            else:
                send_message(chat_id, "🛡 Мут может ставить только владелец аккаунта.", business=conn)
            return
        rt = msg.get("reply_to_message") or {}
        author = rt.get("from") or {}
        target = author.get("id")
        target_name = ("@" + author["username"]) if author.get("username") else \
            (author.get("first_name") or "собеседник")
        if cmd == "muted":
            now = time.time()
            active = ["• <code>%s</code> — ещё %s" % (u, format_duration(int(t - now) // 60 + 1))
                      for (c, u), t in muted.items() if c == "biz" and t > now]
            for (c, u), t in banned.items():
                if c == "biz":
                    active.append("🚫 <code>%s</code> — %s" % (
                        u, "навсегда" if not t else "ещё " + format_duration(int(t - now) // 60 + 1)))
            send_message(chat_id, ("🤐 Замучены/забанены:\n" + "\n".join(active)) if active
                         else "Никого нет в муте.", business=conn)
            return
        if not target:
            send_message(chat_id, "Ответь на сообщение человека: <code>/%s</code>" % cmd, business=conn)
            return
        if owner is not None and target == owner:
            send_message(chat_id, "Себя мутить нельзя 🙂", business=conn)
            return
        if cmd in ("mute", "supermute"):
            mins = parse_duration(arg, default=1440 if cmd == "supermute" else 10,
                                   hi=MAX_MUTE_MIN)
            muted[_mkey(chat_id, target, conn)] = int(time.time()) + mins * 60
            save_muted()
            log_mod(chat_id, "🤐 Мут: %s на %s (%s)" %
                    (target_name, format_duration(mins), "владелец"))
            send_message(chat_id, "🤐 Мут на %s: его сообщения в этом чате будут удаляться." %
                         format_duration(mins),
                         kb=[[btn("🔊 Снять мут", "unmute:%d" % target)]], business=conn)
        else:
            key = _mkey(chat_id, target, conn)
            muted.pop(key, None)
            shield_muted.discard(key)
            save_muted()
            log_mod(chat_id, "🔊 Размут: %s" % target_name)
            send_message(chat_id, "🔊 Мут снят.", business=conn)
        return
    if cmd in ("buttons", "btnmode"):
        send_message(chat_id, "⌨️ Кнопочный режим включается в личке с ботом: /buttons у @%s" %
                     (BOT_USERNAME or "MySuperGame2026_bot"), business=conn)
        return
    if cmd == "mcfont":  # Minecraft font GIF in automation chats too
        api_call("deleteBusinessMessages",
                 {"business_connection_id": conn, "message_ids": [msg.get("message_id")]})
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if content:
            threading.Thread(target=process_mcfont, args=(chat_id, content[:80], conn),
                             daemon=True).start()
        else:
            send_message(chat_id, "Напиши: <code>/mcfont Привет</code>", business=conn)
        return
    if cmd in CHAR_VOICE_CMDS:  # character voices in automation chats too
        api_call("deleteBusinessMessages",
                 {"business_connection_id": conn, "message_ids": [msg.get("message_id")]})
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if content:
            threading.Thread(target=process_voice,
                             args=(chat_id, content[:800], "ru-RU-DmitryNeural", conn),
                             kwargs={"character": CHAR_VOICE_CMDS[cmd]}, daemon=True).start()
        return
    if cmd in VOICE_COMMANDS:  # read text aloud in automation chats too
        api_call("deleteBusinessMessages",
                 {"business_connection_id": conn, "message_ids": [msg.get("message_id")]})
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if not content:
            send_message(chat_id, "Напиши так: <code>/voice Привет мир</code>", business=conn)
        else:
            threading.Thread(target=process_voice,
                             args=(chat_id, content[:800], tts_params(cmd)[0], conn), kwargs={"rate": tts_params(cmd)[1], "pitch": tts_params(cmd)[2]},
                             daemon=True).start()
        return
    if cmd == "quest":
        theme = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else "приключение"
        threading.Thread(target=process_quest_step, args=(chat_id, "", None, conn),
                         kwargs={"theme": theme[:200]}, daemon=True).start()
        return
    if cmd == "queststop":
        quest_state.pop(chat_id, None)
        send_message(chat_id, "🧭 Квест окончен.", business=conn)
        return
    if cmd == "weather":
        city = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if city:
            threading.Thread(target=process_weather, args=(chat_id, city[:80], conn),
                             daemon=True).start()
        return
    if cmd == "convert":
        threading.Thread(target=process_convert, args=(chat_id, text, conn), daemon=True).start()
        return
    if cmd in ("ai", "neuro", "askai", "aiimage", "aipic"):
        api_call("deleteBusinessMessages",
                 {"business_connection_id": conn, "message_ids": [msg.get("message_id")]})
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if not content:
            send_message(chat_id, "Напиши: <code>/ai вопрос</code> или <code>/aiimage картинка</code>",
                         business=conn)
        else:
            fn = process_ai_image if cmd in ("aiimage", "aipic") else process_ai
            threading.Thread(target=fn, args=(chat_id, content[:2000], conn), daemon=True).start()
        return
    if cmd == "geo360web":
        send_message(chat_id, "🌍 360° «Угадай страну» — игра в отдельном экране:",
                     kb([[btn_url("🌍 Играть 360°", GEO360_URL)]]), business=conn)
        return
    if cmd == "geo360":  # in-chat version
        start_geo_game(chat_id, uid, business=conn)
        return
    if cmd in ("aivideo", "videogen", "genvideo"):
        if not attached_photo(msg):
            api_call("deleteBusinessMessages",
                     {"business_connection_id": conn, "message_ids": [msg.get("message_id")]})
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if not content:
            send_message(chat_id, "Напиши: <code>/aivideo описание видео</code>", business=conn)
        else:
            threading.Thread(target=process_ai_video, args=(chat_id, msg, content, conn),
                             daemon=True).start()
        return
    if cmd in ("animate", "animatephoto", "kenburns"):
        if not attached_photo(msg):
            api_call("deleteBusinessMessages",
                     {"business_connection_id": conn, "message_ids": [msg.get("message_id")]})
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        threading.Thread(target=process_animate, args=(chat_id, msg, content, conn),
                         daemon=True).start()
        return
    if cmd in ("slideshow", "videopost"):
        start_slideshow_command(chat_id, msg, arg, business=conn)
        return
    if cmd == "done":
        finish_slideshow(chat_id, business=conn)
        return
    if cmd in MEDIA_CMDS:  # gif / speed / sticker / meme and friends in automation chats
        if cmd == "shakalimg":  # photo: level picker buttons unless a number is given
            if not (msg.get("photo") or []):
                api_call("deleteBusinessMessages",
                         {"business_connection_id": conn, "message_ids": [msg.get("message_id")]})
            start_shakalimg_command(chat_id, msg, arg, business=conn)
            return
        if not message_media(msg) and not (msg.get("photo") or []):
            api_call("deleteBusinessMessages",
                     {"business_connection_id": conn, "message_ids": [msg.get("message_id")]})
        threading.Thread(target=process_media_transform, args=(chat_id, msg, cmd, arg, conn),
                         daemon=True).start()
        return
    if cmd == "myvoice":  # transform your own recorded voice, in automation chats too
        if not message_audio(msg):
            api_call("deleteBusinessMessages",
                     {"business_connection_id": conn, "message_ids": [msg.get("message_id")]})
        threading.Thread(target=process_myvoice, args=(chat_id, msg, arg, conn),
                         daemon=True).start()
        return
    if cmd == "shakaaudio":  # audio downgrade in automation chats too
        if not message_audio(msg):
            api_call("deleteBusinessMessages",
                     {"business_connection_id": conn, "message_ids": [msg.get("message_id")]})
        start_audio_command(chat_id, msg, arg, business=conn)
        return
    if cmd == "shakal":  # interactive: /shakal -> send video -> pick level buttons
        if not message_media(msg):  # a caption command would delete the source video
            api_call("deleteBusinessMessages",
                     {"business_connection_id": conn, "message_ids": [msg.get("message_id")]})
        start_shakal_command(chat_id, msg, arg, business=conn)
        return
    if cmd in CMD_TO_GAME:  # games work in chat-automation conversations too
        with lock:
            sess, err = create_session(chat_id, CMD_TO_GAME[cmd], uid, name, business=conn)
            if sess and not err and CMD_TO_GAME[cmd] == "pacman" and len(text.split(None, 1)) > 1:
                sess["pm_text"] = text.split(None, 1)[1][:40]
        if err:
            send_message(chat_id, err, business=conn)
        return
    if cmd in ("anim", "type", "typing", "rainbow") or cmd in TEXT_EFFECTS or cmd in ANIMATIONS:
        # drop the command message, keep only the animation
        api_call("deleteBusinessMessages",
                 {"business_connection_id": conn, "message_ids": [msg.get("message_id")]})
        content = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        if cmd == "nuke":
            mins = parse_duration(arg, default=10, hi=MAX_MUTE_MIN)
            tid, tname = nuke_target(chat_id, uid, name, msg)
            threading.Thread(target=play_nuke, args=(chat_id, uid, name, tid, tname, mins, conn),
                             daemon=True).start()
            return
        if cmd in ANIMATIONS:
            threading.Thread(target=play_frames,
                             args=(chat_id, ANIMATIONS[cmd](), 0.8, conn), daemon=True).start()
            return
        if not content:
            send_message(chat_id, "Напиши так: <code>/%s текст</code>" % cmd, business=conn)
            return
        if cmd == "rainbow":
            threading.Thread(target=play_frames,
                             args=(chat_id, rainbow_frames(content), 0.5, conn), daemon=True).start()
            return
        eff = text_effect(cmd, content[:80])
        if eff:
            threading.Thread(target=play_frames,
                             args=(chat_id, eff[0], eff[1], conn),
                             kwargs={"final_delete": eff[2]}, daemon=True).start()
            return
        worker = play_animation if cmd == "anim" else play_typing
        threading.Thread(target=worker, args=(chat_id, content[:120], conn), daemon=True).start()
        return
    if cmd in ("quiz", "viktorina", "викторина"):
        start_quiz(chat_id, uid, business=conn)
        return
    reply = fun_command(cmd, arg, text)
    if reply:
        send_message(chat_id, reply, business=conn)


# ---------------------------------------------------------------- WhatsApp (Meta Cloud API)

WA_TOKEN = os.environ.get("WA_TOKEN", "").strip()
WA_PHONE_ID = os.environ.get("WA_PHONE_ID", "").strip()
WA_VERIFY = os.environ.get("WA_VERIFY", "minigames").strip()

WA_HELP = (
    "🎮 Мини-игры\n"
    "/coin /dice /roll 100 /8ball вопрос\n"
    "/choose a | b | c /rps камень /reverse текст /color текст\n"
    "/joke /fact /quote /slot /rate текст /love Аня Боря /split A B C D\n"
    "/calc 2+2 /password 16 /uuid /sha256 текст /base64 текст\n"
    "/ping /uptime\n\n"
    "Игры с кнопками (лабиринт, змейка, 3D и другие) есть в Telegram: @MySuperGame2026_bot"
)


def plain(text):
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def wa_command(body):
    """Text-only commands for WhatsApp (no buttons, no message editing there)."""
    body = (body or "").strip()
    if not body.startswith("/"):
        return None
    parts = body.split()
    cmd = normalize_cmd(parts[0])
    arg = parts[1] if len(parts) > 1 else ""
    if cmd in ("start", "help", "commands"):
        return WA_HELP
    return fun_command(cmd, arg, body)


def wa_send(to, text):
    if not (WA_TOKEN and WA_PHONE_ID):
        print("[wa] not configured (WA_TOKEN / WA_PHONE_ID)")
        return False
    payload = {"messaging_product": "whatsapp", "to": to, "type": "text",
               "text": {"body": plain(text)[:4000]}}
    req = urllib.request.Request(
        "https://graph.facebook.com/v20.0/%s/messages" % WA_PHONE_ID,
        data=json.dumps(payload).encode(),
        headers={"Authorization": "Bearer " + WA_TOKEN, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status == 200
    except Exception as e:
        print("[wa]", e)
        return False


def wa_handle(msg):
    sender = msg.get("from")
    body = ((msg.get("text") or {}).get("body") or "")
    reply = wa_command(body)
    if reply and sender:
        wa_send(sender, reply)


# ---------------------------------------------------------------- health server (free hosts)

GEO360_URL = "https://mysupergame2026-bot.onrender.com/geo360"

GEO360_HTML = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
<title>360° Угадай страну</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/pannellum@2.5.7/build/pannellum.css"/>
<script src="https://cdn.jsdelivr.net/npm/pannellum@2.5.7/build/pannellum.js"></script>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
  *{box-sizing:border-box;margin:0;padding:0}
  html,body{height:100%;overflow:hidden;background:#000;font-family:system-ui,sans-serif;color:#fff}
  #pano{position:absolute;inset:0}
  #hud{position:absolute;left:0;right:0;bottom:0;padding:10px;background:linear-gradient(transparent,rgba(0,0,0,.85))}
  #hud .row{display:flex;gap:8px;align-items:center}
  select,button{flex:1;padding:12px;border-radius:10px;border:none;font-size:16px}
  select{background:#fff;color:#000}
  button{background:#2aabee;color:#fff;font-weight:600}
  #msg{text-align:center;min-height:44px;font-size:15px;margin-bottom:8px;text-shadow:0 1px 3px #000}
  #top{position:absolute;top:0;left:0;right:0;padding:10px;text-align:center;font-weight:600;text-shadow:0 1px 4px #000}
  #hintBtn{flex:0 0 auto;background:#444}
</style>
</head>
<body>
<div id="pano"></div>
<div id="top">🌍 Раунд <span id="round">1</span>/5 · Очки: <span id="score">0</span></div>
<div id="hud">
  <div id="msg">Крути панораму пальцем и угадай страну 👇</div>
  <div class="row">
    <select id="country"></select>
    <button id="hintBtn">💡</button>
    <button id="go">Готово</button>
  </div>
</div>
<script>
var LOCS = [
 {img:"https://thumb.wikimedia.org/wikipedia/commons/thumb/7/7c/Au_March%C3%A9_de_la_Butte%2C_Paris_April_2007.jpg/3840px-Au_March%C3%A9_de_la_Butte%2C_Paris_April_2007.jpg", country:"Франция", city:"Париж", hint:"Рынок на холме Монмартр, французские вывески"},
 {img:"https://thumb.wikimedia.org/wikipedia/commons/thumb/8/89/360_degree_panorama_-_Shinjuku_busta_and_Shinjuku_station_south_Dec16_2020.jpeg/3840px-360_degree_panorama_-_Shinjuku_busta_and_Shinjuku_station_south_Dec16_2020.jpeg", country:"Япония", city:"Токио", hint:"Станция Синдзюку, японские таблички и иероглифы"},
 {img:"https://thumb.wikimedia.org/wikipedia/commons/thumb/5/50/Alcazar_de_Toledo_y_Academia_de_Infanter%C3%ADa.jpg/3840px-Alcazar_de_Toledo_y_Academia_de_Infanter%C3%ADa.jpg", country:"Испания", city:"Толедо", hint:"Крепость Алькасар в старом Толедо"},
 {img:"https://thumb.wikimedia.org/wikipedia/commons/thumb/6/64/Potsdamer_Platz%2C_Berlin%2C_360x180%2C_160403%2C_ako.jpg/3840px-Potsdamer_Platz%2C_Berlin%2C_360x180%2C_160403%2C_ako.jpg", country:"Германия", city:"Берлин", hint:"Площадь Потсдам-платц в Берлине"},
 {img:"https://thumb.wikimedia.org/wikipedia/commons/thumb/9/9e/Basel_Martinsgasse_Panorama.jpg/3840px-Basel_Martinsgasse_Panorama.jpg", country:"Швейцария", city:"Базель", hint:"Узкая улочка Мартинсгассе в Базеле"},
 {img:"https://thumb.wikimedia.org/wikipedia/commons/thumb/6/6f/Kings_Cross_Railway_Station_Concourse_360x180%2C_London%2C_UK_-_Diliff.jpg/3840px-Kings_Cross_Railway_Station_Concourse_360x180%2C_London%2C_UK_-_Diliff.jpg", country:"Великобритания", city:"Лондон", hint:"Станция Кингс-Кросс в Лондоне"},
 {img:"https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a3/St._Gertrude_Old_Church_%28Riga%29.jpg/3840px-St._Gertrude_Old_Church_%28Riga%29.jpg", country:"Латвия", city:"Рига", hint:"Старая церковь Гертруды в Риге"},
 {img:"https://thumb.wikimedia.org/wikipedia/commons/thumb/7/7d/Tallinn%2C_Estonia_%E2%80%93_Vanalinn%2C_Vene_%E2%80%93_2024-05-03_01.jpg/3840px-Tallinn%2C_Estonia_%E2%80%93_Vanalinn%2C_Vene_%E2%80%93_2024-05-03_01.jpg", country:"Эстония", city:"Таллин", hint:"Старый город Таллина, улица Вене"}
];
var COUNTRIES = ["Франция","Япония","Испания","Германия","Швейцария","Великобритания","Латвия","Эстония",
                 "США","Италия","Нидерланды","Австрия","Польша","Финляндия","Швеция","Канада"];
var tg = window.Telegram && window.Telegram.WebApp;
if (tg) { tg.expand(); }
var order = LOCS.map(function(_, i){ return i; }).sort(function(){ return Math.random() - 0.5; }).slice(0, 5);
var round = 0, score = 0, viewer = null, usedHint = false;
var sel = document.getElementById('country');
COUNTRIES.forEach(function(c){ var o = document.createElement('option'); o.value = c; o.textContent = c; sel.appendChild(o); });
function showRound() {
  usedHint = false;
  document.getElementById('round').textContent = round + 1;
  document.getElementById('score').textContent = score;
  document.getElementById('msg').textContent = 'Крути панораму пальцем и угадай страну 👇';
  document.getElementById('go').textContent = 'Готово';
  if (viewer && viewer.destroy) { try { viewer.destroy(); } catch(e) {} }
  viewer = pannellum.viewer('pano', {
    type: 'equirectangular', panorama: LOCS[order[round]].img,
    autoLoad: true, autoRotate: -0.4, showControls: false, compass: true
  });
}
document.getElementById('hintBtn').onclick = function() {
  if (usedHint) return;
  usedHint = true;
  score = Math.max(0, score - 200);
  document.getElementById('score').textContent = score;
  document.getElementById('msg').textContent = '💡 ' + LOCS[order[round]].hint + ' (-200)';
};
document.getElementById('go').onclick = function() {
  var loc = LOCS[order[round]];
  if (document.getElementById('go').dataset.next) {
    round++;
    if (round >= order.length) {
      document.getElementById('msg').textContent = '🏁 Игра окончена! Твой счёт: ' + score;
      document.getElementById('go').textContent = 'Играть снова';
      document.getElementById('go').dataset.next = '';
      order = LOCS.map(function(_, i){ return i; }).sort(function(){ return Math.random() - 0.5; }).slice(0, 5);
      round = 0; score = 0;
      showRound();
      return;
    }
    document.getElementById('go').dataset.next = '';
    showRound();
    return;
  }
  var ok = sel.value === loc.country;
  if (ok) score += 1000;
  document.getElementById('score').textContent = score;
  document.getElementById('msg').textContent = (ok ? '🎉 Верно! Это ' : '❌ Не то. Это ') + loc.city + ', ' + loc.country;
  document.getElementById('go').textContent = 'Дальше ▶';
  document.getElementById('go').dataset.next = '1';
};
showRound();
</script>
</body>
</html>
"""


SITE_HTML = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MySuperGame2026 Bot</title>
<style>
  *{box-sizing:border-box;margin:0}
  body{min-height:100vh;display:flex;align-items:center;justify-content:center;
       font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;
       background:radial-gradient(circle at 20% 10%,#1d2a4d,#0b1020 60%);color:#eaf0ff;padding:20px}
  .card{width:100%;max-width:420px;text-align:center;background:rgba(255,255,255,.06);
        border:1px solid rgba(255,255,255,.12);border-radius:24px;padding:36px 24px;
        box-shadow:0 20px 60px rgba(0,0,0,.45)}
  .logo{font-size:44px}
  h1{font-size:22px;margin:10px 0 2px}
  .sub{color:#9fb0d0;font-size:14px}
  .num{font-size:72px;font-weight:800;margin:22px 0 0;line-height:1;
       background:linear-gradient(90deg,#4facfe,#00f2fe);-webkit-background-clip:text;
       background-clip:text;color:transparent}
  .label{color:#9fb0d0;margin-top:6px}
  .games{margin-top:18px;font-size:15px;color:#c7d4ee}
  a.btn{display:inline-block;margin-top:26px;padding:13px 26px;border-radius:14px;
        background:linear-gradient(90deg,#2aabee,#229ed9);color:#fff;
        text-decoration:none;font-weight:600}
  .foot{margin-top:20px;font-size:12px;color:#5f6f92}
</style>
</head>
<body>
  <div class="card">
    <div class="logo">🎮</div>
    <h1>MySuperGame2026</h1>
    <div class="sub">Telegram-бот с мини-играми</div>
    <div class="num">{{USERS}}</div>
    <div class="label">человек пользовались ботом</div>
    <div class="games">🕹 Игр сыграно: <b>{{GAMES}}</b></div>
    <a class="btn" href="https://t.me/MySuperGame2026_bot">Открыть бота в Telegram</a>
    <div class="foot">Счётчик обновляется автоматически</div>
  </div>
</body>
</html>
"""


class HealthHandler(BaseHTTPRequestHandler):
    def _send(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/geo360"):  # 360° guess-the-country WebApp game
            self._send(GEO360_HTML.encode("utf-8"), "text/html; charset=utf-8")
            return
        if self.path.startswith("/whatsapp"):  # Meta webhook verification handshake
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            mode = (qs.get("hub.mode") or [""])[0]
            token = (qs.get("hub.verify_token") or [""])[0]
            challenge = (qs.get("hub.challenge") or [""])[0]
            if mode == "subscribe" and token == WA_VERIFY:
                self._send(challenge.encode(), "text/plain")
            else:
                self._send(b"verify failed", "text/plain")
            return
        if self.path.startswith("/stats"):  # machine-readable numbers
            body = json.dumps({"users": len(stats["users"]),
                               "games": stats["games"]}).encode()
            self._send(body, "application/json")
            return
        if self.path.startswith("/health"):
            self._send(b"OK: telegram-mini-games-bot running\n", "text/plain")
            return
        page = SITE_HTML.replace("{{USERS}}", str(len(stats["users"]))).replace(
            "{{GAMES}}", str(stats["games"]))
        self._send(page.encode("utf-8"), "text/html; charset=utf-8")

    def do_POST(self):
        if not self.path.startswith("/whatsapp"):  # WhatsApp Cloud API webhook
            self.send_response(404)
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            data = {}
        try:
            for entry in data.get("entry", []):
                for change in entry.get("changes", []):
                    value = change.get("value", {})
                    for m in value.get("messages", []):
                        if m.get("type") == "text":
                            threading.Thread(target=wa_handle, args=(m,), daemon=True).start()
        except Exception as e:
            print("[wa] webhook error:", e)
        self._send(b"OK", "text/plain")

    def log_message(self, *a):
        pass


def start_health_server():
    port = os.environ.get("PORT", "").strip()
    if not port:
        return
    try:
        server = ThreadingHTTPServer(("0.0.0.0", int(port)), HealthHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print("health server on port", port)
    except Exception as e:
        print("health server failed:", e)


def start_self_ping():
    """Render free web services spin down after 15 min without inbound traffic.

    Render sets RENDER_EXTERNAL_URL to the public address; requesting it from
    inside counts as inbound traffic, so the bot keeps itself awake. If the
    service is ever asleep, any external request (open the URL) wakes it.
    """
    url = os.environ.get("RENDER_EXTERNAL_URL", "").strip()
    if not url:
        return

    def loop():
        time.sleep(60)
        while True:
            try:
                with urllib.request.urlopen(url, timeout=30) as r:
                    r.read()
            except Exception as e:
                print("[self-ping]", e)
            time.sleep(300)

    threading.Thread(target=loop, daemon=True).start()
    print("self-ping enabled:", url)


# ---------------------------------------------------------------- main loop

def main():
    if not TOKEN:
        print("ERROR: set BOT_TOKEN env var (get it from @BotFather). See README.md")
        raise SystemExit(1)
    load_stats()
    load_muted()
    load_banned()
    load_dev_ids()
    load_shakal_state()
    start_health_server()
    start_self_ping()
    global BOT_USERNAME, BOT_ID
    me = api_call("getMe", {}, timeout=15)
    if me:
        BOT_ID = me.get("id")
        BOT_USERNAME = me.get("username") or BOT_USERNAME
    print("bot started (@%s), polling..." % (BOT_USERNAME or "?"))
    offset = 0
    while True:
        try:
            res = api_call("getUpdates",
                           {"offset": offset, "timeout": 30,
                            "allowed_updates": ["message", "edited_message", "callback_query",
                                                "business_connection", "business_message",
                                                "deleted_business_messages", "chat_member",
                                                "channel_post", "edited_channel_post"]},
                           timeout=40)
            if res is None or res is False:  # network/API down: back off
                time.sleep(2)
            for upd in res or []:
                offset = upd["update_id"] + 1
                try:
                    if "message" in upd:
                        handle_message(upd["message"])
                    elif "channel_post" in upd:
                        cp = upd["channel_post"]
                        if cp.get("from"):
                            handle_message(cp)
                    elif "callback_query" in upd:
                        handle_callback(upd["callback_query"])
                    elif "edited_message" in upd:
                        em = upd["edited_message"]
                        cid = (em.get("chat") or {}).get("id")
                        euid = (em.get("from") or {}).get("id")
                        if muted.get((cid, euid), 0) > time.time():
                            api_call("deleteMessage", {"chat_id": cid, "message_id": em.get("message_id")})
                    elif "chat_member" in upd:
                        handle_chat_member(upd["chat_member"])
                    elif "business_connection" in upd:
                        handle_business_connection(upd["business_connection"])
                    elif "business_message" in upd:
                        handle_business_message(upd["business_message"])
                    elif "deleted_business_messages" in upd:
                        handle_deleted_business_messages(upd["deleted_business_messages"])
                except Exception as e:
                    print("update error:", e)
        except KeyboardInterrupt:
            break
        except Exception as e:
            print("poll error:", e)
            time.sleep(3)


if __name__ == "__main__":
    main()
