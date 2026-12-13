"""Rivals: one Trainer asks, the other accepts or declines, either can end it, and
/profile shows them (Craig, 9 December)."""
import asyncio

import bot

bot.BOARD_CHANNEL = None      # no Board in these tests unless one sets it
from test_jobpress import CRAIG, NELL, FINN, Interaction, User, setup


def start(asker, other):
    i = Interaction(User(asker))
    asyncio.run(bot.rivalry_start.callback(i, player=User(other)))
    return i


def answer(user, rid, accept):
    i = Interaction(User(user))
    asyncio.run(bot.handle_rivalry_answer(i, rid, accept))
    return i


def test_ask_tags_the_other_trainer_with_buttons():
    s = setup()
    i = start(CRAIG, NELL)
    assert "<@2>: <@1> wants you as their Rival" in i.said(), i.said()
    assert i.said().startswith("👉 **")
    labels = [c.item.label for c in i.response.view.children]
    assert labels == ["Accept", "Decline"], labels
    assert "Only <@2> can answer" in i.said()
    assert s.rivals_of(CRAIG) == []


def test_only_the_asked_trainer_can_answer_and_accept_makes_rivals():
    s = setup()
    start(CRAIG, NELL)
    wrong = answer(FINN, 1, True)
    assert "Only <@2> can answer" in wrong.said()
    own = answer(CRAIG, 1, True)
    assert "Only <@2> can answer" in own.said()
    ok = answer(NELL, 1, True)
    assert "are now Rivals" in ok.response.edited["content"]
    assert ok.response.edited["view"] is None
    assert s.rivals_of(CRAIG) == [NELL] and s.rivals_of(NELL) == [CRAIG]
    again = answer(NELL, 1, True)
    assert "no longer open" in again.said()


def test_decline_leaves_no_rivalry():
    s = setup()
    start(CRAIG, NELL)
    d = answer(NELL, 1, False)
    assert "declined" in d.response.edited["content"]
    assert s.rivals_of(CRAIG) == []


def test_no_duplicates_and_not_yourself():
    setup()
    assert "another Trainer" in start(CRAIG, CRAIG).said()
    start(CRAIG, NELL)
    assert "already waiting" in start(NELL, CRAIG).said()
    answer(NELL, 1, True)
    assert "already Rivals" in start(CRAIG, NELL).said()


def test_several_rivals_and_either_side_ends_it():
    s = setup()
    start(CRAIG, NELL); answer(NELL, 1, True)
    start(FINN, CRAIG); answer(CRAIG, 2, True)
    assert s.rivals_of(CRAIG) == [NELL, FINN]
    e = Interaction(User(NELL))
    asyncio.run(bot.rivalry_end.callback(e, player=User(CRAIG)))
    assert e.said().startswith("⚔️ **<@1>: <@2> has ended your Rivalry.**"), e.said()
    assert "Final record for <@2>: 0 wins, 0 losses" in e.said()
    assert s.rivals_of(CRAIG) == [FINN] and s.rivals_of(NELL) == []
    n = Interaction(User(NELL))
    asyncio.run(bot.rivalry_end.callback(n, player=User(CRAIG)))
    assert "not Rivals" in n.said()


def test_asker_can_withdraw_a_waiting_request():
    s = setup()
    start(CRAIG, NELL)
    w = Interaction(User(CRAIG))
    asyncio.run(bot.rivalry_end.callback(w, player=User(NELL)))
    assert "withdrawn" in w.said()
    assert "no longer open" in answer(NELL, 1, True).said()
    assert s.rivals_of(CRAIG) == []


def test_ledger_lists_every_rivalry():
    s = setup()
    assert "No Rivalries yet." in bot.ledger_text()
    start(CRAIG, NELL); answer(NELL, 1, True)
    start(FINN, CRAIG); answer(CRAIG, 2, True)
    text = bot.ledger_text()
    assert text.startswith("⚔️ **Rivals**\n<@1> ⚔️ <@2>\n<@3> ⚔️ <@1>\n"), text


def test_profile_shows_rivals():
    setup()
    start(CRAIG, NELL); answer(NELL, 1, True)
    p = Interaction(User(CRAIG))
    asyncio.run(bot.profile_cmd.callback(p, player=None))
    field = next(f for f in p.response.embed.fields if f.name == "Rivals")
    assert field.value.startswith("<@2>: 0 wins, 0 losses (since "), field.value
    start(FINN, CRAIG)
    q = Interaction(User(FINN))
    asyncio.run(bot.profile_cmd.callback(q, player=None))
    field = next(f for f in q.response.embed.fields if f.name == "Rivals")
    assert field.value == "<@1>: waiting for them to accept", field.value
    r = Interaction(User(NELL + 50))
    asyncio.run(bot.profile_cmd.callback(r, player=None))
    field = next(f for f in r.response.embed.fields if f.name == "Rivals")
    assert field.value.startswith("None"), field.value


class Post:
    def __init__(self, mid, content):
        self.id, self.content = mid, content


def test_contest_bot_results_build_the_head_to_head_record():
    s = setup()
    start(CRAIG, NELL); answer(NELL, 1, True)
    post = Post(900, "⚔️ **Rival results**: Longfall Local\n<@2> beat <@1>\n<@3> beat <@1>")
    assert bot.take_results(post) == 1        # Finn is not Craig's Rival: not counted
    bot.take_results(post)                    # the same post twice counts once
    bot.take_results(Post(901, "⚔️ **Rival results**: Grudge\n<@1> beat <@2>"))
    bot.take_results(Post(902, "⚔️ **Rival results**: Duet\n<@1> drew with <@2>"))
    assert s.rival_record(CRAIG, NELL) == (1, 1, 1)
    assert s.rival_record(NELL, CRAIG) == (1, 1, 1)
    p = Interaction(User(CRAIG))
    asyncio.run(bot.profile_cmd.callback(p, player=None))
    field = next(f for f in p.response.embed.fields if f.name == "Rivals")
    assert field.value.startswith("<@2>: 1 win, 1 loss, 1 draw"), field.value



def test_contest_bot_awards_show_on_profile():
    s = setup()
    post = Post(950, "🏅 **Awards**: Longfall Local\n<@1> Most Cheers\n<@1> Not One Boo\n"
                     "<@2> Not One Boo")
    assert bot.take_awards(post) == 3
    bot.take_awards(post)                     # the same post twice counts once
    bot.take_awards(Post(951, "🏅 **Awards**: Grudge\n<@1> Most Cheers"))
    assert s.award_counts(CRAIG) == [("Most Cheers", 2), ("Not One Boo", 1)]
    p = Interaction(User(CRAIG))
    asyncio.run(bot.profile_cmd.callback(p, player=None))
    field = next(f for f in p.response.embed.fields if f.name == "Awards")
    assert field.value == "Most Cheers ×2\nNot One Boo", field.value
    q = Interaction(User(FINN))
    asyncio.run(bot.profile_cmd.callback(q, player=None))
    field = next(f for f in q.response.embed.fields if f.name == "Awards")
    assert field.value == "None yet", field.value


def test_keepsakes_show_on_profile_and_staff_look_up():
    s = setup()
    post = Post(960, "🎁 **Keepsakes**: Longfall Local\n"
                     "<@1> 🌼 wildflower that never wilts, from Phantump: crimson\n"
                     "<@2> 🪢 woven tassel braided from its own hair, from Hatterene: gold")
    assert bot.take_keepsakes(post) == 2
    bot.take_keepsakes(post)                  # the same post twice counts once
    bot.take_keepsakes(Post(961, "🎁 **Keepsakes**: Longfall Open\n"
                                 "<@1> 🌼 wildflower that never wilts, from Phantump: lilac"))
    bot.take_keepsakes(Post(962, "🎁 **Keepsakes**: Longfall Cup\n"
                                 "<@1> 🌼 wildflower that never wilts, from Phantump: lilac\n"
                                 "<@1> 📿 amber bead with a drop of forest sap inside, from Heracross: jade"))
    p = Interaction(User(CRAIG))
    asyncio.run(bot.profile_cmd.callback(p, player=None))
    field = next(f for f in p.response.embed.fields if f.name == "Keepsakes")
    assert field.value.splitlines() == [
        "🌼 Wildflower that never wilts, from Phantump: crimson ×1, lilac ×2",
        "📿 Amber bead with a drop of forest sap inside, from Heracross: jade ×1"], field.value
    q = Interaction(User(FINN))
    asyncio.run(bot.profile_cmd.callback(q, player=None))
    field = next(f for f in q.response.embed.fields if f.name == "Keepsakes")
    assert field.value == "None yet", field.value
    assert s.keepsake_judges() == ["Hatterene", "Heracross", "Phantump"]
    text = bot.keepsakes_text("Phantump")
    assert text.splitlines() == ["🎁 **Keepsakes from Phantump**",
        "<@1> 🌼 Wildflower that never wilts, from Phantump: crimson ×1, lilac ×2"], text
    assert "Nobody holds" in bot.keepsakes_text("Xatu")



def test_board_catch_up_reads_past_posts_once():
    """Start-up catch-up (13 December): a past post is counted, a rerun is not,
    and a result for a pair who became Rivals later now counts."""
    import types
    s = setup()
    saved, bot.BOARD_CHANNEL = bot.BOARD_CHANNEL, 77
    try:
        _catch_up(s)
    finally:
        bot.BOARD_CHANNEL = saved


def _catch_up(s):
    import types
    board = types.SimpleNamespace(id=77)
    other = types.SimpleNamespace(bot=True)
    def post(mid, text, channel=board, author=other):
        return types.SimpleNamespace(id=mid, content=text, channel=channel, author=author)
    results = post(970, "⚔️ **Rival results**: First\n<@1> beat <@2>")
    assert bot.take_board_post(results)            # not Rivals yet: nothing counted
    assert s.rival_record(CRAIG, NELL) == (0, 0, 0)
    bot.BOARD_CHANNEL = 0                           # no ledger post in the test
    start(CRAIG, NELL); answer(NELL, 1, True)
    bot.BOARD_CHANNEL = 77
    awards = post(971, "🏅 **Awards**: First\n<@1> Crowd Fave")
    for m in (results, awards, results, awards):    # catch-up run twice
        bot.take_board_post(m)
    assert s.rival_record(CRAIG, NELL) == (1, 0, 0)
    assert s.award_counts(CRAIG) == [("Crowd Fave", 1)]
    human = types.SimpleNamespace(bot=False)
    assert not bot.take_board_post(post(972, "🏅 **Awards**: x\n<@1> Fake", author=human))
    assert not bot.take_board_post(post(973, "🏅 **Awards**: x\n<@1> Fake",
                                        channel=types.SimpleNamespace(id=5)))
    assert s.award_counts(CRAIG) == [("Crowd Fave", 1)]


def test_rivalry_restored_from_its_board_post_only_when_unknown():
    """13 December: a Rivalry the database lost comes back from its post."""
    s = setup()
    text = "⚔️ **<@1> and <@3> are now Rivals.** Finish above your Rival..."
    assert bot.take_rivalry_post(Post(980, text))
    assert s.rivals_of(CRAIG) == [FINN] or FINN in s.rivals_of(CRAIG)
    assert not bot.take_rivalry_post(Post(980, text))     # already there
    start(CRAIG, NELL); answer(NELL, 2, True)
    bot.BOARD_CHANNEL, saved = 0, bot.BOARD_CHANNEL
    try:
        asyncio.run(bot.rivalry_end.callback(Interaction(User(CRAIG)), player=User(NELL)))
    finally:
        bot.BOARD_CHANNEL = saved
    assert not bot.take_rivalry_post(Post(981, "<@1> and <@2> are now Rivals"))
    assert NELL not in s.rivals_of(CRAIG)                 # an ended Rivalry stays ended

if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("pass", name)
            except Exception as e:
                fails += 1
                print("FAIL", name, "-", type(e).__name__, e)
    print("\n%d failed" % fails)
    raise SystemExit(1 if fails else 0)
