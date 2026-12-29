"""Seasons, Landmarks, weekly prompts and the limits on Master effects."""
import asyncio
from datetime import date, datetime, timedelta, timezone

import discord

import bot
import dex
import jobs
import logic
import prompts
import season
from test_jobpress import (CRAIG, FINN, MASTER, NELL, BoardMsg, Interaction, User, at_week, said,
                           setup as base_setup)
from test_jobs import ROWS, via_csv

OTTO, PIA = 5, 6
FIRST = "2027-01-04"     # the Monday at_week(0) stands on


class Channel:
    def __init__(self, cid):
        self.id = cid


class Dex(dex.Dex):
    """Snorlax lives in two places, so its name alone is not enough."""

    def __init__(self):
        super().__init__("sheet")

    def get(self):
        return (["Arcanine", "Growlithe", "Snorlax", "Ursaring"],
                {"Hill": ["Snorlax", "Ursaring"], "Woods": ["Snorlax"]})


async def say(channel_id, **kw):
    emb = kw.get("embed")
    said.append((kw.get("content") or "") + (f"{emb.title}\n{emb.description}" if emb else ""))
    return BoardMsg()


def setup(start=FIRST, **kw):
    s = base_setup(**kw)
    data = jobs.parse(via_csv(ROWS))
    for j in data.jobs:
        j.effect = "Once a Season. Do a thing."
    bot.jobsheet = type("J", (), {"get": lambda self: data})()
    bot.say = say
    bot.dexsheet = Dex()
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


def answer(aid, user, yes=True):
    """One player's press on a request to agree."""
    i = Interaction(User(user))

    async def member(uid):
        return User(uid)

    i.guild.get_member = lambda uid: None
    i.guild.fetch_member = member
    asyncio.run(bot.handle_ask(i, aid, yes))
    return i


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


def test_the_start_date_comes_from_bot_settings():
    s = setup(start=None)
    c = bot.sheet.get()
    c.settings["season 1 start"] = "2027-01-04"
    assert bot.first_season(c).isoformat() == "2027-01-04"
    c.settings["season 1 start"] = "2027-01-05"      # a Tuesday
    assert bot.first_season(c) is None
    c.settings["season 1 start"] = "January"
    assert bot.first_season(c) is None
    s.put("season_first", FIRST)                      # /season start: wins over the sheet
    assert bot.first_season(c).isoformat() == FIRST
    c.settings.pop("season 1 start")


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


DISCOVERY = dict(kind="Researcher - Professor", entry="The ruin is older than the island.")


def test_only_a_master_may_use_one():
    s = setup()
    master(s, CRAIG, "Researcher", 23)
    assert "once you are a **Professor**" in call(bot.chronicle_cmd, User(CRAIG), **DISCOVERY).said()
    master(s, CRAIG, "Researcher", 32)
    assert call(bot.chronicle_cmd, User(CRAIG), **DISCOVERY).response.view


def test_a_cancelled_entry_costs_nothing():
    s = setup()
    master(s, CRAIG, "Researcher")
    call(bot.chronicle_cmd, User(CRAIG), **DISCOVERY)
    assert not s.master_uses(CRAIG)
    confirm(call(bot.chronicle_cmd, User(CRAIG), **DISCOVERY))
    assert len(s.master_uses(CRAIG)) == 1


def test_once_a_season_comes_back_and_once_ever_does_not():
    for effect, back in (("Once a Season. Discover.", True), ("Once ever. Discover.", False)):
        s = setup()
        bot.jobsheet.get().job("Researcher").effect = effect
        master(s, CRAIG, "Researcher")
        confirm(call(bot.chronicle_cmd, User(CRAIG), **DISCOVERY))
        assert "already used" in call(bot.chronicle_cmd, User(CRAIG), **DISCOVERY).said()
        at_week(12)
        assert bool(call(bot.chronicle_cmd, User(CRAIG), **DISCOVERY).response.view) == back


# ---------- agreement ----------

def case(s, *named):
    """Craig's discovery names these players. Returns the request's number."""
    if not s.job_scene_count(CRAIG, "Researcher"):
        master(s, CRAIG, "Researcher")
        bot.jobsheet.get().job("Researcher").effect = "Once ever. Discover."
    kw = {f"named{n}": User(u) for n, u in enumerate(named, 1)}
    confirm(call(bot.chronicle_cmd, User(CRAIG), **DISCOVERY, **kw))
    return s.db.execute("SELECT MAX(id) FROM asks").fetchone()[0]


def test_everyone_named_must_agree():
    s = setup()
    aid = case(s, NELL, FINN)
    assert "<@2> <@3>" in said[-1]
    assert "not for you" in answer(aid, OTTO).last()
    assert "once everyone" in answer(aid, NELL).last()
    assert "once everyone" in answer(aid, NELL).last()       # twice from one player is still one
    assert not s.master_uses(CRAIG)
    before = len(said)
    i = answer(aid, FINN)
    assert len(said) == before + 1 and "is in the Chronicle" in i.message.content
    assert len(s.master_uses(CRAIG)) == 1
    assert "already been settled" in answer(aid, FINN).last()


def test_a_no_ends_it_and_costs_nothing():
    s = setup()
    aid = case(s, NELL, FINN)
    before = len(said)
    answer(aid, NELL, yes=False)
    assert "already been settled" in answer(aid, FINN).last()
    assert len(said) == before and not s.master_uses(CRAIG)
    assert s.ask(case(s, NELL))["status"] == "open"           # they can still use it


def test_a_request_lapses():
    s = setup()
    aid = case(s, NELL)
    old = (datetime.now(timezone.utc) - timedelta(days=logic.PRESS_DAYS + 1)).isoformat()
    s.db.execute("UPDATE asks SET at=?", (old,))
    assert "lapsed" in answer(aid, NELL).last()
    assert not s.master_uses(CRAIG)


def test_a_limit_used_up_while_waiting_still_holds():
    s = setup()
    a, b = case(s, NELL), case(s, FINN)
    answer(a, NELL)
    i = answer(b, FINN)
    assert "can't go ahead" in i.message.content and "once ever" in i.message.content
    assert len(s.master_uses(CRAIG)) == 1


def test_a_contest_master_who_does_not_play_is_not_limited():
    s = setup()
    boss = User(MASTER, staff=True)
    for _ in range(2):
        confirm(call(bot.chronicle_cmd, boss, **DISCOVERY))
    assert not s.master_uses(MASTER)


def test_a_retired_trainer_starts_their_effects_again():
    s = setup()
    master(s, CRAIG, "Artist")
    s.add_master_use(CRAIG, "Artist", 1)
    s.reset_user(CRAIG, MASTER)
    assert not s.master_uses(CRAIG)


def test_once_every_other_season():
    assert season.effect_limit("Once every other Season. Steal one thing.") == "other"
    assert season.effect_limit("Once a Season, for you and one other Trainer. Go.") == "season"
    assert season.used_up("other", [2], 2) and season.used_up("other", [2], 3)
    assert not season.used_up("other", [2], 4) and not season.used_up("other", [], 3)


def test_replaced_jobs_keep_their_scenes():
    s = setup()
    s.db.execute("INSERT OR REPLACE INTO job_choice(user_id,job,biome,shrine,chosen_at) VALUES(?,?,'','','')", (CRAIG, "Nurse"))
    s.db.execute("INSERT INTO job_scenes(user_id,job,partner_id,week,thread_id,shrine,at) "
                 "VALUES(?,?,?,'w1',1,'','')", (CRAIG, "Nurse", NELL))
    s._migrate()
    assert s.job_choice(CRAIG)["job"] == "Matchmaker" and s.job_scene_count(CRAIG, "Matchmaker") == 1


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
