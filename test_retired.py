"""A retired Trainer keeps their record under their own name, and the player's next Trainer
starts clean (Craig, 28 December)."""
import asyncio
from datetime import datetime, timedelta, timezone

import bot

bot.BOARD_CHANNEL = None
import roster
from test_jobpress import CRAIG, NELL, FINN, Interaction, User, setup
from test_rivals import answer, start


def message(text, mid):
    return type("M", (), {"content": text, "id": mid})()


def snowflake(hours):
    """A Discord message id sent this many hours from now."""
    at = datetime.now(timezone.utc) + timedelta(hours=hours)
    return (int(at.timestamp() * 1000) - 1420070400000) << 22


OLD, OLD2, NEW = snowflake(-48), snowflake(-47), snowflake(48)
AWARDS = "🏅 **Awards**\n<@1> Mic Drop"
KEEPSAKES = "🎁 **Keepsakes**\n<@1> 🌼 neverwilt flower, from Phantump: azure"
RESULTS = "⚔️ **Rival results**\n<@1> beat <@2>"
NOW_RIVALS = "⚔️ **<@1> and <@2> are now Rivals.** Finish above"


def delphine():
    """Craig's account with a full record, about to pass to Bituin."""
    s = setup(trainers=[roster.Trainer("a", "Delphine", "Student", "", "1"),
                        roster.Trainer("b", "Bituin", "Student", "", "1", discord_id=CRAIG)])
    start(CRAIG, NELL)
    answer(NELL, 1, True)
    start(FINN, CRAIG)
    s.set_job(CRAIG, "Researcher")
    s.add_job_scene(CRAIG, "Researcher", NELL, "w1", 700)
    s.add_stamp(CRAIG, "award", "k", 0, "x")
    s.add_byname(CRAIG, "The Cold One")
    board()
    return s


def board():
    """Everything on the Board from Delphine's time, as read at every start."""
    bot.take_rivalry_post(message(NOW_RIVALS, OLD))
    bot.take_awards(message(AWARDS, OLD))
    bot.take_keepsakes(message(KEEPSAKES, OLD))
    bot.take_results(message(RESULTS, OLD))


def fields(retired=None, user=CRAIG):
    i = Interaction(User(user))
    asyncio.run(bot.profile_cmd.callback(i, retired=retired))
    e = i.response.embed
    return e.title, {f.name: f.value for f in e.fields}


def blank(f):
    return ("None" in f["Awards"] and "None" in f["Keepsakes"] and "None" in f["Rivals"]
            and "None" in f["Jobs"] and "None" in f["Bynames"] and f["Calendar Stamps"].startswith("0"))


def test_the_record_stays_with_the_retired_trainer():
    s = delphine()
    assert not blank(fields()[1])
    assert s.reset_user(CRAIG, 99, "Delphine") == 1
    title, f = fields()
    assert title == "Bituin" and blank(f), f
    title, f = fields("-1", FINN)
    assert title == "Delphine (retired)"
    assert f["Class"] == "Student" and "Researcher" in f["Jobs"] and f["Awards"] == "Mic Drop"
    assert "azure" in f["Keepsakes"] and "The Cold One" in f["Bynames"]
    assert f["Calendar Stamps"].startswith("1") and f["Rivals"] == "<@2>: 1 win, 0 losses", f


def test_reading_the_board_again_changes_nothing():
    s = delphine()
    s.reset_user(CRAIG, 99, "Delphine")
    before = fields("-1")
    board()
    assert blank(fields()[1]) and fields("-1") == before
    assert s.rivals_of(NELL) == [] and s.all_rivalries() == []


def test_a_result_missed_while_offline_still_goes_to_the_old_trainer():
    s = delphine()
    s.reset_user(CRAIG, 99, "Delphine")
    bot.take_results(message(RESULTS, OLD2))
    bot.take_awards(message(AWARDS, OLD2))
    f = fields("-1")[1]
    assert f["Rivals"] == "<@2>: 2 wins, 0 losses" and f["Awards"] == "Mic Drop ×2"
    assert blank(fields()[1])


def test_the_next_trainer_earns_their_own():
    s = delphine()
    s.reset_user(CRAIG, 99, "Delphine")
    bot.take_awards(message(AWARDS, NEW))
    start(CRAIG, NELL)
    answer(NELL, 3, True)
    bot.take_results(message(RESULTS, NEW))
    f = fields()[1]
    assert f["Awards"] == "Mic Drop" and "1 win, 0 losses" in f["Rivals"], f
    assert fields("-1")[1]["Awards"] == "Mic Drop"
    assert "Delphine (retired)" in bot.keepsakes_text("Phantump")


def test_an_open_request_cannot_be_answered_after():
    s = delphine()
    s.reset_user(CRAIG, 99, "Delphine")
    assert "no longer open" in answer(CRAIG, 2, True).said()


def test_two_retired_rivals_and_two_trainers_of_one_player():
    s = delphine()
    s.reset_user(CRAIG, 99, "Delphine")
    s.reset_user(NELL, 99, "Myrcella")
    assert fields("-1")[1]["Rivals"].startswith("Myrcella (retired): 1 win")
    assert fields("-2")[1]["Rivals"].startswith("Delphine (retired): 0 wins, 1 loss")
    s.reset_user(CRAIG, 99, "Bituin")
    board()
    assert fields("-1")[1]["Awards"] == "Mic Drop" and blank(fields("-3")[1])


def test_only_names_on_the_list():
    delphine()
    for wrong in ("Delphine", "-9", "1"):
        i = Interaction(User(CRAIG))
        asyncio.run(bot.profile_cmd.callback(i, retired=wrong))
        assert "from the list" in i.said()


def test_the_command_names_the_trainer_and_retires_once():
    s = delphine()
    i = Interaction(User(99, staff=True))
    asyncio.run(bot.reset_cmd.callback(i, User(CRAIG), "Delphine"))
    assert "retires **Delphine**" in i.said()
    names = asyncio.run(bot.trainer_autocomplete(i, "del"))
    assert [c.name for c in names] == ["Delphine"]
    i.guild.get_member = lambda uid: None
    button = i.response.view.children[0]
    j = Interaction(User(99, staff=True))
    j.guild = i.guild
    asyncio.run(button.callback(j))
    assert "Delphine** has retired with 1 Stamp." in j.last()
    assert [c.name for c in asyncio.run(bot.retired_autocomplete(i, ""))] == ["Delphine"]
    j = Interaction(User(CRAIG))
    asyncio.run(bot.reset_cmd.callback(j, User(CRAIG), "Bituin"))
    assert "Staff only" in j.said() and len(s.retired_all()) == 1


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
