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
SEASON = "Once per Season, you do a thing. It goes into the Chronicle."
BOARD = "Once per Season, you do a thing. Post it to the Board; it does not go in the Chronicle."
EFFECTS = {      # the printed limits, on the test sheet's Jobs
    "Bookmaker": BOARD, "Musician": SEASON, "Mystic": SEASON, "Matchmaker": SEASON,
    "Daredevil": "Once a Season. Start a race. Post it to the Board.",
    "Costumer": "Once a Season. Disguise a Trainer. Post the stranger to the Board.",
    "Builder": SEASON, "Caller": SEASON, "Captain": SEASON,
    "Writer": "Once per Trainer, ever, you give a Trainer a Byname. It goes into the Chronicle.",
    "Vigilante": SEASON, "Artist": SEASON,
    "Innkeeper": "Once ever, you open the house: name it. It goes into the Chronicle.",
    "Rancher": "Once per Season, for each Trainer, you breed a specific Pokémon. Nothing is written down.",
    "Ranger": "Once per Season, you name one wild Pokémon. Nothing is written down.",
    "Smuggler": "Once a Season. Pull off a heist. Post it to the Board with no name on it."}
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
        j.effect = EFFECTS.get(j.name, j.effect)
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


def test_only_a_master_may_use_one():
    s = setup()
    master(s, CRAIG, "Builder", 23)
    kw = dict(kind="Builder - Master Builder", entry="The loose board.", place="Longfall hall")
    assert "once you are a **Master Builder**" in call(bot.chronicle_cmd, User(CRAIG), **kw).said()
    master(s, CRAIG, "Builder", 32)
    assert call(bot.chronicle_cmd, User(CRAIG), **kw).response.view


def test_once_a_season_comes_back_next_season():
    s = setup()
    master(s, CRAIG, "Builder")
    kw = dict(kind="Builder - Master Builder", entry="The loose board.", place="Longfall hall")
    confirm(call(bot.chronicle_cmd, User(CRAIG), **kw))
    assert "this Season" in call(bot.chronicle_cmd, User(CRAIG), **kw).said()
    at_week(12)
    assert call(bot.chronicle_cmd, User(CRAIG), **kw).response.view


def test_a_cancelled_entry_costs_nothing():
    s = setup()
    master(s, CRAIG, "Builder")
    call(bot.chronicle_cmd, User(CRAIG), kind="Builder - Master Builder", entry="The loose board.",
         place="Longfall hall")
    assert not s.master_uses(CRAIG)


def test_an_update_adds_to_a_case_without_using_it_again():
    s = setup()
    master(s, CRAIG, "Vigilante")
    kind = "Vigilante - Legend"
    assert "not used" in call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Nell did it.", update=True).said()
    confirm(call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="The trophy is gone."))
    assert "add to my entry" in call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Nell did it.").said()
    confirm(call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Nell did it.", update=True))
    assert any("Vigilante - Legend (update)" in x for x in said)
    assert len(s.master_uses(CRAIG)) == 1


def test_a_byname_once_for_each_trainer():
    s = setup()
    master(s, CRAIG, "Writer")
    kind = "Writer - Biographer"
    assert "name them" in call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Lantern-Bearer.").said()
    confirm(call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Lantern-Bearer.", named1=User(NELL)))
    assert not s.master_uses(CRAIG)                          # not until Nell agrees
    answer(1, NELL)
    assert len(s.master_uses(CRAIG)) == 1
    at_week(12)
    assert "once for each Trainer" in call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Again.....", named1=User(NELL)).said()
    assert call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Sharp Tongue.", named1=User(FINN)).response.view


def test_a_house_goes_on_the_map_and_never_falls_quiet():
    s = setup()
    master(s, CRAIG, "Innkeeper")
    kind = "Innkeeper - Host"
    assert "fill in its name" in call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Come in, all of you.").said()
    confirm(call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Come in, all of you.",
                 place="The Lamplighter", region="Aurelle"))
    assert "once ever" in call(bot.chronicle_cmd, User(CRAIG), kind=kind, entry="Another house.",
                               place="Two", region="Aurelle").said()
    turn(48)
    assert stage(s, "The Lamplighter") == season.MAPPED
    assert "is proposed" in propose(User(CRAIG)).said()      # it did not use up their Landmark


def test_a_board_effect_once_a_season():
    s = setup()
    master(s, CRAIG, "Daredevil")
    kw = dict(kind="Daredevil - Record-holder", post="Red fog.")
    assert "Posted" in call(bot.board_cmd, User(CRAIG), week="2027-01-11", **kw).said()
    assert "already used" in call(bot.board_cmd, User(CRAIG), week="2027-01-18", **kw).said()


def test_the_ranger_and_rancher_effects():
    s = setup()
    for job in season.CHOSEN_POKEMON_JOBS:
        master(s, CRAIG, job)

    def use(job, what, trainer=None, **kw):
        return call(bot.effect_cmd, User(CRAIG), job=job, what=what, trainer=trainer, **kw).said()

    assert "`/job`" in use("Smuggler", "Under the sea wall")
    assert "one Trainer" in use("Rancher", "Growlithe")
    assert "Name who owns" in use("Rancher", "Growlithe", User(NELL))
    assert "Noted" in use("Rancher", "Growlithe", User(NELL), owner=User(CRAIG))
    assert "this Season" in use("Rancher", "Growlithe", User(NELL), owner=User(CRAIG))
    assert "Noted" in use("Ranger", "Ursaring")
    assert "Noted" in use("Ranger", "ursaring", User(FINN))
    assert "already had" in use("Ranger", "Ursaring", User(FINN))
    assert "You named **Ursaring in Stormbrow**" in use("Ranger", "Snorlax in Longfall", User(OTTO))


def test_a_chosen_pokemon_is_posted_for_the_contest_bot():
    s = setup()
    master(s, CRAIG, "Ranger")
    master(s, NELL, "Rancher")

    def use(who, job, what, trainer=None, **kw):
        return call(bot.effect_cmd, User(who), job=job, what=what, trainer=trainer, **kw).said()

    assert "more than one place" in use(CRAIG, "Ranger", "Snorlax")
    assert "don't know" in use(CRAIG, "Ranger", "Ursarign")
    assert not s.master_uses(CRAIG)
    said.clear()
    assert "Noted" in use(CRAIG, "Ranger", "snorlax in longfall")
    assert not said                                            # nobody to meet it yet
    assert "on the Board" in use(CRAIG, "Ranger", "Snorlax in Longfall", User(FINN))
    use(NELL, "Rancher", "Arcanine", User(OTTO), owner=User(NELL))
    # The Contest Bot's test_invites.py holds these same two posts.
    assert [(x.split("\n")[0], x.split("\n")[1][:15], x.split("\n")[-1]) for x in said] == [
        ("🐾 **Chosen Pokémon**", "<@3>, <@1> has ", "-# Ranger · Snorlax · Woods"),
        ("🐾 **Chosen Pokémon**", "<@5>, <@2> has ", "-# Rancher · Arcanine · any")], said


def test_a_failed_invitation_uses_nothing_up():
    s = setup()
    master(s, CRAIG, "Ranger")

    async def broken(channel_id, **kw):
        raise RuntimeError("Discord is down")

    bot.say = broken
    try:
        call(bot.effect_cmd, User(CRAIG), job="Ranger", what="Ursaring", trainer=User(NELL))
        assert False, "it should have failed"
    except RuntimeError:
        pass
    assert not s.master_uses(CRAIG)


def test_one_chosen_pokemon_a_season_whoever_gives_it():
    s = setup()
    master(s, CRAIG, "Rancher")
    master(s, OTTO, "Ranger")
    kw = dict(job="Rancher", what="Growlithe", trainer=User(NELL), owner=User(CRAIG))
    call(bot.effect_cmd, User(OTTO), job="Ranger", what="Ursaring", trainer=User(NELL))
    assert "already had" in call(bot.effect_cmd, User(CRAIG), **kw).said()
    at_week(12)
    assert "Noted" in call(bot.effect_cmd, User(CRAIG), **kw).said()


def test_a_rancher_needs_the_owner_to_agree():
    s = setup()
    master(s, CRAIG, "Rancher")
    kw = dict(job="Rancher", what="Growlithe", trainer=User(NELL), owner=User(FINN))
    call(bot.effect_cmd, User(CRAIG), **kw)
    assert "<@3>" in said[-1] and not s.master_uses(CRAIG)
    answer(1, FINN, yes=False)
    assert not s.master_uses(CRAIG)
    call(bot.effect_cmd, User(CRAIG), **kw)
    i = answer(2, FINN)
    assert [u["target"] for u in s.master_uses(CRAIG)] == [NELL]
    assert "The owner agreed" in i.message.content


# ---------- agreement ----------

def case(s, *named):
    """Craig's Vigilante writes a case that names these players. Returns the request's number."""
    if not s.job_scene_count(CRAIG, "Vigilante"):
        master(s, CRAIG, "Vigilante")
    kw = {f"named{n}": User(u) for n, u in enumerate(named, 1)}
    confirm(call(bot.chronicle_cmd, User(CRAIG), kind="Vigilante - Legend", entry="The trophy is gone.", **kw))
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
    assert "can't go ahead" in i.message.content and "this Season" in i.message.content
    assert len(s.master_uses(CRAIG)) == 1


# ---------- what the newer effects do ----------

def test_a_gathering_earns_stamps_for_a_week():
    s = setup()
    master(s, CRAIG, "Caller")
    kw = dict(kind="Caller - Herald", entry="All welcome.")
    assert "Give your gathering a name" in call(bot.chronicle_cmd, User(CRAIG), **kw).said()
    confirm(call(bot.chronicle_cmd, User(CRAIG), place="The Lantern Supper", **kw))
    assert any("Gathering: The Lantern Supper" in x and "/scene" in x for x in said)
    o = s.db.execute("SELECT * FROM occasions").fetchone()
    assert "The Lantern Supper" in tuple(o)
    ends = next(x for x in tuple(o) if isinstance(x, str) and x[:2] == "20" and x > datetime.now(timezone.utc).isoformat())
    left = datetime.fromisoformat(ends) - datetime.now(timezone.utc)
    assert timedelta(days=6, hours=23) < left <= timedelta(days=7)


def test_a_wreck_goes_on_the_map():
    s = setup()
    master(s, CRAIG, "Captain")
    kw = dict(kind="Captain - Admiral", entry="She went down in the fog.")
    assert "fill in its name" in call(bot.chronicle_cmd, User(CRAIG), **kw).said()
    confirm(call(bot.chronicle_cmd, User(CRAIG), place="The Marrow", region="Saltreach", **kw))
    assert stage(s, "The Marrow") == season.MAPPED


def test_works_of_art_stay_in_the_halls():
    s = setup()
    master(s, CRAIG, "Artist")
    kw = dict(kind="Artist - Laureate", entry="Mid-laugh, one glove off.")
    assert "hall or square your work of art" in call(bot.chronicle_cmd, User(CRAIG), **kw).said()
    kw["place"] = "Longfall hall"
    confirm(call(bot.chronicle_cmd, User(CRAIG), named1=User(NELL), named2=User(FINN), **kw))
    line = "Longfall hall: Mid-laugh, one glove off."

    def art(who):
        emb = call(bot.profile_cmd, User(CRAIG), player=User(who)).response.embed
        return next((f.value for f in emb.fields if f.name == "Works of art"), "")

    answer(1, NELL)
    assert not s.master_uses(CRAIG)                  # everyone it is about agrees first
    answer(1, FINN)
    assert line in art(NELL) and line in art(FINN) and not art(CRAIG)
    hung = call(bot.landmark_list, User(FINN)).response.embed.description
    assert hung.count(line) == 1
    assert "already used" in call(bot.chronicle_cmd, User(CRAIG), **kw).said()
    s.reset_user(CRAIG, MASTER)                      # the artist retires; the work stays up
    assert line in art(NELL) and not s.master_uses(CRAIG)
    s.reset_user(NELL, MASTER)                       # a new Trainer was never in it
    s.reset_user(FINN, MASTER)
    assert not art(NELL) and not art(FINN)
    assert line in call(bot.landmark_list, User(FINN)).response.embed.description


def test_a_work_of_art_can_be_about_nobody():
    s = setup()
    master(s, CRAIG, "Artist")
    i = call(bot.chronicle_cmd, User(CRAIG), kind="Artist - Laureate", place="The Rows",
             entry="The night the bridge fell.")
    assert "agree" not in i.said()                   # nobody to ask, so it goes straight in
    confirm(i)
    assert [u["target"] for u in s.master_uses(CRAIG, "Artist")] == [None]
    assert "The Rows: The night the bridge fell." in call(
        bot.landmark_list, User(FINN)).response.embed.description


def test_effects_that_end_later_take_an_update():
    s = setup()
    for job in ("Builder", "Musician", "Mystic", "Matchmaker"):
        master(s, CRAIG, job)
        kind = next(k for k in bot.entry_types() if k.startswith(job))
        kw = dict(kind=kind, entry="A line about what happened.")
        assert "not used your" in call(bot.chronicle_cmd, User(CRAIG), update=True, **kw).said()
        s.add_master_use(CRAIG, job, 1)
        assert "add to my entry" in call(bot.chronicle_cmd, User(CRAIG), place="Hall", **kw).said()
        assert call(bot.chronicle_cmd, User(CRAIG), update=True, **kw).response.view


def test_a_fear_needs_the_trainer_it_belongs_to():
    s = setup()
    master(s, CRAIG, "Mystic")
    kw = dict(kind="Mystic - Oracle", entry="The sound of an empty hall.")
    assert "whose fear or wish" in call(bot.chronicle_cmd, User(CRAIG), **kw).said()
    confirm(call(bot.chronicle_cmd, User(CRAIG), named1=User(NELL), **kw))
    assert not s.master_uses(CRAIG)
    answer(1, NELL)
    assert s.master_uses(CRAIG)


def test_a_big_week_from_booking_to_aftermath():
    s = setup()
    master(s, CRAIG, "Daredevil")
    master(s, NELL, "Daredevil")
    kw = dict(kind="Daredevil - Record-holder", post="It rolls in red.")
    assert "Pick your week" in call(bot.board_cmd, User(CRAIG), week=FIRST, **kw).said()      # already begun
    assert "`/board` first" in call(bot.chronicle_cmd, User(CRAIG), kind=kw["kind"],
                                    entry="The bridge is gone.").said()
    assert "Posted" in call(bot.board_cmd, User(CRAIG), week="2027-01-11", **kw).said()
    assert "That week is taken" in call(bot.board_cmd, User(NELL), week="2027-01-11", **kw).said()
    assert "Posted" in call(bot.board_cmd, User(NELL), week="2027-01-25", **kw).said()

    def tell(week, day=0):
        now = at_week(week) or bot.now_local(None) + timedelta(days=day)
        asyncio.run(bot.big_week_step(bot.sheet.get(), now))

    said.clear()
    tell(0)
    assert not said
    tell(1)
    tell(1, 2)
    assert len(said) == 1 and "This week on the island" in said[0] and "It rolls in red" in said[0], said
    tell(2)
    tell(2, 3)
    assert len(said) == 2 and "<@1>" in said[1] and "is over" in said[1], said
    assert call(bot.chronicle_cmd, User(CRAIG), kind=kw["kind"], entry="The bridge is gone.",
                update=True).response.view


def test_a_failed_post_frees_the_week():
    s = setup()
    master(s, CRAIG, "Daredevil")

    async def broken(channel_id, **kw):
        raise RuntimeError("Discord is down")

    kw = dict(kind="Daredevil - Record-holder", post="Red fog.", week="2027-01-11")
    bot.say = broken
    try:
        call(bot.board_cmd, User(CRAIG), **kw)
        assert False, "it should have failed"
    except RuntimeError:
        pass
    bot.say = say
    assert "Posted" in call(bot.board_cmd, User(CRAIG), **kw).said()


def test_a_fixer_calls_in_debts():
    s = setup()
    master(s, CRAIG, "Fixer")
    kw = dict(kind="Fixer - Patron", post="Find my brother.")
    assert "Name the Trainer" in call(bot.board_cmd, User(CRAIG), **kw).said()
    s.add_debt(CRAIG, FINN, "a boat")
    i = call(bot.board_cmd, User(CRAIG), trainer=User(NELL), **kw)
    assert "Posted" in i.said() and "It was repaid" in i.said()
    assert any("<@3> **Play a part in this job" in x for x in said), said
    assert sorted(d["debtor"] for d in s.debts_held(CRAIG)) == [NELL, FINN]


# ---------- the heist ----------

def with_board(fn):
    """Runs fn(store, shown), where shown collects the edits made to a post on the Board."""
    s, shown = setup(), {}

    class Post:
        async def edit(self, **kw):
            shown.update(kw)

    class Board:
        async def fetch_message(self, mid):
            return Post()

    real, bot.bot.get_channel = bot.bot.get_channel, lambda cid: Board()
    said.clear()
    try:
        fn(s, shown)
    finally:
        bot.bot.get_channel = real


def pull(user, what="The Longfall bell"):
    return call(bot.heist_pull, User(user), what=what, place="the hall").said()


def test_a_heist_is_unsigned_until_the_smuggler_is_caught():
    def run(s, shown):
        master(s, CRAIG, "Smuggler")
        assert "Start it from `/job`" in call(bot.board_cmd, User(CRAIG), kind="Smuggler - Free Trader",
                                     post="I took it").said()
        assert "once you are" in pull(NELL)
        assert not s.open_secret("heist", NELL) and pull(CRAIG) == ""        # the reply comes as a private follow-up
        assert len(said) == 1 and "Longfall bell" in said[0] and "<@" not in said[0], said
        assert "this Season" in pull(CRAIG, "The other bell")
        assert "no heist" in call(bot.heist_caught, User(NELL), how="It was me all along.").said()
        call(bot.heist_caught, User(CRAIG), how="Caught on the sea wall.", by=User(NELL))
        aid = s.db.execute("SELECT MAX(id) FROM asks").fetchone()[0]
        assert s.open_secret("heist", CRAIG)                             # nothing is out until they agree
        answer(aid, NELL)
        assert not s.open_secret("heist", CRAIG)
        assert any("<@1> took it" in x and "<@2>" in x for x in said), said
        assert "returned" in shown["embed"].title
    with_board(run)


def test_a_smuggler_can_own_up():
    def run(s, shown):
        master(s, CRAIG, "Smuggler")
        pull(CRAIG)
        assert "Written" in call(bot.heist_caught, User(CRAIG), how="I put it back myself.").last()
        assert not s.open_secret("heist", CRAIG) and "returned" in shown["embed"].title
    with_board(run)


def test_an_unsolved_heist_comes_out_when_the_season_ends():
    def run(s, shown):
        master(s, CRAIG, "Smuggler")
        pull(CRAIG)

        def step(week):
            at_week(week)
            asyncio.run(bot.secrets_step(bot.sheet.get(), bot.now_local(None)))

        step(11)
        assert s.open_secret("heist", CRAIG) and len(said) == 1
        step(12)
        step(12)
        assert not s.open_secret("heist", CRAIG)
        assert len(said) == 2 and "never caught" in said[1] and "<@1> took it" in said[1], said
    with_board(run)


def test_a_failed_heist_uses_nothing_up():
    s = setup()
    master(s, CRAIG, "Smuggler")

    async def broken(channel_id, **kw):
        raise RuntimeError("Discord is down")

    bot.say = broken
    try:
        pull(CRAIG)
    except RuntimeError:
        pass
    finally:
        bot.say = say
    assert not s.master_uses(CRAIG) and not s.open_secret("heist", CRAIG)


# ---------- the disguise ----------

def dress(sent, ok=True):
    """Craig dresses Nell as a stranger. sent collects the private messages."""
    async def dm(uid, text, view=None):
        sent.append((uid, text))
        return ok

    bot.dm = dm
    return call(bot.disguise_make, User(CRAIG), trainer=User(NELL), stranger="Madame Vesper",
                about="A widow with too many trunks.").last()


def test_a_disguise_is_secret_until_it_is_found_out():
    def run(s, shown):
        real, sent = bot.dm, []
        try:
            master(s, CRAIG, "Costumer")
            assert "Start it from `/job`" in call(bot.board_cmd, User(CRAIG), kind="Costumer - Designer",
                                            post="It is Nell").said()
            assert "privately" in dress(sent)
            assert sent[-1][0] == NELL and not said and not s.master_uses(CRAIG)
            answer(1, NELL)
            assert len(said) == 1 and "Madame Vesper" in said[0] and "<@" not in said[0], said
            assert sent[-1][0] == CRAIG and "said yes" in sent[-1][1]
            assert len(s.master_uses(CRAIG)) == 1
            assert "another player" in call(bot.disguise_unmasked, User(NELL), how="She saw the ring.",
                                            by=User(CRAIG)).said()
            call(bot.disguise_unmasked, User(NELL), how="She saw the ring.", by=User(FINN))
            answer(2, FINN)
            assert "<@2> all along, dressed by <@1>" in said[-1] and "<@3>" in said[-1], said
            assert "unmasked" in shown["embed"].title and not s.open_secret("disguise", NELL)
        finally:
            bot.dm = real
    with_board(run)


def test_a_disguise_refused_or_undeliverable_costs_nothing():
    def run(s, shown):
        real, sent = bot.dm, []
        try:
            master(s, CRAIG, "Costumer")
            assert "direct messages" in dress(sent, ok=False)
            assert s.ask(1)["status"] == "blocked"
            dress(sent)
            answer(2, NELL, yes=False)
            assert sent[-1][0] == CRAIG and "rather not" in sent[-1][1]
            assert not said and not s.master_uses(CRAIG)
        finally:
            bot.dm = real
    with_board(run)


# ---------- the book ----------

def test_a_book_from_open_to_forfeits():
    s = setup()
    shown = {}

    class Post:
        async def edit(self, **kw):
            shown.update(kw)

    class Board:
        async def fetch_message(self, mid):
            return Post()

    real, bot.bot.get_channel = bot.bot.get_channel, lambda cid: Board()
    try:
        book_from_open_to_forfeits(s, shown)
    finally:
        bot.bot.get_channel = real


def book_from_open_to_forfeits(s, shown):
    master(s, CRAIG, "Bookmaker")
    assert "Open your book from `/job`" in call(bot.board_cmd, User(CRAIG), kind="Bookmaker - Banker", post="Odds here").said()
    kw = dict(question="Who wins the next Contest?", outcome1="Nell, 2 to 1", outcome2="Finn, 5 to 1")
    assert "once you are" in call(bot.book_open, User(NELL), **kw).said()
    assert "open" in call(bot.book_open, User(CRAIG), **kw).said()
    assert "this Season" in call(bot.book_open, User(CRAIG), **kw).said()

    def bet(user, n, forfeit):
        i = Interaction(User(user))
        asyncio.run(bot.place_bet(i, 1, n, forfeit))
        return i.said()

    assert "your own book" in bet(CRAIG, 0, "Nothing")
    bet(NELL, 0, "Sing")
    bet(FINN, 0, "Sweep the hall")
    bet(FINN, 1, "Wear the hat")                              # changed their mind
    assert len(s.bets(1)) == 2
    assert "<@3> bets: Wear the hat" in shown["embed"].description and "Sweep" not in shown["embed"].description
    assert "Only your own" in call(bot.book_settle, User(NELL), happened="1|0").said()
    call(bot.book_settle, User(CRAIG), happened="1|0")
    end = next(x for x in said if "The book is closed" in x)
    assert "Called it: <@2>" in end and "<@3>: Wear the hat" in end and "Sweep" not in end
    assert shown["view"] is None and "This is what happened" in shown["embed"].description
    assert "closed" in bet(OTTO, 0, "Too late")


def test_a_contest_master_who_does_not_play_is_not_limited():
    s = setup()
    boss = User(MASTER, staff=True)
    for _ in range(2):
        assert call(bot.chronicle_cmd, boss, kind="Artist - Laureate", entry="For an NPC artist.",
                    place="Longfall hall", named1=User(NELL)).response.view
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
