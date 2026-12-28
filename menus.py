"""The seven commands players see, and the short forms behind them (Craig, 28 December: players
said there were too many commands).

/scene, /job, /profile, /rival, /landmark, /board and /chronicle each show only what the player
can do now, as buttons. A button that needs more opens a form with drop-down lists. The work is
still done by the functions in bot.py that used to be 26 separate commands, so every rule is in
one place. bot.py is run as the main program, so it hands itself to setup() instead of being
imported here.
"""
import time

import discord
from discord import app_commands
from discord.ui import Button, Label, Modal, Select, TextInput, UserSelect, View

import logic
import prompts
import season

B = None                 # bot.py, from setup()
MENU_SECONDS = 900       # how long a private menu's buttons work: run the command again after
LIST_MAX = 25            # Discord's limit for one drop-down list
PLAYER = ("scene", "job", "profile", "rival", "landmark", "board", "chronicle")
STAFF = ("award", "keepsakes", "occasion", "stamp-reset", "season-start")

LANDMARK_KIND = "Landmark (founders)"
WIN_KIND = "Master Contest win"
EFFECT_WORDS = {"Ranger": "Name a wild Pokémon", "Rancher": "Breed a Pokémon",
                "Bookmaker": "Open my book", "Smuggler": "Pull off a heist",
                "Costumer": "Disguise a Trainer", "Skywatcher": "Bring down wild weather",
                "Fixer": "Ask for a job to be done"}


# ---------- forms ----------

class Box:
    """One line of a form. kind is text, long, list or people."""

    def __init__(self, name, label, kind="text", hint=None, options=(), required=True, most=1):
        self.name, self.label, self.kind, self.hint = name, label, kind, hint
        self.options, self.required, self.most = list(options), required, most


_typed = {}              # (player, form) -> (when, {box: text}), so a refusal never loses their words


def recall(user_id, title):
    when, words = _typed.get((user_id, title), (0, {}))
    return words if time.time() - when < MENU_SECONDS else {}


class Form(Modal):
    """A pop-up form. send(interaction, answers) gets every box by name, None when left empty."""

    def __init__(self, user_id, title, boxes, send, limits=None):
        super().__init__(title=title[:45], timeout=MENU_SECONDS)
        self.key, self.boxes, self.send = (user_id, title), boxes, send
        self.inputs, before = [], recall(user_id, title)
        for box in boxes:
            for label, item in self.build(box, (limits or {}).get(box.name), before.get(box.name)):
                self.inputs.append((box, item))
                self.add_item(Label(text=label[:45], description=(box.hint or None) and box.hint[:100],
                                    component=item))

    @staticmethod
    def build(box, limit, before):
        if box.kind == "people":
            return [(box.label, UserSelect(min_values=1 if box.required else 0, max_values=box.most,
                                           required=box.required))]
        if box.kind == "list":
            # A list longer than Discord allows becomes two, split by letter.
            parts = [box.options[n:n + LIST_MAX] for n in range(0, len(box.options), LIST_MAX)]
            alone = len(parts) == 1
            need = box.required and alone
            return [(box.label if alone else f"{box.label}: {p[0][0][:1]} to {p[-1][0][:1]}",
                     Select(min_values=1 if need else 0, max_values=1, required=need,
                            options=[discord.SelectOption(label=n[:100], value=v[:100]) for n, v in p]))
                    for p in parts]
        low, high = limit or (None, None)
        return [(box.label, TextInput(
            style=discord.TextStyle.paragraph if box.kind == "long" else discord.TextStyle.short,
            required=box.required, min_length=low if box.required else None, max_length=high or 200,
            default=before))]

    async def on_submit(self, interaction):
        answers = {box.name: None for box in self.boxes}
        for box, item in self.inputs:
            if box.kind == "people":
                got = list(item.values)
                answers[box.name] = (got if box.most > 1 else got[0]) if got else None
            elif box.kind == "list":
                answers[box.name] = answers[box.name] or (item.values[0] if item.values else None)
            else:
                answers[box.name] = str(item.value).strip() or None
        _typed[self.key] = (time.time(), {b.name: answers[b.name] for b in self.boxes
                                          if b.kind in ("text", "long") and answers[b.name]})
        missing = [b.label for b in self.boxes if b.required and not answers[b.name]]
        if missing:
            return await interaction.response.send_message(
                "Pick one under " + " and ".join(f"**{m}**" for m in missing) + ".", ephemeral=True)
        await self.send(interaction, answers)


def limits_of(command):
    """{box: (shortest, longest)} from the function's own limits, so the form enforces them too."""
    return {p.name: (p.min_value, p.max_value) for p in command.parameters
            if p.type is discord.AppCommandOptionType.string}


def opens(title, command, boxes, **fixed):
    """A button that shows a form and then runs `command` with what was filled in."""
    async def go(interaction):
        lines = boxes() if callable(boxes) else boxes

        async def send(inner, answers):
            await command.callback(inner, **{**fixed, **{k: v for k, v in answers.items() if v is not None}})
        await interaction.response.send_modal(
            Form(interaction.user.id, title, lines, send, limits_of(command)))
    return go


def runs(command, **fixed):
    async def go(interaction):
        await command.callback(interaction, **fixed)
    return go


class Do(Button):
    def __init__(self, label, go, style=discord.ButtonStyle.primary):
        super().__init__(label=label[:80], style=style)
        self.go = go

    async def callback(self, interaction):
        await self.go(interaction)


class PickOne(Select):
    """A list on the menu itself, for when there is too much to show as buttons."""

    def __init__(self, words, choices):
        super().__init__(placeholder=words[:150], options=[
            discord.SelectOption(label=label[:100], value=str(n)) for n, (label, _go) in enumerate(choices)])
        self.choices = choices

    async def callback(self, interaction):
        await self.choices[int(self.values[0])][1](interaction)


def add_choices(view, choices, words="Pick one", style=discord.ButtonStyle.primary, most=5):
    """Up to `most` choices show as buttons, more as a list."""
    if len(choices) <= most:
        for label, go in choices:
            view.add_item(Do(label, go, style))
    else:
        parts = [choices[n:n + LIST_MAX] for n in range(0, len(choices), LIST_MAX)]
        for part in parts:
            view.add_item(PickOne(words if len(parts) == 1 else
                                  f"{words}: {part[0][0][:1]} to {part[-1][0][:1]}", part))
    return view


async def show(interaction, text, choices, **kw):
    view = add_choices(View(timeout=MENU_SECONDS), choices, **kw)
    await interaction.response.send_message(
        text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
        **({"view": view} if choices else {}))


async def listed(source, interaction):
    """Everything one of bot.py's lists offers, as (what they see, its value)."""
    return [(c.name, c.value) for c in await source(interaction, "")]


def job_data():
    try:
        return B.jobsheet.get()
    except Exception:
        return None


# ---------- /scene ----------

async def scene(interaction):
    ch, me = interaction.channel, interaction.user
    if not B.in_scenes(ch):
        return await interaction.response.send_message(
            "**Run `/scene` in the thread where you played it**, in the Scenes channel.", ephemeral=True)
    choices = []
    stamps = await listed(B.custom_autocomplete, interaction)
    if len(stamps) == 1:
        choices.append((f"Stamp: {stamps[0][0]}", runs(B.stamp_cmd, custom=stamps[0][1])))
    elif stamps:
        choices.append(("Claim a Stamp", opens("Claim a Stamp", B.stamp_cmd, [
            Box("custom", "Which custom did you play?", "list", options=stamps)])))
    held = B.rowget(B.store.job_choice(me.id), "job")
    if held:
        choices.append((f"{held} scene", runs(B.jobscene_cmd)))
    else:
        jobs = await listed(B.job_autocomplete, interaction)
        if jobs:
            choices.append(("Job scene", opens("Job scene", B.jobscene_cmd, [
                Box("job", "Your Job", "list", options=jobs,
                    hint="This becomes your Job. You can change it between Contests.")])))
    places = await listed(B.landmark_autocomplete, interaction)
    if places:
        choices.append(("Scene at a Landmark", landmark_scene_form(places)))
    note = "" if stamps else "\nThere is no Stamp to claim here: nothing is on, or you already have it."
    await show(interaction, "**What does this scene count for?** Press each one that fits, one at a time. "
                            "Then another player who was in it presses **I was there**." + note, choices)


def landmark_scene_form(places):
    lost = [lm["name"] for lm in B.store.landmarks() if lm["stage"] in season.ON_MAP]
    boxes = [Box("landmark", "Where is the scene set?", "list", options=places)]
    if lost:
        boxes.append(Box("unmaking", "Is it about the place being lost for good?", "list", required=False,
                         hint="Leave this empty for an ordinary scene.",
                         options=[("No", "no"), ("Yes, it counts towards unmaking it", "yes")]))

    async def go(interaction):
        async def send(inner, got):
            await B.landmark_scene.callback(inner, landmark=got["landmark"],
                                            unmaking=got.get("unmaking") == "yes")
        await interaction.response.send_modal(
            Form(interaction.user.id, "Scene at a Landmark", boxes, send))
    return go


# ---------- /job: the card's buttons ----------

def job_form(label="Pick my Job"):
    async def go(interaction):
        jobs = await listed(B.job_autocomplete, interaction)
        if not jobs:
            return await interaction.response.send_message(
                "I can't read the Job list from the Character Sheet right now. Try again in a few minutes.",
                ephemeral=True)
        await opens(label, B.job_cmd, [Box("job", "Your Job", "list", options=jobs)])(interaction)
    return go


def shrine_form(job):
    async def go(interaction):
        await opens("Change my shrine", B.job_cmd, [
            Box("shrine", "The shrine you tend", "list",
                options=await listed(B.shrine_autocomplete, interaction))], job=job)(interaction)
    return go


def biome_form(job):
    boxes = [Box("biome", "Where your house stands", "list",
                 options=[(f"{logic.SUBREGION[b]} ({b})", b) for b in logic.BIOMES])]
    return opens("Move my house", B.job_cmd, boxes, job=job)


async def debts(interaction):
    """The open debts, with what the player can do about the ones owed to them."""
    me = interaction.user
    held = B.store.open_debts() if B.is_staff(me) else B.store.debts_held(me.id)
    mine = B.store.debts_held(me.id)

    def names(rows):
        return [(f"#{d['id']}: {B.name_of(interaction.guild, d['debtor'])}, {d['helped']}", str(d["id"]))
                for d in rows]

    def on(title, command, rows, *extra):
        async def go(inner):
            async def send(last, got):
                got["number"] = int(got["number"])
                await command.callback(last, **got)
            await inner.response.send_modal(Form(inner.user.id, title, [
                Box("number", "Which debt?", "list", options=names(rows)[-LIST_MAX:]), *extra], send))
        return go
    choices = []
    if held:
        choices += [("It was repaid", on("Repaid", B.debt_repaid, held)),
                    ("They refused", on("Refused", B.debt_defaulted, held))]
    if mine:
        choices.append(("Hand one on", on("Hand on a debt", B.debt_handon, mine,
                                          Box("to", "Who is it owed to now?", "people"))))
    await show(interaction, B.debt_text(me.id), choices)


def effect_done(member, j):
    """True when this Master effect can't be used now, whoever it would be for."""
    limit = season.effect_limit(j.effect)
    if B.exempt(B.sheet.get(), member) or limit not in ("ever", "season"):
        return False
    number = None if limit == "ever" else B.season_now(B.sheet.get()).number
    return bool(B.store.master_uses(member.id, j.name, number))


def effect_button(j):
    """(label, what it opens) for one Job's Master effect."""
    kind = f"{j.name} - {j.master}"
    label = f"{j.name}: {EFFECT_WORDS.get(j.name, 'use my Master effect')}"
    if j.name in season.CHOSEN_POKEMON_JOBS:
        return label, pokemon_form(j.name)
    if j.name == "Bookmaker":
        return label, opens("Open my book", B.book_open, [
            Box("question", "One question about the Season"),
            Box("outcome1", "An answer and its odds", hint="Such as: Nell, 2 to 1"),
            Box("outcome2", "Another answer and its odds"),
            Box("outcome3", "A third, if you want one", required=False),
            Box("outcome4", "A fourth, if you want one", required=False)])
    if j.name == "Smuggler":
        return label, opens("Pull off a heist", B.heist_pull, [
            Box("what", "What did you take?",
                hint="Such as: The Longfall bell. Never another player's, unless they agree."),
            Box("place", "Where has it gone missing from?")])
    if j.name == "Costumer":
        return label, opens("Disguise a Trainer", B.disguise_make, [
            Box("trainer", "Who are you dressing?", "people", hint="I ask them privately."),
            Box("stranger", "The stranger's name"),
            Box("about", "Who does the stranger seem to be?", "long", hint="One line.")])
    if j.board:
        return label, board_form(kind)
    return label, entry_form(kind)


def pokemon_form(job):
    """Ranger and Rancher. The Pokémon is typed, and a near miss gets a list to pick from."""
    ranger = job == "Ranger"
    boxes = [Box("what", "The wild Pokémon" if ranger else "The Pokémon you are breeding", hint="Type its name."),
             Box("trainer", "The Trainer in the scene with you", "people", required=not ranger,
                 hint="Leave this empty to name the Pokémon first." if ranger else None)]
    if not ranger:
        boxes.append(Box("owner", "Who owns the Pokémon?", "people", hint="They have to agree."))

    async def go(interaction):
        async def send(inner, got):
            got = {k: v for k, v in got.items() if v is not None}
            low = got["what"].lower()
            try:
                rows = B.dexsheet.choices(job)
                near = [] if B.dexsheet.find(job, got["what"])[0] else [r[0] for r in rows if low in r[0].lower()]
            except Exception:
                near = []                # the function says it can't read the list
            if not near:
                return await B.effect_cmd.callback(inner, job=job, **got)
            near.sort(key=lambda n: (not n.lower().startswith(low), n))
            await show(inner, "**Which one do you mean?**",
                       [(n, runs(B.effect_cmd, job=job, **{**got, "what": n})) for n in near[:LIST_MAX]])
        await interaction.response.send_modal(Form(interaction.user.id, EFFECT_WORDS[job], boxes, send))
    return go


def ending_form(title, command, by):
    return opens(title, command, [
        Box("how", "How did it end?", "long", hint="Two lines. This goes in the Chronicle for good."),
        Box("by", by, "people", required=False, hint="Leave this empty if nobody did.")])


def job_choices(member):
    """Everything this player's Jobs let them do now, as (label, what it opens)."""
    data, uid, c = job_data(), member.id, B.sheet.get()
    row = B.store.job_choice(uid)
    held = B.rowget(row, "job")
    j = data.job(held) if data and held else None
    out = [("Change my Job", job_form("Change my Job")) if held else ("Pick my Job", job_form())]
    if B.is_warden(j) and B.rowget(row, "shrine"):
        out.append(("Change my shrine", shrine_form(j.name)))
    if j and j.picks_biome and B.rowget(row, "biome"):
        out.append(("Move my house", biome_form(j.name)))
    if held in prompts.PROMPTS:
        out.append(("This week's scene idea", runs(B.prompt_cmd)))
    if held == logic.FIXER_JOB:
        out.append(("Post a debt", opens("Post a debt", B.debt_post, [
            Box("owed_by", "Who got something through you?", "people"),
            Box("helped_with", "What did you get them?", hint="In a few words.")])))
    if B.store.debts_held(uid) or B.store.debts_owed_by(uid) or (B.is_staff(member) and B.store.open_debts()):
        out.append(("Debts", debts))
    if B.books_to_settle(member):
        out.append(("Settle a book", settle))
    if B.store.open_secret("heist", uid):
        out.append(("My heist is over", ending_form("My heist is over", B.heist_caught, "Who caught you?")))
    if B.store.open_secret("disguise", uid):
        out.append(("The disguise is over",
                    ending_form("The disguise is over", B.disguise_unmasked, "Who found out?")))
    return out, effect_choices(c, member, data)


def effect_choices(c, member, data):
    """A button for each Master effect that is ready, and one to add to a written entry."""
    if not data:
        return []
    ours = data.jobs if B.exempt(c, member) else B.masters_held(c, member.id, data)
    out = []
    for j in ours:
        if not (j.name == "Smuggler" and B.store.open_secret("heist", member.id)) and not effect_done(member, j):
            out.append(effect_button(j))
        if j.name in season.FOLLOW_UP_JOBS and B.store.master_uses(member.id, j.name):
            out.append((f"{j.name}: add to my entry", entry_form(f"{j.name} - {j.master}", update=True)))
    return sorted(out, key=lambda x: x[0])


async def settle(interaction):
    await opens("Settle a book", B.book_settle, [
        Box("happened", "What happened?", "list",
            options=(await listed(B.outcome_autocomplete, interaction))[:LIST_MAX * 2])])(interaction)


def add_job_buttons(view, member):
    """The /job card's buttons, under whatever menu the card already has."""
    plain, effects = job_choices(member)
    add_choices(view, plain, "What would you like to do?", discord.ButtonStyle.secondary, most=10)
    add_choices(view, effects, "Use a Master effect", most=5)
    return view


# ---------- /landmark ----------

async def landmark(interaction):
    me = interaction.user
    choices = []
    if not B.store.landmark_effort(me.id, B.season_now(B.sheet.get()).number):
        choices.append(("Propose a Landmark", opens("Propose a Landmark", B.landmark_propose, [
            Box("name", "What is it called?"),
            Box("region", "Where is it?", "list", options=[(n, n) for n in B.REGION_NAMES]),
            Box("what", "What is it?", "long", hint="Two sentences.")])))
    places = await listed(B.landmark_autocomplete, interaction)
    if places and B.in_scenes(interaction.channel):
        choices.append(("Count this scene", landmark_scene_form(places)))
    mine = [(lm["name"], lm["name"]) for lm in B.store.landmarks()
            if lm["stage"] in season.ON_MAP and me.id in B.landmark_founders(lm)
            and me.id not in B.store.agreed_unmaking(lm["id"])]
    if mine:
        choices.append(("Agree to unmake mine", opens("Agree to unmake a Landmark", B.landmark_agree, [
            Box("landmark", "Which one?", "list", options=mine,
                hint="It goes once every founder agrees and it has its scenes.")])))
    if B.entries_due(B.sheet.get(), me):
        choices.append(("Write its Chronicle entry", entry_form(LANDMARK_KIND)))
    view = add_choices(View(timeout=MENU_SECONDS), choices)
    await interaction.response.send_message(embed=B.landmark_embed(), ephemeral=True,
                                            **({"view": view} if choices else {}))


# ---------- /board ----------

def board_form(kind):
    job = kind.split(" - ")[0] if " - " in kind else ""

    async def go(interaction):
        boxes = [Box("post", "What are you putting up?", "long")]
        if job == "Skywatcher":
            boxes += [Box("weather", "What kind of weather?",
                          hint="A storm, a heatwave, a deep fog, a night sky full of falling stars."),
                      Box("region", "Where does it hit?", "list",
                          options=[(n, n) for n in B.REGION_NAMES[:-1]]),
                      Box("week", "Which week?", "list", options=await listed(B.week_autocomplete, interaction))]
            if not boxes[-1].options:
                return await interaction.response.send_message(
                    "Every week ahead already has its weather. Try again next week.", ephemeral=True)
        if job == "Fixer":
            boxes.append(Box("trainer", "Which Trainer is the job for?", "people"))
        await opens(kind if not job else EFFECT_WORDS.get(job, kind), B.board_cmd, boxes, kind=kind)(interaction)
    return go


async def board(interaction):
    choices = [("I'm looking for a scene", board_form(B.SCENE_POSTS[0])),
               ("I'm offering a scene", board_form(B.SCENE_POSTS[1]))]
    data, c = job_data(), B.sheet.get()
    for j in (B.masters_held(c, interaction.user.id, data) if data and not B.exempt(c, interaction.user)
              else data.jobs if data else []):
        if (j.board or j.name in B.SECRET_JOBS) and not effect_done(interaction.user, j):
            choices.append(effect_button(j))
    if B.rowget(B.store.job_choice(interaction.user.id), "job") in prompts.PROMPTS:
        choices.append(("Give me a scene idea", runs(B.prompt_cmd)))
    await show(interaction, "**What would you like to put on the Board?**", choices)


# ---------- /chronicle ----------

def entry_form(kind, update=False):
    """The form for one kind of Chronicle entry, asking only for what that kind needs."""
    job = kind.split(" - ")[0] if " - " in kind else ""

    async def go(interaction):
        c, data = B.sheet.get(), job_data()
        j = data.job(job) if data and job else None
        boxes = [Box("entry", "Your entry", "long", hint="Two lines. Entries are never edited, so read it twice.")]
        if kind == LANDMARK_KIND:
            due = B.entries_due(c, interaction.user)
            if not due:
                return await interaction.response.send_message(
                    "There is no Landmark waiting for your entry.", ephemeral=True)
            boxes.insert(0, Box("place", "Which Landmark?", "list",
                                options=[(lm["name"], lm["name"]) for lm in due][:LIST_MAX]))
        # The first Trainer named is the one the effect is about, so that one has its own box.
        about = j and not update and (season.effect_limit(j.effect) == "trainer" or job == "Mystic")
        if about:
            boxes.append(Box("about", "Whose fear or wish is it?" if job == "Mystic" else "Which Trainer is it about?",
                             "people", hint="I ask them to agree first."))
        if job == "Artist":
            boxes.append(Box("others", "Whose Trainer or Pokémon is it about?", "people", required=False, most=3,
                             hint="Leave empty if nobody's. They choose what it reveals, and have to agree."))
        else:
            boxes.append(Box("others", "Anyone else it names" if about else "Anyone it names", "people",
                             required=False, most=2 if about else 3))
        if not update and (job == "Caller" or job in season.HALL_JOBS or job in season.PLACE_JOBS):
            boxes.append(Box("place", "The gathering's name" if job == "Caller" else
                             f"Which hall or square is your {season.HALL_JOBS[job]} in?" if job in season.HALL_JOBS
                             else f"Name your {season.PLACE_JOBS[job]}"))
        if not update and job in season.PLACE_JOBS:
            boxes.append(Box("region", "Where does it stand?", "list", options=[(n, n) for n in B.REGION_NAMES]))

        async def send(inner, got):
            named = [m for m in [got.pop("about", None), *(got.pop("others", None) or [])] if m]
            named = list(dict.fromkeys(named))[:3]
            await B.chronicle_cmd.callback(
                inner, kind=kind, update=update, **{f"named{n}": m for n, m in enumerate(named, 1)},
                **{k: v for k, v in got.items() if v is not None})
        await interaction.response.send_modal(Form(
            interaction.user.id, f"{job or kind}: add to it" if update else kind, boxes, send,
            limits_of(B.chronicle_cmd)))
    return go


async def chronicle(interaction):
    c, me, data = B.sheet.get(), interaction.user, job_data()
    choices = []
    if B.entries_due(c, me):
        choices.append(("A Landmark I founded", entry_form(LANDMARK_KIND)))
    choices.append(("A Master Contest win", entry_form(WIN_KIND)))
    writes = {j.name for j in data.jobs if j.chronicle} if data else set()
    writes |= set(season.FOLLOW_UP_JOBS)
    choices += [x for x in effect_choices(c, me, data) if x[0].split(":")[0] in writes]
    await show(interaction, "**What are you recording?** An entry is for good. I show it to you before it goes in.",
               choices)


# ---------- /profile and /rival ----------

class ProfileButton(discord.ui.DynamicItem[Button], template=r"profile:(?P<what>passport|season)"):
    """Under every profile. Each opens the presser's own, privately, however old the post is."""

    def __init__(self, what):
        super().__init__(Button(label="My Stamps and Bynames" if what == "passport" else "This Season",
                                style=discord.ButtonStyle.secondary, custom_id=f"profile:{what}"))
        self.what = what

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["what"])

    async def callback(self, interaction):
        await (B.passport_cmd if self.what == "passport" else B.season_cmd).callback(interaction)


def profile_view():
    view = View(timeout=None)
    view.add_item(ProfileButton("passport"))
    view.add_item(ProfileButton("season"))
    return view


async def rival(interaction, player):
    """Not Rivals: asks them. Rivals, or asked: shows where it stands and offers the way out."""
    me = interaction.user.id
    r = None if player.id == me or player.bot else B.store.rivalry_between(me, player.id)
    if not r:
        return await B.rivalry_start.callback(interaction, player=player)
    if r["status"] == "rivals":
        return await show(
            interaction, f"You and <@{player.id}> are Rivals. Your record: "
                         f"{B.record_text(*B.store.rival_record(me, player.id))}.",
            [("End our Rivalry", runs(B.rivalry_end, player=player))], style=discord.ButtonStyle.danger)
    if r["asker"] == me:
        return await show(interaction, f"You have asked <@{player.id}>, and they have not answered yet.",
                          [("Take it back", runs(B.rivalry_end, player=player))],
                          style=discord.ButtonStyle.secondary)

    def answer(accept):
        async def go(inner):
            await B.handle_rivalry_answer(inner, r["id"], accept, fresh=True)
        return go
    await show(interaction, f"👉 **<@{player.id}> has asked to be your Rival. Accept or Decline below.**",
               [("Accept", answer(True)), ("Decline", answer(False))])


# ---------- the commands ----------

def setup(bot_module):
    global B
    B = bot_module
    tree, guild = B.tree, B.GUILD

    @tree.command(name="scene", description="Count the scene in this thread: a Stamp, a Job scene or a Landmark",
                  guild=guild)
    async def scene_command(interaction: discord.Interaction):
        await scene(interaction)

    @tree.command(name="job", description="Your Job, this week's scene idea, and everything your Job can do",
                  guild=guild)
    async def job_command(interaction: discord.Interaction):
        await B.job_cmd.callback(interaction)

    @tree.command(name="profile", description="A Trainer's profile, your Stamps, and this Season", guild=guild)
    @app_commands.describe(player="Whose profile to show. Leave empty for your own",
                           retired="A retired Trainer's profile instead")
    @app_commands.autocomplete(retired=B.retired_autocomplete)
    async def profile_command(interaction: discord.Interaction, player: discord.Member = None,
                              retired: str = None):
        await B.profile_cmd.callback(interaction, player, retired)

    @tree.command(name="rival", description="Ask a Trainer to be your Rival, or end a Rivalry", guild=guild)
    @app_commands.describe(player="The Trainer")
    async def rival_command(interaction: discord.Interaction, player: discord.Member):
        await rival(interaction, player)

    @tree.command(name="landmark", description="The places players have added to the island, and how to add yours",
                  guild=guild)
    async def landmark_command(interaction: discord.Interaction):
        await landmark(interaction)

    @tree.command(name="board", description="Look for a scene, offer one, or post for your Job", guild=guild)
    async def board_command(interaction: discord.Interaction):
        await board(interaction)

    @tree.command(name="chronicle", description="Write an entry in the Chronicle", guild=guild)
    async def chronicle_command(interaction: discord.Interaction):
        await chronicle(interaction)

    @tree.command(name="season-start", description="Staff: set the Monday Season 1 starts", guild=guild)
    @app_commands.describe(start="The date, such as 2027-01-04")
    async def season_start_command(interaction: discord.Interaction, start: str):
        await B.season_cmd.callback(interaction, start)

    # Discord shows these only to people who can Manage Server. Each still checks for staff itself.
    for name in STAFF:
        tree.get_command(name, guild=guild).default_permissions = discord.Permissions(manage_guild=True)
