"""Drives handle_job_press with stand-in Discord objects, to prove the witness rules."""
import asyncio
import os
import tempfile
from datetime import datetime, timedelta, timezone

os.environ.setdefault("DISCORD_TOKEN", "x")
os.environ.setdefault("GUILD_ID", "1")
os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(), "p.db"))

import bot
import jobs
import logic
import roster
from store import Store
from test_jobs import ROWS, via_csv

CRAIG, NELL, FINN, MASTER = 1, 2, 3, 9


class Perms:
    administrator = False


class User:
    def __init__(self, uid, staff=False):
        self.id = uid
        self.display_name = f"user{uid}"
        self.bot = False
        self.roles = [type("R", (), {"id": 777})()] if staff else []
        self.guild_permissions = Perms()

    @property
    def mention(self):
        return f"<@{self.id}>"


class Msg:
    def __init__(self):
        self.content = None

    async def edit(self, content=None, **kw):
        self.content = content


class Resp:
    def __init__(self):
        self.deferred = False
        self.sent = []
        self.view = None
        self.embed = None

    async def defer(self, **kw):
        self.deferred = True

    async def send_message(self, content=None, view=None, embed=None, **kw):
        self.sent.append(content or "")
        self.view = view
        self.embed = embed

    async def edit_message(self, content=None, embed=None, view=None, **kw):
        # Only a menu still owed: the card also always carries the Job's buttons.
        self.edited = {"content": content, "embed": embed, "view": view if view and owed(view) else None}


class Followup:
    def __init__(self):
        self.sent = []

    async def send(self, text, **kw):
        self.sent.append(text)


class Interaction:
    def __init__(self, user, channel_id=500):
        self.user = user
        self.guild = type("G", (), {"id": 1})()
        self.response = Resp()
        self.followup = Followup()
        self.message = Msg()
        self.channel = type("Ch", (), {"id": channel_id})()

    async def original_response(self):
        m = Msg()
        m.id = 9999
        return m

    def last(self):
        return self.followup.sent[-1] if self.followup.sent else ""

    def said(self):
        return self.response.sent[-1] if self.response.sent else ""


def owed(view):
    """The menu a card still owes. Under it the card also carries the Job's buttons, always."""
    return next((x for x in view.children if isinstance(
        x, (bot.BiomeSelect, bot.ShrineSelect, bot.TellSelect, bot.JobTellSelect))), None)


LADDER = [(6, "Familiar Face"), (12, "Islander"), (24, "Household Name"),
          (48, "Pride of the Island"), (96, "Rivienne's Own")]


class FakeSheet:
    def __init__(self, settings):
        self._c = type("C", (), {"settings": settings, "ladder": LADDER, "rules": [],
                                 "colours": {}})()

    def get(self):
        return self._c


class FakeJobs:
    def __init__(self):
        self._d = jobs.parse(via_csv(ROWS))

    def get(self):
        return self._d


said = []


async def fake_say(channel_id, **kw):
    said.append(kw.get("content", ""))
    return Msg()


class FakeRoster:
    def __init__(self, trainers=()):
        self._t = list(trainers)

    def get(self):
        return self._t

    def by_discord(self, uid):
        return next((t for t in self._t if t.discord_id == uid), None)


# Each press lands in a week of its own unless a test pins one, because one witnessed Job
# scene counts a week for the character.
BASE = datetime(2027, 1, 4, 12, 0, tzinfo=timezone.utc)      # a Monday
WEEK = [0]


def at_week(n):
    WEEK[0] = n
    bot.now_local = lambda c: BASE + timedelta(weeks=WEEK[0])


def setup(settings=None, trainers=()):
    """Fresh store and stubs for each test."""
    said.clear()
    at_week(0)
    bot.rostersheet = FakeRoster(trainers)
    path = os.path.join(tempfile.mkdtemp(), "p.db")
    bot.store = Store(path)
    bot.sheet = FakeSheet(settings or {"time zone": "Europe/London",
                                       "staff who also play": ""})
    bot.jobsheet = FakeJobs()
    bot.say = fake_say
    bot.CALENDAR_CHANNEL = 4242
    bot.STAFF_ROLE = 777
    bot.store.set_job(CRAIG, "Writer", "")
    return bot.store


def claim(s, thread=500, job="Writer", claimant=CRAIG, age_days=0, shrine=""):
    cid = s.new_job_claim(thread, claimant, job, shrine)
    s.add_job_press(cid, claimant, True)
    if age_days:
        when = (datetime.now(timezone.utc) - timedelta(days=age_days)).isoformat()
        s.db.execute("UPDATE job_claims SET created_at=? WHERE id=?", (when, cid))
        s.db.commit()
    return cid


def press(cid, user, week=None):
    at_week(WEEK[0] + 1 if week is None else week)
    i = Interaction(user)
    asyncio.run(bot.handle_job_press(i, cid))
    return i


def test_first_witness_counts():
    s = setup()
    i = press(claim(s), User(NELL))
    assert "1 witnessed" in i.last(), i.last()
    assert s.job_scene_count(CRAIG, "Writer") == 1
    assert "Job scene, witnessed" in i.message.content
    assert "<@2>" in i.message.content


def test_cannot_witness_your_own():
    s = setup()
    i = press(claim(s), User(CRAIG))
    assert "your own claim" in i.last()
    assert s.job_scene_count(CRAIG, "Writer") == 0


def test_a_second_scene_the_same_week_is_refused_whoever_the_partner():
    s = setup()
    press(claim(s, thread=500), User(NELL), week=1)
    i = press(claim(s, thread=501), User(NELL), week=1)
    assert "already counted a Job scene this week" in i.last(), i.last()
    j = press(claim(s, thread=502), User(FINN), week=1)
    assert "already counted a Job scene this week" in j.last(), j.last()
    assert s.job_scene_count(CRAIG, "Writer") == 1


def test_a_second_scene_the_same_week_is_refused_whatever_the_job():
    s = setup()
    press(claim(s, thread=500), User(NELL), week=1)
    s.set_job(CRAIG, "Matchmaker", "")
    i = press(claim(s, thread=501, job="Matchmaker"), User(FINN), week=1)
    assert "already counted a Job scene this week" in i.last(), i.last()
    assert s.job_scene_count(CRAIG, "Matchmaker") == 0


def test_a_refused_claim_stays_open_and_counts_next_week():
    s = setup()
    press(claim(s, thread=500), User(NELL), week=1)
    cid = claim(s, thread=501)
    press(cid, User(FINN), week=1)                 # refused this week
    i = press(cid, User(FINN), week=2)             # pressed again on Monday
    assert "2 witnessed" in i.last(), i.last()


def test_two_witnesses_one_scene_counts_once():
    s = setup()
    cid = claim(s, thread=500)
    press(cid, User(NELL), week=1)
    i = press(cid, User(FINN), week=1)
    assert "stays at 1" in i.last(), i.last()
    assert s.job_scene_count(CRAIG, "Writer") == 1


def test_the_same_thread_never_counts_twice():
    s = setup()
    press(claim(s, thread=500), User(NELL), week=1)
    i = run_jobscene(User(CRAIG), channel_id=500)
    assert "already counted as one of your Job scenes" in i.said(), i.said()


def test_claiming_in_a_used_week_warns_but_does_not_refuse():
    s = setup()
    press(claim(s, thread=500), User(NELL), week=1)
    i = run_jobscene(User(CRAIG), channel_id=501)
    assert "can be witnessed from Monday" in i.said(), i.said()
    assert "is claiming a witnessed" in i.said()


def test_contest_master_does_not_count():
    s = setup()
    i = press(claim(s), User(MASTER, staff=True))
    assert "does not count as the witness" in i.last(), i.last()
    assert s.job_scene_count(CRAIG, "Writer") == 0


def test_staff_who_also_plays_does_count():
    # the sheet lists real Discord IDs, which are 15+ digits
    craig = 123456789012345678
    s = setup({"time zone": "Europe/London", "staff who also play": str(craig)})
    i = press(claim(s), User(craig, staff=True))
    assert "1 witnessed" in i.last(), i.last()


def test_lapsed_claim():
    s = setup()
    i = press(claim(s, age_days=logic.PRESS_DAYS + 1), User(NELL))
    assert "lapsed" in i.last()
    assert s.job_scene_count(CRAIG, "Writer") == 0


def test_rank_two_is_announced_at_eight():
    s = setup()
    for n in range(8):
        # a different partner each time, so every scene counts
        press(claim(s, thread=600 + n), User(100 + n))
    assert s.job_scene_count(CRAIG, "Writer") == 8
    assert any("Author" in m for m in said), said
    # and it is not announced twice
    said.clear()
    press(claim(s, thread=700), User(200))
    assert not any("Author" in m for m in said), said


def test_master_is_announced_at_thirtytwo():
    s = setup()
    for n in range(32):
        press(claim(s, thread=800 + n), User(300 + n))
    assert s.job_scene_count(CRAIG, "Writer") == 32
    assert any("Biographer" in m and "Master" in m for m in said), said


def test_unknown_claim():
    setup()
    i = press(99999, User(NELL))
    assert "no longer open" in i.last()


# ---------- /jobscene choosing a Job ----------

def run_jobscene(user, job=None, channel_id=500):
    bot.in_scenes = lambda ch: True          # stand in for a real Scenes thread
    i = Interaction(user, channel_id)
    asyncio.run(bot.jobscene_cmd.callback(i, job=job))
    return i


def test_jobscene_asks_when_you_have_no_job():
    s = setup()
    s.clear_job(CRAIG)
    i = run_jobscene(User(CRAIG))
    assert "Which Job was the scene?" in i.said(), i.said()
    assert s.job_choice(CRAIG) is None       # it asked, it did not guess


def test_jobscene_sets_the_job_when_you_name_one():
    s = setup()
    s.clear_job(CRAIG)
    i = run_jobscene(User(CRAIG), job="Builder")
    assert "Your Job is now **Builder**" in i.said(), i.said()
    assert "witnessed **Builder** Job scene" in i.said()
    assert s.job_choice(CRAIG)["job"] == "Builder"


def test_jobscene_uses_your_stored_job_without_asking():
    setup()                                  # Craig is already Press
    i = run_jobscene(User(CRAIG))
    assert "witnessed **Writer** Job scene" in i.said(), i.said()
    assert "Your Job is now" not in i.said()


def test_jobscene_refuses_a_job_you_do_not_hold():
    s = setup()                               # Craig is Press
    i = run_jobscene(User(CRAIG), job="Builder")
    assert "Your Job is **Writer**" in i.said(), i.said()
    assert "change it with" in i.said().lower()
    assert s.job_choice(CRAIG)["job"] == "Writer"     # not switched behind his back
    assert s.job_claim(1) is None                    # and no claim was opened


def test_jobscene_naming_your_own_job_is_fine():
    setup()
    i = run_jobscene(User(CRAIG), job="writer")       # case-insensitive
    assert "witnessed **Writer** Job scene" in i.said(), i.said()


def test_jobscene_unknown_job():
    s = setup()
    s.clear_job(CRAIG)
    i = run_jobscene(User(CRAIG), job="Plumber")
    assert "no Job called **Plumber**" in i.said(), i.said()
    assert s.job_choice(CRAIG) is None


def test_jobscene_innkeeper_points_at_job():
    """The /job-scene reply is public, so it points at /job rather than carrying a menu."""
    s = setup()
    s.clear_job(CRAIG)
    i = run_jobscene(User(CRAIG), job="Innkeeper")
    assert "run `/job`" in i.said(), i.said()
    assert s.job_choice(CRAIG)["job"] == "Innkeeper"


# ---------- /job picking a Job ----------

def run_job(user, job=None, biome=None, shrine=None):
    i = Interaction(user)
    asyncio.run(bot.job_cmd.callback(i, job=job, biome=biome, shrine=shrine))
    return i


def test_job_innkeeper_is_not_blocked_on_the_biome():
    """Both commands behave the same: set the Job, nudge about the biome, never refuse."""
    s = setup()
    s.clear_job(CRAIG)
    i = run_job(User(CRAIG), job="Innkeeper")
    assert s.job_choice(CRAIG)["job"] == "Innkeeper"
    assert "Pick where your house stands below" in i.said(), i.said()
    assert "Your Job is **Innkeeper**" in i.said()


def test_job_rerun_keeps_the_biome():
    s = setup()
    s.clear_job(CRAIG)
    run_job(User(CRAIG), job="Innkeeper", biome="Marsh")
    assert s.job_choice(CRAIG)["biome"] == "Marsh"
    run_job(User(CRAIG), job="Innkeeper")            # no biome given
    assert s.job_choice(CRAIG)["biome"] == "Marsh", "re-running wiped the biome"


def test_job_changing_job_clears_a_stale_biome():
    s = setup()
    s.clear_job(CRAIG)
    run_job(User(CRAIG), job="Innkeeper", biome="Marsh")
    run_job(User(CRAIG), job="Writer")
    assert s.job_choice(CRAIG)["biome"] == ""


def test_innkeeper_gets_a_biome_menu():
    s = setup()
    s.clear_job(CRAIG)
    i = run_job(User(CRAIG), job="Innkeeper")
    v = i.response.view
    assert v is not None, "no menu was offered"
    sel = v.children[0]
    labels = [o.label for o in sel.options]
    values = [o.value for o in sel.options]
    assert len(labels) == 10
    assert "Sinkfield (Marsh)" in labels and "Aurelle (City)" in labels
    assert values == logic.BIOMES          # the biome is what gets stored, not the place name


def test_the_card_says_the_biome_is_missing():
    f = {x.name: x.value for x in card("Innkeeper").fields}
    where = next(v for k, v in f.items() if "Where" in k)
    assert "Not set yet" in where, where


def test_viewing_an_unset_innkeeper_offers_the_menu_again():
    """Dismissing the first message must not leave a player stuck."""
    s = setup()
    s.clear_job(CRAIG)
    run_job(User(CRAIG), job="Innkeeper")
    i = run_job(User(CRAIG))                     # plain /job, viewing
    assert owed(i.response.view) is not None, "the menu did not come back"


def test_picking_from_the_menu_sets_the_biome():
    s = setup()
    s.clear_job(CRAIG)
    i = run_job(User(CRAIG), job="Innkeeper")
    sel = i.response.view.children[0]
    sel._values = ["Marsh"]                      # the player clicks Sinkfield (Marsh)
    pick = Interaction(User(CRAIG))
    asyncio.run(sel.callback(pick))
    assert s.job_choice(CRAIG)["biome"] == "Marsh"
    assert "Sinkfield (Marsh)" in pick.response.edited.get("content", "")
    f = {x.name: x.value for x in pick.response.edited["embed"].fields}
    assert next(v for k, v in f.items() if "Where" in k) == "Sinkfield (Marsh), the biome you chose"


def test_a_set_innkeeper_gets_no_menu():
    s = setup()
    s.clear_job(CRAIG)
    run_job(User(CRAIG), job="Innkeeper", biome="Marsh")
    i = run_job(User(CRAIG))
    assert owed(i.response.view) is None


def test_other_jobs_never_get_a_menu():
    s = setup()
    for name in ("Writer", "Ranger", "Captain", "Builder"):
        s.clear_job(CRAIG)
        i = run_job(User(CRAIG), job=name)
        assert owed(i.response.view) is None, name


def test_menu_refuses_someone_elses_card():
    s = setup()
    s.clear_job(CRAIG)
    i = run_job(User(CRAIG), job="Innkeeper")
    sel = i.response.view.children[0]
    sel._values = ["Marsh"]
    other = Interaction(User(NELL))
    asyncio.run(sel.callback(other))
    assert "Not yours" in other.said()
    assert s.job_choice(CRAIG)["biome"] == ""


def test_menu_after_changing_job_does_nothing():
    """A stale menu from an old card must not write a biome onto the new Job."""
    s = setup()
    s.clear_job(CRAIG)
    i = run_job(User(CRAIG), job="Innkeeper")
    sel = i.response.view.children[0]
    run_job(User(CRAIG), job="Writer")            # changed Job before clicking
    sel._values = ["Marsh"]
    late = Interaction(User(CRAIG))
    asyncio.run(sel.callback(late))
    assert "no longer **Innkeeper**" in late.said()
    assert s.job_choice(CRAIG)["job"] == "Writer"
    assert s.job_choice(CRAIG)["biome"] == ""


def test_job_rejects_a_biome_that_is_not_one():
    s = setup()
    s.clear_job(CRAIG)
    i = run_job(User(CRAIG), job="Innkeeper", biome="Atlantis")
    assert "is not a biome" in i.said()
    assert s.job_choice(CRAIG) is None


# ---------- the /job card ----------

def card(job_name, biome="", shrine=""):
    setup()
    bot.store.set_job(CRAIG, job_name, biome, shrine)
    data = bot.jobsheet.get()
    return bot.job_embed(User(CRAIG), data.job(job_name),
                         bot.store.job_choice(CRAIG), bot.sheet.get(), data)


def fields(emb):
    return {f.name: f.value for f in emb.fields}


def test_anywhere_jobs_show_no_where_line():
    f = fields(card("Writer"))
    assert not any("Where" in k for k in f), f
    assert "Rank" in f and "Witnessed Job scenes" in f


def test_rooted_jobs_show_named_places():
    f = fields(card("Captain"))
    where = next(v for k, v in f.items() if "Where" in k)
    assert "Saltreach (Beach)" in where and "Pualani (Tropics)" in where, where


def test_anywhere_but_city_is_printed_as_the_handbook_does():
    f = fields(card("Ranger"))
    where = next(v for k, v in f.items() if "Where" in k)
    assert where == "Anywhere but City", where


def test_innkeeper_card_reads_cleanly():
    f = fields(card("Innkeeper", biome="Marsh"))
    where = next(v for k, v in f.items() if "Where" in k)
    assert where == "Sinkfield (Marsh), the biome you chose", where
    # and with no biome set the card says so, rather than restating the Job's own wording
    f2 = fields(card("Innkeeper"))
    assert next(v for k, v in f2.items() if "Where" in k) == "**Not set yet.** Pick it from the menu."


def test_master_effect_is_marked_locked_at_rank_one():
    emb = card("Writer")
    assert any("locked until rank 3" in f.name for f in emb.fields), fields(emb)


# ---------- the Shrinewarden's four tracks ----------

def become_warden(s, shrine=None, user=CRAIG):
    s.clear_job(user)
    i = run_job(User(user), job="Shrinewarden")
    if shrine:
        s.set_shrine(user, shrine)
    return i


def test_warden_is_asked_for_a_shrine():
    s = setup()
    i = become_warden(s)
    v = i.response.view
    assert v is not None, "no shrine menu"
    opts = v.children[0].options
    assert [o.value for o in opts] == ["Thunder", "Ice", "Sea", "Fire"]
    assert "Sea Shrine (Saltreach, Chichenote)" in [o.label for o in opts]
    assert "tends one shrine at a time" in i.said()
    f = {x.name: x.value for x in i.response.embed.fields}
    assert "No shrine yet" in next(v for k, v in f.items() if "Where" in k)


def test_picking_a_shrine_sets_the_track_and_the_where():
    s = setup()
    i = become_warden(s)
    sel = i.response.view.children[0]
    sel._values = ["Sea"]
    p = Interaction(User(CRAIG))
    asyncio.run(sel.callback(p))
    assert s.job_choice(CRAIG)["shrine"] == "Sea"
    f = {x.name: x.value for x in p.response.edited["embed"].fields}
    where = next(v for k, v in f.items() if "Where" in k)
    assert "Saltreach (Beach)" in where and "Chichenote (Desert)" in where, where
    assert "Shrine you tend" in f


def test_jobscene_needs_a_shrine_first():
    s = setup()
    become_warden(s)
    i = run_jobscene(User(CRAIG))
    assert "pick one first" in i.said(), i.said()


def test_scenes_credit_the_tended_shrine_only():
    s = setup()
    become_warden(s, "Thunder")
    for n in range(3):
        press(claim(s, thread=900 + n, job="Shrinewarden", shrine="Thunder"), User(400 + n))
    assert s.job_scene_count(CRAIG, "Shrinewarden", shrine="Thunder") == 3
    assert s.job_scene_count(CRAIG, "Shrinewarden", shrine="Ice") == 0


def test_switching_shrine_keeps_the_old_rank():
    s = setup()
    become_warden(s, "Thunder")
    for n in range(8):
        press(claim(s, thread=910 + n, job="Shrinewarden", shrine="Thunder"), User(410 + n))
    assert logic.job_rank(s.job_scene_count(CRAIG, "Shrinewarden", shrine="Thunder")) == 2
    # move to the Ice Shrine: a fresh track, starting at Novice
    i = run_job(User(CRAIG), shrine="Ice")
    assert s.job_choice(CRAIG)["shrine"] == "Ice"
    assert s.job_scene_count(CRAIG, "Shrinewarden", shrine="Ice") == 0
    f = {x.name: x.value for x in i.response.embed.fields}
    assert f["Rank"] == "1 of 3"
    assert "Thunder Shrine: Tender" in f.get("Your other shrines", ""), f
    # and going back resumes
    j = run_job(User(CRAIG), shrine="Thunder")
    assert "pick up where you left off, at 8 scenes" in j.said(), j.said()


def test_switching_shrine_midweek_cannot_double_count():
    """The weekly cap is per character per week, so the shrine is not part of the key."""
    s = setup()
    become_warden(s, "Thunder")
    i = press(claim(s, thread=920, job="Shrinewarden", shrine="Thunder"), User(NELL), week=1)
    assert "1 witnessed" in i.last(), i.last()
    s.set_shrine(CRAIG, "Ice")
    j = press(claim(s, thread=921, job="Shrinewarden", shrine="Ice"), User(FINN), week=1)
    assert "already counted" in j.last(), j.last()
    assert s.job_scene_count(CRAIG, "Shrinewarden", shrine="Ice") == 0


def test_rank_announcement_names_the_shrine_and_repeats_per_shrine():
    s = setup()
    become_warden(s, "Thunder")
    for n in range(8):
        press(claim(s, thread=930 + n, job="Shrinewarden", shrine="Thunder"), User(430 + n))
    assert any("Tender of the Thunder Shrine" in m for m in said), said
    said.clear()
    s.set_shrine(CRAIG, "Ice")
    for n in range(8):
        press(claim(s, thread=940 + n, job="Shrinewarden", shrine="Ice"), User(440 + n))
    assert any("Tender of the Ice Shrine" in m for m in said), said


def test_the_wayshrine_is_once_ever_not_once_per_shrine():
    s = setup()
    become_warden(s, "Thunder")
    for n in range(32):
        press(claim(s, thread=1000 + n, job="Shrinewarden", shrine="Thunder"), User(500 + n))
    assert any("raise a wayshrine to the Thunder Shrine in another biome" in m for m in said), said
    assert s.get("wayshrine:1") == "Thunder"
    said.clear()
    s.set_shrine(CRAIG, "Fire")
    for n in range(32):
        press(claim(s, thread=1100 + n, job="Shrinewarden", shrine="Fire"), User(600 + n))
    assert any("Elder of the Fire Shrine" in m for m in said), said
    assert any("wayshrine is already raised, from an earlier shrine" in m for m in said), said
    assert s.get("wayshrine:1") == "Thunder"       # unchanged


def test_a_claim_keeps_its_shrine_when_the_warden_switches():
    """A scene claimed at one shrine must not credit another if the Warden moves meanwhile."""
    s = setup()
    become_warden(s, "Thunder")
    cid = claim(s, thread=1200, job="Shrinewarden", shrine="Thunder")
    s.set_shrine(CRAIG, "Ice")
    press(cid, User(NELL))
    assert s.job_scene_count(CRAIG, "Shrinewarden", shrine="Thunder") == 1
    assert s.job_scene_count(CRAIG, "Shrinewarden", shrine="Ice") == 0


# ---------- tells ----------

def warden_at_rank(s, shrine, scenes, base=2000):
    become_warden(s, shrine)
    for n in range(scenes):
        press(claim(s, thread=base + n, job="Shrinewarden", shrine=shrine), User(base + n))


def test_no_tell_at_novice():
    s = setup()
    warden_at_rank(s, "Thunder", 3)
    i = run_job(User(CRAIG))
    assert owed(i.response.view) is None, "a tell was offered at Novice"
    f = {x.name: x.value for x in i.response.embed.fields}
    assert "None yet" in f["Your tells at the Thunder Shrine"]


def test_one_tell_at_tender_and_a_second_at_elder():
    s = setup()
    warden_at_rank(s, "Thunder", 8)
    i = run_job(User(CRAIG))
    sel = i.response.view.children[0]
    assert len(sel.options) == 5                 # the shrine's four, then "Write my own"
    sel._values = ["T2"]
    p = Interaction(User(CRAIG)); asyncio.run(sel.callback(p))
    assert [t["tell_id"] for t in s.tells(CRAIG, "Thunder")] == ["T2"]
    # at Tender the pick is done, so no further menu
    assert p.response.edited["view"] is None
    # on to Elder
    warden_at_rank(s, "Thunder", 0)
    for n in range(32):
        press(claim(s, thread=3000 + n, job="Shrinewarden", shrine="Thunder"), User(3000 + n))
    i2 = run_job(User(CRAIG))
    sel2 = i2.response.view.children[0]
    assert len(sel2.options) == 4, "the tell already taken was offered again"
    assert "T2" not in [o.value for o in sel2.options]


def test_a_pending_tell_waits_rather_than_being_lost():
    s = setup()
    warden_at_rank(s, "Ice", 8)
    run_job(User(CRAIG))                    # offered, not taken
    assert s.tells(CRAIG, "Ice") == []
    i = run_job(User(CRAIG))                # comes back later
    assert owed(i.response.view) is not None
    f = {x.name: x.value for x in i.response.embed.fields}
    assert "1 to pick" in f["Your tells at the Ice Shrine"]


def test_tells_are_per_shrine():
    s = setup()
    warden_at_rank(s, "Thunder", 8)
    i = run_job(User(CRAIG))
    sel = i.response.view.children[0]
    sel._values = ["T1"]
    asyncio.run(sel.callback(Interaction(User(CRAIG))))
    s.set_shrine(CRAIG, "Sea")
    for n in range(8):
        press(claim(s, thread=4000 + n, job="Shrinewarden", shrine="Sea"), User(4000 + n))
    i2 = run_job(User(CRAIG))
    sel2 = i2.response.view.children[0]
    assert {o.value for o in sel2.options} == {"S1", "S2", "S3", "S4", bot.OWN_TELL}


def test_a_stale_tell_menu_cannot_be_used_after_switching():
    s = setup()
    warden_at_rank(s, "Thunder", 8)
    i = run_job(User(CRAIG))
    sel = i.response.view.children[0]
    s.set_shrine(CRAIG, "Ice")
    sel._values = ["T1"]
    late = Interaction(User(CRAIG))
    asyncio.run(sel.callback(late))
    assert "no longer tending the Thunder Shrine" in late.said(), late.said()
    assert s.tells(CRAIG, "Thunder") == []


def test_tells_show_on_the_card_and_survive_a_switch():
    s = setup()
    warden_at_rank(s, "Fire", 8)
    i = run_job(User(CRAIG))
    sel = i.response.view.children[0]
    sel._values = ["F3"]
    asyncio.run(sel.callback(Interaction(User(CRAIG))))
    s.set_shrine(CRAIG, "Thunder")
    s.set_shrine(CRAIG, "Fire")
    f = {x.name: x.value for x in run_job(User(CRAIG)).response.embed.fields}
    assert "warm to the touch" in f["Your tells at the Fire Shrine"]


def test_reset_clears_shrine_progress_and_tells():
    s = setup()
    warden_at_rank(s, "Thunder", 8)
    i = run_job(User(CRAIG))
    sel = i.response.view.children[0]
    sel._values = ["T1"]
    asyncio.run(sel.callback(Interaction(User(CRAIG))))
    s.reset_user(CRAIG, 99)
    assert s.job_choice(CRAIG) is None
    assert s.tells(CRAIG) == []
    assert s.job_scene_count(CRAIG, "Shrinewarden", shrine="Thunder") == 0
    assert s.get("wayshrine:1") is None


# ---------- the Chronicle's list now comes off the sheet ----------

def test_entry_types_come_from_the_sheet():
    setup()
    kinds = bot.entry_types()
    assert kinds[:2] == ["Landmark (founders)", "Master Contest win"]
    assert len(kinds) == 19, kinds
    assert "Writer - Biographer" in kinds
    assert not any(k.startswith("Rancher") for k in kinds)


def test_entry_types_fall_back_when_the_sheet_is_unreachable():
    setup()

    class Broken:
        def get(self):
            raise RuntimeError("no sheet")

    bot.jobsheet = Broken()
    kinds = bot.entry_types()
    assert len(kinds) == 19, kinds
    assert "Writer - Biographer" in kinds
    # and the safety net is exactly what the sheet would give
    setup()
    assert kinds == bot.entry_types()


def run_chronicle(user, kind, entry="a long enough line"):
    i = Interaction(user)
    asyncio.run(bot.chronicle_cmd.callback(i, kind=kind, entry=entry))
    return i


def test_chronicle_rejects_a_kind_not_on_the_list():
    setup()
    i = run_chronicle(User(CRAIG), "Writer - Supreme Overlord")
    assert "not one of the Chronicle's entry kinds" in i.said(), i.said()
    assert i.response.view is None            # no confirm button, so nothing can be written


def test_chronicle_accepts_a_kind_from_the_sheet():
    s = setup()
    job_at(s, "Writer", 32)
    i = Interaction(User(CRAIG))
    asyncio.run(bot.chronicle_cmd.callback(i, kind="writer - biographer",      # typed in lower case
                                           entry="a long enough line", named1=User(NELL)))
    assert "**Writer - Biographer**" in i.said(), i.said()     # normalised to the sheet's spelling
    assert i.response.view is not None


def test_chronicle_rejects_a_board_only_job():
    setup()
    i = run_chronicle(User(CRAIG), "Fixer - Patron")
    assert "not one of the Chronicle's entry kinds" in i.said(), i.said()


# ---------- /profile ----------

def run_profile(user, target=None):
    i = Interaction(user)
    asyncio.run(bot.profile_cmd.callback(i, player=target))
    return i


NELL_T = roster.Trainer(sheet_id="abc", name="Nell Sedgley", cls="Student",
                        archetype="Technician", level="1", discord_id=CRAIG)


def test_profile_uses_the_roster_name_and_class():
    s = setup(trainers=[NELL_T])
    s.clear_job(CRAIG)
    run_job(User(CRAIG), job="Writer")
    e = run_profile(User(CRAIG)).response.embed
    f = {x.name: x.value for x in e.fields}
    assert e.title == "Nell Sedgley"
    assert f["Class"] == "Student", f["Class"]
    assert f["Class level"] == "1"
    assert f["Jobs"].startswith("Writer - Scribbler (now): 0 scenes"), f["Jobs"]


def test_profile_without_a_roster_entry_still_works():
    s = setup()                       # nobody in the roster
    s.clear_job(CRAIG)
    run_job(User(CRAIG), job="Builder")
    e = run_profile(User(CRAIG)).response.embed
    assert e.title == "user1"         # falls back to the Discord name
    assert e.footer.text and "Discord ID" in e.footer.text
    f = {x.name: x.value for x in e.fields}
    assert f["Jobs"].startswith("Builder - Hand (now): 0 scenes"), f["Jobs"]


def test_profile_shows_a_wardens_shrine_and_tells():
    s = setup(trainers=[NELL_T])
    warden_at_rank(s, "Sea", 8)
    i = run_job(User(CRAIG))
    sel = i.response.view.children[0]
    sel._values = ["S2"]
    asyncio.run(sel.callback(Interaction(User(CRAIG))))
    f = {x.name: x.value for x in run_profile(User(CRAIG)).response.embed.fields}
    assert f["Jobs"].startswith("Shrinewarden - Tender of the Sea Shrine (now): 8 scenes, 24 more to "), f["Jobs"]
    assert "tide is turning" in f["Tells"]


def test_profile_never_shows_anything_competitive():
    """Only what a rival could learn by watching. No builds, no scores, no Moves."""
    s = setup(trainers=[NELL_T])
    s.clear_job(CRAIG)
    run_job(User(CRAIG), job="Writer")
    e = run_profile(User(CRAIG)).response.embed
    blob = " ".join([e.title or ""] + [f"{x.name} {x.value}" for x in e.fields]).lower()
    for banned in ("move", "appeal", "jam", "score", "stat", "commitment",
                   "path", "specialis", "roster"):
        assert banned not in blob, banned


def test_profile_of_another_player():
    s = setup(trainers=[NELL_T])
    s.clear_job(NELL)
    run_job(User(NELL), job="Matchmaker")
    e = run_profile(User(CRAIG), target=User(NELL)).response.embed
    f = {x.name: x.value for x in e.fields}
    assert f["Jobs"].startswith("Matchmaker - Friend of a Friend (now): 0 scenes, 8 more to "), f["Jobs"]


def test_profile_is_public():
    """A profile is meant to be seen, so it is not ephemeral."""
    import inspect
    src = inspect.getsource(bot.profile_cmd.callback)
    last = src[src.rindex("interaction.response.send_message"):]
    assert "ephemeral" not in last, "the profile should be public"


# ---------- Job tells, every Job ----------

def job_at(s, job, scenes, base=5000, user=CRAIG):
    s.set_job(user, job, "")
    for n in range(scenes):
        press(claim(s, thread=base + n, job=job, claimant=user), User(base + n))


def test_job_tell_offered_at_rank_two_not_before():
    s = setup()
    job_at(s, "Writer", 7)
    assert owed(run_job(User(CRAIG)).response.view) is None
    press(claim(s, thread=5100), User(5100))
    i = run_job(User(CRAIG))
    sel = i.response.view.children[0]
    assert [o.value for o in sel.options] == ["WRI1", "WRI2", "WRI3", "WRI4", bot.OWN_TELL]
    f = fields(i.response.embed)
    assert "1 to pick" in f["Your tells"]


def test_job_tell_pick_then_a_second_at_master():
    s = setup()
    job_at(s, "Writer", 8)
    sel = run_job(User(CRAIG)).response.view.children[0]
    sel._values = ["WRI2"]
    p = Interaction(User(CRAIG)); asyncio.run(sel.callback(p))
    assert [t["tell_id"] for t in s.tells(CRAIG, job="Writer")] == ["WRI2"]
    assert p.response.edited["view"] is None
    job_at(s, "Writer", 32, base=6000)
    sel2 = run_job(User(CRAIG)).response.view.children[0]
    assert "WRI2" not in [o.value for o in sel2.options] and len(sel2.options) == 4


def test_a_job_tell_cannot_be_taken_early():
    s = setup()
    job_at(s, "Writer", 8)
    sel = run_job(User(CRAIG)).response.view.children[0]
    sel._values = ["WRI1"]
    asyncio.run(sel.callback(Interaction(User(CRAIG))))
    sel._values = ["WRI3"]                       # the same stale menu, clicked again
    late = Interaction(User(CRAIG)); asyncio.run(sel.callback(late))
    assert "no Writer tell left" in late.said(), late.said()
    assert len(s.tells(CRAIG, job="Writer")) == 1


def test_tells_and_master_survive_a_job_switch_but_the_ways_in_do_not():
    s = setup(trainers=[NELL_T])
    job_at(s, "Writer", 32)
    sel = run_job(User(CRAIG)).response.view.children[0]
    sel._values = ["WRI2"]
    asyncio.run(sel.callback(Interaction(User(CRAIG))))
    run_job(User(CRAIG), job="Matchmaker")
    i = run_job(User(CRAIG))
    assert i.response.embed.description.endswith("r")          # the Matchmaker's own ideas only
    assert "Matchmaker" in i.response.embed.title
    f = fields(run_profile(User(CRAIG)).response.embed)
    assert "fill in behind them" in f["Tells"]                  # the Writer tell is kept
    jobs = f["Jobs"].splitlines()
    assert jobs[0].startswith("Matchmaker - Friend of a Friend (now)"), jobs
    assert "Writer - Biographer: 32 scenes, Master" in jobs, jobs


def test_the_card_shows_the_group():
    emb = card("Builder")
    assert emb.description.startswith("*Stage Job.* Stage Jobs shape the live moment.")
    assert card("Fixer").description.startswith("*Shadows Job.*")


# ---------- Homegrown Settled In ----------

def homegrown(level="3", region="Greenland"):
    return roster.Trainer(sheet_id="hg", name="Parry", cls="Homegrown", archetype="Devotee",
                          level=level, discord_id=CRAIG,
                          commitment=f"Homegrown - L{level} - Region: {region}")


def test_settled_in_ranks_up_at_six_and_twentyfour_in_the_home_region():
    s = setup(trainers=[homegrown()])
    job_at(s, "Rancher", 6)                    # Woods, Hill, City: in Greenland
    assert any("Drover" in m for m in said), said
    job_at(s, "Rancher", 24, base=7000)
    assert any("Yardmaster" in m for m in said), said


def test_settled_in_does_not_apply_outside_the_home_region():
    s = setup(trainers=[homegrown(region="Hardland")])
    job_at(s, "Captain", 6)                 # coast and marsh, not Hardland
    assert not any("Skipper" in m for m in said), said
    job_at(s, "Captain", 2, base=7000)
    assert any("Skipper" in m for m in said), said


def test_settled_in_needs_class_level_three():
    s = setup(trainers=[homegrown(level="2")])
    job_at(s, "Rancher", 6)
    assert not any("Drover" in m for m in said), said


def test_settled_in_card_says_so():
    s = setup(trainers=[homegrown()])
    s.set_job(CRAIG, "Writer", "")
    f = fields(run_job(User(CRAIG)).response.embed)
    assert "6 more for rank 2" in f["Next rank"], f
    assert "Settled In" in f


def test_thresholds_follow_bot_settings():
    s = setup({"time zone": "Europe/London", "staff who also play": "",
               "job rank 2 scenes": "10", "job master scenes": "40"})
    s.set_job(CRAIG, "Writer", "")
    f = fields(run_job(User(CRAIG)).response.embed)
    assert "10 more for rank 2" in f["Next rank"], f


# ---------- Discord roles ----------

class FakeRole:
    def __init__(self, name):
        self.name, self.id = name, hash(name)


class FakeMember:
    def __init__(self, roles=(), forbid=False):
        self.roles = [FakeRole(n) for n in roles]
        self.forbid = forbid

    async def add_roles(self, role, reason=None):
        if self.forbid:
            raise bot.discord.Forbidden(type("R", (), {"status": 403, "reason": "x"})(), "no")
        self.roles.append(role)

    async def remove_roles(self, role, reason=None):
        if self.forbid:
            raise bot.discord.Forbidden(type("R", (), {"status": 403, "reason": "x"})(), "no")
        self.roles = [r for r in self.roles if r.name != role.name]


class FakeGuild:
    def __init__(self, member):
        self.member, self.roles = member, []

    def get_member(self, uid):
        return self.member

    async def create_role(self, name, colour=None, reason=None):
        r = FakeRole(name)
        self.roles.append(r)
        return r


def run_role(member, job):
    setup()
    bot.get_role = lambda g, n, c: _role(n)
    return asyncio.run(bot.sync_job_role(FakeGuild(member), CRAIG, job, bot.jobsheet.get()))


async def _role(name):
    return FakeRole(name)


def test_every_job_role_is_granted_and_the_old_one_removed():
    m = FakeMember(["Press", "Matchmaker", "Friends"])
    setup()
    for job in bot.jobsheet.get().names():
        assert run_role(m, job) == ""
        names = {r.name for r in m.roles}
        assert job in names and "Press" not in names and "Friends" in names
        assert len(names & set(bot.jobsheet.get().names())) == 1


def test_a_role_too_low_tells_the_player():
    note = run_role(FakeMember(forbid=True), "Fixer")
    assert "drag its own role above all the Job roles" in note


# ---------- the Board ----------

def run_board(user, kind, post="A long enough notice", **more):
    i = Interaction(user)
    asyncio.run(bot.board_cmd.callback(i, kind=kind, post=post, **more))
    return i


def test_board_takes_the_board_jobs_only():
    s = setup()
    for n, job in enumerate(("Bookmaker", "Daredevil", "Fixer")):
        for k in range(32):      # straight into the store: these Trainers are Masters already
            s.add_job_scene(CRAIG, job, NELL, f"{n}-{k}", 9000 + n * 100 + k)
    bot.BOARD_CHANNEL = 31
    bot.say = board_say
    for kind, more in (("Daredevil - Record-holder", dict(
            week="2027-01-11")),
                       ("Fixer - Patron", dict(trainer=User(NELL)))):
        said.clear()
        i = run_board(User(CRAIG), kind, **more)
        assert "Posted to the Board" in i.said(), (kind, i.said())
    for kind in ("Ranger - Wayfinder", "Rancher - Yardmaster", "Musician - Bandleader",
                 "Builder - Master Builder", "Writer - Biographer"):
        i = run_board(User(CRAIG), kind)
        assert "not one of the Board's post kinds" in i.said(), kind
    for kind in ("Looking for", "Offering"):      # anybody may ask for a scene
        assert "Posted to the Board" in run_board(User(FINN), kind).said()


class BoardMsg(Msg):
    id = 4321
    jump_url = "https://discord/board/1"
    channel = type("Ch", (), {"id": 31})()


async def board_say(channel_id, **kw):
    said.append((channel_id, kw))
    return BoardMsg()


def test_a_fixer_debt_posts_to_the_board():
    s = setup()
    bot.BOARD_CHANNEL = 31
    bot.say = board_say
    s.set_job(CRAIG, "Fixer", "")
    i = Interaction(User(CRAIG))
    asyncio.run(bot.debt_post.callback(i, owed_by=User(NELL), helped_with="a dock pass"))
    assert "Debt #1 is on the Board" in i.said(), i.said()
    ch, kw = said[-1]
    assert ch == 31 and "<@2> owes <@1> one favour" in kw["embed"].description
    d = s.debt(1)
    assert d["status"] == "owed" and d["message_id"] == 4321
    assert [x["id"] for x in s.debts_owed_by(NELL)] == [1]
    assert [x["id"] for x in s.debts_held(CRAIG)] == [1]


def test_only_a_fixer_posts_debts():
    s = setup()
    bot.BOARD_CHANNEL = 31
    i = Interaction(User(CRAIG))                  # Craig is a Writer
    asyncio.run(bot.debt_post.callback(i, owed_by=User(NELL), helped_with="a dock pass"))
    assert "Only a Fixer" in i.said()
    assert s.debt(1) is None


def test_a_refused_debt_is_marked_defaulted_and_a_handed_on_one_moves():
    s = setup()
    bot.BOARD_CHANNEL = 31
    bot.say = board_say
    s.set_job(CRAIG, "Fixer", "")
    asyncio.run(bot.debt_post.callback(Interaction(User(CRAIG)), owed_by=User(NELL),
                                       helped_with="a dock pass"))
    asyncio.run(bot.debt_post.callback(Interaction(User(CRAIG)), owed_by=User(NELL),
                                       helped_with="a word with the harbourmaster"))
    bot.refresh_debt = lambda did: _none()
    # Nell cannot mark her own debt
    n = Interaction(User(NELL)); asyncio.run(bot.debt_defaulted.callback(n, number=1))
    assert "Only the person the favour is owed to" in n.said()
    asyncio.run(bot.debt_defaulted.callback(Interaction(User(CRAIG)), number=1))
    assert s.debt(1)["status"] == "defaulted"
    # the second is handed on to Finn, who now holds it
    asyncio.run(bot.debt_handon.callback(Interaction(User(CRAIG)), number=2, to=User(FINN)))
    assert [x["id"] for x in s.debts_held(FINN)] == [2]
    assert s.debts_held(CRAIG) == []
    c = Interaction(User(CRAIG)); asyncio.run(bot.debt_repaid.callback(c, number=2))
    assert "Only the person" in c.said()
    asyncio.run(bot.debt_repaid.callback(Interaction(User(FINN)), number=2))
    assert s.debt(2)["status"] == "repaid"


async def _none():
    return None


def test_profile_class_commitment_path_and_every_job():
    for text, want in (("Typecast - L1 - Type: Ice (Winter's Breath)", "Ice"),
                       ("Homegrown - L1 - Region: Greenland", "Greenland"),
                       ("Courtier - L1 - Reputation: Beauty", "Beauty"), ("", "")):
        assert roster.Trainer(commitment=text).committed == want, text
    ice = roster.Trainer(sheet_id="abc", name="Nell Sedgley", cls="Typecast",
                         archetype="Devotee", level="3", discord_id=CRAIG,
                         commitment="Typecast - L1 - Type: Ice (Winter's Breath)",
                         path="Innate")
    s = setup(trainers=[ice])
    job_at(s, "Writer", 10)
    run_job(User(CRAIG), job="Matchmaker")
    f = fields(run_profile(User(CRAIG)).response.embed)
    assert f["Class"] == "Typecast (Ice)", f["Class"]
    assert f["Path"] == "Innate"
    jobs = f["Jobs"].splitlines()
    assert jobs[0].startswith("Matchmaker - Friend of a Friend (now): 0 scenes"), jobs
    assert jobs[1].startswith("Writer - ") and ": 10 scenes, 22 more to " in jobs[1], jobs
    assert f["Calendar Stamps"].startswith("0"), f["Calendar Stamps"]
    assert "Stamps" not in f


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
