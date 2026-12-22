#!/usr/bin/env python3
"""
Telegram Mini Games Bot — stdlib only (no pip dependencies).

Games (group or private chat):
  /maze     — maze race: arrows, first to the exit wins
  /snail    — snail tap race: mash the button, first to finish wins
  /ascii3d  — ASCII 3D tunnel: dodge incoming blocks, last alive wins

Run:  BOT_TOKEN=xxxx python3 bot.py
Hosting: Render / Railway / Docker / any VPS. See README.md.
If PORT is set, a tiny HTTP health server is started (needed for free web hosts).
"""

import html
import http.client
import json
import os
import random
import ssl
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
API = "https://api.telegram.org/bot%s/" % TOKEN if TOKEN else ""
BOT_USERNAME = os.environ.get("BOT_USERNAME", "").strip().lstrip("@")

MAX_PLAYERS = 8
MAZE_W, MAZE_H = 13, 13
SNAIL_TRACK = 18
TUNNEL_TIME = 75          # seconds, then tunnel game ends
TUNNEL_HEARTS = 3

sessions = {}             # chat_id -> session dict (duel: BOTH chats map to one session)
pending_duels = {}        # invite code -> creator chat_id
lock = threading.Lock()   # guards sessions + edits

PLAYER_EMOJI = ["🔴", "🔵", "🟢", "🟠", "🟣", "🟡", "⚫", "⚪"]
PLAYER_LETTER = "ABCDEFGH"


# ---------------------------------------------------------------- Bot API

class _TelegramClient:
    """One persistent HTTPS connection to api.telegram.org.

    Opening a fresh TLS connection per request (urllib) was the main lag on
    the phone: every button press cost answerCallback + edit(s), each with a
    full handshake. Keep-alive makes those calls ~10x cheaper. The polling
    client is separate so its 30s long-poll never blocks action calls.
    Returns: result | False (HTTP error, already logged) | None (no network).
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
                        # Do NOT sleep here: callers hold the session lock.
                        # The next tick/move redraws anyway.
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
                    # else: stale keep-alive connection — reconnect and retry once
            return None


_api_client = _TelegramClient(timeout=15)    # action calls: answers, edits, sends
_poll_client = _TelegramClient(timeout=45)   # getUpdates long poll only


def api_call(method, payload=None, timeout=35):
    if method == "getUpdates":
        return _poll_client.call(method, payload)
    return _api_client.call(method, payload)


def send_message(chat_id, text, kb=None):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
               "disable_web_page_preview": True}
    if kb:
        payload["reply_markup"] = kb
    return api_call("sendMessage", payload)


def edit_message(chat_id, msg_id, text, kb=None):
    payload = {"chat_id": chat_id, "message_id": msg_id, "text": text,
               "parse_mode": "HTML", "disable_web_page_preview": True}
    if kb:
        payload["reply_markup"] = kb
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
    return {"inline_keyboard": rows}


# ---------------------------------------------------------------- sessions

def make_player(user_id, name, idx):
    return {
        "id": user_id, "name": (name or "Игрок")[:20], "idx": idx,
        "emoji": PLAYER_EMOJI[idx], "letter": PLAYER_LETTER[idx],
        # maze
        "x": 1, "y": 1, "moves": 0,
        # snail
        "pos": 0, "taps": 0, "last_tap": 0.0,
        # tunnel
        "px": 0, "py": 0, "hearts": TUNNEL_HEARTS, "alive": True,
        "death_tick": None, "survived": 0,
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
    "tunnel": ("🕹 ASCII 3D тоннель", "Уклоняйся от блоков, летящих навстречу. У каждого 3 ❤️. Живучий выигрывает!"),
}


def invite_url(sess):
    if sess.get("duel_code") and BOT_USERNAME:
        return "https://t.me/%s?start=%s" % (BOT_USERNAME, sess["duel_code"])
    return None


def lobby_keyboard(sess):
    if sess.get("duel_code"):  # 1v1 in private chats: friend joins by link, no "join" button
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
            extra = ("\n\n👥 <b>Дуэль в личке:</b> отправь другу ссылку кнопкой ниже "
                     "(или перешли боту его username — ссылка открывается в его личке).\n"
                     "Как друг зайдёт — любой жмёт «▶️ Старт».")
    else:
        extra = "\n\nВ группе могут играть все! В личке — соло (против времени) или 👥 /duo с другом."
    text = ("<b>%s</b>\n%s\n\n<b>Игроки:</b>\n%s%s" %
            (title, desc, player_list_text(sess), extra))
    return text, lobby_keyboard(sess)


def playing_keyboard(sess):
    g = sess["game"]
    if g == "maze":
        return kb([
            [btn("·", "noop"), btn("⬆️ Вверх", "maze:up"), btn("·", "noop")],
            [btn("⬅️ Влево", "maze:left"), btn("⬇️ Вниз", "maze:down"), btn("➡️ Вправо", "maze:right")],
        ])
    if g == "snail":
        return kb([[btn("👆 ШЛЁП!", "snail:tap")],
                   [btn("❌ Отмена", "cancel")]])
    return kb([  # tunnel
        [btn("·", "noop"), btn("⬆️", "tun:up"), btn("·", "noop")],
        [btn("⬅️", "tun:left"), btn("⬇️", "tun:down"), btn("➡️", "tun:right")],
        [btn("❌ Отмена", "cancel")],
    ])


# ---------------------------------------------------------------- MAZE

def gen_maze(w=MAZE_W, h=MAZE_H):
    """walls[y][x] = True if wall. Recursive-backtracker, odd size."""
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
    text = ("<b>🌀 Лабиринт</b>  ⏱ %.0f c\n<pre>%s</pre>\nДобеги до <b>★</b>!\n%s" %
            (elapsed, html.escape(board), legend))
    return text


def maze_ranking(sess):
    ranked = sorted(sess["players"].values(),
                    key=lambda p: (sess["dist"][p["y"]][p["x"]], p["moves"]))
    return ranked


# ---------------------------------------------------------------- SNAIL

def render_snail(sess):
    lines = ["<b>🐌 Гонки улиток</b> 🏁 финиш справа, жми «ШЛЁП!»\n"]
    for p in sorted(sess["players"].values(), key=lambda p: -p["pos"]):
        track = ["·"] * (SNAIL_TRACK + 1)
        if p["pos"] >= SNAIL_TRACK:
            track[SNAIL_TRACK] = "🏆"
        else:
            track[p["pos"]] = "🐌"
        lane = "".join(track)
        lines.append("%s %s  <code>%s</code>  тапов: %d" %
                     (p["emoji"], html.escape(p["name"]), html.escape(lane), p["taps"]))
    return "\n".join(lines)


# ---------------------------------------------------------------- ASCII 3D TUNNEL

def render_tunnel_canvas(sess):
    rows_n, cols_n = 17, 33
    cx, cy = 16, 8
    canvas = [[" "] * cols_n for _ in range(rows_n)]

    def put(x, y, ch):
        if 0 <= x < cols_n and 0 <= y < rows_n:
            canvas[y][x] = ch

    # tunnel rings, far -> near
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

    # obstacles approaching (far first so near ones draw on top)
    for ob in sorted(sess["obstacles"], key=lambda o: -o[2]):
        ox, oy, z = ob
        f = (10 - z) / 9.0                      # 0 far .. 1 near
        sx = cx + int(ox * (1 + f * 5))
        sy = cy + int(oy * (1 + f * 3))
        bw = 1 + int(f * 2)
        bh = 1 + int(f * 1)
        for yy in range(sy - bh // 2, sy - bh // 2 + bh):
            for xx in range(sx - bw // 2, sx - bw // 2 + bw):
                put(xx, yy, "▓")

    # players on the near plane
    for p in sess["players"].values():
        sx = cx + p["px"] * 6
        sy = cy + p["py"] * 3
        put(sx, sy, p["letter"])
    return "\n".join("".join(r).rstrip() for r in canvas)


def advance_tunnel(sess):
    """One tick: blocks fly closer, spawn, collisions. Returns True if game over."""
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
    text = ("<b>🕹 ASCII 3D тоннель</b>  ⏱ %d c\n<pre>%s</pre>\n%s" %
            (elapsed, html.escape(board), "\n".join(lines)))
    return text


def tunnel_ranking(sess):
    return sorted(sess["players"].values(),
                  key=lambda p: (p["alive"], p["death_tick"] or 10 ** 9, p["survived"]),
                  reverse=True)


# ---------------------------------------------------------------- render dispatch

def render_playing(sess):
    if sess["game"] == "maze":
        return render_maze(sess), playing_keyboard(sess)
    if sess["game"] == "snail":
        return render_snail(sess), playing_keyboard(sess)
    return render_tunnel(sess), playing_keyboard(sess)


def render_finished(sess, winner):
    text, _ = render_playing(sess)
    if winner:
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
    """Edit the game message(s) if text changed (Telegram rate-limits edits).

    For a duel the same board is edited in BOTH private chats, so each
    player sees every move of the opponent."""
    if sess["stage"] == "finished":
        text, k = render_finished(sess, sess.get("winner"))
    elif sess["stage"] == "playing":
        text, k = render_playing(sess)
    else:
        text, k = render_lobby(sess)
    # Tunnel ticks faster than Telegram allows edits (~1/sec per chat):
    # redraw at most once per 0.9s, intermediate ticks are skipped.
    if sess["game"] == "tunnel" and sess["stage"] == "playing" and not force:
        if time.monotonic() - sess.get("_last_edit_ts", 0.0) < 0.9:
            return
    last = sess.setdefault("last_texts", {})
    for chat_id, msg_id in session_targets(sess):
        if not msg_id:
            continue
        if force or text != last.get(chat_id):
            res = edit_message(chat_id, msg_id, text, k)
            sess["_last_edit_ts"] = time.monotonic()
            if res is not None:  # False = HTTP error (already logged), counts as attempted
                last[chat_id] = text
    sess["last_text"] = text


def close_session(sess):
    """Remove a session from every chat it lives in + kill its invite code."""
    for chat_id, _ in session_targets(sess):
        sessions.pop(chat_id, None)
    if sess.get("peer_chat"):
        sessions.pop(sess["peer_chat"], None)
    if sess.get("duel_code"):
        pending_duels.pop(sess["duel_code"], None)


# ---------------------------------------------------------------- tunnel loop

def tunnel_loop(chat_id):
    while True:
        with lock:
            sess = sessions.get(chat_id)
            if not sess or sess["game"] != "tunnel" or sess["stage"] != "playing":
                return
            elapsed = time.time() - sess["start_time"]
            interval = max(0.32, 0.6 - elapsed * 0.004)   # speeds up over time
            if advance_tunnel(sess):
                sess["stage"] = "finished"
                ranking = tunnel_ranking(sess)
                sess["winner"] = ranking[0] if ranking else None
                update_message(sess, force=True)
                return
            update_message(sess)
        time.sleep(interval)


# ---------------------------------------------------------------- create / start

def make_session(chat_id, game, user_id, name):
    sess = {
        "game": game, "stage": "lobby", "chat_id": chat_id, "msg_id": None,
        "creator_id": user_id, "players": {}, "start_time": None,
        "winner": None, "last_text": "", "last_texts": {}, "tick": 0, "obstacles": [],
        # duel (1v1 across two private chats) fields; None for group/solo games
        "duel_code": None, "peer_chat": None, "peer_msg_id": None, "peer_id": None,
        "created_ts": time.time(),
    }
    if game == "maze":
        sess["walls"] = gen_maze()
        sess["w"], sess["h"] = MAZE_W, MAZE_H
        sess["fx"], sess["fy"] = MAZE_W - 2, MAZE_H - 2
        sess["dist"] = maze_distances(sess["walls"], MAZE_W, MAZE_H, sess["fx"], sess["fy"])
    add_player(sess, user_id, name)
    return sess


def create_session(chat_id, game, user_id, name):
    """Returns (sess, error_text). Caller must hold lock or accept small race."""
    old = sessions.get(chat_id)
    if old and old["stage"] in ("lobby", "playing"):
        return old, "⚠️ В этом чате уже идёт игра. Закончи её или нажми «Отмена»."
    sess = make_session(chat_id, game, user_id, name)
    sessions[chat_id] = sess
    text, k = render_lobby(sess)
    res = send_message(chat_id, text, k)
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
        res = send_message(chat_id, text, k)  # friend's own lobby message
        if res and res.get("message_id"):
            sess["peer_msg_id"] = res["message_id"]
            sess["last_texts"][chat_id] = text
        if sess.get("msg_id"):  # refresh creator's lobby: friend is in!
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
    if sess["game"] == "maze":
        sess["walls"] = gen_maze()
        sess["dist"] = maze_distances(sess["walls"], sess["w"], sess["h"], sess["fx"], sess["fy"])


def start_game(sess):
    sess["stage"] = "playing"
    sess["start_time"] = time.time()
    update_message(sess, force=True)
    if sess["game"] == "tunnel":
        threading.Thread(target=tunnel_loop, args=(sess["chat_id"],), daemon=True).start()


# ---------------------------------------------------------------- commands

HELP_TEXT = (
    "<b>🎮 Мини-игры</b>\n\n"
    "🌀 <b>/maze</b> — лабиринт-гонка: жми стрелки, кто первый до ★\n"
    "🐌 <b>/snail</b> — гонки улиток: жми «ШЛЁП!» быстрее всех\n"
    "🕹 <b>/ascii3d</b> — 3D-тоннель из символов: уклоняйся от блоков\n\n"
    "<b>Как играть в группе:</b>\n"
    "1) Добавь бота в группу и сделай его <b>админом</b> (или открой ему все сообщения в @BotFather → /setprivacy → Disable)\n"
    "2) Напиши /games, выбери игру\n"
    "3) Все жмут «✅ Я играю», потом кто-то жмёт «▶️ Старт»\n"
    "В личке те же игры работают соло — на время / на выживание.\n\n"
    "<b>👥 Игра с другом в личке (1 на 1):</b>\n"
    "/duo — создать дуэль и получить ссылку-приглашение\n"
    "Отправь ссылку другу → он нажмёт → вы оба в игре, каждый жмёт кнопки в своём чате"
)

MENU_TEXT = "🎮 <b>Выбери игру:</b>\n🌀 Лабиринт • 🐌 Улитки • 🕹 ASCII 3D тоннель"


def menu_keyboard():
    return kb([
        [btn("🌀 Лабиринт-гонка", "game:maze")],
        [btn("🐌 Гонки улиток", "game:snail")],
        [btn("🕹 ASCII 3D тоннель", "game:tunnel")],
        [btn("👥 Дуэль с другом в личке (1 на 1)", "duelmenu")],
    ])


DUEL_TEXT = "👥 <b>Дуэль с другом в личке:</b>\nВыбери игру — бот даст ссылку. Отправь её другу: он нажмёт, зайдёт в бот, и игра начнётся одновременно в обоих чатах. Кнопки каждый жмёт у себя!"


def duel_menu_keyboard():
    return kb([
        [btn("🌀 Лабиринт 1 на 1", "duelgame:maze")],
        [btn("🐌 Улитки 1 на 1", "duelgame:snail")],
        [btn("🕹 ASCII 3D тоннель 1 на 1", "duelgame:tunnel")],
    ])


def handle_message(msg):
    text = (msg.get("text") or "").strip()
    if not text.startswith("/"):
        return
    chat = msg.get("chat", {})
    chat_id = chat.get("id")
    user = msg.get("from", {})
    uid = user.get("id", 0)
    name = user.get("first_name") or "Игрок"
    parts = text.split()
    cmd = parts[0].split("@")[0].lower().lstrip("/")
    arg = parts[1] if len(parts) > 1 else ""
    is_private = chat.get("type") == "private"

    if cmd == "start" and arg.startswith("D"):  # friend opened a duel invite link
        accept_duel(arg, chat_id, uid, name)
    elif cmd in ("start", "help"):
        send_message(chat_id, HELP_TEXT)
    elif cmd == "games":
        send_message(chat_id, MENU_TEXT, menu_keyboard())
    elif cmd in ("duo", "duel"):
        if not is_private:
            send_message(chat_id, "👥 Дуэль с другом — только в личке с ботом: открой @{0} и напиши /duo".format(BOT_USERNAME or "бот"))
        else:
            send_message(chat_id, DUEL_TEXT, duel_menu_keyboard())
    elif cmd.startswith(("duo_", "duel_")):
        suffix = cmd.split("_", 1)[1]
        game = "tunnel" if suffix in ("ascii3d", "tunnel") else suffix
        if game not in GAME_TITLES:
            return
        if not is_private:
            send_message(chat_id, "👥 Дуэль с другом — только в личке с ботом. Открой его и напиши /duo")
            return
        with lock:
            _, err = create_duel(chat_id, game, uid, name)
        if err:
            send_message(chat_id, err)
    elif cmd in ("maze", "snail", "ascii3d", "tunnel"):
        game = "tunnel" if cmd in ("ascii3d", "tunnel") else cmd
        with lock:
            _, err = create_session(chat_id, game, uid, name)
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
                delete_message(cid, mid)
        if sess:
            send_message(chat_id, "❌ Игра отменена. /games — новая игра.")
            peer = sess.get("peer_chat")
            if peer and peer != chat_id:
                send_message(peer, "⚠️ Противник отменил дуэль. /duo — создать свою!")
    # unknown commands ignored


# ---------------------------------------------------------------- callbacks

def handle_callback(cq):
    cb_id = cq.get("id")
    data = cq.get("data") or ""
    user = cq.get("from", {})
    uid = user.get("id", 0)
    name = user.get("first_name") or "Игрок"
    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    if chat_id is None:
        answer_callback(cb_id)
        return

    if data == "noop":
        answer_callback(cb_id)
        return
    if data == "menu":
        answer_callback(cb_id)
        send_message(chat_id, MENU_TEXT, menu_keyboard())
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
                    edit_message(cid, mid, "❌ Игра отменена. /games — новая.")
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

        if sess["game"] == "maze" and data.startswith("maze:"):
            d = data.split(":", 1)[1]
            dx, dy = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}.get(d, (0, 0))
            nx, ny = p["x"] + dx, p["y"] + dy
            if not (0 <= nx < sess["w"] and 0 <= ny < sess["h"]) or sess["walls"][ny][nx]:
                answer_callback(cb_id, "🧱 Стена!")
                return
            p["x"], p["y"] = nx, ny
            p["moves"] += 1
            if nx == sess["fx"] and ny == sess["fy"]:
                sess["stage"] = "finished"
                sess["winner"] = p
                secs = time.time() - sess["start_time"]
                update_message(sess, force=True)
                answer_callback(cb_id, "🏆 %s дошёл за %.0f с!" % (p["name"], secs))
            else:
                answer_callback(cb_id)
                update_message(sess)

        elif sess["game"] == "snail" and data == "snail:tap":
            now = time.monotonic()
            if now - p["last_tap"] < 0.07:   # anti-flood
                answer_callback(cb_id)
                return
            p["last_tap"] = now
            p["pos"] = min(SNAIL_TRACK, p["pos"] + 1)
            p["taps"] += 1
            answer_callback(cb_id)
            if p["pos"] >= SNAIL_TRACK:
                sess["stage"] = "finished"
                sess["winner"] = p
                update_message(sess, force=True)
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


# ---------------------------------------------------------------- health server (free hosts)

class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"OK: telegram-mini-games-bot running\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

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


# ---------------------------------------------------------------- main loop

def main():
    if not TOKEN:
        print("ERROR: set BOT_TOKEN env var (get it from @BotFather). See README.md")
        raise SystemExit(1)
    start_health_server()
    global BOT_USERNAME
    me = api_call("getMe", {}, timeout=15)
    if me and me.get("username"):
        BOT_USERNAME = me["username"]
    print("bot started (@%s), polling..." % (BOT_USERNAME or "?"))
    offset = 0
    while True:
        try:
            res = api_call("getUpdates",
                           {"offset": offset, "timeout": 30,
                            "allowed_updates": ["message", "callback_query"]},
                           timeout=40)
            if res is None or res is False:  # network/API down: back off, don't hammer
                time.sleep(2)
            for upd in res or []:
                offset = upd["update_id"] + 1
                try:
                    if "message" in upd:
                        handle_message(upd["message"])
                    elif "callback_query" in upd:
                        handle_callback(upd["callback_query"])
                except Exception as e:
                    print("update error:", e)
        except KeyboardInterrupt:
            break
        except Exception as e:
            print("poll error:", e)
            time.sleep(3)


if __name__ == "__main__":
    main()
