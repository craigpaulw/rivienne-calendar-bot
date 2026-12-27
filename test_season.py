"""Seasons, Landmarks, weekly prompts and the limits on Master effects."""
import asyncio
from datetime import date, datetime, timedelta, timezone

import discord

import bot
import jobs
import logic
import prompts
import season
from test_jobpress import (CRAIG, FINN, MASTER, NELL, BoardMsg, Interaction, User, at_week, said,
                           setup as base_setup)
from test_jobs import ROWS, via_csv

OTTO, PIA = 5, 6
SEASON = "Once per Season, you do a thing. It goes into the Chronicle."
EFFECTS = {      # the printed limits, on the test sheet's Jobs
    "Builder": "Once per Season, you name a feature of one hall. Post it to the Board; it does not go in the Chronicle.",
    "Writer": "Once per Trainer, ever, you give a Trainer a Byname. It goes into the Chronicle.",
    "Officer": SEASON, "Artist": SEASON,
    "Innkeeper": "Once ever, you open the house: name it. It goes into the Chronicle.",
    "Rancher": "Once per Season, for each Trainer, you breed a specific Pokémon. Nothing is written down.",
    "Ranger": "Once per Season, you name one wild Pokémon. Nothing is written down.",
    "Smuggler": "Once per Season, you open a back way. Nothing is written down."}
FIRST = "2027-01-04"     # the Monday at_week(0) stands on


class Channel:
    def __init__(self, cid):
        self.id = cid


async def say(channel_id, **kw):
    emb = kw.get("embed")
    said.append((kw.get("content") or "") + (f"{emb.title}\n{emb.description}" if emb else ""))
    return BoardMsg()


def setup(start=FIRST, **kw):
    s = base_setup(**kw)
    data = jobs.parse(via_csv(ROWS))
    for j in data.jobs:
        j.effect = EFFECTS.get(j.name, j.effect)
    bot.jobsheet = type("J", (), {"get": lambda self: data})()
    bot.say = say
    bot.BOARD_CHANNEL = bot.CHRONICLE_CHANNEL = 31
    bot.in_scenes = lambda ch: True
    if start:
        s.put("season_first", start)
        s.put("season_turned", "1")
    return s


def master(s, user, job, scenes=32):
    for k in range(scenes):
        s.add_job_scene(user, job, 99, f"{job}{user}-{k}", hash((job, user, k)) % 10**9)


def call(cmd, user, channel=500, **kw):
    i = Interaction(user, channel)
    asyncio.run(cmd.callback(i, **kw))
    return i


def turn(week, day=0):
    at_week(week)
    now = bot.now_local(None) + timedelta(days=day)
    bot.now_local = lambda c: now
    asyncio.run(bot.season_step(bot.sheet.get(), now))


def propose(user, name="The Long Table"):
    return call(bot.landmark_propose, user, name=name, region="Longfall", what="A diner. It never shuts.")


def scene(setter, witness=PIA, thread=500, name="The Long Table", staff=False, **kw):
    i = call(bot.landmark_scene, User(setter), channel=thread, landmark=name, **kw)
    if i.response.view is None:
        return i
    cid = i.response.view.children[0].item.custom_id.split(":")[1]
    p = Interaction(User(witness, staff=staff), thread)
    asyncio.run(bot.handle_landmark_press(p, int(cid)))
    p.claim = i
    return p


def confirm(i):
    out = Interaction(i.user)
    asyncio.run(i.response.view.go.callback(out))
    return out


def stage(s, name="The Long Table"):
    return s.landmark_named(name)["stage"]


def found(s):
    """Craig proposes; Craig, Nell and Finn found it."""
    propose(User(CRAIG))
    for n, u in enumerate((CRAIG, NELL, FINN)):
        scene(u, thread=600 + n)
    assert stage(s) == season.FOUNDED


# ---------- the calendar ----------

def test_season_dates():
    first = date(2027, 1, 4)
    assert season.season_on(None, first).number == 0
    assert season.season_on(first, date(2027, 1, 3)).number == 0
    a = season.season_on(first, first)
    assert (a.number, a.week, a.end) == (1, 1, date(2027, 3, 28))
    assert season.season_on(first, date(2027, 3, 28)).last_week
    b = season.season_on(first, date(2027, 3, 29))
    assert (b.number, b.week, b.start) == (2, 1, date(2027, 3, 29))


def test_only_staff_set_the_start_and_only_a_monday():
    s = setup(start=None)
    assert "Only staff" in call(bot.season_cmd, User(CRAIG), start=FIRST).said()
    boss = User(MASTER, staff=True)
    assert "2027-01-11" in call(bot.season_cmd, boss, start="2027-01-06").said()
    assert "year-month-day" in call(bot.season_cmd, boss, start="next week").said()
    assert "no start date yet" in call(bot.season_cmd, User(CRAIG)).said()
    assert "4 January 2027" in call(bot.season_cmd, boss, start=FIRST).said()
    assert "Season 1, week 1 of 12" in call(bot.season_cmd, User(CRAIG)).said()
    assert "already started" in call(bot.season_cmd, boss, start="2027-02-01").said()


def test_each_turn_and_last_week_is_announced_once():
    s = setup()
    s.drop("season_turned")
    turn(0)
    turn(0, 1)
    assert sum("Season 1 begins" in x for x in said) == 1, said
    turn(11)
    turn(11, 2)
    assert sum("last week of Season 1" in x for x in said) == 1, said
    turn(12)
    assert sum("Season 2 begins" in x for x in said) == 1, said


def test_the_turn_waits_for_the_post_time():
    s = setup()
    early = datetime(2027, 3, 29, 6, 0, tzinfo=timezone.utc)
    bot.now_local = lambda c: early
    asyncio.run(bot.season_step(bot.sheet.get(), early))
    assert not any("begins" in x for x in said)


# ---------- prompts ----------

def test_every_job_has_six_prompts():
    names = {j.name for j in bot.jobs.parse(via_csv(ROWS)).jobs}
    assert set(prompts.PROMPTS) == names
    assert all(len(v) == 6 for v in prompts.PROMPTS.values())


def test_one_prompt_a_week():
    s = setup()
    a = call(bot.prompt_cmd, User(CRAIG)).said()
    assert a == call(bot.prompt_cmd, User(CRAIG)).said()
    at_week(1)
    assert a != call(bot.prompt_cmd, User(CRAIG)).said()
    assert "Pick yours with `/job`" in call(bot.prompt_cmd, User(FINN)).said()


def test_a_prompt_posts_to_the_board_once():
    setup()
    i = call(bot.prompt_cmd, User(CRAIG))
    assert "Posted to the Board" in confirm(i).said()
    assert any("This week: Writer" in x for x in said)
    assert "already on the Board" in confirm(call(bot.prompt_cmd, User(CRAIG))).said()


# ---------- Landmarks ----------

def test_a_landmark_from_proposal_to_map():
    s = setup()
    found(s)
    assert any("is founded" in x for x in said)
    p = scene(CRAIG, thread=700)                    # a founder cannot map it
    assert stage(s) == season.FOUNDED and "another Trainer" in p.claim.said()
    scene(OTTO, thread=701)
    assert stage(s) == season.READY
    turn(12)
    assert stage(s) == season.MAPPED
    assert any("Joined the map" in x for x in said)
    assert any("Write its entry together" in x and "<@1> <@2> <@3>" in x for x in said), said


def test_each_founding_scene_needs_a_different_trainer():
    s = setup()
    propose(User(CRAIG))
    scene(CRAIG, thread=600)
    scene(CRAIG, thread=601)
    scene(NELL, thread=602)
    assert s.founders(s.landmark_named("The Long Table")["id"]) == [CRAIG, NELL]


def test_one_landmark_each_season():
    s = setup()
    propose(User(CRAIG))
    assert "Your Landmark this Season" in propose(User(CRAIG), "Second Place").said()
    propose(User(NELL), "Nell's Bridge")
    scene(CRAIG, thread=600, name="Nell's Bridge")           # a visit, not a founding scene
    assert s.founders(s.landmark_named("Nell's Bridge")["id"]) == []
    scene(FINN, thread=601, name="Nell's Bridge")
    assert "Your Landmark this Season" in propose(User(FINN), "Finn's Rest").said()
    at_week(12)
    assert "is proposed" in propose(User(FINN), "Finn's Rest").said()


def test_a_scene_needs_a_player_witness_and_counts_once():
    s = setup()
    propose(User(CRAIG))
    lid = s.landmark_named("The Long Table")["id"]
    assert "own claim" in scene(CRAIG, witness=CRAIG).last()
    assert "Contest Master does not count" in scene(CRAIG, witness=MASTER, staff=True).last()
    assert s.founders(lid) == []
    scene(CRAIG)
    assert s.founders(lid) == [CRAIG]
    assert "already counted" in scene(NELL).said()


def mapped(s):
    found(s)
    scene(OTTO, thread=701)
    turn(12)


def test_quiet_then_awake_then_quiet_then_forgotten():
    s = setup()
    mapped(s)                       # founded in Season 1, on the map in Season 2
    turn(24)
    assert stage(s) == season.QUIET
    scene(PIA, witness=OTTO, thread=800)
    assert stage(s) == season.MAPPED
    turn(36)
    assert stage(s) == season.MAPPED      # Season 3 had a scene
    turn(48)
    assert stage(s) == season.QUIET
    turn(60)
    assert stage(s) == season.FORGOTTEN


def test_turns_missed_while_offline_are_caught_up_in_order():
    s = setup()
    mapped(s)
    turn(36)                        # Seasons 2 and 3 both ended with no scene
    assert stage(s) == season.FORGOTTEN
    assert sum("begins" in x for x in said) == 2


def test_unmaking_needs_five_scenes_and_every_founder():
    s = setup()
    mapped(s)
    for n in range(5):
        scene(PIA, witness=OTTO, thread=900 + n, unmaking=True)
    assert stage(s) == season.MAPPED
    assert "Only a founder" in call(bot.landmark_agree, User(OTTO), landmark="The Long Table").said()
    for u in (CRAIG, NELL):
        call(bot.landmark_agree, User(u), landmark="The Long Table")
    assert stage(s) == season.MAPPED
    call(bot.landmark_agree, User(FINN), landmark="The Long Table")
    assert stage(s) == season.FORGOTTEN


def test_the_founders_write_one_entry():
    s = setup()
    kind = "Landmark (founders)"
    found(s)
    assert "no Landmark waiting" in call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="It stands here now.").said()
    scene(OTTO, thread=701)
    turn(12)
    assert "no Landmark waiting" in call(bot.chronicle_cmd, User(OTTO), kind=kind, entry="It stands here now.").said()
    a = call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="It stands here now.")
    b = call(bot.chronicle_cmd, User(NELL), kind=kind, entry="Come in and sit down.")
    assert "Written" in confirm(a).last()
    assert "no Landmark waiting" in confirm(b).said()        # both previews were open


def test_the_list_says_what_each_needs():
    s = setup()
    propose(User(CRAIG))
    i = call(bot.landmark_list, User(FINN))
    assert "0 of 3 founding scenes" in i.response.embed.description


# ---------- Master effects ----------

def test_limits_are_read_from_the_printed_text():
    f = season.effect_limit
    assert f("Once per Season, you name a feature") == f("**Once a Season.** Name a feature") == "season"
    assert f("Once ever, you open the house") == f("**Once ever.** Open the house") == "ever"
    assert f("Once per Trainer, ever, you give") == f("**Once for each Trainer, ever.** Give") == "trainer"
    assert f("Once per Season, for each Trainer, you breed") == f("**Once a Season for each Trainer.** Breed") \
        == "season_trainer"
    assert f("You do it whenever you like") == ""


def test_only_a_master_may_use_one():
    s = setup()
    master(s, CRAIG, "Artist", 31)
    kind = "Artist - Laureate"
    assert "once you are a **Laureate**" in call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Twelve portraits.").said()
    master(s, CRAIG, "Artist", 32)
    assert call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Twelve portraits.").response.view


def test_once_a_season_comes_back_next_season():
    s = setup()
    master(s, CRAIG, "Artist")
    kind = "Artist - Laureate"
    confirm(call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Twelve portraits."))
    assert "this Season" in call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Another show.").said()
    at_week(12)
    assert call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Another show.").response.view


def test_a_cancelled_entry_costs_nothing():
    s = setup()
    master(s, CRAIG, "Artist")
    call(bot.chronicle_cmd, User(CRAIG), kind="Artist - Laureate", entry="Twelve portraits.")
    assert not s.master_uses(CRAIG)


def test_an_update_adds_to_a_case_without_using_it_again():
    s = setup()
    master(s, CRAIG, "Officer")
    kind = "Officer - Inspector"
    assert "not used" in call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Nell did it.", update=True).said()
    confirm(call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="The trophy is gone."))
    assert "`update`" in call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Nell did it.").said()
    confirm(call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Nell did it.", update=True))
    assert any("Officer - Inspector (update)" in x for x in said)
    assert len(s.master_uses(CRAIG)) == 1


def test_a_byname_once_for_each_trainer():
    s = setup()
    master(s, CRAIG, "Writer")
    kind = "Writer - Biographer"
    assert "name them" in call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Lantern-Bearer.").said()
    confirm(call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Lantern-Bearer.", named1=User(NELL)))
    at_week(12)
    assert "once for each Trainer" in call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Again.....", named1=User(NELL)).said()
    assert call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Sharp Tongue.", named1=User(FINN)).response.view


def test_a_house_goes_on_the_map_and_never_falls_quiet():
    s = setup()
    master(s, CRAIG, "Innkeeper")
    kind = "Innkeeper - Host"
    assert "`place`" in call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Come in, all of you.").said()
    confirm(call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Come in, all of you.",
                 place="The Lamplighter", region="Aurelle"))
    assert "once ever" in call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Another house.",
                               place="Two", region="Aurelle").said()
    turn(48)
    assert stage(s, "The Lamplighter") == season.MAPPED
    assert "is proposed" in propose(User(CRAIG)).said()      # it did not use up their Landmark


def test_a_board_effect_once_a_season():
    s = setup()
    master(s, CRAIG, "Builder")
    kw = dict(kind="Builder - Master Builder", post="The loose board.")
    assert "Posted" in call(bot.board_cmd, User(CRAIG), **kw).said()
    assert "this Season" in call(bot.board_cmd, User(CRAIG), **kw).said()


def test_the_unwritten_three():
    s = setup()
    for job in season.UNWRITTEN_JOBS:
        master(s, CRAIG, job)

    def use(job, what, trainer=None):
        return call(bot.effect_cmd, User(CRAIG), job=job, what=what, trainer=trainer).said()

    assert "Noted" in use("Smuggler", "Under the sea wall")
    assert "this Season" in use("Smuggler", "Another way")
    assert "one Trainer" in use("Rancher", "Growlithe")
    assert "Noted" in use("Rancher", "Growlithe", User(NELL))
    assert "Noted" in use("Rancher", "Growlithe", User(FINN))
    assert "this Season" in use("Rancher", "Growlithe", User(NELL))
    assert "Noted" in use("Ranger", "Ursaring")
    assert "Noted" in use("Ranger", "ursaring", User(NELL))
    assert "already met" in use("Ranger", "Ursaring", User(NELL))
    assert "You named **Ursaring**" in use("Ranger", "Snorlax", User(FINN))


def test_a_contest_master_who_does_not_play_is_not_limited():
    s = setup()
    boss = User(MASTER, staff=True)
    for _ in range(2):
        assert call(bot.chronicle_cmd, boss, kind="Artist - Laureate", entry="For an NPC artist.").response.view
    assert not s.master_uses(MASTER)


def test_a_retired_trainer_starts_their_effects_again():
    s = setup()
    master(s, CRAIG, "Artist")
    s.add_master_use(CRAIG, "Artist", 1)
    s.reset_user(CRAIG, MASTER)
    assert not s.master_uses(CRAIG)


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
