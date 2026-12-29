"""Every Master effect from start to finish, played through the buttons and forms players use."""
from datetime import datetime, timedelta, timezone

import bot
import effects
import store
import test_season as ts
from test_jobpress import CRAIG, FINN, NELL, User
from test_menus import Press, check_view, command, fill, press, run, setup as menu_setup

OTTO, PIA, QUIN, ROSA = 5, 6, 7, 8
ALL = (NELL, FINN, OTTO, PIA, QUIN)
S, O, E = "Once a Season.", "Once every other Season.", "Once ever."
LIMITS = {        # as printed in Between Contests
    "Builder": E, "Costumer": S, "Caller": E, "Writer": S, "Artist": E, "Musician": S, "Mystic": O, "Shrinewarden": S,
    "Gravekeeper": E, "Bookmaker": S, "Smuggler": O, "Fixer": O, "Captain": E, "Vigilante": O, "Envoy": O,
    "Ranger": "Once a Season, for you and one other Trainer.", "Daredevil": O, "Researcher": E, "Matchmaker": S,
    "Rancher": "Once a Season, for you and one other Trainer.", "Innkeeper": E}


class Post:
    """One message on the Board or in the calendar channel."""
    n = 100

    def __init__(self, cid, kw):
        Post.n += 1
        self.id, self.channel, self.kw = Post.n, type("C", (), {"id": cid})(), kw
        self.jump_url = f"https://x/{self.id}"

    async def edit(self, **kw):
        self.kw.update(kw)

    def text(self):
        e = self.kw.get("embed")
        return (self.kw.get("content") or "") + (f"{e.title}\n{e.description}" if e else "")


posts, dms, broken = [], [], []


class World:
    """A Season that has begun, one Master, and a clock the test moves."""

    def __init__(self, job, uid=CRAIG):
        self.s, self.job, self.uid = menu_setup(), job, uid
        for j in bot.jobsheet.get().jobs:
            j.effect = LIMITS[j.name] + " Do a thing."
        posts.clear(), dms.clear(), broken.clear()
        bot.CALENDAR_CHANNEL = 41

        async def say(cid, **kw):
            if broken:
                raise RuntimeError("Discord is down")
            assert len(kw.get("content") or "") <= 2000
            if kw.get("view"):
                check_view(kw["view"])
            posts.append(Post(cid, kw))
            return posts[-1]

        async def dm(user_id, text, view=None):
            dms.append((user_id, text, view))
            return True
        bot.say, bot.dm = say, dm

        class Channel:
            async def fetch_message(self, mid):
                return next(p for p in posts if p.id == mid)
        bot.bot.get_channel = lambda cid: Channel()
        guild = Press(uid).guild
        bot.bot.get_guild = lambda gid: guild
        self.day = datetime(2027, 1, 6, 12, tzinfo=timezone.utc)      # the Wednesday of week 1
        bot.now_local = lambda c: self.day
        store.now_iso = lambda: self.day.isoformat()
        if job == "Shrinewarden":
            self.s.set_job(uid, job)
            self.s.set_shrine(uid, "Ice")
            for k in range(32):
                self.s.add_job_scene(uid, job, 99, f"w{k}", 7000 + k, "Ice")
        elif job:
            self.s.set_job(uid, job)
            ts.master(self.s, uid, job)

    def go(self, days):
        """Lets the days pass one at a time, as the bot would live them."""
        for _ in range(days):
            self.day += timedelta(days=1)
            self.tick()

    def tick(self):
        run(effects.step(bot.sheet.get(), self.day))

    def start(self, **got):
        label = f"{self.job}: "
        out = press(command("job", self.uid), label, **got)
        haps = self.s.haps(job=self.job)
        self.hid = haps[-1]["id"] if haps else None
        return out

    @property
    def h(self):
        return self.s.hap(self.hid)

    def board(self):
        return next(p for p in posts if p.id == self.h["message_id"]).text()

    def click(self, uid, act, n=0, hidden=False, **got):
        """A press on the Board post. The button has to be on it."""
        if not hidden:
            on = [(b[0], b[3] if len(b) > 3 else 0) for b in effects.buttons(self.h)]
            assert (act, n) in on, (act, on)
            shown = next(p for p in posts if p.id == self.h["message_id"]).kw.get("view")
            assert shown and any(x.item.custom_id == f"hap:{act}:{self.hid}:{n}" for x in shown.children), act
        i = Press(uid)
        run(effects.HapButton(act, self.hid, n=n).callback(i))
        return fill(i, **got) if i.form else i

    def witnessed(self, uid, label, witness=ROSA, **got):
        """/scene in the thread, then somebody who was there."""
        i = press(command("scene", uid), label, **got)
        cid = int(i.response.view.children[0].item.custom_id.split(":")[1])
        p = Press(witness)
        run(effects.press_claim(p, cid))
        return p

    def stamps(self, uid):
        """What a scene begun today could earn them a Stamp for."""
        thread = type("T", (), {"created_at": self.day})()
        c = bot.sheet.get()
        c.customs = c.standing = []
        return [o["key"] for o in bot.options_for(uid, thread, c, self.day.date())]

    def marks(self, uid):
        return " | ".join(self.s.marks(uid))

    def calendar(self):
        return "\n".join(p.text() for p in posts if p.channel.id == 41)

    def season_ends(self):
        while bot.season_now(bot.sheet.get()).end.isoformat() != self.day.date().isoformat():
            self.go(1)


def week_of(w):
    return effects.free_weeks()[0][1]


def booked(job, **got):
    w = World(job)
    out = w.start(week=week_of(w), **got)
    assert w.hid, out.text()
    assert w.h["status"] == "booked"
    return w


def test_every_master_has_a_working_form():
    for job in LIMITS:
        w = World(job)
        labels = [x for x in command("job", CRAIG).labels() if x.startswith(job + ": ")]
        assert len(labels) == 1, (job, labels)
        i = Press(CRAIG)
        run(command("job", CRAIG).labels()[labels[0]](i))       # check_form runs on it
        assert i.form, job
        assert w.s.haps() == []


def test_only_one_big_week_at_a_time():
    w = booked("Innkeeper", title="The Lantern", body="A warm inn by the sea.", region="Saltreach (Beach)")
    first = w.h["week"]
    assert first == "2027-01-11"
    assert first not in [v for _n, v in effects.free_weeks()]
    ts.master(w.s, NELL, "Captain")
    out = press(command("job", NELL), "Captain: ", title="The Gull", body="North, past the ice.",
                week=effects.free_weeks()[0][1])
    assert "on the Board" in out.text()
    assert w.s.haps(job="Captain")[0]["week"] == "2027-01-18"
    assert not [x for x in command("job", CRAIG).labels() if x.startswith("Innkeeper: Open")]


def test_a_failed_post_costs_nothing():
    w = World("Captain")
    broken.append(1)
    try:
        w.start(title="The Gull", body="North, past the ice.", week=week_of(w))
    except RuntimeError:
        pass
    assert w.s.haps() == [] and not w.s.master_uses(CRAIG) and week_of(w) == "2027-01-11"


def test_a_festival_comes_back_every_year():
    w = booked("Caller", title="Lantern Night", body="We light one for each boat.", region="Saltreach (Beach)")
    w.go(5)                                                      # Monday
    assert w.h["status"] == "open" and w.s.landmark_named("Lantern Night")
    key = f"occasion:{w.h['data']['occasion']}"
    assert key in w.stamps(NELL)
    w.s.add_stamp(NELL, "occasion", key, 0, "Lantern Night")
    assert key not in w.stamps(NELL)
    w.go(7)
    assert w.h["status"] == "over"
    assert "Trainers who earned" in w.click(OTTO, "tradition").text()
    w.click(NELL, "tradition", what="Nobody speaks until the last lantern is lit.")
    assert "Nobody speaks" in w.board() and not effects.buttons(w.h)
    w.day = datetime(2028, 1, 9, 12, tzinfo=timezone.utc)
    w.tick()
    assert "is back" not in w.calendar()
    w.go(1)
    assert "is back" in w.calendar() and len(w.s.occasions()) == 2
    w.go(1)
    assert len(w.s.occasions()) == 2                             # announced once
    w.go(6)
    assert w.h["data"]["asking"] == 2028
    w.click(CRAIG, "tradition", what="Children steal one lantern each.")
    assert len(w.h["data"]["traditions"]) == 2


def test_a_masquerade_from_mask_to_unmasking():
    w = booked("Costumer", title="The Long Night", body="Come as somebody else.")
    assert "can't be in it" in w.click(CRAIG, "join").text()
    for u in (NELL, FINN):
        w.click(u, "join")
    assert "<@2>" not in w.board() and "<@3>" not in w.board()
    make = lambda: command("job", CRAIG)
    press(make(), "Make a mask", pick=str(NELL), mask="The Heron", look="Grey feathers and a cane.")
    assert dms[-1][0] == NELL and "The Heron" in dms[-1][1]
    w.go(5)
    press(make(), "Make a mask", pick=str(FINN), mask="The Tin King", look="A crown of spoons.")
    assert "Make a mask" not in make().labels()
    said = press(command("scene", NELL), "Speak as The Heron", text="*bows* Good evening.")
    assert posts[-1].text() == "**The Heron**\n*bows* Good evening." and "Said" in said.text()
    i = Press(OTTO)
    run(effects.HapButton("guess", w.hid).callback(i))
    listed = [o.value for b, item in i.form.inputs if b.kind == "list" for o in item.options]
    assert listed == ["The Heron", "The Tin King"], "the list must not carry whose mask it is"
    fill(i, pick="The Heron", who=User(NELL))
    w.click(OTTO, "guess", pick="The Tin King", who=User(PIA))
    assert "every mask" in w.click(OTTO, "guess").text()
    assert "<@2>" not in w.board()
    w.go(7)
    assert "**The Heron** was <@2>." in w.board() and "fooled" in w.calendar()
    assert "The Heron" in w.marks(NELL)
    assert "whoever fooled" in w.click(NELL, "byname").text()
    w.click(FINN, "byname")
    assert w.s.has_byname(FINN, "The Tin King")


def test_a_venue_hides_a_secret():
    w = World("Builder")
    w.start(title="The great door", body="Oak, with a wheel on it.", region="Longfall (Woods)")
    venue = [p.text() for p in posts if p.text().startswith(effects.VENUE_HEAD)]
    assert venue[0].splitlines()[-1] == f"-# Woods · {w.hid} · The great door. Oak, with a wheel on it."
    assert "- **The great door**, Longfall" in bot.landmark_embed().description
    assert not [x for x in command("scene", CRAIG).labels() if x.startswith("I found the secret")]
    w.witnessed(NELL, "I found the secret", what="The wheel opens a stair.")
    assert "found by <@2>" in w.board()
    assert "The wheel opens a stair." in [p.text() for p in posts if p.text().startswith(effects.VENUE_HEAD)][-1]
    assert not [x for x in command("scene", FINN).labels() if x.startswith("I found the secret")]
    assert "The great door" in str(list(command("chronicle", CRAIG).labels()))


def test_a_craze_stays_with_five_or_goes():
    for n in (5, 4):
        w = World("Writer")
        w.start(title="Hat day", body="Wear two hats.")
        for u in ALL[:n]:
            w.witnessed(u, "My twist on the craze", what=f"Three hats, says {u}.")
        w.season_ends()
        stays = n == 5
        assert bool(w.h["data"].get("stays")) == stays and w.h["status"] == "over"
        assert (f"craze:{w.hid}" in w.stamps(ROSA)) == stays
    assert "gone out of fashion" in w.calendar()


def test_a_masterpiece_shows_everything_at_the_end():
    w = booked("Artist", title="The Tide Wall", body="A mural as long as the harbour.", region="Saltreach (Beach)")
    assert "Tide Wall" not in bot.landmark_embed().description
    w.click(NELL, "truth", what="Nell cannot swim.")
    w.go(5)
    w.click(FINN, "truth", what="Finn was left at a station.")
    w.click(NELL, "truth", what="Nell learned to swim last year.")
    assert "swim" not in w.board() and "has 2 so far" in w.board()
    w.go(7)
    assert "learned to swim" in w.board() and "cannot swim" not in w.board()
    assert "station" in w.marks(FINN) and "Tide Wall" in bot.landmark_embed().description


def test_a_concert_gives_an_entrance_theme():
    w = booked("Musician", title="The Big Noise", body="Brass on every roof.", region="Aurelle (City)")
    assert not [x for x in command("scene", NELL).labels() if x.startswith("My entrance")]
    w.go(5)
    w.witnessed(NELL, "My entrance theme", title="Here She Comes", what="Two trumpets and a slammed door.")
    assert any(p.text().endswith("-# Here She Comes · Two trumpets and a slammed door.") for p in posts)
    assert "Here She Comes" in w.marks(NELL)
    w.go(7)
    assert not [x for x in command("scene", FINN).labels() if x.startswith("My entrance")]
    n = len(posts)
    run(effects.retire(FINN))
    assert len(posts) == n
    run(effects.retire(NELL))
    assert posts[-1].text().splitlines()[-1] == "-# none"


def test_a_dream_needs_another_trainer():
    w = booked("Mystic", title="The house with no doors", body="Someone is humming inside.")
    w.go(5)
    i = press(command("scene", NELL), "I faced it in the dream", met="her old teacher", what="a brass key")
    cid = int(i.response.view.children[0].item.custom_id.split(":")[1])
    p = Press(NELL)
    run(effects.press_claim(p, cid))
    assert "Another player" in p.text() and not w.marks(NELL)
    p = Press(9, staff=True)
    run(effects.press_claim(p, cid))
    assert "does not count" in p.text() and not w.marks(NELL)
    run(effects.press_claim(Press(FINN), cid))
    assert "brass key" in w.marks(NELL) and "brass key" in w.board()
    p = Press(OTTO)
    run(effects.press_claim(p, cid))
    assert "not open" in p.text()


def test_vows_are_settled_when_the_season_ends():
    w = booked("Shrinewarden", region="Longfall (Woods)", wayshrine="The First Step", body="Uphill, in silence.")
    w.go(5)
    assert w.s.landmark_named("The First Step")
    w.witnessed(NELL, "My vow", what="Tell Finn the truth.")
    w.witnessed(FINN, "My vow", what="Win nothing on purpose.")
    w.go(7)
    assert w.h["status"] == "open" and not [
        x for x in command("scene", OTTO).labels() if x.startswith("My vow")]
    press(command("job", NELL), "My vow", pick="kept")
    w.season_ends()
    assert "vow kept: Tell Finn" in w.marks(NELL) and "vow broken: Win nothing" in w.marks(FINN)
    assert "Kept by: <@2>" in w.calendar() and w.h["status"] == "over"
    boxes = [b.name for b in effects.start_boxes("Shrinewarden", effects.free_weeks(), User(CRAIG))]
    assert "wayshrine" not in boxes


def test_the_dead_come_back_for_a_week():
    w = booked("Gravekeeper", title="The Quiet Garden", body="Willows and low stones.", region="Longfall (Woods)")
    w.go(5)
    assert w.s.landmark_named("The Quiet Garden")
    w.click(NELL, "lost", who="Her grandmother", by=User(FINN))
    assert "<@3>, <@2> asks" in posts[-1].text() or any("<@3>, <@2> asks" in p.text() for p in posts)
    assert "one last conversation" in w.click(NELL, "lost", who="Somebody else").text()
    w.click(OTTO, "wall", who="Old Marrow")
    w.click(OTTO, "wall", who="Biscuit the Growlithe")
    w.go(7)
    assert [b[0] for b in effects.buttons(w.h)] == ["wall"]
    w.click(PIA, "wall", who="Captain Reed")
    assert "Old Marrow, Biscuit the Growlithe, Captain Reed" in w.board()


def result(name, uid, at=None):
    return type("M", (), {"content": f"**Contest won**: {name}\n<@{uid}>", "channel": type("C", (), {"id": 31})(),
                          "author": type("A", (), {"bot": True, "id": 77})(), "id": 1,
                          "created_at": at or datetime(2027, 1, 20, tzinfo=timezone.utc)})()


def test_the_big_one():
    w = World("Bookmaker")
    w.start(title="Longfall Regional", body="Nobody has ever won it twice.")
    assert "can't back" in w.click(CRAIG, "back").text()
    w.click(NELL, "back", on=User(OTTO), dare="Sing in the fountain.")
    w.click(FINN, "back", on=User(PIA), dare="Shave my eyebrows.")
    w.click(OTTO, "back", on=User(PIA), dare="Nothing at all.")
    run(bot.read_board_post(result("Longfall Regional", OTTO, datetime(2026, 1, 1, tzinfo=timezone.utc))))
    assert w.h["status"] == "open", "a result from before it was called"
    run(bot.read_board_post(result("Longfall Regional Contest", OTTO)))
    assert w.h["status"] == "over" and effects.belt() == (OTTO, "Longfall Regional")
    assert w.h["data"]["lost"] == [FINN], "the winner was entered, so their own backing is void"
    assert "for those who backed" in w.click(FINN, "dare").text()
    w.click(NELL, "dare", pick=str(FINN))
    assert "Shave my eyebrows." in posts[-1].text()
    assert "once each" in w.click(NELL, "dare", hidden=True).text()
    i = Press(OTTO)
    run(bot.profile_cmd.callback(i))
    assert any(f.name == "The Belt" for f in i.response.embed.fields)


def test_the_master_can_settle_the_big_one():
    w = World("Bookmaker")
    w.start(title="The Glass Cup", body="It is very shiny.")
    press(command("job", CRAIG), "Who won The Glass Cup", who=User(PIA))
    assert effects.belt()[0] == PIA


def test_a_theft_that_is_never_solved():
    w = World("Smuggler")
    w.start(title="The Longfall bell", place="the bell tower", helpers=[User(NELL)])
    public = "\n".join(p.text() for p in posts)
    assert "<@1>" not in public and "<@2>" not in public
    assert dms[0][0] == NELL
    press(command("job", CRAIG), "Leave a taunt", what="Ding dong.")
    assert "this week's taunt" in press(command("job", CRAIG), "Leave a taunt", what="Again.").text()
    w.go(7)
    press(command("job", CRAIG), "Leave a taunt", what="Still ringing.")
    assert "Still ringing" in w.board() and "<@1>" not in "\n".join(p.text() for p in posts)
    w.season_ends()
    assert "<@1> took it" in w.board() and "got away" in w.marks(CRAIG) and "Helped" in w.marks(NELL)


def test_a_thief_who_is_caught():
    w = World("Smuggler")
    w.start(title="The Longfall bell", place="the bell tower", helpers=[User(NELL)])
    assert "not in on it" in press(command("job", CRAIG), "I was caught", by=User(NELL)).text()
    press(command("job", CRAIG), "I was caught", by=User(FINN))
    assert "whoever caught" in w.click(NELL, "fate").text()
    w.click(FINN, "fate", what="It hangs in the school now.")
    assert "hangs in the school" in w.board() and "Caught the thief" in w.marks(FINN)
    w.season_ends()
    assert "got away" not in w.marks(CRAIG)


def test_the_fixer_holds_a_secret():
    for pays in (True, False):
        w = World("Fixer")
        w.start(trainer=User(NELL), title="Clear her name")
        assert not w.s.master_uses(CRAIG) and not posts
        assert "already settled" in w.click(FINN, "price", hidden=True).text()
        w.click(NELL, "price", hidden=True, what="She lost the map herself.")
        assert w.s.master_uses(CRAIG) and "nobody knows how" in w.board()
        assert "map herself" not in "\n".join(p.text() for p in posts)
        press(command("job", CRAIG), "Call in a secret", what="Carry a parcel for me.")
        assert "Call in a secret: Clear her name" not in command("job", CRAIG).labels()
        w.click(NELL, "yes" if pays else "no", hidden=True)
        assert ("map herself" in "\n".join(p.text() for p in posts)) == (not pays)
        w.click(NELL, "no", hidden=True)
        assert ("map herself" in "\n".join(p.text() for p in posts)) == (not pays)


def test_a_fixer_turned_down_has_used_nothing():
    w = World("Fixer")
    w.start(trainer=User(NELL), title="Clear her name")
    w.click(NELL, "no", hidden=True)
    assert not w.s.haps() and not w.s.master_uses(CRAIG)
    w.start(trainer=User(FINN), title="Open the old door")
    w.s.db.execute("UPDATE happenings SET at='2020-01-01T00:00:00+00:00'")
    w.tick()
    assert not w.s.haps()


def test_a_voyage_finds_somewhere():
    w = booked("Captain", title="The Gull", body="North, past the ice.")
    w.click(NELL, "join")
    w.go(5)
    w.click(FINN, "join")
    assert "already in" in w.click(FINN, "join").text()
    w.go(7)
    press(command("job", CRAIG), "Name what we found", name="Hollow Sound", what="A bay inside a cliff.",
          region="Cryonne (Glacier)")
    assert w.s.landmark_named("Hollow Sound") and "<@2>, <@3>" in posts[-1].text()
    assert "for the crew" in w.click(OTTO, "fact").text()
    w.click(NELL, "fact", what="It hums at night.")
    w.click(FINN, "fact", what="Somebody left a chair there.")
    assert "It hums at night. (<@2>)" in w.board() and "Hollow Sound" in w.marks(FINN)


def test_a_scandal_from_suspects_to_the_truth():
    w = World("Vigilante")
    w.start(title="The empty safe", body="The orphans' fund is gone.")
    for u in (NELL, FINN):
        w.click(u, "join")
    assert "at least 3" in press(command("job", CRAIG), "Open the trial").text()
    w.click(OTTO, "join")
    press(command("job", CRAIG), "Open the trial")
    guilty = w.h["data"]["culprit"]
    told = [u for u, text, v in dms if "you did it" in text]
    assert told == [guilty] and len(dms) == 3
    innocent = next(u for u in (NELL, FINN, OTTO) if u != guilty)
    assert "for the suspects" in w.click(innocent, "clue", hidden=True).text()
    w.click(guilty, "clue", hidden=True, what="A wet left glove.")
    assert "already given" in w.click(guilty, "clue", hidden=True, what="Another glove.").text()
    w.click(innocent, "alibi", what="Asleep in the tram.")
    assert "a clue:* A wet left glove." in w.board() and f"<@{innocent}>:* Asleep" in w.board()
    w.go(7)
    assert "Week 2" in w.calendar()
    w.click(guilty, "clue", hidden=True, what="A second wet glove.")
    w.go(14)
    assert w.h["data"]["stage"] == "vote"
    assert "don't get a vote" in w.click(guilty, "vote").text()
    w.click(PIA, "vote", pick=str(innocent))
    w.click(QUIN, "vote", pick=str(guilty))
    w.click(QUIN, "vote", pick=str(innocent))                    # a change of mind
    w.go(7)
    assert w.h["data"]["convicted"] == innocent and "Convicted" in w.marks(innocent)
    assert f"<@{guilty}> did it" not in "\n".join(p.text() for p in posts)
    w.season_ends()
    assert f"<@{guilty}> did it" in w.board() and "wrong" in w.calendar() and w.h["status"] == "over"


def test_a_late_trial_runs_into_the_next_season():
    w = World("Vigilante")
    w.go(70)
    w.start(title="The empty safe", body="The orphans' fund is gone.")
    for u in (NELL, FINN, OTTO):
        w.click(u, "join")
    press(command("job", CRAIG), "Open the trial")
    w.season_ends()
    assert w.h["status"] == "open" and w.h["data"]["stage"] == "trial"
    w.go(1)
    w.season_ends()
    assert w.h["status"] == "over" and w.h["data"]["truth"]


def test_a_law_stands_or_lapses():
    for yes, stands in ((ALL[:3], True), (ALL[:2], False)):
        w = World("Envoy")
        w.start(title="The Quiet Hour", body="No music after ten.", place="the whole island")
        for u in yes:
            w.click(u, "sign")
        for u in ALL[3:]:
            w.click(u, "refuse")
        w.click(OTTO, "broke")
        assert "**Broke it:** <@5>" in w.board()
        w.season_ends()
        assert w.h["data"]["stands"] == stands and w.h["status"] == "over"
    w = World("Envoy")
    w.start(title="The Quiet Hour", body="No music after ten.", place="the whole island")
    w.click(NELL, "sign")
    w.click(NELL, "refuse")
    assert "Signed" not in w.board() and "**Refused:** <@2>" in w.board()


ROUTE = "Longfall, in the fog\nThe rope bridge\nThe salt flats at noon\nThe lighthouse steps"


def test_the_great_race():
    w = World("Daredevil")
    assert "four lines" in w.start(route="Here\nThere, quickly", week=week_of(w)).text()
    w.start(route=ROUTE, week=week_of(w))
    w.click(NELL, "race", mon="Arcanine", how="Bareback.")
    w.click(FINN, "race", mon="Snorlax", how="Downhill.")
    assert "Join the race first" in w.click(OTTO, "risk").text()
    w.click(NELL, "risk")
    assert "risk" not in w.board().split("Racers")[0].lower().replace("take a risk", "")
    real, effects.random.random = effects.random.random, lambda: 0.1       # every risk pays
    try:
        w.go(7)                                  # Monday, then the first stop on Wednesday
        assert w.h["data"]["leg"] == 1 and "<@2> took a risk and pulled ahead" in w.board()
        assert not any(b[0] == "race" for b in effects.buttons(w.h))
        w.go(5)
    finally:
        effects.random.random = real
    d = w.h["data"]
    assert d["winner"] == NELL and d["score"] == 8 and w.h["status"] == "over"
    assert "for the winner" in w.click(FINN, "course").text()
    w.click(NELL, "course", name="The Long Drop")
    assert w.s.landmark_named("The Long Drop") and list(effects.courses()) == ["The Long Drop"]
    boxes = {b.name: b for b in effects.start_boxes("Daredevil", effects.free_weeks(), User(CRAIG))}
    assert boxes["old"].options == [("The Long Drop", "The Long Drop")]


def test_a_missed_race_day_is_caught_up():
    w = World("Daredevil")
    w.start(route=ROUTE, week=week_of(w))
    w.click(NELL, "race", mon="Arcanine", how="Bareback.")
    w.day += timedelta(days=13)
    w.tick()
    assert w.h["status"] == "over" and w.h["data"]["winner"] == NELL and len(w.h["data"]["log"]) == 3


def test_a_race_with_nobody_in_it():
    w = World("Daredevil")
    w.start(route=ROUTE, week=week_of(w))
    w.go(13)
    assert w.h["status"] == "over" and "Nobody turned up" in w.calendar() and not effects.courses()


def test_the_hat_pairs_strangers():
    w = booked("Matchmaker", body="Trust me.")
    for u in (NELL, FINN, OTTO, PIA, QUIN):
        w.click(u, "join")
    for k in range(3):                              # these two know each other well
        w.s.add_job_scene(NELL, "Writer", FINN, f"x{k}", 900 + k)
    w.go(5)
    pairs = w.h["data"]["pairs"]
    assert sorted(map(len, pairs)) == [2, 3] and sorted(sum(pairs, [])) == sorted(ALL)
    assert [NELL, FINN] not in [sorted(p) for p in pairs]
    press(command("job", CRAIG), "Give a pair their task", pick="0", what="Cook one meal, blindfolded.")
    assert "blindfolded" in w.board()
    a, b = pairs[0][:2]
    i = w.click(a, "bond", what="partners in crime")
    cid = int(i.response.view.children[0].item.custom_id.split(":")[1])
    outsider = next(u for u in ALL if u not in pairs[0])
    p = Press(outsider)
    run(effects.press_claim(p, cid))
    assert "not for you" in p.text() and not w.marks(a)
    run(effects.press_claim(Press(b), cid))
    assert "Partners in crime with" in w.marks(a) and "Partners in crime with" in w.marks(b)
    assert "already said" in w.click(a, "bond").text()


def test_an_open_house_keeps_a_room():
    w = booked("Innkeeper", title="The Lantern", body="Snowed in, and out of soup.", region="Cryonne (Glacier)")
    w.go(5)
    w.witnessed(NELL, "Take my room", what="A coat that is not hers.")
    assert "A room at The Lantern" in w.marks(NELL) and w.s.landmark_named("The Lantern")


def test_the_ranger_finds_two():
    w = World("Ranger")
    w.start(mate=User(NELL), what="ursa", tale="It moves the stones.")      # near enough: a list
    i = press(press(command("job", CRAIG), "Ranger: ", mate=User(NELL), what="ursa"), "Ursaring")
    assert "Asked" in i.text()
    w.hid = w.s.haps()[-1]["id"]
    assert not w.s.master_uses(CRAIG)
    assert "not settled yet" in press(command("job", CRAIG), "Ranger: ", mate=User(FINN), what="Ursaring").text()
    assert "to answer" in w.click(FINN, "name").text()
    w.click(NELL, "name", what="Snorlax")            # lives in two places, but only one is this one
    tails = [p.text().splitlines()[-1] for p in posts if p.text().startswith(bot.INVITE_HEAD)]
    assert tails == ["-# Ranger · Ursaring · Hill", "-# Ranger · Snorlax · Hill"]
    who = [p.text().splitlines()[1][:20] for p in posts if p.text().startswith(bot.INVITE_HEAD)]
    assert who == ["<@1>, you and <@2> h", "<@2>, you and <@1> h"]
    assert not [x for x in command("job", CRAIG).labels() if x.startswith("Ranger: ")]
    ts.master(w.s, FINN, "Rancher")
    out = press(command("job", FINN), "Rancher: ", mate=User(NELL), what="Arcanine", owner=User(FINN))
    assert "already had a Pokémon" in out.text()


def test_the_rancher_breeds_a_pair():
    w = World("Rancher")
    w.start(mate=User(NELL), what="Arcanine", owner=User(CRAIG))
    w.click(NELL, "name", what="Snorlax", owner=User(OTTO))
    assert w.h["status"] == "owners" and "<@5>" in w.board() and not w.s.master_uses(CRAIG)
    assert "not for you" in w.click(PIA, "lend").text()
    w.click(OTTO, "lend")
    assert w.h["status"] == "open"
    w.click(CRAIG, "young", 1)
    assert "one young each" in w.click(CRAIG, "young", 0).text()
    w.click(NELL, "young", 1)                        # both may take the same line
    tails = [p.text().splitlines()[-1] for p in posts if p.text().startswith(bot.INVITE_HEAD)]
    assert tails == ["-# Rancher · Snorlax · any"] * 2 and w.h["status"] == "over"


def test_an_owner_can_say_no():
    w = World("Rancher")
    w.start(mate=User(NELL), what="Arcanine", owner=User(OTTO))
    w.click(NELL, "name", what="Snorlax", owner=User(NELL))
    w.click(OTTO, "decline")
    assert w.h["status"] == "over" and not w.s.master_uses(CRAIG) and "did not go ahead" in w.board()
    assert [x for x in command("job", CRAIG).labels() if x.startswith("Rancher: ")]


def test_what_came_of_it_is_written_once():
    w = booked("Captain", title="The Gull", body="North, past the ice.")
    assert not [x for x in command("chronicle", CRAIG).labels() if x.startswith("Captain")]
    w.go(12)
    i = press(command("chronicle", CRAIG), "Captain: The Gull", entry="We found it, and lost an oar.")
    run(i.response.view.go.callback(Press(CRAIG)))
    assert w.h["data"]["entry"]
    assert not [x for x in command("chronicle", CRAIG).labels() if x.startswith("Captain")]


def test_a_retired_trainer_leaves_their_mark():
    w = booked("Innkeeper", title="The Lantern", body="Snowed in, and out of soup.", region="Cryonne (Glacier)")
    w.go(5)
    w.witnessed(NELL, "Take my room", what="A coat.")
    w.s.reset_user(NELL, 9, "Old Nell")
    assert not w.s.marks(NELL)
    run(effects.refresh(w.hid))
    assert "**Old Nell**'s room" in w.board()


def test_a_contest_master_is_not_one_of_the_trainers():
    w = booked("Captain", title="The Gull", body="North, past the ice.")
    i = Press(9, staff=True)
    run(effects.HapButton("join", w.hid).callback(i))
    assert "not for a Contest Master" in i.text() and not effects.ids(w.hid, "in")


def also_plays(w):
    """Lists the World's player as staff who also play. Real IDs are longer than the tests' own."""
    c = bot.sheet.get()
    was, bot.plays_too = bot.plays_too, lambda _c: {w.uid} if _c is c else was(_c)
    assert not bot.exempt(c, User(w.uid, staff=True))


def for_npc(w, job, **got):
    """Staff who also play run one from the button under /board."""
    i = press(press(command("board", w.uid, staff=True), "Run an effect for an NPC"), f"{job}: ", **got)
    w.job, w.hid = job, (w.s.haps(job=job) or [{"id": None}])[-1]["id"]
    return i


def test_staff_who_also_play_can_run_one_for_an_npc():
    w = World("Captain")
    also_plays(w)
    week = effects.free_weeks()[0][1]
    for_npc(w, "Captain", title="The Tern", body="North, past the ice.", week=week)
    assert w.h["data"]["npc"] and not w.s.master_uses()
    w.click(NELL, "join")
    w.go(12)
    i = Press(CRAIG, staff=True)
    run(effects.found_form(w.h)(i))
    fill(i, name="Tern Rock", what="A bare rock.", region=bot.REGION_NAMES[0])
    assert w.s.landmark_named("Tern Rock") and not w.marks(CRAIG)          # the NPC found it
    # and their own Trainer still has theirs, once
    label = [x for x in command("job", CRAIG, staff=True).labels() if x.startswith("Captain: ")]
    assert label
    press(command("job", CRAIG, staff=True), "Captain: ", title="The Gull", body="South.", week=effects.free_weeks()[0][1])
    assert len(w.s.master_uses(CRAIG, "Captain")) == 1
    assert not [x for x in command("job", CRAIG, staff=True).labels() if x.startswith("Captain: ")]


def test_an_npcs_ranger_fixer_and_big_one():
    w = World("Ranger")
    also_plays(w)
    for_npc(w, "Ranger", mate=User(NELL), what="Ursaring")
    w.click(NELL, "name", what="Snorlax")
    assert w.h["status"] == "over" and not w.s.master_uses(CRAIG) and len(w.s.master_uses(target=NELL)) == 1
    assert [x for x in command("job", CRAIG, staff=True).labels() if x.startswith("Ranger: ")]
    for_npc(w, "Fixer", trainer=User(NELL), title="A seat at the table")
    i = Press(NELL)
    run(effects.HapButton("price", w.hid).callback(i))
    fill(i, what="She can't swim.")
    assert w.h["status"] == "open" and not w.s.master_uses(CRAIG)
    for_npc(w, "Bookmaker", title="Harvest Cup", body="The old cup is back.")
    assert effects.caller(w.h) is None                # their own Trainer may enter it, and win


def test_an_npcs_discovery():
    w = World("Captain")
    also_plays(w)
    i = press(press(command("board", CRAIG, staff=True), "Run an effect for an NPC"), "Researcher: ", entry="It hums in the rain.")
    assert i.response.view and "for good" in i.text()
    ts.confirm(i)
    assert not w.s.master_uses(CRAIG)
    assert "once you are a" in ts.call(bot.chronicle_cmd, User(CRAIG, staff=True), kind="Researcher - Professor",
                                       entry="It hums in the rain.").said()


if __name__ == "__main__":
    import traceback
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("pass", name)
            except Exception as e:
                fails += 1
                tb = traceback.extract_tb(e.__traceback__)
                here = [f for f in tb if f.filename.endswith("test_effects.py")][-1]
                print("FAIL", name, "-", type(e).__name__, str(e)[:300], f"(line {here.lineno}: {here.line}; {tb[-1].name}:{tb[-1].lineno})")
    print("\n%d failed" % fails)
    raise SystemExit(1 if fails else 0)
