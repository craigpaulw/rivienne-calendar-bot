"""Plays the seven player commands through their buttons and forms, as Discord would.

Every menu and form is also checked against Discord's own limits, since a menu over one is
refused whole and the player sees only "interaction failed".
"""
import asyncio
from datetime import timedelta

import discord

import bot
import logic
import menus
import season
from test_jobpress import CRAIG, FINN, MASTER, NELL, Interaction, User, said
from test_season import FIRST, found, master, setup as season_setup, stage

PIA = 6


class Channel:
    """The Board, for posts that are changed later."""
    id = 31

    async def fetch_message(self, mid):
        return self

    async def send(self, *a, **kw):
        return self

    async def edit(self, **kw):
        pass

    async def pin(self):
        pass


def setup(**kw):
    s = season_setup(**kw)
    bot.bot.get_channel = lambda cid: Channel()

    async def dm(user_id, text, view=None):
        return True
    bot.dm = dm
    c = bot.sheet.get()
    c.standing_names = lambda: ["First Bread"]
    return s


class Guild:
    id = 1

    def get_member(self, uid):
        return User(uid)

    async def fetch_member(self, uid):
        return User(uid)


class Press(Interaction):
    """One player's click or command. It keeps the form it was shown."""

    def __init__(self, uid, channel=500, staff=False):
        super().__init__(User(uid, staff=staff), channel)
        self.guild, self.form = Guild(), None

        async def send_modal(form):
            check_form(form)
            self.form = form
        self.response.send_modal = send_modal
        inner = self.response.send_message

        async def send_message(content=None, view=None, **kw):
            assert not content or len(content) <= 2000
            if view:
                check_view(view)
            await inner(content, view=view, **kw)
        self.response.send_message = send_message

    def text(self):
        return self.said() or self.last()

    def labels(self):
        """Everything this menu offers, whether it shows as buttons or as a list."""
        out = {}
        for x in (self.response.view.children if self.response.view else []):
            if isinstance(x, menus.Do):
                out[x.label] = x.go
            elif isinstance(x, menus.PickOne):
                out.update(dict(x.choices))
        return out


def check_view(view):
    assert len(view.children) <= 25
    view.to_components()             # raises when a row is over full
    assert len({x.row for x in view.children if x.row is not None} | set()) <= 5
    for x in view.children:
        if isinstance(x, discord.ui.Select):
            check_list(x)


def check_list(x):
    assert 1 <= len(x.options) <= 25, x.placeholder
    values = [o.value for o in x.options]
    assert len(set(values)) == len(values), values
    assert all(o.label and len(o.label) <= 100 and len(o.value) <= 100 for o in x.options)


def check_form(form):
    assert 1 <= len(form.children) <= 5, form.title
    assert form.title and len(form.title) <= 45
    for x in form.children:
        assert len(x.text) <= 45 and len(x.description or "") <= 100, x.text
        if isinstance(x.component, discord.ui.Select):
            check_list(x.component)
    form.to_dict()


def run(coro):
    return asyncio.run(coro)


def command(name, uid, channel=500, staff=False, **kw):
    i = Press(uid, channel, staff)
    run(bot.tree.get_command(name, guild=bot.GUILD).callback(i, **kw))
    return i


def press(menu, label, uid=None, **answers):
    """Click a button and, if it opens a form, fill the form in and send it."""
    go = next((g for text, g in menu.labels().items() if text.startswith(label)), None)
    assert go, f"no {label!r} in {list(menu.labels())}"
    i = Press(uid or menu.user.id, menu.channel.id, bool(menu.user.roles))
    run(go(i))
    return fill(i, **answers) if i.form else i


def fill(i, **answers):
    out = Press(i.user.id, i.channel.id, bool(i.user.roles))
    names = [b.name for b, _ in i.form.inputs]
    assert set(answers) <= set(names), (answers, names)
    for box, item in i.form.inputs:
        got = answers.get(box.name)
        if box.kind == "people":
            item._values = got if isinstance(got, list) else [got] if got else []
        elif box.kind == "list":
            item._values = [o.value for o in item.options if got and got in (o.label, o.value)]
        else:
            item._value = got or item.default or ""
            assert not got or (item.min_length or 0) <= len(got) <= item.max_length, box.name
    run(i.form.on_submit(out))
    return out


# ---------- what players and staff see ----------

def test_players_see_seven_commands():
    seen = {c.name: c for c in bot.tree.get_commands(guild=bot.GUILD)}
    assert set(seen) == set(menus.PLAYER) | set(menus.STAFF)
    for name, c in seen.items():
        c.to_dict(bot.tree)
        hidden = c.default_permissions is not None
        assert hidden == (name in menus.STAFF), name
        assert len(c.description) <= 100
        assert all("_" not in p.display_name for p in c.parameters), name


def test_no_post_names_a_command_that_is_gone():
    import re
    ok = set(menus.PLAYER) | set(menus.STAFF) | {"encounter"}      # the Contest Bot's
    for name in ("bot.py", "menus.py", "dex.py", "season.py", "prompts.py"):
        for word in re.findall(r"`/([a-z][a-z -]*)", open(name).read()):
            assert word.strip() in ok, f"/{word} in {name}"


# ---------- /scene ----------

def test_a_job_scene_from_the_thread():
    s = setup()
    s.set_job(CRAIG, "Writer")
    i = press(command("scene", CRAIG), "Writer scene")
    assert "claiming a witnessed **Writer**" in i.text()
    assert "I was there" in str([x.item.label for x in i.response.view.children])


def test_scene_without_a_job_picks_one():
    s = setup()
    s.clear_job(CRAIG)
    i = press(command("scene", CRAIG), "Job scene", job="Writer")
    assert "Your Job is now **Writer**" in i.text() and s.job_choice(CRAIG)["job"] == "Writer"


def test_scene_outside_a_thread_says_where():
    setup()
    bot.in_scenes = lambda ch: False
    i = command("scene", CRAIG)
    assert "Run `/scene` in the thread" in i.text() and not i.labels()


def test_a_stamp_event_from_the_thread():
    setup()

    async def auto(interaction, current):
        return [discord.app_commands.Choice(name=n, value=v) for n, v in items]
    was, claims = bot.custom_autocomplete, []

    async def stamp(interaction, custom):
        claims.append(custom)
    old, bot.custom_autocomplete = bot.stamp_cmd, auto
    bot.stamp_cmd = type("C", (), {"callback": staticmethod(stamp), "parameters": []})
    try:
        items = [("Lantern Night 2027", "d|Lantern Night|2027")]
        press(command("scene", CRAIG), "Stamp: Lantern Night 2027")
        items.append(("First Bread (standing custom)", "s|First Bread"))
        press(command("scene", CRAIG), "Claim a Stamp", custom="s|First Bread")
        items.clear()
        assert "no Stamp to claim" in command("scene", CRAIG).text()
    finally:
        bot.custom_autocomplete, bot.stamp_cmd = was, old
    assert claims == ["d|Lantern Night|2027", "s|First Bread"]


# ---------- /job ----------

def test_pick_and_change_a_job_from_the_card():
    s = setup()
    s.clear_job(CRAIG)
    i = command("job", CRAIG)
    assert "no Job yet" in i.text()
    i = press(i, "Pick my Job", job="Innkeeper")
    assert s.job_choice(CRAIG)["job"] == "Innkeeper"
    s.set_job(CRAIG, "Innkeeper", "Marsh")
    i = press(command("job", CRAIG), "Move my house", biome="Woods")
    assert s.job_choice(CRAIG)["biome"] == "Woods"
    i = press(command("job", CRAIG), "Change my Job", job="Shrinewarden")
    s.set_shrine(CRAIG, "Ice")
    press(command("job", CRAIG), "Change my shrine", shrine="Thunder")
    assert s.job_choice(CRAIG)["shrine"] == "Thunder"


def tell_menu(uid):
    return next((x for x in command("job", uid).response.view.children if isinstance(x, bot.AnyTellSelect)), None)


def write_own(uid, text, kind="Luck", menu=None):
    """Pick "Write my own" on the Job card, fill the form in and send it."""
    menu = menu or tell_menu(uid)
    menu._values = [bot.OWN_TELL]
    i = Press(uid)
    run(menu.callback(i))
    return fill(i, text=text, kind=kind) if i.form else i


def test_players_can_write_both_their_tells():
    s = setup()
    master(s, CRAIG, "Writer")
    stale = tell_menu(CRAIG)
    assert [o.label for o in stale.options][-1] == "Write my own"
    out = write_own(CRAIG, "A pen never\nruns dry near me.")
    assert "A pen never runs dry near me." in out.response.edited["content"]
    listed = [o.value for o in tell_menu(CRAIG).options]
    assert listed == ["WRI1", "WRI2", "WRI3", "WRI4", bot.OWN_TELL], "an own tell used up a listed one"
    write_own(CRAIG, "Doors creak when I lie.", "World")
    assert [(t["text"], t["kind"]) for t in s.tells(CRAIG, job="Writer")] == [
        ("A pen never runs dry near me.", "Luck"), ("Doors creak when I lie.", "World")]
    assert tell_menu(CRAIG) is None
    assert "no Writer tell left" in write_own(CRAIG, "A third tell.", menu=stale).text()
    for embed in (command("job", CRAIG).response.embed, command("profile", CRAIG).response.embed):
        shown = next(f.value for f in embed.fields if f.name in ("Your tells", "Tells"))
        assert "- A pen never runs dry near me.\n- Doors creak when I lie." in shown
    s.reset_user(CRAIG, 99)
    assert s.tells(CRAIG) == []


def test_a_warden_writes_a_tell_for_one_shrine():
    s = setup()
    s.set_job(CRAIG, "Shrinewarden")
    s.set_shrine(CRAIG, "Ice")
    for n in range(8):
        s.add_job_scene(CRAIG, "Shrinewarden", NELL, f"w{n}", 7000 + n, shrine="Ice")
    assert "at least 10" in write_own(CRAIG, "Too few     ").text()
    write_own(CRAIG, "Snow settles on my hat first.", "Mark")
    assert [t["text"] for t in s.tells(CRAIG, "Ice")] == ["Snow settles on my hat first."]
    assert tell_menu(CRAIG) is None


def test_scene_idea_and_what_a_new_job_is_offered():
    s = setup()
    s.set_job(CRAIG, "Writer")
    i = command("job", CRAIG)
    assert set(i.labels()) == {"Change my Job", "This week's scene idea"}
    assert "This week, Writer" in press(i, "This week").text()


def test_debts_from_both_sides():
    s = setup()
    s.set_job(CRAIG, "Fixer")
    press(command("job", CRAIG), "Post a debt", owed_by=User(NELL), helped_with="A boat at night")
    owes = press(command("job", NELL), "Debts")
    assert "You owe" in owes.text() and not owes.labels()
    i = press(command("job", CRAIG), "Debts")
    press(i, "Hand one on", number="1", to=User(FINN))
    assert s.debts_held(FINN)
    done = press(press(command("job", FINN), "Debts"), "It was repaid", number="1")
    assert "marked repaid" in done.text() and not s.open_debts()


def job_names():
    setup()
    return [j.name for j in bot.jobsheet.get().jobs]


def test_every_master_effect_opens_from_the_job_card():
    """Each Job's Master gets a button that works, and it goes once the effect is used."""
    names = job_names()
    for name in names:
        s = setup()
        s.set_job(CRAIG, name)
        if name == "Shrinewarden":
            s.set_shrine(CRAIG, "Ice")
            for k in range(logic.JOB_RANK3):
                s.add_job_scene(CRAIG, name, 99, f"w{k}", 7000 + k, "Ice")
        else:
            master(s, CRAIG, name)
        i = command("job", CRAIG)
        label = next(x for x in i.labels() if x.startswith(name + ":"))
        got = press_filled(i, label)
        assert "Traceback" not in got.text() and got.text(), name
        if got.response.view and any(getattr(x, "label", "") == "Add to the Chronicle"
                                     for x in got.response.view.children):
            continue           # shown for a last look; test_season covers what follows
        assert any(w in got.text() for w in ("Posted", "Noted", "Asked", "gone", "open")), (name, got.text())


SAMPLE = {"weather": "A deep fog", "entry": "Two lines about what happened.", "place": "The Long Hall", "post": "Someone find my brother.",
          "what": "Growlithe", "question": "Who takes the Season?", "outcome1": "Nell, 2 to 1",
          "outcome2": "Finn, 3 to 1", "stranger": "Old Marrow", "about": "A pedlar nobody has met before."}


def press_filled(i, label):
    j = Press(i.user.id)
    run(i.labels()[label](j))
    if not j.form:
        return j
    answers = {}
    for box, item in j.form.inputs:
        if box.name == "what" and "wild" in box.label:
            answers["what"] = "Ursaring"
        elif box.kind == "people":
            if box.required:
                answers[box.name] = User(NELL)
        elif box.kind == "list":
            answers[box.name] = item.options[0].value
        elif box.required:
            answers[box.name] = SAMPLE[box.name]
    return fill(j, **answers)


def test_a_used_effect_leaves_the_card_and_can_be_added_to():
    s = setup()
    s.set_job(CRAIG, "Officer")
    master(s, CRAIG, "Officer")
    s.add_master_use(CRAIG, "Officer", 1, None, "The case")
    i = command("job", CRAIG)
    assert [x for x in i.labels() if x.startswith("Officer")] == ["Officer: add to my entry"]
    i = press(command("chronicle", CRAIG), "Officer: add to my entry", entry="Nell closed the case at last.")
    assert "(update)" in i.text()


def test_a_heist_from_start_to_caught():
    s = setup()
    s.set_job(CRAIG, "Smuggler")
    master(s, CRAIG, "Smuggler")
    press(command("job", CRAIG), "Smuggler", what="The Longfall bell", place="the chapel")
    assert s.open_secret("heist", CRAIG)
    i = command("job", CRAIG)
    assert not [x for x in i.labels() if x.startswith("Smuggler")]
    press(i, "My heist is over", how="I put it back and owned up to it.")
    assert not s.open_secret("heist", CRAIG)


def test_a_book_is_opened_and_settled():
    s = setup()
    s.set_job(CRAIG, "Bookmaker")
    master(s, CRAIG, "Bookmaker")
    press(command("board", CRAIG), "Bookmaker", question="Who wins the Season?", outcome1="Nell", outcome2="Finn")
    i = press(command("job", CRAIG), "Settle a book", happened="1|0")
    assert "Closed" in i.text() and not s.open_books()


def test_a_ranger_who_types_part_of_a_name_gets_a_list():
    s = setup()
    s.set_job(CRAIG, "Ranger")
    master(s, CRAIG, "Ranger")
    i = press(command("job", CRAIG), "Ranger", what="Snorlax")
    assert "Which one" in i.text() and len(i.labels()) == 2
    assert "Noted" in press(i, sorted(i.labels())[0]).text()


def test_staff_can_use_any_effect_for_an_npc():
    setup()
    i = command("job", MASTER, staff=True)
    assert len([x for x in i.labels() if ":" in x]) == len(bot.jobsheet.get().jobs)
    command("board", MASTER, staff=True), command("chronicle", MASTER, staff=True)


# ---------- the rest ----------

def test_a_refusal_never_loses_what_was_typed():
    s = setup()
    text = "A diner that never shuts, on the edge of town."
    press(command("landmark", CRAIG), "Propose", name="The Long Table",
              region=bot.REGION_NAMES[0], what=text)
    assert s.landmark_named("The Long Table")
    j = Press(NELL)
    run(command("landmark", NELL).labels()["Propose a Landmark"](j))
    assert "already a Landmark" in fill(j, name="The Long Table", region=bot.REGION_NAMES[0], what=text).text()
    again = Press(NELL)
    run(command("landmark", NELL).labels()["Propose a Landmark"](again))
    assert text in [x.default for _b, x in again.form.inputs if isinstance(x, discord.ui.TextInput)]


def test_a_landmark_from_proposal_to_entry():
    s = setup()
    found(s)
    i = press(command("scene", PIA, channel=777), "Scene at a Landmark", landmark="The Long Table")
    assert "set this scene at **The Long Table**" in i.text()
    s.set_landmark(1, stage=season.MAPPED)
    i = command("landmark", CRAIG)
    assert "Agree to unmake mine" in i.labels() and "Write its Chronicle entry" in i.labels()
    press(i, "Agree", landmark="The Long Table")
    assert CRAIG in s.agreed_unmaking(1) and stage(s) == season.MAPPED
    i = press(command("chronicle", CRAIG), "A Landmark I founded", place="The Long Table",
              entry="It never shut, not once.", others=[User(NELL), User(FINN)])
    assert "for good" in i.text()
    i = press(command("scene", PIA, channel=778), "Scene at a Landmark", landmark="The Long Table",
              unmaking="yes")
    assert "counts towards unmaking" in i.text()


def test_the_board_scene_posts():
    setup()
    for label, title in (("I'm looking", "Looking for"), ("I'm offering", "Offering")):
        press(command("board", CRAIG), label, post="A quiet walk by the sea")
        assert title in said[-1]


def test_a_storm_from_the_board():
    s = setup()
    s.set_job(CRAIG, "Skywatcher")
    master(s, CRAIG, "Skywatcher")
    week = (season.date.fromisoformat(FIRST) + timedelta(days=7)).isoformat()
    press(command("board", CRAIG), "Skywatcher", post="It comes in off the sea.", weather="A heatwave",
          region=bot.REGION_NAMES[0], week=week)
    assert "A heatwave" in s.get(f"weather:{week}")


def test_rivals_from_asking_to_ending():
    s = setup()
    assert "wants you as their Rival" in command("rival", CRAIG, player=User(NELL)).text()
    assert "Take it back" in command("rival", CRAIG, player=User(NELL)).labels()
    press(command("rival", NELL, player=User(CRAIG)), "Accept")
    assert s.rivalry_between(CRAIG, NELL)["status"] == "rivals"
    i = command("rival", CRAIG, player=User(NELL))
    assert "Your record" in i.text()
    press(i, "End our Rivalry")
    assert not s.rivalry_between(CRAIG, NELL)
    assert "Pick another Trainer" in command("rival", CRAIG, player=User(CRAIG)).text()


def test_a_long_list_is_split_and_either_half_counts():
    boxes = [menus.Box("job", "Your Job", "list", options=[(f"{chr(65 + n % 26)}{n}", str(n)) for n in range(40)])]
    got = []

    async def send(i, answers):
        got.append(answers["job"])

    async def go():
        form = menus.Form(CRAIG, "t", boxes, send)
        check_form(form)
        assert len(form.children) == 2
        i = Press(CRAIG)
        await form.on_submit(i)
        assert "Pick one under" in i.text()
        form.inputs[1][1]._values = ["30"]
        await form.on_submit(Press(CRAIG))
    run(go())
    assert got == ["30"]


def test_profile_buttons_open_the_pressers_own():
    setup()
    view = menus.profile_view()
    check_view(view)
    for item, words in zip(view.children, ("", "Season 1")):
        i = Press(NELL)
        run(item.callback(i))
        assert words in i.text()
    ids = [x.item.custom_id for x in view.children]
    assert all(menus.ProfileButton.__discord_ui_compiled_template__.fullmatch(x) for x in ids)
