"""Rivals: one Trainer asks, the other accepts or declines, either can end it, and
/profile shows them (Craig, 9 December)."""
import asyncio

import bot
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
    assert "has ended their Rivalry" in e.said()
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
    assert field.value == "<@2>", field.value
    q = Interaction(User(FINN))
    asyncio.run(bot.profile_cmd.callback(q, player=None))
    field = next(f for f in q.response.embed.fields if f.name == "Rivals")
    assert field.value == "None"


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
