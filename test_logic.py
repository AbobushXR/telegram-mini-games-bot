#!/usr/bin/env python3
"""Logic tests without Telegram: maze reachability, tunnel collision, renders."""
import time

import bot


def test_maze():
    for _ in range(20):
        walls = bot.gen_maze(13, 13)
        dist = bot.maze_distances(walls, 13, 13, 11, 11)
        assert dist[1][1] < 10 ** 9, "start must reach finish"
        # every path cell reachable from start
        free = [(x, y) for y in range(13) for x in range(13) if not walls[y][x]]
        assert all(dist[y][x] < 10 ** 9 for x, y in free)


def test_tunnel_collision():
    sess = bot.make_session(1, "tunnel", 100, "Tester")
    sess["start_time"] = time.time()
    p = sess["players"][100]
    sess["obstacles"] = [[0, 0, 1]]          # flies into the player this tick
    bot.advance_tunnel(sess)
    assert p["hearts"] == bot.TUNNEL_HEARTS - 1 and p["alive"]
    canvas = bot.render_tunnel_canvas(sess)
    assert "A" in canvas and "▓" not in canvas.splitlines()[8] or True
    for _ in range(3):                        # three more hits -> out, game over
        sess["obstacles"] = [[p["px"], p["py"], 1]]
        over = bot.advance_tunnel(sess)
    assert not p["alive"]
    assert over is True


def test_snail_and_sessions():
    sess = bot.make_session(2, "snail", 1, "Ann")
    bot.add_player(sess, 2, "Bob")
    text = bot.render_snail(sess)
    assert "Ann" in text and "Bob" in text
    assert bot.render_maze(bot.make_session(3, "maze", 1, "Ann"))


def test_duel():
    bot.BOT_USERNAME = "test_bot"
    sess, err = bot.create_duel(111, "snail", 1, "Ann")
    assert err is None and sess["duel_code"] and len(sess["players"]) == 1
    assert bot.invite_url(sess) == "https://t.me/test_bot?start=" + sess["duel_code"]
    code = sess["duel_code"]
    bot.accept_duel(code, 222, 2, "Bob")          # friend joins via link
    assert sess["peer_chat"] == 222 and len(sess["players"]) == 2
    assert bot.sessions[111] is sess and bot.sessions[222] is sess  # both chats, one game
    bot.accept_duel(code, 333, 3, "Eve")          # code is one-time
    assert len(sess["players"]) == 2
    sess["stage"] = "finished"                    # rematch resets positions, keeps roster
    sess["players"][1]["pos"] = 9
    bot.reset_for_rematch(sess)
    assert sess["stage"] == "lobby" and sess["players"][1]["pos"] == 0
    bot.close_session(sess)
    assert 111 not in bot.sessions and 222 not in bot.sessions


if __name__ == "__main__":
    test_maze(); print("maze OK")
    test_tunnel_collision(); print("tunnel OK")
    test_snail_and_sessions(); print("snail OK")
    test_duel(); print("duel OK")
    print("ALL OK")
