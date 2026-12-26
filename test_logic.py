#!/usr/bin/env python3
"""Logic tests without Telegram: games, rendering, duels."""
import os
import time

import bot


def test_maze():
    for _ in range(20):
        walls = bot.gen_maze(13, 13)
        dist = bot.maze_distances(walls, 13, 13, 11, 11)
        assert dist[1][1] < 10 ** 9, "start must reach finish"
        free = [(x, y) for y in range(13) for x in range(13) if not walls[y][x]]
        assert all(dist[y][x] < 10 ** 9 for x, y in free)
    s = bot.make_session(3, "maze", 1, "Ann")
    bot.prepare_game(s)
    assert "🌟" not in bot.render_maze(s) and "★" in bot.render_maze(s)


def test_tunnel_collision():
    sess = bot.make_session(1, "tunnel", 100, "Tester")
    bot.prepare_game(sess)
    sess["start_time"] = time.time()
    p = sess["players"][100]
    sess["obstacles"] = [[0, 0, 1]]
    bot.advance_tunnel(sess)
    assert p["hearts"] == bot.TUNNEL_HEARTS - 1 and p["alive"]
    assert "A" in bot.render_tunnel_canvas(sess)
    over = False
    for _ in range(3):
        sess["obstacles"] = [[p["px"], p["py"], 1]]
        over = bot.advance_tunnel(sess)
    assert not p["alive"] and over


def test_race():
    sess = bot.make_session(1, "race", 1, "Ann")
    bot.add_player(sess, 2, "Bob")
    bot.prepare_game(sess)
    sess["start_time"] = time.time()
    p = sess["players"][1]
    p["rx"] = 0
    sess["obstacles"] = [[0, 1]]
    bot.advance_race(sess)
    assert p["hearts"] == bot.TUNNEL_HEARTS - 1
    text = bot.render_race(sess)
    assert "3D Гонка" in text and "A" in text


def test_snake():
    sess = bot.make_session(1, "snake", 1, "Ann")
    bot.add_player(sess, 2, "Bob")
    bot.prepare_game(sess)
    sess["start_time"] = time.time()
    p = sess["players"][1]
    other = sess["players"][2]
    other["body"], other["sdir"] = [(15, 9), (14, 9), (13, 9)], (1, 0)  # far away, deterministic
    p["body"] = [(3, 3), (2, 3), (1, 3)]
    p["sdir"] = (1, 0)
    sess["food"] = (4, 3)
    bot.advance_snake(sess)
    assert p["body"][0] == (4, 3) and p["score"] == 1 and len(p["body"]) == 4
    p["sdir"] = (0, -1)          # into the top wall
    p["body"] = [(2, 1), (2, 2)]
    bot.advance_snake(sess)
    assert not p["alive"]
    assert "Змейка" in bot.render_snake(sess)


def test_maze3d():
    sess = bot.make_session(1, "maze3d", 1, "Ann")
    bot.add_player(sess, 2, "Bob")
    bot.prepare_game(sess)
    sess["start_time"] = time.time()
    p = sess["players"][1]
    view = bot.m3d_view(sess, p)
    assert len(view.splitlines()) == 13
    assert any(ch in view for ch in "█▓▒░"), "walls should be visible at start"
    text = bot.render_maze3d(sess)
    assert "3D Лабиринт" in text and "до выхода" in text
    # minimap: locator arrow showing position + facing, explored cells only
    mmap = bot.m3d_minimap(sess, p)
    assert any(a in mmap for a in bot.M3D_ARROWS)
    assert "Мини-карта" in text
    p["seen"].add((3, 1))
    assert "·" in bot.m3d_minimap(sess, p).splitlines()[1]
    # details: key + coins/gems on the map, ghost, torches, lock on the exit
    assert "key" in sess["m3d_items"].values()
    assert list(sess["m3d_items"].values()).count("coin") == 6
    assert sess["m3d_ghost"] and sess["m3d_torches"]
    assert "Осталось" in text and "🪙" in text
    sess["stage"] = "playing"
    bot.sessions[1] = sess
    try:
        # exit is locked without the key
        fx, fy = sess["fx"], sess["fy"]
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            if not sess["walls"][fy + dy][fx + dx]:
                p["x"], p["y"] = fx + dx, fy + dy
                p["dir"] = bot.DIRS.index((-dx, -dy))
                break
        p["has_key"] = False
        before = (p["x"], p["y"])
        bot.handle_callback({"id": "cb", "data": "m3d:fwd", "from": {"id": 1, "first_name": "Ann"},
                             "message": {"message_id": 1, "chat": {"id": 1, "type": "private"}}})
        assert (p["x"], p["y"]) == before  # locked door blocked the move
        # coin pickup on the next open cell
        p["x"], p["y"] = 1, 1
        for di, (dx, dy) in enumerate(bot.DIRS):
            if not sess["walls"][1 + dy][1 + dx]:
                p["dir"] = di
                sess["m3d_items"][(1 + dx, 1 + dy)] = "coin"
                break
        sess["m3d_ghost"] = [sess["w"] - 2, 1]
        score0 = p["score"]
        bot.handle_callback({"id": "cb", "data": "m3d:fwd", "from": {"id": 1, "first_name": "Ann"},
                             "message": {"message_id": 1, "chat": {"id": 1, "type": "private"}}})
        assert p["score"] >= score0 + 10
        # ghost step catches an adjacent player (lose a heart, back to start)
        for dx, dy in bot.DIRS:
            if not sess["walls"][p["y"] + dy][p["x"] + dx]:
                sess["m3d_ghost"] = [p["x"] + dx, p["y"] + dy]
                break
        hearts0 = p["hearts"]
        caught = bot.m3d_ghost_step(sess)
        assert p in caught and p["hearts"] == hearts0 - 1
    finally:
        bot.sessions.pop(1, None)


def test_pacman():
    sess = bot.make_session(1, "pacman", 1, "Ann")
    bot.add_player(sess, 2, "Bob")
    sess["pm_text"] = "ПРИВЕТ"
    bot.prepare_game(sess)
    sess["stage"] = "playing"
    sess["start_time"] = time.time()
    bot.sessions[1] = sess
    assert sess["pm_pellets"] and sess["pm_ghosts"]
    assert "Пакман" in bot.render_pacman(sess)
    p = sess["players"][1]
    nxt = None
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        if not sess["walls"][p["y"] + dy][p["x"] + dx]:
            nxt = (p["x"] + dx, p["y"] + dy, dx, dy)
            break
    assert nxt
    nx, ny, dx, dy = nxt
    sess["pm_pellets"][(nx, ny)] = "Ы"
    sess["pm_ghosts"] = [[14, 8]]  # far away
    dname = {(1, 0): "right", (-1, 0): "left", (0, 1): "down", (0, -1): "up"}[(dx, dy)]
    bot.handle_callback({"id": "cb", "data": "pm:" + dname, "from": {"id": 1, "first_name": "Ann"},
                         "message": {"message_id": 1, "chat": {"id": 1, "type": "private"}}})
    assert (p["x"], p["y"]) == (nx, ny) and "Ы" in p["collected"]
    bot.sessions.pop(1)


def test_business_game():
    bot.business_conns[77] = "conn-1"
    bot.handle_business_message({"business_connection_id": "conn-1", "chat": {"id": 7777},
                                 "message_id": 1, "from": {"id": 77},
                                 "text": "/pacman МОЙТЕКСТ"})
    sess = bot.sessions.get(7777)
    assert sess and sess["business"] == "conn-1" and sess["pm_text"] == "МОЙТЕКСТ"
    bot.close_session(sess)
    bot.business_conns.pop(77)


def test_react():
    sess = bot.make_session(1, "react", 1, "Ann")
    bot.add_player(sess, 2, "Bob")
    bot.prepare_game(sess)
    sess["start_time"] = time.time()
    a, b = sess["players"][1], sess["players"][2]
    a["react"], b["react"] = 0.42, 0.30
    ranked = bot.react_ranking(sess)
    assert ranked[0]["id"] == 2
    b["early"] = True
    b["react"] = -1
    assert bot.react_ranking(sess)[0]["id"] == 1
    assert "Реакция" in bot.GAME_TITLES["react"][0]


def test_ttt():
    sess = bot.make_session(5, "ttt", 1, "Ann")  # private chat id > 0: vs bot
    bot.prepare_game(sess)
    assert sess["ttt_solo_bot"] and sess["ttt_turn"] == 1
    bot.ttt_place(sess, 0, "X")
    assert sess["ttt_turn"] == -1
    bot.ttt_bot_move(sess)
    assert sess["board"].count("·") == 7
    assert sess["ttt_turn"] == 1
    # bot must block: X at 0 and 1 -> bot takes 2
    sess["board"] = ["X", "X", "·", "O", "·", "·", "·", "·", "·"]
    sess["ttt_turn"] = -1
    bot.ttt_bot_move(sess)
    assert sess["board"][2] == "O"
    # winner detection
    assert bot.ttt_winner(["X", "X", "X", "O", "O", "·", "·", "·", "·"]) == "X"
    assert bot.ttt_winner(["X", "O", "X", "X", "O", "O", "O", "X", "X"]) == "draw"
    assert bot.ttt_winner(["X", "O", "·", "·", "X", "·", "·", "O", "X"]) == "X"


def test_snail_and_sessions():
    sess = bot.make_session(2, "snail", 1, "Ann")
    bot.add_player(sess, 2, "Bob")
    text = bot.render_snail(sess)
    assert "Ann" in text and "Bob" in text
    # map-style board: border, finish, one coloured snail per player
    assert "🟩" in text and "🏁" in text
    assert "🔴" in text and "🔵" in text
    rows = text.split("<pre>")[1].split("</pre>")[0].splitlines()
    assert len(rows) == 8 and all(len(r) == 17 for r in rows)  # 17x8 emoji grid


def test_tools():
    for c in ("/maze", "/duo", "/mute", "/anim", "/commands",
              "/spam", "/spamstop", "/antispam", "/slow", "/coin", "/8ball", "/ping",
              "/choose", "/rps", "/reverse", "/joke", "/fact", "/quote",
              "/antimute", "/fire", "/matrix", "/rocket", "/spinner"):
        assert c in bot.ALL_COMMANDS_TEXT, c
    # fun commands work in normal and business chats
    assert "🎲" in bot.fun_command("dice", "", "/dice")
    assert "1..50" in bot.fun_command("roll", "50", "/roll 50")
    assert "Я выбираю" in bot.fun_command("choose", "", "/choose пицца | суши")
    assert "Ты:" in bot.fun_command("rps", "камень", "/rps камень")
    assert bot.fun_command("reverse", "", "/reverse привет") == "тевирп"
    assert "😂" in bot.fun_command("joke", "", "/joke")
    assert bot.fun_command("nope", "", "/nope") is None
    # calculator is safe: no code execution, only maths
    assert bot.safe_calc("2+2*10") == 22
    assert bot.safe_calc("2**10") == 1024
    for bad in ("__import__('os')", "9**9**9", "1/0"):
        try:
            bot.safe_calc(bad)
            raise AssertionError("should reject: " + bad)
        except (ValueError, ZeroDivisionError):
            pass
    # new utilities
    pw = bot.fun_command("password", "12", "/password 12")
    assert "Пароль (12)" in pw
    assert bot.fun_command("uuid", "", "/uuid").count("-") >= 4
    b64 = bot.fun_command("base64", "", "/base64 привет")
    enc = b64.split("<code>")[1].split("</code>")[0]
    assert "привет" in bot.fun_command("unbase64", "", "/unbase64 " + enc)
    assert "🎰" in bot.fun_command("slot", "", "/slot")
    assert "%" in bot.fun_command("love", "", "/love Аня Боря")
    assert "Команда 1" in bot.fun_command("split", "", "/split A B C D")
    assert "🧮" in bot.fun_command("calc", "", "/calc 2+2")
    colored = bot.fun_command("color", "", "/color Привет")
    assert "🟥П" in colored and "🟪т" in colored   # colourful letters
    # spam count is clamped to 1..100
    assert bot.clamp_count("0") == 1
    assert bot.clamp_count("500") == 100
    assert bot.clamp_count("7") == 7
    assert bot.clamp_count("abc") == 5
    # animations
    hf = bot.heart_frames()
    assert len(hf) >= 12 and hf[-1] == "💖"
    first = hf[0].splitlines()
    # 10 rows x 11 cells (an emoji cell can be 1-2 code points)
    assert len(first) == 10 and all(11 <= len(r) <= 22 for r in first)
    assert "".join(first).count("❤️") == 70   # clear pixel-heart shape
    assert "🤍" in first[0]
    hk = bot.hack_frames("Привет")
    assert hk[-1] == "Привет" and any(ch in hk[0] for ch in bot.GLITCH_CHARS)
    ld = bot.loading_frames("Готово")
    assert "100%" in ld[-2] and ld[-1] == "Готово"
    mg = bot.magic_frames("Привет")
    assert mg[-1] == "Привет" and any("❤️" in f for f in mg)
    for cmd in bot.TEXT_EFFECTS:  # every text effect produces frames
        eff = bot.text_effect(cmd, "Привет")
        assert eff and eff[0] and isinstance(eff[2], bool), cmd
    wf = bot.walk_frames("Привет")
    indents = [len(f) - len(f.lstrip()) for f in wf[:-1]]
    assert indents[0] == 0 and max(indents) == 8          # goes right...
    mid = indents.index(max(indents))
    assert indents[mid + 1] < max(indents)                 # ...then left
    assert wf[-1] == "Привет"
    br = bot.backrooms_frames("Я в бекрумсе")
    assert all("🟨" in f and "🟫" in f for f in br[:-1])
    assert "Я в бекрумсе" in br[0] and br[-1] == "🚪 Я в бекрумсе"
    assert bot.text_effect("nope", "x") is None
    # button menus cover the same actions as the commands
    fx = [b["callback_data"] for row in bot.effects_keyboard()["inline_keyboard"] for b in row]
    assert "fx:heart" in fx and "fxp:anim" in fx
    for cb in [b["callback_data"] for row in bot.fun_keyboard()["inline_keyboard"]
               for b in row if b["callback_data"].startswith("fun:")]:
        if cb in ("fun:riddle", "fun:daily", "fun:quest", "fun:quiz"):  # handled by the callback itself
            continue
        assert bot.fun_command(cb.split(":", 1)[1], "", ""), cb
    # pressing an effect button then sending text runs the effect once
    bot.pending_effects[(1, 2)] = ("hack", time.time())
    assert bot.take_pending_effect(1, 2) == "hack"
    assert bot.take_pending_effect(1, 2) is None
    bot.pending_effects[(1, 2)] = ("hack", time.time() - 500)
    assert bot.take_pending_effect(1, 2) is None
    # kind replacement of bad words
    nt = bot.nice_text("ты еблан!! и пиздец")
    assert "!!" in nt and not bot.has_mat(nt)
    assert any(p in nt for p in bot.NICE_PHRASES)
    assert bot.nice_text("привет как дела") == "привет как дела"
    rf = bot.rainbow_frames("привет")
    assert rf and "🔴п" in rf[0] and "🔵" in rf[1]
    # mat filter
    assert bot.has_mat("ты хуй") and bot.has_mat("ПИЗДЕЦ")
    assert not bot.has_mat("привет как дела")
    bot.mat_filter[-77] = True
    handled = bot.mat_check({"message_id": 1}, -77, 5, "Vasya", "да ну нахуй")
    assert handled
    bot.mat_filter.pop(-77)
    # mat deletion also works in private chats (not only groups)
    bot.mat_filter[500] = True
    assert bot.mat_check({"message_id": 2}, 500, 7, "Me", "блин нахуй")
    bot.mat_filter.pop(500)
    # anti-spam deletes after 6 messages in the window
    bot.antispam[-55] = True
    bot.recent_msgs.pop((-55, 1), None)
    handled = False
    for i in range(6):
        handled = bot.antispam_check({"message_id": i}, -55, 1, "Spammer", "куплю крипту")
    assert handled
    bot.antispam.pop(-55)
    bot.recent_msgs.pop((-55, 1), None)
    # muted list survives a restart via muted.json
    import tempfile
    bot.MUTED_PATH = tempfile.mktemp(suffix="muted.json")
    bot.muted.clear()
    bot.muted[(-5, 7)] = time.time() + 600
    bot.save_muted()
    bot.muted.clear()
    bot.load_muted()
    assert (-5, 7) in bot.muted
    bot.muted.clear()
    assert len(bot.anim_frames("Привет")) > 5
    assert any("<b>" in f for f in bot.anim_frames("Привет"))
    # typewriter: growing prefixes, cursor, final frame without cursor
    tf = bot.typing_frames("Привет мир")
    assert tf[-1] == "Привет мир" and "▒" not in tf[-1]
    assert all(len(f) > 0 for f in tf) and any("▒" in f for f in tf)
    assert tf[0].startswith("П")
    assert len(bot.typing_frames("x" * 200)) <= 13  # capped frame count
    msg = {"chat": {"id": -100, "type": "group"}, "from": {"id": 9, "first_name": "Vasya"},
           "message_id": 5, "text": "болтаю"}
    bot.muted[(-100, 9)] = time.time() + 600
    bot.handle_message(msg)  # must be silently deleted, no crash
    assert (-100, 9) in bot.muted
    bot.muted.pop((-100, 9))
    # admin-only tool commands are refused for non-admins (api unreachable in tests)
    bot.handle_tool_command("mute", "5", "/mute 5", msg, -100, 9, "Vasya", False)
    assert bot.reply_target({"reply_to_message": {"from": {"id": 7, "first_name": "Bob"}}}) == (7, "Bob")


def test_all_games_prepare_render():
    for game in bot.GAME_ORDER:
        sess = bot.make_session(-100, game, 1, "Ann")
        bot.add_player(sess, 2, "Bob")
        bot.prepare_game(sess)
        sess["start_time"] = time.time()
        text, keyboard = bot.render_playing(sess)
        assert text and keyboard["inline_keyboard"], game


def test_stats_and_site():
    import tempfile
    bot.STATS_PATH = tempfile.mktemp(suffix="stats.json")
    bot.stats["users"].clear()
    bot.stats["games"] = 0
    bot.touch_stats(5)
    bot.touch_stats(5)
    bot.touch_stats(6)
    bot.touch_stats(game=True)
    assert len(bot.stats["users"]) == 2 and bot.stats["games"] == 1
    bot.stats["users"].clear()
    bot.stats["games"] = 0
    bot.load_stats()  # roundtrip through the saved file
    assert len(bot.stats["users"]) == 2 and bot.stats["games"] == 1
    page = bot.SITE_HTML.replace("{{USERS}}", "2").replace("{{GAMES}}", "1")
    assert "{{" not in page and "человек пользовались ботом" in page


def test_business():
    bot.business_conns[77] = "conn-1"
    def bmsg(uid, text):
        return {"business_connection_id": "conn-1", "chat": {"id": 10},
                "from": {"id": uid, "first_name": "U"}, "text": text}
    bot.handle_business_message(bmsg(77, "/ping"))          # owner: answered
    bot.handle_business_message(bmsg(99, "/ping"))          # contact, not addressed: ignored
    bot.handle_business_message(bmsg(99, "/ping@MySuperGame2026_bot"))  # addressed: answered
    bot.handle_business_message(bmsg(77, "/anim привет"))     # animated text works too
    bot.handle_business_message(bmsg(77, "просто текст"))    # not a command
    bot.business_conns.pop(77)
    bot.handle_business_connection({"id": "conn-1", "is_enabled": False, "user": {"id": 77}})


def test_antimute_and_animations():
    for name, fn in bot.ANIMATIONS.items():
        assert fn(), name
    bot.antimute[-99] = {5}
    bot.muted[(-99, 5)] = time.time() + 600
    bot.handle_chat_member({"chat": {"id": -99},
                            "new_chat_member": {"status": "restricted", "can_send_messages": False,
                                                "user": {"id": 5, "first_name": "Bob"}}})
    assert (-99, 5) not in bot.muted          # unmuted by anti-mute
    bot.antimute.pop(-99)
    bot.handle_chat_member({"chat": {"id": -99},
                            "new_chat_member": {"status": "restricted", "can_send_messages": False,
                                                "user": {"id": 6, "first_name": "Eve"}}})
    # /antimuteme is not available in groups
    bot.muted[(-98, 42)] = time.time() + 600
    bot.handle_tool_command("antimuteme", "", "/antimuteme",
                            {"chat": {"id": -98}, "from": {"id": 42, "first_name": "Me"}},
                            -98, 42, "Me", False)
    assert 42 not in (bot.antimute.get(-98) or set())
    assert (-98, 42) in bot.muted
    bot.muted.pop((-98, 42))
    # counter-mute in private clears your mutes everywhere (incl. other bots' mutes)
    bot.muted[(500, 7)] = time.time() + 600
    bot.muted[(-300, 7)] = time.time() + 600
    bot.known_chats[-300] = {"title": "G", "type": "supergroup", "ts": time.time()}
    bot.handle_tool_command("antimuteme", "", "/antimuteme",
                            {"chat": {"id": 500, "type": "private"}, "from": {"id": 7}},
                            500, 7, "Me", True)
    assert not [k for k in bot.muted if k[1] == 7]
    # even a mute set by another bot gets targeted in every known group
    assert 7 in (bot.antimute.get(-300) or set())
    bot.antimute.pop(-300)
    bot.known_chats.pop(-300)


def test_dev_console():
    bot.DEV_ID = 1
    assert bot.handle_dev_command("users", "", "/users", 10, 1, "Dev")
    assert bot.handle_dev_command("connect", "2", "/connect 2", 10, 1, "Dev")
    assert bot.dev_target == 2
    assert not bot.handle_dev_command("connect", "3", "/connect 3", 10, 9, "Other")
    assert bot.dev_target == 2                     # strangers can't use the console
    bot.user_usernames[2] = "bob"
    assert bot.resolve_user("@bob") == 2 and bot.resolve_user("2") == 2
    assert bot.resolve_user("@nobody") is None
    assert bot.handle_dev_command("connect", "@bob", "/connect @bob", 10, 1, "Dev")
    assert bot.dev_target == 2
    assert bot.handle_dev_command("say", "@bob", "/say @bob привет", 10, 1, "Dev")
    assert bot.handle_dev_command("disconnect", "", "/disconnect", 10, 1, "Dev")
    assert bot.dev_target is None
    # one-tap connect from the /users buttons
    bot.handle_callback({"id": "cb", "data": "devconn:2", "from": {"id": 1, "first_name": "Dev"},
                         "message": {"message_id": 5, "chat": {"id": 10, "type": "private"}}})
    assert bot.dev_target == 2
    bot.handle_callback({"id": "cb", "data": "devdisconnect", "from": {"id": 1, "first_name": "Dev"},
                         "message": {"message_id": 5, "chat": {"id": 10, "type": "private"}}})
    assert bot.dev_target is None
    # picking a person from Telegram contacts (works for any @username)
    bot.handle_message({"message_id": 3, "chat": {"id": 10, "type": "private"},
                        "from": {"id": 1, "first_name": "Dev"},
                        "users_shared": {"request_id": 1, "users": [
                            {"user_id": 2, "first_name": "Pasha", "username": "Pashadayntt"}]}})
    assert bot.dev_target == 2 and bot.user_usernames[2] == "pashadayntt"
    bot.handle_dev_command("disconnect", "", "/disconnect", 10, 1, "Dev")
    bot.DEV_ID = None


def test_dev_pranks():
    k = bot.kb([[bot.btn("А", "x")]])
    assert k["inline_keyboard"][0][0]["text"] == "А"
    bot.set_prank("вас взломали хаха")
    k = bot.kb([[bot.btn("А", "x"), bot.btn("·", "noop"), bot.btn("Сброс", "devreset")]])
    row = k["inline_keyboard"][0]
    assert row[0]["text"] == "вас взломали хаха"
    assert row[1]["text"] == "·" and row[2]["text"] == "Сброс"  # dev panel stays usable
    bot.set_prank(None)
    bot.set_dev_label("хакер")
    assert "хакер" in bot.dev_prefix()
    bot.set_dev_label("Разработчик")
    assert bot.dev_prefix() == "👨‍💻 <b>Разработчик:</b> "


def test_co_devs():
    bot.DEV_ID = 1
    bot.dev_ids.clear()
    assert bot.is_dev(1) and not bot.is_dev(2)
    # a stranger can't add developers
    bot.handle_dev_command("devadd", "2", "/devadd 2", 10, 2, "Friend")
    assert not bot.is_dev(2)
    # the owner can
    bot.handle_dev_command("devadd", "2", "/devadd 2", 10, 1, "Owner")
    assert bot.is_dev(2)
    assert bot.handle_dev_command("users", "", "/users", 10, 2, "Friend")  # co-dev has the console
    bot.dev_ids.clear()
    bot.DEV_ID = None


def test_effect_command_deleted():
    calls = []
    orig = bot.api_call
    bot.api_call = lambda m, p=None, timeout=35: calls.append((m, p)) or None
    try:
        bot.handle_message({"message_id": 42, "chat": {"id": 5, "type": "private"},
                            "from": {"id": 1, "first_name": "Ann"}, "text": "/heart"})
    finally:
        bot.api_call = orig
    assert any(m == "deleteMessage" and p and p.get("message_id") == 42 for m, p in calls)
    calls.clear()
    orig = bot.api_call
    bot.api_call = lambda m, p=None, timeout=35: calls.append((m, p)) or None
    try:
        bot.handle_message({"message_id": 43, "chat": {"id": 5, "type": "private"},
                            "from": {"id": 1, "first_name": "Ann"}, "text": "/ping"})
    finally:
        bot.api_call = orig
    assert not any(m == "deleteMessage" and p and p.get("message_id") == 43 for m, p in calls)


def test_whatsapp():
    assert "🎮" in bot.wa_command("/start")
    assert "🎲" in bot.wa_command("/dice")
    assert "1..50" in bot.wa_command("/roll 50")
    assert bot.wa_command("привет") is None
    assert bot.plain("<b>Да</b> ✅ &amp;") == "Да ✅ &"


def test_shakal():
    import subprocess
    import tempfile
    widths = [bot.shakal_params(l)[0] for l in (1, 2, 3, 4, 5, 6)]
    assert widths == sorted(widths, reverse=True)
    f = bot.shakal_filter(5)
    assert "flags=neighbor" in f and "noise=" in f and "fps=5" in f
    bunker = bot.shakal_filter(6)
    assert "vignette=" in bunker and "hue=" in bunker and "fps=4" in bunker
    # extended levels 7-10: narrower and narrower, blur/noise mush, button exists
    widths10 = [bot.shakal_params(l)[0] for l in (7, 8, 9, 10)]
    assert widths10 == sorted(widths10, reverse=True) and widths10[-1] < widths[5]
    mush = bot.shakal_filter(10)
    assert "gblur=" in mush and "noise=" in mush and "fps=1" in mush
    assert bot.shakal_filter(99) == mush and bot.shakal_params(99) == bot.shakal_params(10)
    assert "shakal_lvl:10" in str(bot.shakal_keyboard())
    # multipart body must use the real boundary for the file part (regression test)
    import urllib.request as _ur2
    captured = {}
    with tempfile.NamedTemporaryFile("wb", suffix=".mp4", delete=False) as tf:
        tf.write(b"fakevideo")
        fake_path = tf.name

    def _fake_urlopen(req, timeout=0):
        captured["data"] = req.data
        raise RuntimeError("stop")

    orig_urlopen = _ur2.urlopen
    _ur2.urlopen = _fake_urlopen
    try:
        bot.send_video_file(1, fake_path, "test")
    finally:
        _ur2.urlopen = orig_urlopen
    assert b"--%s" not in captured["data"]          # boundary must be substituted
    assert b'name="video"' in captured["data"] and b"fakevideo" in captured["data"]
    msg = {"reply_to_message": {"video": {"file_id": "abc", "file_size": 1000}}}
    assert bot.replied_video(msg)["file_id"] == "abc"
    assert bot.replied_video({"reply_to_message": {"text": "hi"}}) is None
    # too-big videos are rejected before any download
    sent = []
    orig = bot.send_message
    bot.send_message = lambda chat_id, text, kb=None, business=None: sent.append(text) or True
    try:
        bot.process_shakal(1, {"file_id": "x", "file_size": 21_000_000}, 3)
    finally:
        bot.send_message = orig
    assert sent and "20 МБ" in sent[0]
    # interactive flow: /shakal -> send video -> pick level with a button
    bot.pending_shakal.clear()
    bot.recent_media.clear()
    processed = []
    orig_send, orig_proc = bot.send_message, bot.process_shakal
    bot.send_message = lambda chat_id, text, kb=None, business=None: sent.append((text, kb)) or True
    bot.process_shakal = lambda *a, **k: processed.append((a, k)) or True
    try:
        bot.handle_message({"message_id": 1, "chat": {"id": 5, "type": "private"},
                            "from": {"id": 1, "first_name": "Ann"}, "text": "/shakal"})
        assert 5 in bot.pending_shakal and bot.pending_shakal[5]["media"] is None
        bot.handle_message({"message_id": 2, "chat": {"id": 5, "type": "private"},
                            "from": {"id": 1, "first_name": "Ann"},
                            "video": {"file_id": "vid1", "file_size": 1000}})
        assert bot.pending_shakal[5]["media"]["file_id"] == "vid1"   # waiting for a level
        bot.handle_callback({"id": "cb", "data": "shakal_lvl:5", "from": {"id": 1, "first_name": "Ann"},
                             "message": {"message_id": 3, "chat": {"id": 5, "type": "private"}}})
        time.sleep(0.3)
        # pressing a level button twice must not process the same video twice
        bot.handle_callback({"id": "cb2", "data": "shakal_lvl:5", "from": {"id": 1, "first_name": "Ann"},
                             "message": {"message_id": 3, "chat": {"id": 5, "type": "private"}}})
        time.sleep(0.3)
    finally:
        bot.send_message, bot.process_shakal = orig_send, orig_proc
    assert processed and processed[0][0][1]["file_id"] == "vid1" and processed[0][0][2] == 5
    assert len(processed) == 1
    # pending state survives a restart via shakal_state.json
    import tempfile as _tf
    orig_path = bot.SHK_PATH
    bot.SHK_PATH = _tf.mktemp(suffix="shakal_state.json")
    bot.save_shakal_state()
    bot.pending_shakal.clear()
    bot.recent_media.clear()
    bot.load_shakal_state()
    assert bot.pending_shakal[5]["media"]["file_id"] == "vid1"
    bot.pending_shakal.clear()
    bot.recent_media.clear()
    bot.save_shakal_state()
    bot.SHK_PATH = orig_path
    # real ffmpeg run on a tiny generated video (skipped if ffmpeg is absent)
    exe = bot.ffmpeg_exe()
    if exe:
        with tempfile.TemporaryDirectory() as d:
            src, dst = d + "/in.mp4", d + "/out.mp4"
            subprocess.run([exe, "-y", "-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=10",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", src],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            proc = subprocess.run([exe, "-y", "-i", src, "-vf", bot.shakal_filter(5),
                                   "-c:v", "libx264", "-preset", "ultrafast", "-crf", "51",
                                   "-an", dst],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            assert proc.returncode == 0 and os.path.getsize(dst) > 0
            # extreme photo level 10: still-frame filter chain must run cleanly
            photo_dst = d + "/out10.jpg"
            vf10 = ",".join(bot.shakal_filter(10).split(",")[1:])
            proc = subprocess.run([exe, "-y", "-i", src, "-vf", vf10, "-frames:v", "1",
                                   "-q:v", "30", photo_dst],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            assert proc.returncode == 0 and os.path.getsize(photo_dst) > 0
    # full run: status bar while downloading/processing/sending, then cleaned up
    assert "[░░░░░░░░░░] 0%" in bot.shakal_status(0, "x")
    assert "[█████░░░░░] 50%" in bot.shakal_status(50, "x")
    if exe:
        import urllib.request as _ur
        with tempfile.TemporaryDirectory() as d:
            src = d + "/in.mp4"
            subprocess.run([exe, "-y", "-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=10",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", src],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            data = open(src, "rb").read()

            class FakeResp:
                headers = {}

                def __init__(self):
                    self.pos = 0

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def read(self, n=-1):
                    chunk = data[self.pos:self.pos + n] if n and n > 0 else data[self.pos:]
                    self.pos += len(chunk)
                    return chunk

            edits, sent_videos, deleted = [], [], []
            orig = (bot.api_call, bot.send_message, bot.edit_message,
                    bot.delete_message, bot.send_video_file, _ur.urlopen)
            bot.api_call = lambda m, p=None, timeout=35: {"file_path": "x.mp4"} if m == "getFile" else None
            bot.send_message = lambda chat_id, text, kb=None, business=None: {"message_id": 99}
            bot.edit_message = lambda chat_id, mid, text, kb=None, business=None: edits.append(text) or True
            bot.delete_message = lambda chat_id, mid: deleted.append(mid) or True
            bot.send_video_file = lambda chat_id, path, caption, business=None: sent_videos.append(path) or True
            _ur.urlopen = lambda url, timeout=90: FakeResp()
            try:
                bot.process_shakal(5, {"file_id": "v", "file_size": len(data)}, 5)
            finally:
                (bot.api_call, bot.send_message, bot.edit_message,
                 bot.delete_message, bot.send_video_file, _ur.urlopen) = orig
            assert sent_videos and deleted == [99]
            assert any("30%" in e or "35%" in e for e in edits) and any("80%" in e for e in edits)


def test_tts():
    assert bot.tts_voice_for("voice") == "ru-RU-SvetlanaNeural"
    assert bot.tts_voice_for("voice_m") == "ru-RU-DmitryNeural"
    assert "voice" in bot.VOICE_COMMANDS and "voice" in bot.EFFECT_COMMANDS
    # /voice with no text asks for text; with text it starts generation
    bot.handle_tool_command("voice", "", "/voice", {"chat": {"id": 1}}, 1, 1, "Ann", True)
    calls = []
    orig = bot.process_voice
    bot.process_voice = lambda *a, **k: calls.append(a) or True
    try:
        bot.handle_tool_command("voice_m", "привет", "/voice_m привет",
                                {"chat": {"id": 1}}, 1, 1, "Ann", True)
        time.sleep(0.3)
    finally:
        bot.process_voice = orig
    assert calls and calls[0][1] == "привет" and calls[0][2] == "ru-RU-DmitryNeural"
    # more voices: distinct presets incl. pitch/tempo variants and Ukrainian ones
    params = [bot.tts_params(c) for c in
              ("voice", "voice_m", "voice2", "voice3", "voice4", "voice5", "voice6", "voice7", "voice8", "voice9")]
    assert len(set(params)) == len(params)
    assert bot.tts_params("voice7")[2] == "-10Hz"
    assert "/voice7" in bot.voices_text()
    # own-voice filters all run through ffmpeg
    exe = bot.ffmpeg_exe()
    if exe:
        import subprocess as _sp
        import tempfile as _tf2
        with _tf2.TemporaryDirectory() as d:
            src = d + "/in.mp3"
            _sp.run([exe, "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=1",
                     "-c:a", "libmp3lame", src], stdout=_sp.DEVNULL, stderr=_sp.DEVNULL, check=True)
            for preset in ("deep", "chipmunk", "robot", "echo", "normal"):
                out = d + "/" + preset + ".mp3"
                proc = _sp.run([exe, "-y", "-i", src, "-vn", "-filter:a", bot.myvoice_filter(preset),
                                "-c:a", "libmp3lame", out],
                               stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
                assert proc.returncode == 0, preset


def test_new_features():
    # --- text transformers ---
    code = bot.morse_encode("Привет мир")
    assert code == ".--. .-. .. .-- . - / -- .. .-."
    assert bot.morse_decode(code) == "привет мир"
    assert bot.roman_encode(2026) == "MMXXVI" and bot.roman_encode(4) == "IV"
    assert bot.roman_encode(0) is None and bot.roman_encode(4000) is None
    assert bot.roman_decode("MMXXVI") == 2026 and bot.roman_decode("IX") == 9
    assert bot.roman_decode("XYZ") is None
    b = bot.binary_encode("Hi")
    assert b == "01001000 01101001" and bot.binary_decode(b) == "Hi"
    assert bot.binary_decode("0101") is None
    assert bot.leet_text("привет") == "npub3t"
    assert bot.mock_text("привет мир") == "пРиВеТ мИр"
    assert bot.clap_text("это   отлично") == "это 👏 отлично"
    assert bot.flip_text("abc") == "ɔqɐ"
    assert bot.spread_text("да нет") == "д а н е т"
    assert bot.fun_command("md5", "", "/md5 abc") == "🔒 <code>%s</code>" % \
        __import__("hashlib").md5(b"abc").hexdigest()
    assert "Москва" in bot.fun_command("time", "", "/time москва")
    assert "Токио" in bot.fun_command("time", "", "/time Токио")
    assert "Известные" in bot.fun_command("time", "", "/time Атлантида")
    assert ".--." in bot.fun_command("morse", "", "/morse Привет")
    assert "привет" in bot.fun_command("unmorse", "", "/unmorse " + bot.morse_encode("привет"))
    assert "MMXXVI" in bot.fun_command("roman", "", "/roman 2026")
    assert "2026" in bot.fun_command("unroman", "", "/unroman MMXXVI")
    assert "01001000" in bot.fun_command("binary", "", "/binary H")
    assert "H" in bot.fun_command("unbinary", "", "/unbinary 01001000")
    assert "😎" in bot.fun_command("leet", "", "/leet привет")
    assert "🙃" in bot.fun_command("mock", "", "/mock привет")
    assert "👏" in bot.fun_command("clap", "", "/clap раз два")
    assert "🙃" in bot.fun_command("flip", "", "/flip abc")
    assert "🔤" in bot.fun_command("spread", "", "/spread аб")
    assert bot.fun_command("morse", "", "/morse") and "Напиши" in bot.fun_command("morse", "", "/morse")

    # --- quiz with inline buttons ---
    bot.quiz_state.pop(7, None)
    sent, edits = [], []
    orig = (bot.send_message, bot.edit_message, bot.answer_callback, bot.award_xp, bot.api_call)
    bot.send_message = lambda chat_id, text, kb=None, business=None: \
        sent.append((text, kb)) or {"message_id": 77}
    bot.edit_message = lambda chat_id, mid, text, kb=None, business=None: \
        edits.append((mid, text, kb)) or True
    bot.answer_callback = lambda cb_id, text=None, alert=False: True
    xp_calls = []
    bot.award_xp = lambda chat_id, uid, name, amount, win=False, business=None: \
        xp_calls.append((uid, amount, win)) or []
    bot.api_call = lambda *a, **k: {"message_id": 77}
    try:
        assert bot.start_quiz(7, 100)
        item = bot.quiz_state[7]["item"]
        assert len(item["options"]) == 4 and 0 <= item["a"] < 4
        assert "quiz:" in str(sent[0][1]) and item["q"] in sent[0][0]
        # wrong answer first: no XP, result shows the right answer
        wrong = (item["a"] + 1) % 4
        bot.handle_callback({"id": "cb", "data": "quiz:%d" % wrong,
                              "from": {"id": 101, "first_name": "Bob"},
                              "message": {"message_id": 77, "chat": {"id": 7, "type": "group"}}})
        assert bot.quiz_state[7]["answered"] and not xp_calls
        assert edits and "не угадал" in edits[-1][1] and "Ещё вопрос" in str(edits[-1][2])
        # a second click after it's answered does nothing
        bot.handle_callback({"id": "cb", "data": "quiz:%d" % item["a"],
                              "from": {"id": 102, "first_name": "Eve"},
                              "message": {"message_id": 77, "chat": {"id": 7, "type": "group"}}})
        assert not xp_calls
        # next question: correct answer gives +10 XP and a win
        sent.clear()
        bot.handle_callback({"id": "cb", "data": "quiz:next",
                              "from": {"id": 100, "first_name": "Ann"},
                              "message": {"message_id": 77, "chat": {"id": 7, "type": "group"}}})
        item2 = bot.quiz_state[7]["item"]
        assert item2 is not item and not bot.quiz_state[7]["answered"]
        bot.handle_callback({"id": "cb", "data": "quiz:%d" % item2["a"],
                              "from": {"id": 100, "first_name": "Ann"},
                              "message": {"message_id": 77, "chat": {"id": 7, "type": "group"}}})
        assert xp_calls == [(100, 10, True)]
        assert "ответил верно" in edits[-1][1]
        # fun:quiz button and /quiz command
        sent.clear()
        bot.handle_callback({"id": "cb", "data": "fun:quiz",
                              "from": {"id": 100, "first_name": "Ann"},
                              "message": {"message_id": 78, "chat": {"id": 7, "type": "group"}}})
        assert sent and "Викторина" in sent[-1][0]
        assert bot.handle_tool_command("quiz", "", "/quiz", {}, 7, 100, "Ann", False)
    finally:
        bot.send_message, bot.edit_message, bot.answer_callback, bot.award_xp, bot.api_call = orig
        bot.quiz_state.pop(7, None)

    # --- group welcome for newcomers ---
    bot.welcome_map.pop(-6, None)
    bot.captcha_on.discard(-6)
    bot.known_chats[-6] = {"title": "Наш чат", "type": "supergroup", "ts": time.time()}
    orig_s, orig_admin = bot.send_message, bot.is_chat_admin
    sent = []
    bot.send_message = lambda chat_id, text, kb=None, business=None: sent.append(text) or True
    bot.is_chat_admin = lambda chat_id, uid: True
    try:
        assert bot.handle_tool_command("welcome", "Привет, {name}! Добро пожаловать в {chat}",
                                        "/welcome Привет, {name}! Добро пожаловать в {chat}",
                                        {}, -6, 5, "Admin", False)
        assert bot.welcome_map[-6].startswith("Привет, {name}")
        sent.clear()
        bot.handle_chat_member({"chat": {"id": -6, "type": "supergroup"},
                                 "old_chat_member": {"status": "left"},
                                 "new_chat_member": {"status": "member",
                                                      "user": {"id": 321, "first_name": "Новичок"}}})
        assert sent and sent[0] == "Привет, Новичок! Добро пожаловать в Наш чат"
        # leaving/updating an existing member does not re-welcome
        sent.clear()
        bot.handle_chat_member({"chat": {"id": -6, "type": "supergroup"},
                                 "old_chat_member": {"status": "member"},
                                 "new_chat_member": {"status": "member",
                                 "user": {"id": 321, "first_name": "Новичок"}}})
        assert not sent
        assert bot.handle_tool_command("welcome", "off", "/welcome off", {}, -6, 5, "Admin", False)
        assert -6 not in bot.welcome_map
        sent.clear()
        bot.handle_chat_member({"chat": {"id": -6, "type": "supergroup"},
                                 "old_chat_member": {"status": "left"},
                                 "new_chat_member": {"status": "member",
                                                      "user": {"id": 322, "first_name": "Ещё"}}})
        assert not sent
    finally:
        bot.send_message, bot.is_chat_admin = orig_s, orig_admin
        bot.welcome_map.pop(-6, None)
        bot.known_chats.pop(-6, None)


def test_mute_pack():
    # durations: minutes by default, units in Russian and English, capped
    assert bot.parse_duration("10") == 10
    assert bot.parse_duration("30м") == 30
    assert bot.parse_duration("2ч") == 120
    assert bot.parse_duration("1ч30м") == 90
    assert bot.parse_duration("1д") == 1440
    assert bot.parse_duration("1н") == 10080
    assert bot.parse_duration("45с") == 1
    assert bot.parse_duration("2h") == 120
    assert bot.parse_duration("какая-то фигня", default=7) == 7
    assert bot.parse_duration("999999") == 10080
    assert bot.parse_duration("999999", hi=bot.MAX_MUTE_MIN) == bot.MAX_MUTE_MIN
    assert bot.format_duration(45) == "45 мин"
    assert bot.format_duration(120) == "2 ч"
    assert bot.format_duration(90) == "1 ч 30 мин"
    assert bot.format_duration(1440) == "1 д"
    assert bot.format_duration(2880 + 90) == "2 д 1 ч"
    for raw, want in [("/дыра", "blackhole"), ("/чёрная_дыра", "blackhole"),
                      ("/чернаядыра", "blackhole"), ("/закрыть", "lockdown"),
                      ("/локдаун", "lockdown"), ("/открыть", "unlock"),
                      ("/журнал", "mutelog"), ("/blackhole", "blackhole"),
                      ("/lockdown", "lockdown"), ("/unlock", "unlock"),
                      ("/mutelog", "mutelog")]:
        assert bot.normalize_cmd(raw) == want, raw
    frames = bot.blackhole_frames()
    assert len(frames) >= 6 and "🕳" in frames[0] and "ЧЁРНАЯ ДЫРА" in frames[-1]

    orig = (bot.api_call, bot.send_message, bot.is_chat_admin, bot.play_frames,
            bot.BOT_ID, bot.business_owner, bot.DEV_ID)
    sent, api_calls = [], []
    bot.BOT_ID = 999
    bot.DEV_ID = 8847753379
    bot.business_owner = lambda conn: 77
    bot.api_call = lambda m, p=None, timeout=35: (
        api_calls.append((m, p or {})) or
        ({"status": "administrator", "can_restrict_members": True,
          "can_delete_messages": True}
         if m == "getChatMember" and (p or {}).get("user_id") == 999 else
         ({"status": "member"} if m == "getChatMember" else True)))
    bot.send_message = lambda chat_id, text, kb=None, business=None: sent.append(text) or True
    bot.is_chat_admin = lambda chat_id, uid: True
    bot.play_frames = lambda *a, **k: True
    bot.muted.clear()
    bot.shield_muted.clear()
    bot.mod_log.clear()
    bot.lockdown_state.clear()
    try:
        # group /mute 2ч: two hours, logged
        before = time.time()
        bot.handle_tool_command(
            "mute", "2ч", "/mute 2ч",
            {"reply_to_message": {"from": {"id": 55, "first_name": "Vic"}}},
            -9, 5, "Admin", False)
        assert (-9, 55) in bot.muted
        assert 7000 < bot.muted[(-9, 55)] - before < 7300
        assert any("2 ч" in t for t in sent)
        assert any("Мут: Vic на 2 ч" in t for _, t in bot.mod_log[-9])
        # group: a non-admin black-holing the owner gets reflected
        bot.muted.clear()
        bot.shield_muted.clear()
        bot.mod_log.pop(-9, None)
        real_admin = bot.is_chat_admin
        bot.is_chat_admin = lambda chat_id, uid: False
        bot.handle_tool_command(
            "blackhole", "", "/дыра",
            {"reply_to_message": {"from": {"id": 8847753379, "first_name": "Owner"}}},
            -9, 66, "Stranger", False)
        bot.is_chat_admin = real_admin
        assert (-9, 66) in bot.muted and (-9, 8847753379) not in bot.muted
        assert any("Отражение" in t for _, t in bot.mod_log[-9])
        # /lockdown and /unlock
        api_calls.clear()
        sent.clear()
        bot.handle_tool_command("lockdown", "5", "/lockdown 5", {}, -9, 5, "Admin", False)
        assert -9 in bot.lockdown_state
        assert any(m == "setChatPermissions" and
                   p.get("permissions") == {"can_send_messages": False}
                   for m, p in api_calls)
        assert any("ЧАТ ЗАКРЫТ" in t for t in sent)
        api_calls.clear()
        sent.clear()
        bot.handle_tool_command("unlock", "", "/unlock", {}, -9, 5, "Admin", False)
        assert -9 not in bot.lockdown_state
        assert any(m == "setChatPermissions" and p.get("permissions") == bot.FULL_PERMS
                   for m, p in api_calls)
        assert any("Чат открыт" in t for t in sent)
        # business: owner /blackhole 2ч, then non-owner attack reflects, /mutelog works
        bot.muted.clear()
        bot.shield_muted.clear()
        bot.mod_log.pop(20, None)
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 20}, "message_id": 1,
             "from": {"id": 77, "first_name": "Me"}, "text": "/blackhole 2ч",
             "reply_to_message": {"from": {"id": 99, "first_name": "Bob"}}})
        for _ in range(80):
            if ("biz", 99) in bot.muted and any("ЧЁРНАЯ ДЫРА" in t for t in sent):
                break
            time.sleep(0.05)
        assert ("biz", 99) in bot.muted and ("biz", 99) in bot.shield_muted
        assert any("ЧЁРНАЯ ДЫРА" in t for t in sent)
        bot.muted.clear()
        bot.shield_muted.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 20}, "message_id": 2,
             "from": {"id": 99, "first_name": "Bob"}, "text": "/blackhole",
             "reply_to_message": {"from": {"id": 77, "first_name": "Me"}}})
        assert ("biz", 99) in bot.muted and ("biz", 77) not in bot.muted
        # business /mute 2ч from the owner
        bot.muted.clear()
        sent.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 20}, "message_id": 3,
             "from": {"id": 77, "first_name": "Me"}, "text": "/mute 2ч",
             "reply_to_message": {"from": {"id": 99, "first_name": "Bob"}}})
        assert ("biz", 99) in bot.muted and bot.muted[("biz", 99)] - time.time() > 7000
        sent.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 20}, "message_id": 4,
             "from": {"id": 77, "first_name": "Me"}, "text": "/mutelog"})
        assert any("Журнал модерации" in t and "Мут: Bob" in t for t in sent)
    finally:
        (bot.api_call, bot.send_message, bot.is_chat_admin, bot.play_frames,
         bot.BOT_ID, bot.business_owner, bot.DEV_ID) = orig
        for t in list(bot.lockdown_timers.values()):
            t.cancel()
        bot.lockdown_timers.clear()
        bot.lockdown_state.clear()
        bot.mod_log.clear()
        bot.muted.clear()
        bot.shield_muted.clear()


def test_mute_bypass_and_ban():
    import tempfile
    import threading
    orig = (bot.api_call, bot.send_message, bot.edit_message, bot.is_chat_admin,
            bot.play_frames, bot.answer_callback, bot.business_owner, bot.BOT_ID, bot.DEV_ID)
    sent, api_calls, answers = [], [], []
    bot.BOT_ID = 999
    bot.DEV_ID = 8847753379
    bot.business_owner = lambda conn: 77
    bot.api_call = lambda m, p=None, timeout=35: (
        api_calls.append((m, p or {})) or
        ({"status": "administrator"} if m == "getChatMember" and (p or {}).get("user_id") == 999 else
         ({"status": "member"} if m == "getChatMember" else True)))
    bot.send_message = lambda chat_id, text, kb=None, business=None: \
        sent.append((chat_id, text, kb)) or {"message_id": len(sent)}
    bot.edit_message = lambda *a, **k: True
    bot.is_chat_admin = lambda chat_id, uid: True
    bot.play_frames = lambda *a, **k: True
    bot.answer_callback = lambda cb_id, text=None, alert=False: answers.append(text) or True
    bot.muted.clear()
    bot.banned.clear()
    bot.shield_muted.clear()
    bot.mod_log.clear()
    try:
        # 1) simultaneous /nuke: the friend attacks the owner while the owner
        # attacks the friend — the owner is never muted, the friend is
        a = {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 1,
             "from": {"id": 77, "first_name": "Me"}, "text": "/nuke",
             "reply_to_message": {"from": {"id": 99, "first_name": "Bob"}}}
        b = {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 2,
             "from": {"id": 99, "first_name": "Bob"}, "text": "/nuke",
             "reply_to_message": {"from": {"id": 77, "first_name": "Me"}}}
        real_frames = bot.play_frames
        bot.play_frames = lambda *a, **k: time.sleep(0.15)  # both nukes in flight together
        try:
            t1 = threading.Thread(target=bot.handle_business_message, args=(a,))
            t2 = threading.Thread(target=bot.handle_business_message, args=(b,))
            t1.start(); t2.start(); t1.join(); t2.join()
            for _ in range(80):
                if ("biz", 99) in bot.muted and any("отразил" in s[1] for s in sent):
                    break
                time.sleep(0.05)
        finally:
            bot.play_frames = real_frames
        assert ("biz", 99) in bot.muted and ("biz", 77) not in bot.muted
        assert any("отразил" in s[1] for s in sent)
        # 2) replying to a deleted message (no author) must not self-nuke anyone,
        # and an owner's nuke on himself never mutes/deletes his texts
        assert bot.nuke_target(10, 77, "Me", {"reply_to_message": {"message_id": 5}}) == (None, None)
        bot.muted.clear(); bot.shield_muted.clear()
        bot.play_nuke(10, 77, "Me", None, None, mins=5, business="c")
        assert ("biz", 77) not in bot.muted and not bot.muted
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 3,
             "from": {"id": 77, "first_name": "Me"}, "text": "/nuke"})
        for _ in range(40):
            time.sleep(0.05)
            if any("не замутить" in s[1] for s in sent):
                break
        assert ("biz", 77) not in bot.muted
        api_calls.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 4,
             "from": {"id": 77, "first_name": "Me"}, "text": "мой текст"})
        assert not any(m == "deleteBusinessMessages" for m, _ in api_calls)

        # 3) ban in a conversation: forever by default, deletes messages even
        # if the contact deletes the chat and starts a new one (new chat id)
        bot.muted.clear(); bot.banned.clear(); bot.shield_muted.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 1,
             "from": {"id": 77, "first_name": "Me"}, "text": "/ban",
             "reply_to_message": {"from": {"id": 99, "first_name": "Bob"}}})
        assert ("biz", 99) in bot.banned and bot.banned[("biz", 99)] == 0
        api_calls.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 777}, "message_id": 5,
             "from": {"id": 99, "first_name": "Bob"}, "text": "привет из нового чата"})
        assert any(m == "deleteBusinessMessages" for m, _ in api_calls)
        # "even in the bot": a private chat with the bot is a separate key space
        api_calls.clear()
        bot.handle_message({"chat": {"id": 99, "type": "private"}, "message_id": 7,
                            "from": {"id": 99, "first_name": "Bob"}, "text": "/ping"})
        assert not any(m == "deleteMessage" for m, _ in api_calls)
        # banned user cannot write in a business chat either
        api_calls.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 6,
             "from": {"id": 99, "first_name": "Bob"}, "text": "ещё пишу"})
        assert any(m == "deleteBusinessMessages" for m, _ in api_calls)
        # a contact cannot unban himself
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 7,
             "from": {"id": 99, "first_name": "Bob"}, "text": "/unban@MySuperGame2026_bot"})
        assert ("biz", 99) in bot.banned
        # owner unbans by reply
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 8,
             "from": {"id": 77, "first_name": "Me"}, "text": "/unban",
             "reply_to_message": {"from": {"id": 99, "first_name": "Bob"}}})
        assert ("biz", 99) not in bot.banned
        # timed ban: "2ч" and automatic expiry
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 9,
             "from": {"id": 77, "first_name": "Me"}, "text": "/ban 2ч",
             "reply_to_message": {"from": {"id": 88, "first_name": "Tim"}}})
        assert ("biz", 88) in bot.banned and bot.banned[("biz", 88)] - time.time() > 7000
        bot.banned[("biz", 88)] = time.time() - 5
        api_calls.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 10,
             "from": {"id": 88, "first_name": "Tim"}, "text": "снова я"})
        assert ("biz", 88) not in bot.banned
        assert not any(m == "deleteBusinessMessages" for m, _ in api_calls)
        # contact tries /бан on the owner -> reflects (owner never banned/muted)
        bot.muted.clear(); bot.shield_muted.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 30}, "message_id": 11,
             "from": {"id": 88, "first_name": "Tim"}, "text": "/бан",
             "reply_to_message": {"from": {"id": 77, "first_name": "Me"}}})
        assert ("biz", 88) in bot.muted and ("biz", 77) not in bot.banned
        # unban button in a conversation
        bot.banned[("biz", 99)] = 0
        bot.handle_callback({"id": "cb", "data": "unban:99", "business_connection_id": "c",
                              "from": {"id": 77, "first_name": "Me"},
                              "message": {"message_id": 9, "chat": {"id": 30, "type": "private"}}})
        assert ("biz", 99) not in bot.banned
        # 4) mutes do not leak between the automation chat and the bot private chat
        bot.muted.clear(); bot.banned.clear(); bot.shield_muted.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 12,
             "from": {"id": 77, "first_name": "Me"}, "text": "/mute 1ч",
             "reply_to_message": {"from": {"id": 99, "first_name": "Bob"}}})
        assert ("biz", 99) in bot.muted
        api_calls.clear()
        bot.handle_message({"chat": {"id": 99, "type": "private"}, "message_id": 13,
                            "from": {"id": 99, "first_name": "Bob"}, "text": "привет"})
        assert not any(m == "deleteMessage" for m, _ in api_calls)
        # 5) the owner can always write to the bot (stale self-mute is lifted)
        bot.muted[(8847753379, 8847753379)] = time.time() + 600
        api_calls.clear()
        bot.handle_message({"chat": {"id": 8847753379, "type": "private"}, "message_id": 14,
                            "from": {"id": 8847753379, "first_name": "Owner"}, "text": "/ping"})
        assert not any(m == "deleteMessage" for m, _ in api_calls)
        assert (8847753379, 8847753379) not in bot.muted

        # 6) group /ban: forever (no until_date), timed (until_date), /unban, shield
        bot.muted.clear(); bot.banned.clear(); bot.shield_muted.clear()
        api_calls.clear()
        bot.handle_tool_command("ban", "", "/ban",
                                 {"reply_to_message": {"from": {"id": 55, "first_name": "Vic"}}},
                                 -9, 5, "Admin", False)
        bcalls = [p for m, p in api_calls if m == "banChatMember"]
        assert bcalls and bcalls[-1]["user_id"] == 55 and "until_date" not in bcalls[-1]
        assert (-9, 55) in bot.banned and bot.banned[(-9, 55)] == 0
        api_calls.clear()
        bot.handle_tool_command("ban", "2ч", "/ban 2ч",
                                 {"reply_to_message": {"from": {"id": 56, "first_name": "Tim"}}},
                                 -9, 5, "Admin", False)
        bc = [p for m, p in api_calls if m == "banChatMember"][-1]
        assert bc["user_id"] == 56 and bc["until_date"] - time.time() > 7000
        assert (-9, 56) in bot.banned
        api_calls.clear()
        bot.handle_tool_command("unban", "", "/unban",
                                 {"reply_to_message": {"from": {"id": 56, "first_name": "Tim"}}},
                                 -9, 5, "Admin", False)
        assert any(m == "unbanChatMember" and p.get("user_id") == 56 for m, p in api_calls)
        assert (-9, 56) not in bot.banned
        # non-admin cannot ban
        real_admin = bot.is_chat_admin
        bot.is_chat_admin = lambda chat_id, uid: False
        api_calls.clear()
        bot.handle_tool_command("ban", "", "/ban",
                                 {"reply_to_message": {"from": {"id": 57, "first_name": "Eve"}}},
                                 -9, 66, "Stranger", False)
        bot.is_chat_admin = real_admin
        assert not any(m == "banChatMember" for m, _ in api_calls)
        # attempt to ban the owner reflects onto the attacker
        bot.muted.clear(); bot.shield_muted.clear(); api_calls.clear()
        bot.handle_tool_command("ban", "", "/ban",
                                 {"reply_to_message": {"from": {"id": 8847753379, "first_name": "Owner"}}},
                                 -9, 66, "Stranger", False)
        assert (-9, 66) in bot.muted and not any(m == "banChatMember" for m, _ in api_calls)
        # unban button in a group
        bot.banned[(-9, 58)] = 0
        api_calls.clear()
        bot.handle_callback({"id": "cb", "data": "unban:58", "from": {"id": 5, "first_name": "Admin"},
                              "message": {"message_id": 10, "chat": {"id": -9, "type": "supergroup"}}})
        assert (-9, 58) not in bot.banned and any(m == "unbanChatMember" for m, _ in api_calls)
        # 7) persistence of bans (forever = 0 + timed), owner is never restored as banned
        old_bp = bot.BANNED_PATH
        bot.BANNED_PATH = tempfile.mktemp(suffix="banned.json")
        try:
            bot.banned.clear()
            bot.banned[("biz", 99)] = 0
            bot.banned[(-5, 7)] = time.time() + 600
            bot.banned[(-5, 8847753379)] = 0
            bot.save_banned()
            bot.banned.clear()
            bot.load_banned()
            assert bot.banned[("biz", 99)] == 0 and (-5, 7) in bot.banned
            assert (-5, 8847753379) not in bot.banned
        finally:
            bot.BANNED_PATH = old_bp
    finally:
        (bot.api_call, bot.send_message, bot.edit_message, bot.is_chat_admin,
         bot.play_frames, bot.answer_callback, bot.business_owner, bot.BOT_ID, bot.DEV_ID) = orig
        for t in list(bot.lockdown_timers.values()):
            t.cancel()
        bot.lockdown_timers.clear()
        bot.lockdown_state.clear()
        bot.mod_log.clear()
        bot.muted.clear()
        bot.banned.clear()
        bot.shield_muted.clear()
        bot.punish_targets.clear()


def test_punish_and_kick():
    # /punish panel + its buttons in a group and in a chat-automation conversation
    orig = (bot.api_call, bot.send_message, bot.is_chat_admin, bot.play_frames,
            bot.answer_callback, bot.business_owner, bot.BOT_ID, bot.DEV_ID)
    sent, api_calls, answers = [], [], []
    bot.BOT_ID = 999
    bot.DEV_ID = 8847753379
    bot.business_owner = lambda conn: 77
    bot.api_call = lambda m, p=None, timeout=35: (
        api_calls.append((m, p or {})) or
        ({"status": "administrator", "can_restrict_members": True,
          "can_delete_messages": True}
         if m == "getChatMember" and (p or {}).get("user_id") == 999 else
         ({"status": "member"} if m == "getChatMember" else True)))
    bot.send_message = lambda chat_id, text, kb=None, business=None: sent.append((text, kb)) or True
    bot.is_chat_admin = lambda chat_id, uid: True
    bot.play_frames = lambda *a, **k: True
    bot.answer_callback = lambda cb_id, text=None, alert=False: answers.append(text) or True
    bot.muted.clear()
    bot.shield_muted.clear()
    bot.mod_log.clear()
    bot.punish_targets.clear()
    try:
        # /punish as a reply in a group: buttons for all actions
        assert bot.handle_tool_command(
            "punish", "", "/punish",
            {"reply_to_message": {"from": {"id": 55, "first_name": "Vic"}}},
            -9, 5, "Admin", False)
        panel = sent[-1][1]
        data = [b["callback_data"] for row in panel["inline_keyboard"] for b in row]
        assert "pun:m10:55" in data and "pun:m60:55" in data and "pun:m1440:55" in data
        assert "pun:hole:55" in data and "pun:nuke:55" in data
        assert "pun:kick:55" in data and "pun:un:55" in data
        # mute 1 hour via button
        bot.handle_callback({"id": "cb", "data": "pun:m60:55",
                              "from": {"id": 5, "first_name": "Admin"},
                              "message": {"message_id": 8, "chat": {"id": -9, "type": "supergroup"}}})
        assert (-9, 55) in bot.muted and bot.muted[(-9, 55)] - time.time() > 3500
        assert any(m == "restrictChatMember" and p.get("user_id") == 55 for m, p in api_calls)
        # unmute via button
        bot.handle_callback({"id": "cb", "data": "pun:un:55",
                              "from": {"id": 5, "first_name": "Admin"},
                              "message": {"message_id": 8, "chat": {"id": -9, "type": "supergroup"}}})
        assert (-9, 55) not in bot.muted
        # kick issues ban + unban
        api_calls.clear()
        bot.handle_callback({"id": "cb", "data": "pun:kick:55",
                              "from": {"id": 5, "first_name": "Admin"},
                              "message": {"message_id": 8, "chat": {"id": -9, "type": "supergroup"}}})
        assert any(m == "banChatMember" for m, _ in api_calls)
        assert any(m == "unbanChatMember" for m, _ in api_calls)
        # non-admin cannot press punish buttons
        answers.clear()
        bot.is_chat_admin = lambda chat_id, uid: False
        bot.handle_callback({"id": "cb", "data": "pun:m10:55",
                              "from": {"id": 66, "first_name": "Stranger"},
                              "message": {"message_id": 8, "chat": {"id": -9, "type": "supergroup"}}})
        assert any("Только админ" in str(a) for a in answers)
        bot.is_chat_admin = lambda chat_id, uid: True
        # nuke button: target gets supermuted after the animation
        bot.muted.clear()
        bot.handle_callback({"id": "cb", "data": "pun:nuke:55",
                              "from": {"id": 5, "first_name": "Admin"},
                              "message": {"message_id": 8, "chat": {"id": -9, "type": "supergroup"}}})
        for _ in range(80):
            if (-9, 55) in bot.muted:
                break
            time.sleep(0.05)
        assert (-9, 55) in bot.muted
        bot.muted.clear()
        # /kick command as a reply: ban + immediate unban, logged
        bot.mod_log.pop(-9, None)
        api_calls.clear()
        bot.handle_tool_command("kick", "", "/kick",
                                 {"reply_to_message": {"from": {"id": 56, "first_name": "Kick"}}},
                                 -9, 5, "Admin", False)
        assert sum(1 for m, _ in api_calls if m == "banChatMember") == 1
        assert sum(1 for m, _ in api_calls if m == "unbanChatMember") == 1
        assert any("Кик" in t for _, t in bot.mod_log[-9])
        # business chat: owner /punish reply -> buttons without kick; buttons work
        sent.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 20}, "message_id": 1,
             "from": {"id": 77, "first_name": "Me"}, "text": "/punish",
             "reply_to_message": {"from": {"id": 99, "first_name": "Bob"}}})
        bpanel = sent[-1][1]
        bdata = [b["callback_data"] for row in bpanel["inline_keyboard"] for b in row]
        assert "pun:m10:99" in bdata and "pun:hole:99" in bdata and "pun:kick:99" not in bdata
        bot.handle_callback({"id": "cb", "data": "pun:m10:99", "business_connection_id": "c",
                              "from": {"id": 77, "first_name": "Me"},
                              "message": {"message_id": 9, "chat": {"id": 20, "type": "private"}}})
        assert ("biz", 99) in bot.muted
        assert any("Мут: Bob на 10 мин" in t for _, t in bot.mod_log[20])
        # a non-owner pressing the buttons is refused
        answers.clear()
        bot.muted.pop(("biz", 99), None)
        bot.handle_callback({"id": "cb", "data": "pun:m10:99", "business_connection_id": "c",
                              "from": {"id": 99, "first_name": "Bob"},
                              "message": {"message_id": 9, "chat": {"id": 20, "type": "private"}}})
        assert ("biz", 99) not in bot.muted and any("владелец" in str(a) for a in answers)
        # trying to punish the owner in a group reflects onto the attacker
        bot.muted.clear()
        bot.shield_muted.clear()
        bot.handle_tool_command(
            "punish", "", "/punish",
            {"reply_to_message": {"from": {"id": 8847753379, "first_name": "Owner"}}},
            -9, 66, "Stranger", False)
        assert (-9, 66) in bot.muted
        # tools button points at the punish panel help
        sent.clear()
        bot.handle_callback({"id": "cb", "data": "tool:punish",
                              "from": {"id": 5, "first_name": "Admin"},
                              "message": {"message_id": 10, "chat": {"id": -9, "type": "supergroup"}}})
        assert sent and "/punish" in sent[-1][0]
    finally:
        (bot.api_call, bot.send_message, bot.is_chat_admin, bot.play_frames,
         bot.answer_callback, bot.business_owner, bot.BOT_ID, bot.DEV_ID) = orig
        for t in list(bot.lockdown_timers.values()):
            t.cancel()
        bot.lockdown_timers.clear()
        bot.lockdown_state.clear()
        bot.mod_log.clear()
        bot.muted.clear()
        bot.shield_muted.clear()
        bot.punish_targets.clear()


def test_big_additions():
    # 2048 sliding/merging
    board = [[2, 2, 0, 0], [0, 0, 0, 0], [4, 0, 4, 0], [0, 0, 0, 0]]
    nb, gained, moved = bot.move2048(board, "left")
    assert moved and nb[0] == [4, 0, 0, 0] and nb[2] == [8, 0, 0, 0] and gained == 12
    # hangman + mines prepare/render
    s = bot.make_session(1, "hangman", 1, "Ann")
    bot.prepare_game(s)
    assert s["hg_word"] in bot.HANGMAN_WORDS and "Виселица" in bot.render_hangman(s)
    s2 = bot.make_session(2, "mines", 1, "Ann")
    bot.prepare_game(s2)
    assert len(s2["ms_mines"]) == 5 and "Сапёр" in bot.render_mines(s2)
    # opened cell shows an emoji digit, not a plain number
    s2["ms_opened"] = {(0, 0)}
    face = bot.ms_cell_face(s2, 0, 0) if (0, 0) not in s2["ms_mines"] else None
    if face is not None:
        assert face in bot.DIGIT_EMOJI or face == "⬜"
    assert len(bot.DIGIT_EMOJI) == 10 and bot.DIGIT_EMOJI[3] == "3️⃣"
    kb_rows = bot.mines_keyboard(s2)["inline_keyboard"]
    assert any(b["text"] in bot.DIGIT_EMOJI or b["text"] in ("💥", "💣", "⬜", "⬛")
               for r in kb_rows for b in r)
    # XP + achievements + top
    bot.xp_map[42] = 90
    bot.user_names[42] = "Tester"
    earned = bot.award_xp(1, 42, "Tester", 20, win=True)
    assert bot.xp_map[42] == 110 and any("100 XP" in e for e in earned)
    assert "Tester" in bot.top_text()
    # daily bonus once per day
    bot.last_daily[43] = time.time()
    assert "уже получен" in bot.daily_reply(1, 43, "Ann")
    bot.last_daily[43] = time.time() - 90000
    assert "+50 XP" in bot.daily_reply(1, 43, "Ann")
    # guess-the-number
    bot.guess_state[(1, 9)] = {"secret": 50, "tries": 0}
    assert "больше" in bot.guess_try(1, 9, 25)
    assert "Угадал" in bot.guess_try(1, 9, 50)
    assert (1, 9) not in bot.guess_state
    # triggers
    bot.triggers[9] = {"привет": "и тебе привет"}
    bot.trigger_last[9] = 0
    assert bot.trigger_reply(9, "ну привет всем") == "и тебе привет"
    assert bot.trigger_reply(9, "привет") is None  # throttled
    bot.triggers.pop(9)
    # meme / ascii art (needs Pillow; skipped where unavailable)
    try:
        from PIL import Image
    except ImportError:
        return
    import io
    img = Image.new("RGB", (160, 120), (200, 30, 30))
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    art = bot.photo_to_ascii(buf.getvalue(), width=20)
    assert len(art.splitlines()) >= 5
    meme = bot.make_meme(buf.getvalue(), "верх", "низ")
    assert meme[:2] == b"\xff\xd8"


def test_button_mode():
    bot.DEV_ID = None
    plain = str(bot.main_reply_keyboard(9))
    assert "Разработчик" not in plain
    bot.DEV_ID = 1
    assert "Разработчик" in str(bot.main_reply_keyboard(1))
    sent = []
    orig = bot.send_message
    bot.send_message = lambda chat_id, text, kb=None, business=None: sent.append((text, kb)) or True
    try:
        bot.handle_tool_command("buttons", "on", "/buttons", {"chat": {"id": 5}}, 5, 1, "Dev", True)
        assert (5, 1) in bot.button_mode
        assert sent[-1][1].get("is_persistent") is True
        sent.clear()
        assert bot.handle_button_text(bot.BTN_DEV, 5, 1, "Dev")   # dev panel opens
        assert sent and "Режим разработчика" in sent[0][0]
        sent.clear()
        assert bot.handle_button_text(bot.BTN_GAMES, 5, 1, "Dev")
        assert sent and "Выбери игру" in sent[0][0]
        sent.clear()
        assert bot.handle_button_text(bot.BTN_DEV, 5, 9, "Stranger")  # not a developer: nothing
        assert not sent
        assert bot.handle_button_text(bot.BTN_OFF, 5, 1, "Dev")
        assert (5, 1) not in bot.button_mode
        assert sent[-1][1] == {"remove_keyboard": True}
    finally:
        bot.send_message = orig
        bot.button_mode.discard((5, 1))
        bot.DEV_ID = None


def test_audio_shakal():
    rates = [bot.audio_params(l)[0] for l in (1, 2, 3, 4, 5, 6)]
    assert rates == sorted(rates, reverse=True)
    assert "lowpass=" in bot.audio_shakal_filter(3) and "aresample=8000" in bot.audio_shakal_filter(3)
    assert "asetrate=" in bot.audio_shakal_filter(6)
    voice_msg = {"voice": {"file_id": "v1", "file_size": 100}}
    assert bot.message_audio(voice_msg)["file_id"] == "v1"
    doc_msg = {"document": {"file_id": "d1", "mime_type": "audio/mpeg", "file_name": "a.mp3"}}
    assert bot.message_audio(doc_msg)["file_id"] == "d1"
    # interactive: /shakaaudio -> send voice -> pick level by button
    bot.pending_audio.clear()
    bot.recent_audio.clear()
    processed = []
    orig_send, orig_proc = bot.send_message, bot.process_audio_shakal
    bot.send_message = lambda chat_id, text, kb=None, business=None: True
    bot.process_audio_shakal = lambda *a, **k: processed.append((a, k)) or True
    try:
        bot.handle_message({"message_id": 1, "chat": {"id": 5, "type": "private"},
                            "from": {"id": 1, "first_name": "Ann"}, "text": "/shakaaudio"})
        assert 5 in bot.pending_audio and bot.pending_audio[5]["media"] is None
        bot.handle_message({"message_id": 2, "chat": {"id": 5, "type": "private"},
                            "from": {"id": 1, "first_name": "Ann"},
                            "voice": {"file_id": "voice9", "file_size": 1000}})
        assert bot.pending_audio[5]["media"]["file_id"] == "voice9"
        bot.handle_callback({"id": "cb", "data": "audiolvl:6", "from": {"id": 1, "first_name": "Ann"},
                             "message": {"message_id": 3, "chat": {"id": 5, "type": "private"}}})
        time.sleep(0.3)
    finally:
        bot.send_message, bot.process_audio_shakal = orig_send, orig_proc
    assert processed and processed[0][0][1]["file_id"] == "voice9" and processed[0][0][2] == 6
    bot.pending_audio.clear()
    bot.recent_audio.clear()


def test_photo_media():
    # a photo sent "as file" arrives as a document, not a photo message
    msg = {"reply_to_message": {"document": {"file_id": "img1", "mime_type": "image/png",
                                              "file_name": "spongebob.png"}}}
    assert bot.find_media(msg, 5, want_photo=True)["file_id"] == "img1"
    # status is shown immediately, even when no photo can be found
    bot.recent_photo.clear()
    bot.recent_media.clear()
    sent, edits = [], []
    orig_s, orig_e = bot.send_message, bot.edit_message
    bot.send_message = lambda chat_id, text, kb=None, business=None: sent.append(text) or {"message_id": 9}
    bot.edit_message = lambda chat_id, mid, text, kb=None, business=None: edits.append(text) or True
    try:
        bot.process_media_transform(5, {}, "shakalimg", "3")
    finally:
        bot.send_message, bot.edit_message = orig_s, orig_e
    assert sent and "Обрабатываю" in sent[0]
    assert edits and "Не вижу фото" in edits[0]


def test_shakalimg_buttons():
    # separate menu buttons per shakal kind + level buttons for the photo flow
    menu = str(bot.effects_keyboard())
    assert "shakalmenu" in menu and "shakalimgmenu" in menu and "audiomenu" in menu
    assert "shakalimg_lvl:10" in str(bot.shakalimg_keyboard())
    bot.pending_shakalimg.clear()
    bot.recent_photo.pop(5, None)
    calls = []
    sent = []
    orig_s, orig_p = bot.send_message, bot.process_media_transform
    bot.send_message = lambda chat_id, text, kb=None, business=None: sent.append((text, kb)) or True
    bot.process_media_transform = lambda *a, **k: calls.append(a) or True
    try:
        # /shakalimg replying to a photo, no number -> level buttons, no processing yet
        photo_msg = {"reply_to_message": {"photo": [{"file_id": "p1"}]}}
        bot.start_shakalimg_command(5, photo_msg, "")
        assert any("Выбери уровень" in t and kb is not None and "shakalimg_lvl:7" in str(kb)
                   for t, kb in sent)
        assert not calls
        # /shakalimg first, then the photo arrives -> buttons appear
        bot.pending_shakalimg.clear()
        sent.clear()
        bot.start_shakalimg_command(5, {}, "")
        assert any("Пришли фото" in t for t, kb in sent)
        assert bot.take_shakal_photo(5, {"photo": [{"file_id": "p2"}]})
        assert any("Выбери уровень" in t for t, kb in sent)
        assert bot.pending_shakalimg[5]["media"]["file_id"] == "p2"
        # a number right away skips the buttons and launches level 10
        bot.pending_shakalimg.clear()
        calls.clear()
        bot.start_shakalimg_command(5, photo_msg, "10")
        for _ in range(40):
            if calls:
                break
            time.sleep(0.05)
        assert calls and calls[0][2] == "shakalimg" and calls[0][3] == "10"
        assert bot.pending_shakalimg[5]["started"] is True
        # no re-trigger while started
        assert not bot.take_shakal_photo(5, {"photo": [{"file_id": "p3"}]})
    finally:
        bot.send_message, bot.process_media_transform = orig_s, orig_p
        bot.pending_shakalimg.pop(5, None)
        bot.recent_photo.pop(5, None)


def test_slideshow():
    args = bot.slideshow_args("ffmpeg", ["a.jpg", "b.jpg"], "voice.mp3", "out.mp4", 2.5)
    joined = " ".join(args)
    assert "concat=n=2" in joined and "-map" in joined and "2:a" in args
    # mixed photo + video: video is trimmed/padded, photo loops
    assert bot.media_is_video({"duration": 3}) and not bot.media_is_video({"file_id": "p"})
    args2 = bot.slideshow_args("ffmpeg", ["a.jpg", "b.mp4"], "voice.mp3", "out.mp4", 2.5,
                               kinds=[False, True])
    assert args2.count("-loop") == 0 and "tpad=stop_mode=clone" in " ".join(args2)
    assert "zoompan=" in " ".join(args2)  # photo scenes move (Ken Burns)
    assert bot.parse_ffmpeg_duration("Duration: 00:01:23.45") == 83.45
    # interactive: /slideshow -> photo -> narration text -> process
    bot.pending_slideshow.clear()
    bot.recent_photo.clear()
    bot.recent_media.clear()
    processed = []
    orig_send, orig_proc = bot.send_message, bot.process_slideshow
    bot.send_message = lambda chat_id, text, kb=None, business=None: True
    bot.process_slideshow = lambda *a, **k: processed.append((a, k)) or True
    try:
        bot.handle_message({"message_id": 1, "chat": {"id": 5, "type": "private"},
                            "from": {"id": 1, "first_name": "Ann"}, "text": "/slideshow"})
        assert 5 in bot.pending_slideshow and not bot.pending_slideshow[5]["photos"]
        bot.handle_message({"message_id": 2, "chat": {"id": 5, "type": "private"},
                            "from": {"id": 1, "first_name": "Ann"},
                            "photo": [{"file_id": "ph1"}]})
        assert bot.pending_slideshow[5]["photos"][0]["file_id"] == "ph1"
        bot.handle_message({"message_id": 3, "chat": {"id": 5, "type": "private"},
                            "from": {"id": 1, "first_name": "Ann"}, "text": "Мой рассказ"})
        time.sleep(0.3)
        assert not processed  # now waiting for the voice choice button
        bot.handle_callback({"id": "cb", "data": "slvoice:spongebob", "from": {"id": 1, "first_name": "Ann"},
                             "message": {"message_id": 4, "chat": {"id": 5, "type": "private"}}})
        time.sleep(0.3)
    finally:
        bot.send_message, bot.process_slideshow = orig_send, orig_proc
    assert processed and processed[0][0][2] == "Мой рассказ"
    assert processed[0][1].get("voice") == "spongebob"
    bot.pending_slideshow.clear()


def test_ai_video_and_animate():
    scenes = bot.ai_video_scenes("Спанч Боб в бункере. Он смеётся!")
    assert len(scenes) == 2 and "Спанч Боб в бункере" in scenes[0]
    assert len(bot.ai_video_scenes("Кот в космосе")) == 3
    assert bot.split_video_prompt("кот бежит | Кот бежит быстро") == ("кот бежит", "Кот бежит быстро")
    assert bot.split_video_prompt("просто кот") == ("просто кот", None)
    # real generators: Agnes (free Flash) and Zhipu CogVideoX-Flash, on mocked HTTP
    orig_http, orig_dl, orig_sleep = bot._http_json, bot._download_url, bot.time.sleep
    old_agnes, old_zhipu = os.environ.get("AGNES_API_KEY"), os.environ.get("ZHIPU_API_KEY")
    bot.time.sleep = lambda *a, **k: None
    try:
        os.environ["AGNES_API_KEY"] = "test-key"
        os.environ.pop("ZHIPU_API_KEY", None)
        calls = []

        def fake_agnes(method, url, payload=None, key=None, timeout=60):
            calls.append((method, url, payload))
            if method == "POST":
                return {"video_id": "v123"}
            return {"status": "completed", "url": "https://example.com/v.mp4"}

        bot._http_json = fake_agnes
        bot._download_url = lambda url, path, timeout=180: True
        assert bot.generate_real_video("кот бежит", "/tmp/x.mp4")
        # queue-full on create: bot waits and retries instead of failing
        import io as _io
        import urllib.error as _ue
        tries = {"n": 0}

        def flaky_agnes(method, url, payload=None, key=None, timeout=60):
            if method == "POST":
                tries["n"] += 1
                if tries["n"] < 3:
                    raise _ue.HTTPError(url, 503, "full", {}, _io.BytesIO(b'{"code":"video_queue_full"}'))
                return {"video_id": "v9"}
            return {"status": "completed", "url": "https://example.com/v.mp4"}

        bot._http_json = flaky_agnes
        assert bot._agnes_video("кот бежит", "/tmp/x.mp4")
        assert tries["n"] == 3
        assert calls[0][2]["model"] == "agnes-video-2.5-flash" and calls[0][2]["size"] == "720P"
        os.environ.pop("AGNES_API_KEY", None)
        os.environ["ZHIPU_API_KEY"] = "test-key"
        calls.clear()

        def fake_zhipu(method, url, payload=None, key=None, timeout=60):
            calls.append((method, url, payload))
            if method == "POST":
                return {"id": "t1"}
            return {"data": {"task_status": "SUCCEED",
                             "video_result": [{"url": "https://example.com/z.mp4"}]}}

        bot._http_json = fake_zhipu
        assert bot.generate_real_video("кот бежит", "/tmp/x.mp4")
        assert calls[0][2]["model"] == "cogvideox-flash"
        # with both keys set, Zhipu is tried first
        os.environ["AGNES_API_KEY"] = "test-key"
        calls.clear()
        assert bot.generate_real_video("кот бежит", "/tmp/x.mp4")
        assert calls[0][2]["model"] == "cogvideox-flash"
        # Replicate (MiniMax/Hailuo) provider
        os.environ.pop("ZHIPU_API_KEY", None)
        os.environ["REPLICATE_API_TOKEN"] = "r8_test"
        calls.clear()

        def fake_replicate(method, url, payload=None, key=None, timeout=60, extra_headers=None):
            calls.append((method, url, payload))
            if method == "POST":
                return {"id": "pred1", "status": "starting",
                        "urls": {"get": "https://api.replicate.com/v1/predictions/pred1"}}
            return {"status": "succeeded", "output": ["https://example.com/r.mp4"]}

        bot._http_json = fake_replicate
        assert bot.generate_real_video("кот бежит", "/tmp/x.mp4")
        assert calls[0][1].endswith("/models/minimax/video-01/predictions")
        assert calls[0][2]["input"]["prompt"] == "кот бежит"
        # a character photo becomes the first frame (image-to-video)
        import tempfile as _tf3
        photo = _tf3.mktemp(suffix=".jpg")
        open(photo, "wb").write(b"\xff\xd8\xff\xe0fakejpeg")
        calls.clear()
        assert bot.generate_real_video("Гарри Поттер летит на метле", "/tmp/x.mp4", image_path=photo)
        assert calls[0][2]["input"]["first_frame_image"].startswith("data:image/jpeg;base64,")
        os.environ.pop("REPLICATE_API_TOKEN", None)
        # Zhipu image-to-video uses image_url with base64
        os.environ["ZHIPU_API_KEY"] = "test-key"
        bot._http_json = fake_zhipu
        calls.clear()
        assert bot.generate_real_video("Гарри Поттер летит на метле", "/tmp/x.mp4", image_path=photo)
        assert "image_url" in calls[0][2] and calls[0][2]["model"] == "cogvideox-flash"
        os.environ.pop("ZHIPU_API_KEY", None)
    finally:
        bot._http_json, bot._download_url, bot.time.sleep = orig_http, orig_dl, orig_sleep
        os.environ.pop("AGNES_API_KEY", None)
        os.environ.pop("ZHIPU_API_KEY", None)
        if old_agnes:
            os.environ["AGNES_API_KEY"] = old_agnes
        if old_zhipu:
            os.environ["ZHIPU_API_KEY"] = old_zhipu
    args = bot.animate_args("ffmpeg", "in.jpg", "voice.mp3", "out.mp4", 4.0)
    joined = " ".join(args)
    assert "zoompan=" in joined and "fade=t=out" in joined and "1:a" in args
    # menu button -> next text message becomes the video prompt
    bot.pending_prompts.clear()
    bot.pending_prompts[5] = ("aivideo", time.time())
    calls = []
    orig = bot.process_ai_video
    bot.process_ai_video = lambda *a, **k: calls.append((a, k)) or True
    try:
        bot.handle_message({"message_id": 1, "chat": {"id": 5, "type": "private"},
                            "from": {"id": 1, "first_name": "Ann"},
                            "text": "Спанч Боб в бункере"})
        time.sleep(0.3)
    finally:
        bot.process_ai_video = orig
    assert calls and calls[0][0][2] == "Спанч Боб в бункере"
    bot.pending_prompts.clear()


def test_blocktext():
    out = bot.blocktext_render("ПРИВЕТ")
    assert "█" in out and len(out.splitlines()) == 5  # 5 glyph rows inside <pre>
    assert bot.text_effect("enchant", "Привет")[0][-1].endswith("✨")
    assert bot.text_effect("3dtext", "Привет")[0][-1] == "Привет"


def test_mcfont():
    import os as _os
    if not _os.path.exists(bot.MC_FONT_PATH):
        return
    try:
        data = bot.mcfont_gif("Привет", "#FFFF55")
    except ImportError:
        return  # Pillow missing in this env; Render installs it from requirements
    assert data and data[:6] == b"GIF89a"
    assert bot.mcfont_parse("red Кот") == ("#FF5555", "Кот")
    assert bot.mcfont_parse("Кот") == ("#FFFFFF", "Кот")


def test_spy_quest_convert():
    # Spyfall: exactly one spy, everyone else shares the location
    sess = bot.make_session(-100, "spyfall", 1, "A")
    for uid in (2, 3, 4):
        bot.add_player(sess, uid, "P%d" % uid)
    bot.prepare_game(sess)
    roles = sess["spy_roles"]
    assert sum(1 for r in roles.values() if r["spy"]) == 1
    assert len({r["loc"] for r in roles.values()}) == 1
    spy_uid = sess["spy_spy"]
    sess["spy_votes"] = {u: spy_uid for u in roles}
    bot.spy_resolve(sess)
    assert "Шпиона поймали" in sess["spy_result"] and sess["winner"]["id"] != spy_uid
    other = next(u for u in roles if u != spy_uid)
    sess["spy_votes"] = {u: other for u in roles}
    bot.spy_resolve(sess)
    assert "не пойман" in sess["spy_result"] and sess["winner"]["id"] == spy_uid
    assert "Моя роль" in str(bot.playing_keyboard(sess))
    # quest options parsing + one step with a mocked neural reply
    story, opts = bot.parse_quest_options("Ты в лесу.\nВарианты: Вперёд | Назад | Домой")
    assert story == "Ты в лесу." and opts == ["Вперёд", "Назад", "Домой"]
    orig_ai, orig_send, orig_edit = bot.ai_reply, bot.send_message, bot.edit_message
    edits = []
    bot.ai_reply = lambda prompt: "Ты вышел к реке.\nВарианты: Плыть | Идти вдоль берега"
    bot.send_message = lambda chat_id, text, kb=None, business=None: {"message_id": 7}
    bot.edit_message = lambda chat_id, mid, text, kb=None, business=None: edits.append((text, kb)) or True
    try:
        bot.process_quest_step(5, "", None, theme="лес")
    finally:
        bot.ai_reply, bot.send_message, bot.edit_message = orig_ai, orig_send, orig_edit
    assert bot.quest_state[5]["options"] == ["Плыть", "Идти вдоль берега"]
    assert edits and "к реке" in edits[0][0]
    bot.quest_state.pop(5)
    # currency conversion math + parsing
    assert bot.convert_amount(100, {"USD": 1, "KZT": 500}, "USD", "KZT") == 50000
    assert bot.parse_convert("/convert 100 USD KZT") == (100.0, "USD", "KZT")
    assert bot.parse_convert("/convert 50 EUR") == (50.0, "EUR", "KZT")
    assert "Ясно" in bot.WEATHER_CODES[0]


def test_geo360_page():
    assert "pannellum.viewer" in bot.GEO360_HTML
    for c in ("Франция", "Япония", "Германия", "Эстония"):
        assert c in bot.GEO360_HTML
    cbs = [b.get("callback_data") for row in bot.menu_keyboard()["inline_keyboard"] for b in row]
    assert "geostart" in cbs  # in-chat game from the menu button


def test_geo_chat_and_unmute_button():
    import io as _io
    import tempfile as _tf
    from PIL import Image
    # viewport crop wraps around the panorama edges
    pano = _tf.mktemp(suffix=".jpg")
    Image.new("RGB", (3600, 1800), (30, 120, 200)).save(pano, "JPEG")
    view = bot.geo_view_bytes(pano, 350)
    from PIL import Image as _Img
    assert _Img.open(_io.BytesIO(view)).size == (900, 600)
    # sending the current view attaches rotate + country buttons and tracks the message
    sent = []
    orig = (bot.ensure_geo_pano, bot.send_media_file, bot.delete_message)
    bot.ensure_geo_pano = lambda loc: pano
    bot.send_media_file = lambda chat_id, path, field, **k: sent.append(k) or 55
    bot.delete_message = lambda *a, **k: True
    bot.geo_state[(5, 1)] = {"order": [0, 1, 2, 3, 4], "round": 0, "score": 0,
                             "angle": 10, "hint_used": False, "msg_id": None}
    try:
        bot.geo_send_current(5, 1)
        assert bot.geo_state[(5, 1)]["msg_id"] == 55
        kb_text = str(sent[0].get("kb") or "")
        assert "geo_guess:Франция" in kb_text and "geo_rot:-45" in kb_text
        # guessing right advances the round and scores
        calls = []
        orig_send_now = bot.geo_send_current
        bot.geo_send_current = lambda *a, **k: calls.append((a, k)) or True
        try:
            bot.handle_callback({"id": "cb", "data": "geo_guess:Франция",
                                 "from": {"id": 1, "first_name": "Ann"},
                                 "message": {"message_id": 9, "chat": {"id": 5, "type": "private"}}})
            time.sleep(0.3)
        finally:
            bot.geo_send_current = orig_send_now
        assert bot.geo_state[(5, 1)]["score"] == 1000 and bot.geo_state[(5, 1)]["round"] == 1 and calls
    finally:
        bot.ensure_geo_pano, bot.send_media_file, bot.delete_message = orig
        bot.geo_state.pop((5, 1), None)
    # unmute button: only an admin/owner can lift the mute
    bot.muted[(5, 9)] = time.time() + 600
    orig_api, orig_admin, orig_edit = bot.api_call, bot.is_chat_admin, bot.edit_message
    bot.api_call = lambda *a, **k: True
    bot.is_chat_admin = lambda chat_id, uid: True
    bot.edit_message = lambda *a, **k: True
    try:
        bot.handle_callback({"id": "cb", "data": "unmute:9", "from": {"id": 1, "first_name": "Admin"},
                             "message": {"message_id": 3, "chat": {"id": 5, "type": "supergroup"}}})
    finally:
        bot.api_call, bot.is_chat_admin, bot.edit_message = orig_api, orig_admin, orig_edit
    assert (5, 9) not in bot.muted


def test_smerte():
    # ☠️ С.М.Е.Р.Т.: dotted/Russian aliases normalize to one canonical command
    for raw, want in [("/с.м.е.р.т", "smert"), ("смёрт", "smert"), ("/S_M_E_R_T", "smert"),
                      ("/С.М.Е.Р.Т", "smert"), ("С.М.Е.Р.Т", "smert"), ("/смёрт", "smert"),
                      ("/s.m.e.r.t@MySuperGame2026_bot", "smert"), ("/smerte", "smert"),
                      ("/мут", "mute"), ("/voice_spongebob", "voice_spongebob"), ("/mute", "mute")]:
        assert bot.normalize_cmd(raw) == want, raw
    bot.muted.clear()
    bot.shield_muted.clear()
    bot.smerte_chats.clear()
    bot.shield_disabled.clear()
    bot.autoantimute_disabled.clear()
    orig = (bot.api_call, bot.send_message, bot.is_chat_admin, bot.play_frames, bot.business_owner)
    sent = []
    bot.api_call = lambda *a, **k: {"status": "member"}
    bot.send_message = lambda chat_id, text, kb=None, business=None: sent.append(text) or True
    bot.is_chat_admin = lambda chat_id, uid: False
    bot.play_frames = lambda *a, **k: True
    old_dev = bot.DEV_ID
    try:
        bot.DEV_ID = 8847753379
        bot.business_owner = lambda conn: 77
        # owner activates ☠️ С.М.Е.Р.Т. in the conversation with dotted spelling:
        # shield + auto-antimute + restore on, his own mute entry lifted
        bot.shield_disabled.add(10)
        bot.autoantimute_disabled.add(10)
        bot.restore_mode[10] = False
        bot.muted[("biz", 77)] = int(time.time()) + 3600
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 1,
             "from": {"id": 77, "first_name": "Me"}, "text": "/с.м.е.р.т"})
        assert 10 in bot.smerte_chats and 10 not in bot.shield_disabled
        assert 10 not in bot.autoantimute_disabled and bot.restore_mode.get(10) is True
        assert ("biz", 77) not in bot.muted
        assert any("С.М.Е.Р.Т. АКТИВИРОВАН" in t for t in sent)
        # a contact cannot switch it off, but his mute attempt on the owner now
        # reflects with the boosted 30-minute counter-supermute
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 2,
             "from": {"id": 99, "first_name": "Bob"}, "text": "/s_m_e_r_t off@MySuperGame2026_bot"})
        assert 10 in bot.smerte_chats
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 3,
             "from": {"id": 99, "first_name": "Bob"}, "text": "/мут",
             "reply_to_message": {"from": {"id": 77, "first_name": "Me"}}})
        assert ("biz", 99) in bot.muted
        assert bot.muted[("biz", 99)] - time.time() > 25 * 60  # boosted while S.M.E.R.T. is on
        assert ("biz", 77) not in bot.muted
        # owner can switch it back off
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 4,
             "from": {"id": 77, "first_name": "Me"}, "text": "/smert off"})
        assert 10 not in bot.smerte_chats and 10 in bot.shield_disabled
        # bare word without slash (uppercase Russian) also activates in a conversation
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 11}, "message_id": 1,
             "from": {"id": 77, "first_name": "Me"}, "text": "С.М.Е.Р.Т"})
        assert 11 in bot.smerte_chats
        # full normal path: uppercase Russian /С.М.Е.Р.Т in a group, English in private
        bot.handle_message(
            {"chat": {"id": -12, "type": "supergroup"}, "message_id": 1,
             "from": {"id": 8847753379, "first_name": "Owner"}, "text": "/С.М.Е.Р.Т"})
        assert -12 in bot.smerte_chats
        bot.handle_message(
            {"chat": {"id": 8847753379, "type": "private"}, "message_id": 2,
             "from": {"id": 8847753379, "first_name": "Owner"}, "text": "/s_m_e_r_t"})
        assert 8847753379 in bot.smerte_chats
        # group: the developer activates even without admin rights; a stranger cannot
        assert bot.handle_tool_command("с.м.е.р.т", "", "/с.м.е.р.т", {}, -7, 8847753379, "Owner", False)
        assert -7 in bot.smerte_chats
        assert bot.handle_tool_command("smert", "", "/smert", {}, -8, 5, "Stranger", False)
        assert -8 not in bot.smerte_chats
    finally:
        (bot.api_call, bot.send_message, bot.is_chat_admin,
         bot.play_frames, bot.business_owner) = orig
        bot.DEV_ID = old_dev
        bot.smerte_chats.clear()
        bot.shield_disabled.discard(10)
        bot.autoantimute_disabled.discard(10)
        bot.restore_mode.pop(10, None)
        bot.restore_mode.pop(11, None)
        bot.muted.clear()
        bot.shield_muted.clear()


def test_auto_reply_nuke():
    # plain reply by the owner (no command) -> automatic nuke + supermute on the author
    bot.muted.clear()
    bot.shield_muted.clear()
    orig = (bot.api_call, bot.send_message, bot.play_frames, bot.business_owner)
    sent = []
    api_methods = []
    bot.api_call = lambda *a, **k: api_methods.append(a[0] if a else "") or {"status": "member"}
    bot.send_message = lambda chat_id, text, kb=None, business=None: sent.append(text) or True
    bot.play_frames = lambda *a, **k: True
    old_dev = bot.DEV_ID
    try:
        bot.DEV_ID = 8847753379
        bot.business_owner = lambda conn: 77
        bot.restore_mode[10] = True  # even with restore on, the nuke supermute sticks
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 1,
             "from": {"id": 77, "first_name": "Me"}, "text": "ответил тебе",
             "reply_to_message": {"from": {"id": 99, "first_name": "Bob", "username": "bob"},
                                  "text": "привет"}})
        for _ in range(60):
            if ("biz", 99) in bot.muted and any("СУПЕРМУТ" in t for t in sent):
                break
            time.sleep(0.05)
        assert ("biz", 99) in bot.muted and ("biz", 99) in bot.shield_muted
        assert any("СУПЕРМУТ" in t for t in sent)
        # the nuked contact's next messages get deleted despite restore mode
        api_methods.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 2,
             "from": {"id": 99, "first_name": "Bob"}, "text": "ещё пишу"})
        assert "deleteBusinessMessages" in api_methods
        # explicit /nuke reply also sticks in restore mode now
        bot.muted.pop(("biz", 99), None)
        bot.shield_muted.discard(("biz", 99))
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 3,
             "from": {"id": 77, "first_name": "Me"}, "text": "/nuke",
             "reply_to_message": {"from": {"id": 99, "first_name": "Bob"}, "text": "привет"}})
        for _ in range(60):
            if ("biz", 99) in bot.muted:
                break
            time.sleep(0.05)
        assert ("biz", 99) in bot.muted and ("biz", 99) in bot.shield_muted
        # contact replying to the owner triggers nothing; owner replying to
        # himself or to a bot triggers nothing either
        bot.muted.clear()
        bot.shield_muted.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 4,
             "from": {"id": 99, "first_name": "Bob"}, "text": "мой ответ",
             "reply_to_message": {"from": {"id": 77, "first_name": "Me"}, "text": "x"}})
        assert ("biz", 77) not in bot.muted
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 5,
             "from": {"id": 77, "first_name": "Me"}, "text": "сам себе",
             "reply_to_message": {"from": {"id": 77, "first_name": "Me"}, "text": "x"}})
        assert ("biz", 77) not in bot.muted
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 6,
             "from": {"id": 77, "first_name": "Me"}, "text": "боту",
             "reply_to_message": {"from": {"id": 555, "first_name": "Bot", "is_bot": True},
                                  "text": "x"}})
        assert ("biz", 555) not in bot.muted
        # group helper: developer's reply nukes the author; no re-trigger while muted
        assert bot.maybe_auto_reply_nuke(
            -5, 8847753379, "Owner",
            {"reply_to_message": {"from": {"id": 42, "first_name": "Vic", "username": "vic"}}})
        for _ in range(60):
            if (-5, 42) in bot.muted:
                break
            time.sleep(0.05)
        assert (-5, 42) in bot.muted
        assert not bot.maybe_auto_reply_nuke(
            -5, 8847753379, "Owner",
            {"reply_to_message": {"from": {"id": 42, "first_name": "Vic"}}})
    finally:
        (bot.api_call, bot.send_message, bot.play_frames, bot.business_owner) = orig
        bot.DEV_ID = old_dev
        bot.restore_mode.pop(10, None)
        bot.muted.clear()
        bot.shield_muted.clear()


def test_nuke_animation():
    frames = bot.nuke_frames()
    assert frames[0].startswith("☢️") and "БУМ" in frames[-1]
    assert any("☁️" in f for f in frames)
    assert len(frames) >= 20 and any("🚀" in f for f in frames)  # epic, multi-stage
    assert bot.ANIMATIONS["nuke"] is bot.nuke_frames
    # the supermute text uses the target's @nickname when they have one
    msg = {"from": {"id": 1, "first_name": "Me"},
           "reply_to_message": {"from": {"id": 2, "first_name": "Sense", "username": "SenseTheVR"}}}
    assert bot.nuke_target(5, 1, "Me", msg) == (2, "@SenseTheVR")
    # after the explosion the target (or the launcher) gets an automatic supermute
    bot.muted.clear()
    played, api_calls = [], []
    orig = (bot.play_frames, bot.api_call, bot.send_message)
    bot.play_frames = lambda *a, **k: played.append((a, k)) or True
    bot.api_call = lambda m, p=None, timeout=35: api_calls.append((m, p)) or {"status": "member"}
    bot.send_message = lambda *a, **k: True
    try:
        bot.play_nuke(-5, 1, "Ann", 2, "Bob", mins=10)
        assert played and (-5, 2) in bot.muted and bot.muted[(-5, 2)] > time.time()
        assert any(m == "restrictChatMember" for m, _ in api_calls)
        # self-nuke without a reply targets the launcher
        assert bot.nuke_target(-5, 7, "Ann", {}) == (7, "Ann")
        # admins cannot be nuked into a mute
        bot.api_call = lambda m, p=None, timeout=35: {"status": "administrator"}
        bot.muted.clear()
        assert bot.apply_supermute(-5, 3, "Boss", mins=10) is False
        assert (-5, 3) not in bot.muted
    finally:
        bot.play_frames, bot.api_call, bot.send_message = orig
        bot.muted.pop((-5, 2), None)
    # the supermute announcement uses the requested wording
    sent_texts = []
    orig2 = (bot.api_call, bot.send_message)
    bot.api_call = lambda *a, **k: {"status": "member"}
    bot.send_message = lambda chat_id, text, kb=None, business=None: sent_texts.append(text) or True
    try:
        bot.apply_supermute(-5, 2, "SenseTheVR", mins=10)
    finally:
        bot.api_call, bot.send_message = orig2
        bot.muted.pop((-5, 2), None)
    assert sent_texts and "нахуй мут на 10 мин после ядерки" in sent_texts[0]
    assert "Каждое сообщение удаляется" in sent_texts[0] and "взорвётся" in sent_texts[0]
    # in a conversation (business chat) a self-nuke super-mutes the owner too,
    # and his following messages get deleted; a contact cannot nuke the owner
    orig2 = (bot.play_frames, bot.api_call, bot.send_message, bot.business_owner)
    bot.play_frames = lambda *a, **k: True
    bot.business_owner = lambda conn: 77
    bot.send_message = lambda *a, **k: True
    bot.api_call = lambda *a, **k: api_calls.append(a[0]) or True
    try:
        bot.muted.clear()
        bot.play_nuke(10, 77, "Me", 77, "Me", mins=5, business="c")
        assert ("biz", 77) not in bot.muted  # the owner is never muted, even by himself
        api_calls.clear()
        bot.handle_business_message({"business_connection_id": "c", "chat": {"id": 10},
                                     "message_id": 3, "from": {"id": 77, "first_name": "Me"},
                                     "text": "привет"})
        assert "deleteBusinessMessages" not in api_calls  # owner's text is never deleted
        bot.muted.clear()
        bot.play_nuke(10, 99, "Bob", 77, "Me", mins=5, business="c")
        assert ("biz", 77) not in bot.muted and ("biz", 99) in bot.muted  # attack reflects
    finally:
        bot.play_frames, bot.api_call, bot.send_message, bot.business_owner = orig2
        bot.muted.pop(("biz", 77), None)


def test_owner_shield():
    bot.muted.clear()
    bot.shield_disabled.clear()
    orig = (bot.api_call, bot.send_message, bot.is_chat_admin, bot.play_frames)
    sent = []
    api_methods = []
    bot.api_call = lambda *a, **k: api_methods.append(a[0] if a else "") or {"status": "member"}
    bot.send_message = lambda chat_id, text, kb=None, business=None: sent.append(text) or True
    bot.is_chat_admin = lambda chat_id, uid: True
    bot.play_frames = lambda *a, **k: True
    old_dev, old_owner = bot.DEV_ID, bot.business_owner
    try:
        # group: an admin tries to mute the bot owner -> attacker gets supermuted instead
        bot.DEV_ID = 8847753379
        bot.handle_tool_command(
            "mute", "10", "/mute 10",
            {"reply_to_message": {"from": {"id": 8847753379, "first_name": "Owner"}}},
            -5, 5, "Admin", False)
        assert (-5, 5) in bot.muted and (-5, 8847753379) not in bot.muted
        # even a NON-admin trying to mute the owner gets reflected
        bot.muted.clear()
        real_admin_check = bot.is_chat_admin
        bot.is_chat_admin = lambda chat_id, uid: False
        try:
            bot.handle_tool_command(
                "mute", "10", "/mute 10",
                {"reply_to_message": {"from": {"id": 8847753379, "first_name": "Owner"}}},
                -5, 6, "Stranger", False)
        finally:
            bot.is_chat_admin = real_admin_check
        assert (-5, 6) in bot.muted and (-5, 8847753379) not in bot.muted
        bot.muted.pop((-5, 6), None)
        # business chat: a contact tries /mute@bot on the owner -> reflects onto the contact
        bot.business_owner = lambda conn: 77
        bot.muted.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 1,
             "from": {"id": 99, "first_name": "Bob"}, "text": "/mute@MySuperGame2026_bot",
             "reply_to_message": {"from": {"id": 77, "first_name": "Owner"}}})
        assert ("biz", 99) in bot.muted
        assert any("владение" in t for t in sent) and any("отразил атаку" in t for t in sent)
        # plain /mute (no @bot) from a contact also reflects — even with restore
        # mode on, the shield supermute on the attacker still deletes his messages
        bot.muted.clear()
        bot.shield_muted.clear()
        bot.restore_mode[10] = True
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 5,
             "from": {"id": 99, "first_name": "Bob"}, "text": "/mute",
             "reply_to_message": {"from": {"id": 77, "first_name": "Owner"}}})
        assert ("biz", 99) in bot.muted and ("biz", 99) in bot.shield_muted
        api_methods.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 6,
             "from": {"id": 99, "first_name": "Bob"}, "text": "ещё пишу"})
        assert "deleteBusinessMessages" in api_methods
        bot.restore_mode.pop(10, None)
        bot.shield_muted.clear()
        # nuke onto the owner reflects too
        bot.muted.clear()
        bot.play_nuke(10, 99, "Bob", 77, "Owner", mins=10, business="c")
        assert ("biz", 99) in bot.muted and ("biz", 77) not in bot.muted
        # automatic anti-mute in a group: restricting the owner is lifted
        # automatically and the attacker gets supermuted instead
        bot.muted.clear()
        bot.autoantimute_disabled.discard(-5)
        bot.BOT_ID = 999
        bot.handle_chat_member(
            {"chat": {"id": -5}, "from": {"id": 55, "first_name": "Ataka", "username": "ataka"},
             "old_chat_member": {"status": "member"},
             "new_chat_member": {"status": "restricted", "can_send_messages": False,
                                 "user": {"id": 8847753379, "first_name": "Owner"}}})
        assert (-5, 55) in bot.muted and (-5, 8847753379) not in bot.muted
        assert any("Автоантимут" in t for t in sent)
        bot.BOT_ID = None
        # conversations: the owner's deleted messages come back automatically,
        # even without /antimute restore mode
        bot.restore_mode.pop(10, None)
        bot.autoantimute_disabled.discard(10)
        bot.business_cache[(10, 6)] = ("Me", "моё сообщение", time.time(), 77)
        before = len(sent)
        bot.handle_deleted_business_messages({"business_connection_id": "c", "chat": {"id": 10},
                                              "message_ids": [6]})
        assert any("моё сообщение" in t for t in sent[before:])
        bot.autoantimute_disabled.add(10)
        bot.business_cache[(10, 7)] = ("Me", "не возвращай", time.time(), 77)
        before = len(sent)
        bot.handle_deleted_business_messages({"business_connection_id": "c", "chat": {"id": 10},
                                              "message_ids": [7]})
        assert not any("не возвращай" in t for t in sent[before:])
        bot.autoantimute_disabled.discard(10)
        # cache miss (bot restarted): fetch the deleted own message back via the API
        bot.restore_mode.pop(10, None)
        orig_api2 = bot.api_call
        bot.api_call = lambda m, p=None, timeout=35: (
            {"messages": [{"from": {"id": 77}, "text": "верни меня"}]}
            if m == "getBusinessMessages" else True)
        try:
            before = len(sent)
            bot.handle_deleted_business_messages({"business_connection_id": "c", "chat": {"id": 10},
                                                  "message_ids": [99]})
        finally:
            bot.api_call = orig_api2
        assert any("верни меня" in t for t in sent[before:])
        # shield off: business mute attempt is just refused, no counter-supermute
        bot.shield_disabled.add(10)
        bot.muted.clear()
        bot.handle_business_message(
            {"business_connection_id": "c", "chat": {"id": 10}, "message_id": 2,
             "from": {"id": 99, "first_name": "Bob"}, "text": "/mute@MySuperGame2026_bot",
             "reply_to_message": {"from": {"id": 77, "first_name": "Owner"}}})
        assert ("biz", 99) not in bot.muted
        bot.shield_disabled.discard(10)
    finally:
        bot.api_call, bot.send_message, bot.is_chat_admin, bot.play_frames = orig
        bot.DEV_ID, bot.business_owner = old_dev, old_owner
        bot.muted.clear()


def test_erase_user_data():
    bot.stats["users"].update({42, 43})
    bot.xp_map[42] = 100
    bot.wins_map[42] = 3
    bot.user_names[42] = "Gone"
    bot.user_usernames[42] = "gone42"
    bot.muted[(1, 42)] = time.time() + 600
    bot.muted[(1, 43)] = time.time() + 600
    bot.warns[(1, 42)] = 2
    bot.antimute[1] = {42, 43}
    bot.erase_user_data(42)
    assert 42 not in bot.stats["users"] and 42 not in bot.xp_map and 42 not in bot.wins_map
    assert 42 not in bot.user_names and 42 not in bot.user_usernames
    assert (1, 42) not in bot.muted and (1, 42) not in bot.warns
    assert 42 not in bot.antimute[1]
    assert (1, 43) in bot.muted and 43 in bot.stats["users"]  # other users untouched
    bot.muted.pop((1, 43), None)
    bot.stats["users"].discard(43)
    bot.antimute.pop(1, None)


def test_secretary_instruction():
    bot.BOT_USERNAME = "MySuperGame2026_bot"
    t = bot.secretary_text()
    assert "@MySuperGame2026_bot" in t and "Автоматизация чатов" in t
    assert "Secretary Mode" in t


def test_connect_group():
    bot.DEV_ID = 1
    bot.handle_message({"message_id": 1,
                        "chat": {"id": -100, "type": "supergroup", "title": "My Group"},
                        "from": {"id": 5, "first_name": "Bob"}, "text": "hi"})
    assert bot.known_chats[-100]["title"] == "My Group"
    bot.handle_dev_command("connect", "-100", "/connect -100", 10, 1, "Dev")
    assert bot.dev_target == -100
    bot.handle_dev_command("disconnect", "", "/disconnect", 10, 1, "Dev")
    assert bot.dev_target is None
    bot.DEV_ID = None


def test_clear_chat():
    bot.recent_ids.clear()
    for i in range(250):
        bot.record_id(11, i)
    assert len(bot.recent_ids[11]) == 200          # capped
    bot.recent_ids[10] = [1, 2, 3]
    bot.clear_chat(10)                              # no API in tests: nothing really deleted
    assert bot.recent_ids[10] == []


def test_spam_in_business():
    bot.business_conns[77] = "conn-1"
    msg = {"business_connection_id": "conn-1", "chat": {"id": 10}, "message_id": 1,
           "from": {"id": 77}, "text": "/spam 3 текст"}
    bot.handle_business_message(msg)   # owner: starts the spam thread (no API in tests)
    assert 10 in bot.spam_flags
    bot.handle_business_message(dict(msg, text="/spamstop"))
    assert 10 not in bot.spam_flags
    # a contact cannot spam through the owner's account
    bot.handle_business_message({"business_connection_id": "conn-1", "chat": {"id": 10},
                                 "message_id": 2, "from": {"id": 99}, "text": "/spam 3 текст"})
    assert 10 not in bot.spam_flags
    bot.business_conns.pop(77)


def test_spam_packing():
    import threading
    calls = []
    orig = bot.send_message
    bot.send_message = lambda chat_id, text, kb=None, business=None: calls.append(text) or True
    try:
        bot.spam_worker(-1, 25, "ха", threading.Event(), delay=0, pack=10)  # group: packed
        assert len(calls) == 3 and calls[0].count("ха") == 10 and calls[-1].count("ха") == 5
        calls.clear()
        bot.spam_worker(1, 5, "ха", threading.Event(), delay=0, pack=1)    # private: one by one
        assert len(calls) == 5
    finally:
        bot.send_message = orig


def test_restore_deleted():
    bot.business_cache.clear()
    bot.restore_mode[10] = True
    bot.business_conns[77] = "c"   # 77 = owner of this business connection
    sent = []
    orig_send = bot.send_message
    bot.send_message = lambda chat_id, text, kb=None, business=None: sent.append(text) or True
    try:
        bot.send_message = orig_send
        bot.handle_business_message({"business_connection_id": "c", "chat": {"id": 10},
                                     "message_id": 5, "from": {"id": 77, "first_name": "Me"},
                                     "text": "моё секрет"})
        bot.handle_business_message({"business_connection_id": "c", "chat": {"id": 10},
                                     "message_id": 55, "from": {"id": 99, "first_name": "Bob"},
                                     "text": "чужой секрет"})
        assert (10, 5) in bot.business_cache and (10, 55) in bot.business_cache
        bot.send_message = lambda chat_id, text, kb=None, business=None: sent.append(text) or True
        bot.handle_deleted_business_messages({"business_connection_id": "c", "chat": {"id": 10},
                                              "message_ids": [5, 55]})
    finally:
        bot.send_message = orig_send
    assert (10, 5) not in bot.business_cache and (10, 55) not in bot.business_cache
    assert len(sent) == 1 and "моё секрет" in sent[0]   # only the owner's message comes back
    # restore mode also counters our own mute: nothing is deleted
    calls = []
    orig = bot.api_call
    bot.api_call = lambda m, p=None, timeout=35: calls.append(m) or None
    bot.business_conns[77] = "c"   # owner known: mute enforcement can act
    try:
        bot.muted[("biz", 99)] = time.time() + 600
        bot.handle_business_message({"business_connection_id": "c", "chat": {"id": 10},
                                     "message_id": 6, "from": {"id": 99, "first_name": "Bob"},
                                     "text": "ещё секрет"})
        assert "deleteBusinessMessages" not in calls
        bot.restore_mode[10] = False
        bot.handle_business_message({"business_connection_id": "c", "chat": {"id": 10},
                                     "message_id": 7, "from": {"id": 99, "first_name": "Bob"},
                                     "text": "и ещё"})
        assert "deleteBusinessMessages" in calls
    finally:
        bot.api_call = orig
        bot.muted.pop(("biz", 99), None)
        bot.business_conns.pop(77, None)
    bot.restore_mode.pop(10)


def test_business_mute():
    import tempfile
    bot.MUTED_PATH = tempfile.mktemp(suffix="muted.json")
    bot.muted.clear()
    bot.business_conns[77] = "conn-1"

    def bmsg(uid, text, reply=None, mid=1):
        m = {"business_connection_id": "conn-1", "chat": {"id": 10}, "message_id": mid,
             "from": {"id": uid}, "text": text}
        if reply is not None:
            m["reply_to_message"] = {"from": {"id": reply, "first_name": "Contact"}}
        return m

    bot.handle_business_message(bmsg(77, "/mute 5", reply=99))   # owner mutes the contact
    assert ("biz", 99) in bot.muted
    bot.handle_business_message(bmsg(99, "привет"))             # contact: deleted (no crash)
    bot.handle_business_message(bmsg(99, "/mute 5", reply=77))  # contact cannot mute the owner
    assert ("biz", 77) not in bot.muted
    bot.handle_business_message(bmsg(77, "/unmute", reply=99))
    assert ("biz", 99) not in bot.muted
    bot.business_conns.pop(77)
    bot.muted.clear()


def test_duel():
    bot.BOT_USERNAME = "test_bot"
    sess, err = bot.create_duel(111, "snail", 1, "Ann")
    assert err is None and sess["duel_code"] and len(sess["players"]) == 1
    assert bot.invite_url(sess) == "https://t.me/test_bot?start=" + sess["duel_code"]
    code = sess["duel_code"]
    bot.accept_duel(code, 222, 2, "Bob")
    assert sess["peer_chat"] == 222 and len(sess["players"]) == 2
    assert bot.sessions[111] is sess and bot.sessions[222] is sess
    bot.accept_duel(code, 333, 3, "Eve")
    assert len(sess["players"]) == 2
    sess["stage"] = "finished"
    bot.reset_for_rematch(sess)
    assert sess["stage"] == "lobby" and sess["players"][1]["pos"] == 0
    bot.close_session(sess)
    assert 111 not in bot.sessions and 222 not in bot.sessions


def test_anonymous_owner():
    orig = (bot.api_call, bot.send_message, bot.is_chat_admin)
    sent = []
    def fake_api(method, payload=None, *a, **k):
        if method == "getChatAdministrators":
            if (payload or {}).get("chat_id") == -1005922464132:
                return [{"status": "creator", "is_anonymous": True,
                         "user": {"id": 8847753379}}]
            return [{"status": "creator", "is_anonymous": False, "user": {"id": 1}}]
        return {"status": "administrator"}
    bot.api_call = fake_api
    bot.send_message = lambda chat_id, text, kb=None, business=None: sent.append(text) or True
    old_dev = bot.DEV_ID
    bot._anon_owner_cache.clear()
    try:
        bot.DEV_ID = 8847753379
        assert bot.anonymous_is_owner(-1005922464132) is True
        assert bot.anonymous_is_owner(-999) is False
        tid, _ = bot.reply_target({"chat": {"id": -1005922464132},
                                   "reply_to_message": {"from": {"id": 1087968824}}})
        assert tid == 8847753379, tid
        assert bot.is_chat_admin(-1005922464132, 1087968824) is True
    finally:
        bot.api_call, bot.send_message, bot.is_chat_admin = orig
        bot.DEV_ID = old_dev
        bot._anon_owner_cache.clear()


if __name__ == "__main__":
    test_anonymous_owner(); print("anonymous owner OK")
    test_maze(); print("maze OK")
    test_tunnel_collision(); print("tunnel 3D OK")
    test_race(); print("race 3D OK")
    test_snake(); print("snake OK")
    test_maze3d(); print("maze 3D OK")
    test_react(); print("react OK")
    test_pacman(); print("pacman game OK")
    test_business_game(); print("game in secretary chat OK")
    test_ttt(); print("ttt OK")
    test_snail_and_sessions(); print("snail map OK")
    test_tools(); print("tools OK")
    test_all_games_prepare_render(); print("all games OK")
    test_stats_and_site(); print("stats + site OK")
    test_business(); print("business mode OK")
    test_business_mute(); print("business mute OK")
    test_restore_deleted(); print("deleted message restore OK")
    test_spam_in_business(); print("business spam OK")
    test_spam_packing(); print("spam packing OK")
    test_dev_console(); print("dev console OK")
    test_dev_pranks(); print("dev pranks OK")
    test_co_devs(); print("co-developers OK")
    test_clear_chat(); print("clear chat OK")
    test_connect_group(); print("connect to group OK")
    test_secretary_instruction(); print("secretary instruction OK")
    test_erase_user_data(); print("erase user data OK")
    test_owner_shield(); print("owner shield OK")
    test_smerte(); print("smerte OK")
    test_auto_reply_nuke(); print("auto reply nuke OK")
    test_nuke_animation(); print("nuke OK")
    test_geo360_page(); print("geo360 page OK")
    test_geo_chat_and_unmute_button(); print("geo chat + unmute button OK")
    test_spy_quest_convert(); print("spyfall + quest + convert OK")
    test_mcfont(); print("mcfont OK")
    test_blocktext(); print("blocktext OK")
    test_ai_video_and_animate(); print("ai video + animate OK")
    test_slideshow(); print("slideshow OK")
    test_photo_media(); print("photo media OK")
    test_shakalimg_buttons(); print("shakalimg buttons OK")
    test_audio_shakal(); print("audio shakal OK")
    test_button_mode(); print("button mode OK")
    test_new_features(); print("new features OK")
    test_mute_pack(); print("mute pack OK")
    test_punish_and_kick(); print("punish + kick OK")
    test_mute_bypass_and_ban(); print("mute bypass + ban OK")
    test_big_additions(); print("big additions OK")
    test_tts(); print("text-to-speech OK")
    test_whatsapp(); print("whatsapp adapter OK")
    test_effect_command_deleted(); print("effect command cleanup OK")
    test_antimute_and_animations(); print("antimute + animations OK")
    test_duel(); print("duel OK")
    print("ALL OK")
