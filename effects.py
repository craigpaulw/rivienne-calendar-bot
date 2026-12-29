"""The Master effects: how each one starts, who joins in, and how it ends.

Every effect but the Researcher's is a "happening": one row in
the store, one post on the Board that is kept up to date, and buttons under it. The ones that fill
a week are booked for a Monday and only one runs at a time. The words follow Between Contests, and
the rules on who may use an effect, and how often, are in bot.py (master_block).

Like menus.py, this module is handed bot.py by setup().
"""
import asyncio
import logging
import random
import re
from datetime import date, datetime, timedelta, timezone

import discord

import logic
import menus
import season
from menus import Box

log = logging.getLogger("rivbot")
B = None                      # bot.py, from setup()

CRAZE_TWISTS = 5              # other Trainers who take a craze up before it stays for good
SUSPECTS = 3                  # the fewest a trial can open with
TRIAL_WEEKS = 3               # weeks of clues and alibis before the island votes
LEG_DAYS = (2, 4, 6)          # the days of its week a race reaches each stop, then the finish
LEGS = ("the first stop", "the second stop", "the finish")

ENTRANCE_HEAD = "**Entrance theme**"       # the Contest Bot reads these two posts, so keep the format
VENUE_HEAD = "**Rebuilt venue**"
WON = re.compile(r"\*\*Contest won\*\*: (?P<name>.+)\n<@!?(?P<who>\d+)>")      # and this is one of theirs

# What the /job button says, and the heading of the post.
WORDS = {
    "Caller": ("Hold a new festival", "A new festival"),
    "Costumer": ("Throw a masquerade", "A masquerade"),
    "Builder": ("Rebuild a Contest venue", "Rebuilt"),
    "Writer": ("Start a craze", "A new craze"),
    "Artist": ("Unveil my masterpiece", "A masterpiece"),
    "Musician": ("Play a great concert", "A great concert"),
    "Mystic": ("Send everyone a dream", "The same dream"),
    "Shrinewarden": ("Lead a pilgrimage", "A pilgrimage"),
    "Gravekeeper": ("Open a resting place", "A resting place"),
    "Bookmaker": ("Call the Big One", "The Big One"),
    "Smuggler": ("Steal something", "Stolen"),
    "Fixer": ("Do the impossible", "The impossible, done"),
    "Captain": ("Sail off the map", "A voyage off the map"),
    "Vigilante": ("Expose a scandal", "A scandal"),
    "Envoy": ("Change the law", "A new law"),
    "Daredevil": ("Start the great race", "The great race"),
    "Matchmaker": ("Bring strangers together", "Names in a hat"),
    "Innkeeper": ("Open my house", "An open house"),
    "Ranger": ("Go into the wild together", "Into the wild"),
    "Rancher": ("Breed a pair together", "A pair at the yard"),
}

# Those whose new place goes on the map the day they start.
OPENS_PLACE = ("Caller", "Gravekeeper", "Innkeeper")

# What a player can do in a scene thread: the button, the form's boxes, and the days it is open.
IN_SCENE = {
    "Builder": ("I found the secret", [Box("what", "What was the secret?", "long")]),
    "Writer": ("My twist on the craze", [Box("what", "What is your twist?", "long")]),
    "Musician": ("My entrance theme", [Box("title", "What is it called?"),
                                       Box("what", "How does it sound?", hint="One line.")]),
    "Mystic": ("I faced it in the dream", [Box("met", "What did you meet?", hint="What you fear most, or want most."),
                                           Box("what", "What are you holding when you wake?")]),
    "Shrinewarden": ("My vow", [Box("what", "What do you vow to do before the Season ends?", "long")]),
    "Innkeeper": ("Take my room", [Box("what", "What do you leave in your room?")]),
}


# ---------- small helpers ----------

def now():
    return B.now_local(B.sheet.get())


def this_season(c):
    """The Season something belongs to. Before the first one starts, that is Season 1."""
    return max(1, B.season_now(c).number)


def when(d):
    return f"{d.day} {d.strftime('%B')}"


def words(text, most=200):
    return " ".join((text or "").split())[:most]


def is_big(job):
    return job in season.BIG_WEEK_JOBS


def monday(h):
    return date.fromisoformat(h["week"]) if h["week"] else None


def people(hid, role):
    return B.store.joined(hid, role)


def ids(hid, role):
    return [p["user_id"] for p in people(hid, role)]


def tag(user):
    """A mention, or the name of a Trainer who has since retired."""
    if user > 0:
        return f"<@{user}>"
    old = B.store.retired(user)
    return f"**{old['name']}**" if old else "A retired Trainer"


def names(users):
    return ", ".join(tag(u) for u in users)


def keep(user, h, text):
    """Something a Trainer keeps for good, shown on their /profile."""
    B.store.add_mark(user, h["id"], text[:300])


def plays(member):
    """A Contest Master who does not also play can't be one of the Trainers in an effect."""
    return not member.bot and not (B.is_staff(member) and member.id not in B.plays_too(B.sheet.get()))


async def tell(interaction, text, view=None):
    kw = dict(ephemeral=True, allowed_mentions=discord.AllowedMentions.none(), **({"view": view} if view else {}))
    if interaction.response.is_done():
        await interaction.followup.send(text[:2000], **kw)
    else:
        await interaction.response.send_message(text[:2000], **kw)


async def hold(interaction):
    """Discord gives three seconds for an answer, so anything slow says so first."""
    if not interaction.response.is_done():
        await interaction.response.defer(ephemeral=True)


def form(title, boxes, done, limits=None):
    async def go(interaction):
        lim = {b.name: (2, 280 if b.kind == "long" else 100) for b in boxes if b.kind in ("text", "long")}
        await interaction.response.send_modal(menus.Form(
            interaction.user.id, title, boxes, done, {**lim, **(limits or {})}))
    return go


def pick(title, label, options, done, hint=None):
    """A form with one list on it."""
    return form(title, [Box("pick", label, "list", options=options[:menus.LIST_MAX * 2], hint=hint)], done)


# ---------- the buttons ----------

class HapButton(discord.ui.DynamicItem[discord.ui.Button], template=r"hap:(?P<act>[a-z]+):(?P<hid>\d+):(?P<n>\d+)"):
    def __init__(self, act, hid, label="Open", style=discord.ButtonStyle.primary, n=0):
        super().__init__(discord.ui.Button(label=label[:80], style=style, custom_id=f"hap:{act}:{hid}:{n}"))
        self.act, self.hid, self.n = act, hid, n

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["act"], int(match["hid"]), n=int(match["n"]))

    async def callback(self, interaction):
        h = B.store.hap(self.hid)
        if not h or self.act not in ACTS:
            return await tell(interaction, "This one is not open any more.")
        if self.act not in ("clue", "yes", "no") and not plays(interaction.user):
            return await tell(interaction, "This is for players' Trainers, not for a Contest Master.")
        await ACTS[self.act](interaction, h, self.n)


ACTS = {}


def act(fn):
    ACTS[fn.__name__.removeprefix("do_")] = fn
    return fn


GREY, GREEN = discord.ButtonStyle.secondary, discord.ButtonStyle.success


def buttons(h):
    """[(act, label, style)] under the Board post as things stand."""
    job, st, d = h["job"], h["status"], h["data"]
    live = st in ("booked", "open")
    if job == "Costumer":
        if st == "over":
            return [("byname", "Take my mask's name", GREEN)] if d.get("fooled") else []
        return [("join", "Join the masquerade", GREEN)] + ([("guess", "Guess a mask", GREY)] if d.get("made") else [])
    if job == "Artist" and live:
        return [("truth", "Give it something true", GREEN)]
    if job == "Gravekeeper":
        return ([("lost", "Meet someone I lost", GREEN)] if live else []) + (
            [("wall", "Add a name to the wall", GREY)] if st != "booked" else [])
    if job == "Captain":
        if live:
            return [("join", "Sign on", GREEN)]
        return [("fact", "Add one true thing", GREEN)] if d.get("found") else []
    if job == "Matchmaker":
        if st == "booked":
            return [("join", "Put my name in the hat", GREEN)]
        return [("bond", "What we are now", GREEN)] if d.get("pairs") else []
    if job == "Daredevil":
        if live:
            return [("race", "Join the race", GREEN)] * (d.get("leg", 0) == 0) + [
                ("safe", "Play it safe", GREY), ("risk", "Risk it", discord.ButtonStyle.danger)]
        return [("course", "Name the course", GREEN)] if d.get("winner") and not d.get("course") else []
    if job == "Bookmaker":
        if st == "open":
            return [("back", "Back a Trainer", GREEN)]
        return [("dare", "Pick who plays their dare", GREEN)] if d.get("lost") and d.get("right") else []
    if job == "Envoy" and st == "open":
        return [("sign", "Sign it", GREEN), ("refuse", "Refuse it", GREY), ("broke", "I broke it", discord.ButtonStyle.danger)]
    if job == "Vigilante":
        stage = d.get("stage")
        return {None: [("join", "Make me a suspect", GREEN)], "trial": [("alibi", "Give my alibi", GREEN)],
                "vote": [("vote", "Vote", GREEN)]}.get(stage, [])
    if job == "Smuggler" and d.get("catcher") and not d.get("fate"):
        return [("fate", "Decide what happens to it", GREEN)]
    if job == "Caller" and d.get("asking"):
        return [("tradition", "Add this year's tradition", GREEN)]
    if job in season.CHOSEN_POKEMON_JOBS:
        if st == "asked":
            return [("name", "Name mine", GREEN), ("decline", "No thanks", GREY)]
        if st == "owners":
            return [("lend", "I agree", GREEN), ("decline", "No thanks", GREY)]
        if st == "open" and job == "Rancher":
            return [("young", f"{p}'s line", GREEN, n) for n, p in enumerate(parents(d))]
    return []


def view_of(h):
    view = discord.ui.View(timeout=None)
    for a, label, style, *n in buttons(h):
        view.add_item(HapButton(a, h["id"], label, style, *n))
    return view


# ---------- the post on the Board ----------

def state(h):
    """The lines under the opening words: who is in, what happened, and what to do next."""
    hid, job, st, d = h["id"], h["job"], h["status"], h["data"]
    out = []
    week = monday(h)
    if week and st == "booked":
        out.append(f"**It fills the week of {B.day_text(week)}.** Any Trainer may play a scene in it.")
    elif week and st == "open":
        out.append(f"**It is on until {B.day_text(week + timedelta(days=6))}.** Any Trainer may play a scene in it.")
    if job == "Caller":
        out += [f"- {t['year']}: {t['text']} ({tag(t['by'])})" for t in d.get("traditions", [])]
        if st == "open":
            out.append("**Start a scene there, then run `/scene` in its thread to earn a Stamp.**")
        if d.get("asking"):
            out.append("**Were you there this year? Add one new tradition below.** The first one written is kept.")
    elif job == "Costumer":
        n = len(people(hid, "in"))
        if st == "over":
            out += [f"- **{p['data']['mask']}** was {tag(p['user_id'])}"
                    + (". Nobody guessed." if p["user_id"] in d.get("fooled", []) else ".")
                    for p in people(hid, "in") if p["data"].get("mask")]
        else:
            out += [f"{n} Trainer{'' if n == 1 else 's'} will be masked."] if n else []
            out += [f"- **{p['data']['mask']}:** {p['data']['look']}" for p in masked(hid)] if d.get("made") else []
            if d.get("made"):
                out.append("**Guess who is behind each mask below.** You get one guess at each.")
    elif job == "Builder":
        if d.get("found"):
            out.append(f"**The secret, found by {tag(d['found']['by'])}:** {d['found']['text']}")
        else:
            out.append("There is a secret in it. **Find it in a scene, then run `/scene` in its thread.** The first "
                       "Trainer to find it decides what it was.")
    elif job == "Writer":
        twists = people(hid, "scene")
        out += [f"- {tag(p['user_id'])}: {p['data']['what']}" for p in twists]
        if d.get("stays"):
            out.append("**It is an everyday custom now.** Play it in a scene and run `/scene` to earn a Stamp.")
        elif st == "over":
            out.append("It has gone out of fashion.")
        else:
            out.append(f"**Take it up in a scene, then run `/scene` in its thread and add your twist.** If "
                       f"{CRAZE_TWISTS} Trainers do before the Season ends, it stays for good.")
    elif job == "Artist":
        given = people(hid, "truth")
        if st == "over":
            out += [f"- {tag(p['user_id'])}: {p['data']['what']}" for p in given]
        else:
            out.append(f"**Give it one true thing about your Trainer that nobody has been told.** It has {len(given)} "
                       "so far. All of them are shown when the week ends.")
    elif job == "Musician":
        out += [f"- {tag(p['user_id'])}: **{p['data']['title']}**, {p['data']['what']}" for p in people(hid, "scene")]
        if st == "open":
            out.append("**Play a scene there, then run `/scene` in its thread.** You leave with an entrance theme.")
    elif job == "Mystic":
        out += [f"- {tag(p['user_id'])} met {p['data']['met']}, and woke holding {p['data']['what']}."
                for p in people(hid, "scene")]
        if st == "open":
            out.append("**Walk into it with another Trainer, then run `/scene` in the scene's thread.** You meet what "
                       "you fear most or want most.")
    elif job == "Shrinewarden":
        out += [f"- {tag(p['user_id'])}: {p['data']['what']}" + {True: " **Kept.**", False: " **Broken.**"}.get(
            p["data"].get("kept"), "") for p in people(hid, "scene")]
        if st == "open" and d.get("walking"):
            out.append("**Walk it with others, then run `/scene` in its thread and make a vow.** You have until the "
                       "Season ends to keep it.")
        elif st == "open":
            out[0:1] = []
            out.append("**Kept your vow, or broken it? Run `/job` and say so before the Season ends.**")
    elif job == "Gravekeeper":
        out += [f"- {tag(p['user_id'])} is looking for **{p['data']['who']}**"
                + (f", played by {tag(p['data']['by'])}" if p["data"].get("by") else "") + "."
                for p in people(hid, "lost")] if st != "over" else []
        wall = [p["data"]["who"] for p in people(hid, "wall")]
        if wall:
            out.append("**On the wall:** " + ", ".join(wall))
        if st == "open":
            out.append("**The dead are back until Sunday night.** You get one last conversation each.")
    elif job == "Bookmaker":
        out += [f"- {tag(p['user_id'])} backs {tag(p['data']['on'])}, or: {p['data']['dare']}" for p in people(hid, "back")]
        if st == "open":
            out.append("**Not entered? Back a Trainer who is, and stake a dare.** It never changes the Contest.")
        elif d.get("winner"):
            out.append(f"**{tag(d['winner'])} won it, and holds the Belt until the next Big One.**")
            out += [f"- {tag(a)} picked {tag(b)}. **Play your dare out in a scene.**" for a, b in d.get("picked", [])]
            if d.get("lost") and d.get("right"):
                out.append("**Backed the winner? Pick who plays out their dare.**")
    elif job == "Smuggler":
        out += [f"- *“{t}”*" for t in d.get("taunts", [])]
        if d.get("fate"):
            out.append(f"**{tag(h['author'])} took it, and {tag(d['catcher'])} caught them.** {d['fate']}")
        elif d.get("catcher"):
            out.append(f"**{tag(h['author'])} took it, and has been caught.** {tag(d['catcher'])}, it is yours to decide "
                       "what happens to it.")
        elif st == "over":
            out.append(f"**{tag(h['author'])} took it, and nobody caught them. It is theirs now.**")
        else:
            out.append("Nobody knows who took it. **Anyone may play a scene hunting for them.**")
    elif job == "Fixer":
        out.append(f"It is done for {tag(d['for'])}, and nobody knows how.")
        if d.get("told"):
            out.append(f"They would not pay what they owed. **Their secret:** {d['secret']}")
    elif job == "Captain":
        crew = ids(hid, "in")
        out += [f"**The crew:** {names(crew)}"] if crew else []
        if d.get("found"):
            out.append(f"**They found {d['found']['name']}**, {d['found']['region']}. {d['found']['what']}")
            out += [f"- {p['data']['fact']} ({tag(p['user_id'])})" for p in people(hid, "in") if p["data"].get("fact")]
            left = [p["user_id"] for p in people(hid, "in") if not p["data"].get("fact")]
            out += ["**Crew, add one true thing about it below.**"] if left else []
    elif job == "Vigilante":
        who = ids(hid, "in")
        out += [f"**Suspects:** {names(who)}"] if who else []
        stage = d.get("stage")
        out += [f"- *Week {x['week']}, a clue:* {x['text']}" if x["clue"] else
                f"- *Week {x['week']}, {tag(x['by'])}:* {x['text']}" for x in d.get("said", [])][-24:]
        if stage is None:
            out.append(f"**Sign up as a suspect below.** It takes at least {SUSPECTS}. One of them did it, and only "
                       "they will know.")
        elif stage == "trial":
            out.append("**Suspects, give an alibi each week.** One of you also leaves a true clue.")
        elif stage == "vote":
            out.append("**Vote on who did it.** Anyone but a suspect may vote. It closes in a week.")
        else:
            out.append(f"**The island convicted {tag(d['convicted'])}.**" if d.get("convicted") else
                       "**The island convicted nobody.**")
            out.append(f"**The truth:** {tag(d['culprit'])} did it." if d.get("truth") else
                       "The truth comes out on the last day of the Season.")
    elif job == "Envoy":
        for role, head in (("sign", "Signed"), ("refuse", "Refused"), ("broke", "Broke it")):
            who = ids(hid, role)
            out += [f"**{head}:** {names(who)}"] if who else []
        out.append("**It is in force. Sign it or refuse it below.** The count is on the last day of the Season."
                   if st == "open" else "**It stands for good.**" if d.get("stands") else "**It has lapsed.**")
    elif job == "Daredevil":
        out.append("**The course:** " + " → ".join(d["route"]))
        if d.get("old"):
            out.append(f"It is an old course, **{d['old']}**. Its record: {d['old_record']}.")
        racers = people(hid, "in")
        out += [f"- {tag(p['user_id'])} with **{p['data']['mon']}**" for p in racers] if st != "over" else []
        out += d.get("log", [])
        if st == "booked":
            out.append("**Join the race below.**")
        elif st == "open" and d.get("leg", 0) < 3:
            day = monday(h) + timedelta(days=LEG_DAYS[d.get("leg", 0)])
            out.append(f"**Racers, choose how you go for {LEGS[d.get('leg', 0)]} before {when(day)}.** Nobody sees it.")
        elif d.get("winner"):
            out.append(f"**{tag(d['winner'])} won it.** " + (f"The course is **{d['course']}** now." if d.get("course")
                       else "They name the course."))
    elif job == "Matchmaker":
        hat = ids(hid, "in")
        if st == "booked":
            out.append(f"**Put your name in the hat below.** In it so far: {names(hat) or 'nobody yet'}.")
        for n, pair in enumerate(d.get("pairs", [])):
            line = f"- {names(pair)}: {d.get('tasks', {}).get(str(n)) or 'waiting to hear what they have to do'}"
            bond = d.get("bonds", {}).get(str(n))
            out.append(line + (f" **They are {bond} now.**" if bond else ""))
        if d.get("pairs"):
            out.append("**Do it together in a scene, then say below what you are to each other now.**")
    elif job == "Innkeeper":
        out += [f"- {tag(p['user_id'])}'s room: {p['data']['what']}" for p in people(hid, "scene")]
        if st == "open":
            out.append("**Nobody can leave until Sunday night.** Play a scene there, then run `/scene` in its thread "
                       "to take a room of your own.")
    elif job in season.CHOSEN_POKEMON_JOBS:
        mate = d["mate"]
        for u, p in d["picks"].items():
            owner = p.get("owner")
            out.append(f"- {tag(int(u))} names **{p['species']}**" + (f", owned by {tag(owner)}" if owner else "") + "."
                       + (f" *{p['tale']}*" if p.get("tale") else ""))
        out += [f"- {tag(int(u))} takes a young of **{p}**'s line." for u, p in d.get("took", {}).items()]
        if d.get("off"):
            out.append("It did not go ahead. Nothing was used up.")
        elif st == "asked":
            out.append(f"**{tag(mate)}, name yours below**" + (", from the same place." if job == "Ranger" else "."))
        elif st == "owners":
            out.append(f"**{names(owners_left(d))}, may they?** Answer below.")
        elif st == "open":
            out.append("**Choose which parent's young you want below.**")
        else:
            out.append("**Run the Contest Bot's `/encounter` when you have a Wandering Encounter, and choose it.**")
    return out


def embed_of(h):
    job, st = h["job"], h["status"]
    title = f"{WORDS[job][1]}: {h['title']}" if job in WORDS else h["title"]
    text = "\n\n".join(x for x in (h["body"], "\n".join(state(h))) if x)
    emb = discord.Embed(title=title[:256], description=text[:4000], colour=0x555555 if st == "over" else 0xA68000)
    if h["region"]:
        emb.add_field(name="Where", value=h["region"])
    if job not in ("Smuggler", "Fixer"):
        emb.add_field(name=f"The {job}", value=f"{tag(h['author'])}")
    return emb


async def refresh(hid):
    h = B.store.hap(hid)
    if not h or not h["message_id"]:
        return
    try:
        ch = B.bot.get_channel(h["channel_id"]) or await B.bot.fetch_channel(h["channel_id"])
        view = view_of(h)
        await (await ch.fetch_message(h["message_id"])).edit(embed=embed_of(h), view=view if view.children else None)
    except discord.HTTPException:
        log.warning("could not update happening %s on the Board", hid)


async def put_up(h, content=None, users=()):
    view = view_of(h)
    msg = await B.say(B.BOARD_CHANNEL, content=content, embed=embed_of(h),
                      allowed_mentions=discord.AllowedMentions(users=[discord.Object(u) for u in users]),
                      **({"view": view} if view.children else {}))
    B.store.set_hap(h["id"], channel_id=msg.channel.id, message_id=msg.id)
    return msg


async def announce(text, users=()):
    """On the calendar channel, telling the Trainers who have something to do."""
    if B.CALENDAR_CHANNEL:
        await B.say(B.CALENDAR_CHANNEL, content=text[:2000], allowed_mentions=discord.AllowedMentions(
            users=[discord.Object(u) for u in dict.fromkeys(users) if u > 0][:100]))


# ---------- starting one ----------

def earlier(job, member, npc, status=None):
    """What they have already started: their own Trainer's, or an NPC's, never both."""
    return [h for h in B.store.haps(job=job, author=member.id, status=status) if bool(h["data"].get("npc")) == npc]


def caller(h):
    """The Trainer who started it, or None when it was an NPC, so that staff's own Trainer can take part."""
    return None if h["data"].get("npc") else h["author"]


def start_boxes(job, weeks, member, npc=False):
    """The form for one effect. A form holds five boxes at most."""
    regions = [(n, n) for n in B.REGION_NAMES]
    where = Box("region", "Where is it?", "list", options=regions)
    boxes = {
        "Caller": [Box("title", "What is the festival called?"),
                   Box("body", "What does it remember, and what happens?", "long"), where],
        "Costumer": [Box("title", "What is the masquerade called?"), Box("body", "What should people know?", "long")],
        "Builder": [Box("title", "What did you rebuild?", hint="Such as: the great door."),
                    Box("body", "How does it look now?", "long", hint="The Contest Bot reads this out there."),
                    Box("region", "Which venue is it in?", "list", options=regions[:-1])],
        "Writer": [Box("title", "What is it called?"), Box("body", "What is everybody reading?", "long")],
        "Artist": [Box("title", "What is the work called?"), Box("body", "What is it?", "long"), where],
        "Musician": [Box("title", "What is the concert called?"), Box("body", "What is it like?", "long"), where],
        "Mystic": [Box("title", "What is the place in the dream?"), Box("body", "What is wrong with it?", "long")],
        "Shrinewarden": [Box("region", "Where does the walk begin?", "list", options=regions[:-1]),
                         Box("body", "What is the walk like?", "long")],
        "Gravekeeper": [Box("title", "What is the place called?"), Box("body", "What is it like?", "long"), where],
        "Bookmaker": [Box("title", "Which Contest is the Big One?", hint="Its name, as the calendar has it."),
                      Box("body", "Why does everybody want to win it?", "long")],
        "Smuggler": [Box("title", "What did you take?", hint="Never another player's, unless they agree."),
                     Box("place", "Where has it gone missing from?"),
                     Box("helpers", "Who was in on it?", "people", required=False, most=2)],
        "Fixer": [Box("trainer", "Who asked you?", "people", hint="I ask them privately for the price: a secret."),
                  Box("title", "What is the impossible thing?")],
        "Captain": [Box("title", "What is the voyage called?"), Box("body", "What do you need a crew for?", "long")],
        "Vigilante": [Box("title", "What is the scandal?"), Box("body", "What was done?", "long")],
        "Envoy": [Box("title", "What is it called?"), Box("body", "What does it say?", "long"),
                  Box("place", "Who does it bind?", hint="The whole island, or two places.")],
        "Daredevil": [Box("route", "Start, two stops and the finish", "long",
                          hint="Four lines, each with the one thing that makes it dangerous.")],
        "Matchmaker": [Box("body", "What do you tell people?", "long")],
        "Innkeeper": [Box("title", "What is the house called?"),
                      Box("body", "What is it like, and why can nobody leave?", "long"), where],
    }[job]
    if job == "Shrinewarden" and not earlier(job, member, npc):
        boxes.insert(1, Box("wayshrine", "Name the wayshrine you raise there"))
    if job == "Daredevil":
        old = courses()
        if old:
            boxes.append(Box("old", "Is it an old course?", "list", required=False, hint="Leave empty for a new one.",
                             options=[(n, n) for n in old][:menus.LIST_MAX]))
    if is_big(job):
        boxes.append(Box("week", "Which week?", "list", options=weeks))
    return boxes


def free_weeks():
    return [(f"Week of {B.day_text(d)}", d.isoformat()) for d in season.big_weeks(now().date())
            if not B.store.hap_in_week(d.isoformat())]


def start_form(job, npc=False):
    async def go(interaction):
        for_npc = B.exempt(B.sheet.get(), interaction.user, npc)
        weeks = free_weeks() if is_big(job) else []
        if is_big(job) and not weeks:
            return await tell(interaction, "Every week ahead is taken. Try again next week.")

        async def done(inner, got):
            await start(inner, job, got, npc)
        await form(WORDS[job][0], start_boxes(job, weeks, interaction.user, for_npc), done,
                   {"body": (5, 600), "title": (3, 80), "route": (10, 600), "wayshrine": (3, 80)})(interaction)
    return go


def start_block(member, j, got, npc=False):
    """Why this effect can't start like this, or ''."""
    if not B.BOARD_CHANNEL:
        return "The Board channel is not set up yet. Ask a member of staff."
    job, block = j.name, B.master_block(B.sheet.get(), member, j, B.jobsheet.get(), npc=npc)
    if block:
        return block
    if is_big(job) and got.get("week") not in {v for _n, v in free_weeks()}:
        return "That week is taken, or has already begun. Pick another."
    new = got.get("wayshrine") or (got.get("title") if job in OPENS_PLACE else None)
    if new and taken(new):
        return f"There is already a place called **{words(new)}** on the island."
    if job == "Smuggler" and earlier(job, member, npc, "open"):
        return "Your last theft is not over yet."
    if job == "Daredevil" and len(lines_of(got["route"])) != 4:
        return "Write the course on **four lines**: the start, two stops and the finish."
    if job == "Fixer":
        who = got["trainer"]
        if who.id == member.id or who.bot:
            return "Name another player's Trainer."
        if any(h["data"]["for"] == who.id for h in earlier(job, member, npc, "asked")):
            return "You have already asked them, and they have not answered yet."
    return ""


def lines_of(text):
    return [x.strip() for x in (text or "").splitlines() if x.strip()]


def taken(name):
    there = B.store.landmark_named(words(name))
    return bool(there and there["stage"] != season.FORGOTTEN)


async def start(interaction, job, got, npc=False):
    c, me = B.sheet.get(), interaction.user
    npc = B.exempt(c, me, npc)
    try:
        j = B.jobsheet.get().job(job)
    except Exception:
        return await tell(interaction, "I can't read the Job list from the Character Sheet right now. Try again in a "
                                       "few minutes.")
    block = start_block(me, j, got, npc) if j else f"There is no {job} Job."
    if block:
        return await tell(interaction, block)
    await hold(interaction)
    title, body, d = words(got.get("title"), 80), (got.get("body") or "").strip(), {}
    if job == "Shrinewarden":
        shrine = B.rowget(B.store.job_choice(me.id), "shrine")
        title = f"to the {shrine} Shrine" if shrine else "to the shrine"
        d = dict(wayshrine=words(got.get("wayshrine")))
    elif job == "Smuggler":
        body = f"It has gone from {words(got['place'])}, and from every scene."
        d = dict(place=words(got["place"]), helpers=[m.id for m in got.get("helpers") or [] if m.id != me.id and not m.bot])
    elif job == "Envoy":
        body = f"{body}\n\nIt binds {words(got['place'])}."
    elif job == "Daredevil":
        title = got.get("old") or "Across the island"
        d = dict(route=[words(x, 150) for x in lines_of(got["route"])])
        if got.get("old"):
            old = courses()[got["old"]]
            d.update(old=got["old"], old_record=record_of(old))
    elif job == "Matchmaker":
        title = f"the week of {B.day_text(date.fromisoformat(got['week']))}"
    elif job == "Fixer":
        return await ask_price(interaction, got["trainer"], title, npc)
    if npc:
        d["npc"] = True
    hid = B.store.add_hap(job, me.id, title, body, got.get("region") or "", this_season(c),
                          got.get("week") or "", "booked" if is_big(job) else "open", d)
    try:
        msg = await put_up(B.store.hap(hid))
    except Exception:
        B.store.drop_hap(hid)            # nothing is used up, and the week is free again
        raise
    B.record_use(c, me, j, None, title, npc)
    note = f"It is on the Board. {msg.jump_url}"
    if job == "Builder":
        await post_venue(B.store.hap(hid))
    if job == "Smuggler":
        for u in d["helpers"]:
            await B.dm(u, f"You are in on it: {tag(me.id)} stole **{title}** from {d['place']}. **Tell nobody.** If that "
                          "doesn't suit your Trainer, tell them so.")
        note = (f"It's gone, and nobody knows it was you. {msg.jump_url}\n**Leave a taunt each week from `/job`.** If you "
                "are caught in a scene, press “I was caught” there.")
    elif job == "Vigilante":
        note += f"\n**Once {SUSPECTS} Trainers have signed up, run `/job` and press “Open the trial”.**"
    elif job == "Bookmaker":
        note += "\nI close it when the Contest Bot posts the result. If it can't, run `/job` and say who won."
    elif job == "Costumer":
        note += "\n**Run `/job` and press “Make a mask” for each Trainer who joins.**"
    await tell(interaction, note)


async def do_join(interaction, h, n):
    """Costumer, Captain, Vigilante and Matchmaker: one press puts a Trainer in."""
    uid, job = interaction.user.id, h["job"]
    late = {"Matchmaker": h["status"] != "booked", "Vigilante": bool(h["data"].get("stage"))}.get(
        job, h["status"] == "over")
    if late:
        return await tell(interaction, "It is too late to join this one.")
    if job in ("Vigilante", "Costumer", "Matchmaker") and uid == h["author"]:
        return await tell(interaction, "You are running this one, so you can't be in it.")
    if not B.store.join(h["id"], uid, "in"):
        return await tell(interaction, "You are already in.")
    await tell(interaction, {
        "Costumer": "You are in. The Costumer makes your mask, and I'll send it to you privately. **Tell nobody.**",
        "Captain": "You are in the crew.", "Vigilante": "You are a suspect. I'll tell you privately if you did it.",
        "Matchmaker": "Your name is in the hat. I draw the pairs when the week starts."}[job])
    await refresh(h["id"])
act(do_join)


# ---------- the scene thread: what a scene can count for ----------

def in_window(h, thread_day):
    """Whether a scene that began on this day can still count for this happening."""
    if h["job"] == "Builder":
        return h["status"] == "open" and not h["data"].get("found")
    if h["job"] == "Writer":
        return h["status"] == "open" and not h["data"].get("stays")
    first = monday(h)
    return h["status"] != "booked" and first <= thread_day <= first + timedelta(days=6)


def thread_day(channel):
    at = getattr(channel, "created_at", None)
    return at.astimezone(B.zone(B.sheet.get())).date() if at else now().date()


def scene_choices(interaction):
    """/scene: what this thread can count for, as (label, what it opens)."""
    out, uid, day = [], interaction.user.id, thread_day(interaction.channel)
    for h in B.store.haps():
        if h["job"] in IN_SCENE and in_window(h, day) and uid not in ids(h["id"], "scene") and not (
                uid == h["author"] and h["job"] in ("Builder", "Writer")):
            label, boxes = IN_SCENE[h["job"]]
            out.append((f"{label}: {h['title']}", scene_form(h["id"], label, boxes)))
    for h in B.store.haps(job="Costumer", status="open"):
        mine = next((p for p in masked(h["id"]) if p["user_id"] == uid), None)
        if mine:
            out.append((f"Speak as {mine['data']['mask']}", speak_form(h["id"], mine["data"]["mask"])))
    return out


def scene_form(hid, title, boxes):
    async def done(interaction, got):
        h = B.store.hap(hid)
        if not in_window(h, thread_day(interaction.channel)) or interaction.user.id in ids(hid, "scene"):
            return await tell(interaction, "It is too late for that one.")
        if not plays(interaction.user):
            return await tell(interaction, "This is for players' Trainers, not for a Contest Master.")
        got = {k: words(v, 280) for k, v in got.items()}
        cid = B.store.add_hap_claim(hid, interaction.user.id, got, interaction.channel.id)
        view = discord.ui.View(timeout=None)
        view.add_item(ClaimButton(cid))
        # The secret is not told until somebody else was there to see it.
        await interaction.response.send_message(
            f"{interaction.user.mention} · **{title}: {h['title']}**\n" + ", ".join(got.values()) +
            "\n\n**Another player who was in the scene, press the button.** A Contest Master or NPC does not count. "
            f"It stays open for {logic.PRESS_DAYS} days.", view=view,
            allowed_mentions=discord.AllowedMentions.none())
    return form(title, boxes, done)


def speak_form(hid, mask):
    async def done(interaction, got):
        if B.store.hap(hid)["status"] != "open":
            return await tell(interaction, "The masquerade is over.")
        await B.say(interaction.channel.id, content=f"**{mask}**\n{got['text']}",
                    allowed_mentions=discord.AllowedMentions.none())
        await tell(interaction, "Said, and only you can see this.")
    return form(f"Speak as {mask}", [Box("text", "What do they say and do?", "long")], done, {"text": (2, 1800)})


class ClaimButton(discord.ui.DynamicItem[discord.ui.Button], template=r"hapwas:(?P<cid>\d+)"):
    def __init__(self, cid, label="I was there"):
        super().__init__(discord.ui.Button(label=label, style=GREEN, custom_id=f"hapwas:{cid}"))
        self.cid = cid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["cid"]))

    async def callback(self, interaction):
        await press_claim(interaction, self.cid)


async def press_claim(interaction, cid):
    x, user = B.store.hap_claim(cid), interaction.user
    if not x or x["passed"]:
        return await tell(interaction, "This one is not open any more.")
    if user.id == x["user_id"]:
        return await tell(interaction, "This is yours. Another player who was in the scene needs to press.")
    if x["data"].get("only") and user.id not in x["data"]["only"]:
        return await tell(interaction, "This one is not for you to answer.")
    if not plays(user):
        return await tell(interaction, "A Contest Master does not count. A player who was in the scene needs to press.")
    if datetime.now(timezone.utc) - datetime.fromisoformat(x["at"]) > timedelta(days=logic.PRESS_DAYS):
        return await tell(interaction, "This has lapsed. Run it again.")
    if not B.store.pass_hap_claim(cid):
        return await tell(interaction, "This one has just been settled.")
    h = B.store.hap(x["hid"])
    if x["data"].get("only"):
        note = await bonded(h, x)
    else:
        note = await scene_counted(h, x)
    await tell(interaction, note or "Witnessed.")
    try:
        await interaction.message.edit(content=(
            f"{tag(x['user_id'])}, with {tag(user.id)}. {note or 'Counted.'}"), view=None,
            allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        pass


async def scene_counted(h, x):
    """A witnessed scene inside a happening: what it adds, and what its Trainer keeps."""
    hid, job, uid, got, d = h["id"], h["job"], x["user_id"], x["data"], h["data"]
    note = ""
    if job == "Builder":
        if d.get("found"):
            return "Somebody else found the secret first."
        d["found"] = dict(by=uid, text=got["what"])
        B.store.set_hap(hid, data=d)
        keep(uid, h, f"Found the secret of {h['title']}, {h['region']}: {got['what']}")
        await post_venue(B.store.hap(hid))
        await announce(f"{tag(uid)} found the secret of **{h['title']}**: {got['what']}")
    elif not B.store.join(hid, uid, "scene", got):
        return "That already counts for them."
    if job == "Writer" and not d.get("stays") and len(ids(hid, "scene")) >= CRAZE_TWISTS and h["status"] == "open":
        d["stays"] = True
        B.store.set_hap(hid, data=d)
        note = "The craze is an everyday custom now."
        await announce(f"**{h['title']}** has caught on. It is an everyday custom now, and playing it earns a Stamp.")
    elif job == "Musician":
        keep(uid, h, f"Enters to **{got['title']}**: {got['what']}")
        await B.say(B.BOARD_CHANNEL, allowed_mentions=discord.AllowedMentions.none(), content=(
            f"{ENTRANCE_HEAD}\n{tag(uid)} has one now, written with {tag(h['author'])}.\n"
            f"-# {got['title']} · {got['what']}"))
    elif job == "Mystic":
        keep(uid, h, f"From a dream of {h['title']}: {got['what']}")
    elif job == "Innkeeper":
        keep(uid, h, f"A room at {h['title']}, {h['region']}. In it: {got['what']}")
    await refresh(hid)
    return note


async def post_venue(h):
    """For the Contest Bot, which reads it out whenever a Contest opens there."""
    found = h["data"].get("found")
    text = f"{h['title']}. {h['body']}" + (f" The secret, found by {tag(found['by'])}: {found['text']}" if found else "")
    await B.say(B.BOARD_CHANNEL, allowed_mentions=discord.AllowedMentions.none(), content=(
        f"{VENUE_HEAD}\n{tag(h['author'])} has rebuilt part of {h['region']}.\n"
        f"-# {h['region'].split('(')[-1].rstrip(')')} · {h['id']} · {' '.join(text.split())}"))


# ---------- the Costumer's masks ----------

def masked(hid):
    return [p for p in people(hid, "in") if p["data"].get("mask")]


def mask_form(interaction, h):
    bare = [(B.name_of(interaction.guild, p["user_id"]), str(p["user_id"])) for p in people(h["id"], "in")
            if not p["data"].get("mask")]

    async def done(inner, got):
        now_h, uid = B.store.hap(h["id"]), int(got["pick"])
        mask = words(got["mask"], 60)
        if now_h["status"] == "over" or any(p["data"]["mask"].lower() == mask.lower() for p in masked(h["id"])):
            return await tell(inner, "That mask is taken, or the masquerade is over.")
        B.store.set_join(h["id"], uid, "in", dict(mask=mask, look=words(got["look"])))
        if now_h["status"] == "open":
            now_h["data"]["made"] = True
            B.store.set_hap(h["id"], data=now_h["data"])
        sent = await B.dm(uid, f"Your mask for **{h['title']}** is **{mask}**: {got['look']}\n**Tell nobody.** While it is "
                               "on, run `/scene` in a scene's thread to speak as your mask.")
        await tell(inner, f"**{mask}** is ready." + ("" if sent else " I couldn't message them, so tell them privately."))
        await refresh(h["id"])
    return form("Make a mask", [Box("pick", "Who is it for?", "list", options=bare[:menus.LIST_MAX]),
                                Box("mask", "The mask's name"), Box("look", "How does it look?")], done,
                {"mask": (2, 60)})


@act
async def do_guess(interaction, h, n):
    uid = interaction.user.id
    if h["status"] != "open":
        return await tell(interaction, "It is not the time to guess.")
    tried = {p["data"]["mask"] for p in people(h["id"], f"guess{uid}")}
    left = [p for p in masked(h["id"]) if p["user_id"] != uid and p["data"]["mask"] not in tried]
    if not left:
        return await tell(interaction, "You have had your guess at every mask.")

    async def done(inner, got):
        mask = got["pick"]
        owner = next(p["user_id"] for p in masked(h["id"]) if p["data"]["mask"] == mask)
        # One row for each mask guessed at, so a second guess at it is refused.
        if B.store.hap(h["id"])["status"] != "open" or not B.store.join(
                h["id"], owner, f"guess{uid}", dict(mask=mask, who=got["who"].id)):
            return await tell(inner, "You have already guessed at that one.")
        await tell(inner, f"Noted: you think **{mask}** is {tag(got['who'].id)}. You'll find out when the masks come off.")
    # The list carries only the masks' names: a player's own Discord can read whatever is in it.
    await form("Guess a mask", [Box("pick", "Which mask?", "list", options=[
        (p["data"]["mask"], p["data"]["mask"]) for p in left][:menus.LIST_MAX]),
        Box("who", "Who is behind it?", "people")], done)(interaction)


@act
async def do_byname(interaction, h, n):
    uid = interaction.user.id
    mask = next((p["data"]["mask"] for p in masked(h["id"]) if p["user_id"] == uid), None)
    if uid not in h["data"].get("fooled", []) or not mask:
        return await tell(interaction, "This is for whoever fooled the whole island.")
    if B.store.has_byname(uid, mask):
        return await tell(interaction, "It is already yours.")
    B.store.add_byname(uid, mask)
    await tell(interaction, f"**{mask}** is a Byname of yours now.")


# ---------- giving something to it ----------

@act
async def do_truth(interaction, h, n):
    async def done(inner, got):
        if B.store.hap(h["id"])["status"] == "over":
            return await tell(inner, "It has already been unveiled.")
        B.store.set_join(h["id"], inner.user.id, "truth", dict(what=words(got["what"], 280)))
        await tell(inner, "It is in the work. Nobody else sees it until the week ends, and you can change it until then.")
        await refresh(h["id"])
    if h["status"] == "over":
        return await tell(interaction, "It has already been unveiled.")
    await form("Something true", [Box("what", "One true thing about your Trainer", "long",
                                      hint="Nobody has been told it. It goes on your profile.")], done)(interaction)


@act
async def do_lost(interaction, h, n):
    async def done(inner, got):
        by = got.get("by")
        if B.store.hap(h["id"])["status"] == "over":
            return await tell(inner, "They have gone again.")
        if by and (by.bot or by.id == inner.user.id):
            return await tell(inner, "Name another player, or leave that box empty.")
        if not B.store.join(h["id"], inner.user.id, "lost", dict(who=words(got["who"]), by=by.id if by else None)):
            return await tell(inner, "You get one last conversation, and you have asked for yours.")
        await tell(inner, "They'll be there. **Play it in a scene at the resting place.**")
        if by:
            await B.say(B.BOARD_CHANNEL, content=(
                f"{tag(by.id)}, {tag(inner.user.id)} asks if you would play **{words(got['who'])}** for one last "
                f"conversation at **{h['title']}**. **Tell them yes or no.**"),
                allowed_mentions=discord.AllowedMentions(users=[discord.Object(by.id)]))
        await refresh(h["id"])
    if h["status"] == "over":
        return await tell(interaction, "They have gone again.")
    await form("Meet someone I lost", [
        Box("who", "Who are you meeting?", hint="A person or a Pokémon your Trainer has lost."),
        Box("by", "Who could play them?", "people", required=False, hint="They can say no.")], done)(interaction)


@act
async def do_wall(interaction, h, n):
    async def done(inner, got):
        # Each name is its own row, so a Trainer may add more than one.
        role_id = -(len(people(h["id"], "wall")) + 1)
        B.store.join(h["id"], role_id, "wall", dict(who=words(got["who"], 60), by=inner.user.id))
        await tell(inner, "It is on the wall.")
        await refresh(h["id"])
    await form("Add a name to the wall", [Box("who", "Whose name?")], done, {"who": (1, 60)})(interaction)


@act
async def do_fact(interaction, h, n):
    mine = next((p for p in people(h["id"], "in") if p["user_id"] == interaction.user.id), None)
    if not mine or not h["data"].get("found"):
        return await tell(interaction, "This is for the crew.")
    if mine["data"].get("fact"):
        return await tell(interaction, "You have already added yours.")

    async def done(inner, got):
        B.store.set_join(h["id"], inner.user.id, "in", dict(fact=words(got["what"], 280)))
        keep(inner.user.id, h, f"Found {h['data']['found']['name']} with the crew of {h['title']}")
        await tell(inner, "It is true from now on.")
        await refresh(h["id"])
    await form("One true thing", [Box("what", "What is true about it?", "long",
               hint="What lives there, what was left there, what it does at night.")], done)(interaction)


def found_form(h):
    async def done(interaction, got):
        name = words(got["name"], 80)
        if taken(name):
            return await tell(interaction, f"There is already a place called **{name}** on the island.")
        d = B.store.hap(h["id"])["data"]
        if d.get("found"):
            return await tell(interaction, "You have already named it.")
        d["found"] = dict(name=name, region=got["region"], what=words(got["what"], 280))
        B.store.set_hap(h["id"], data=d)
        B.store.add_landmark(name, got["region"], d["found"]["what"], h["author"], h["season"], season.MAPPED,
                             own_terms=True)
        if caller(h):
            keep(h["author"], h, f"Found {name}, {got['region']}")
        crew = ids(h["id"], "in")
        await tell(interaction, f"**{name}** is on the map.")
        await refresh(h["id"])
        await announce(f"{tag(h['author'])} and the crew have found **{name}**, where nobody has ever been. {names(crew)} "
                       "**Add one true thing about it, under the voyage's post on the Board.**", crew)
    return form("Name what we found", [
        Box("name", "What is it called?"), Box("what", "What is it?", "long"),
        Box("region", "Where is it?", "list", options=[(n, n) for n in B.REGION_NAMES])], done, {"name": (3, 80)})


@act
async def do_tradition(interaction, h, n):
    uid, d = interaction.user.id, h["data"]
    if not d.get("asking"):
        return await tell(interaction, "This year's tradition is already written.")
    if uid != h["author"] and not B.store.has_stamp(uid, f"occasion:{d['occasion']}", 0):
        return await tell(interaction, "This is for the Trainers who earned this year's Stamp.")

    async def done(inner, got):
        now_d = B.store.hap(h["id"])["data"]
        if not now_d.get("asking"):
            return await tell(inner, "Somebody has just written this year's.")
        now_d.setdefault("traditions", []).append(dict(year=now_d["asking"], text=words(got["what"], 280),
                                                       by=inner.user.id))
        now_d["asking"] = None
        B.store.set_hap(h["id"], data=now_d)
        await tell(inner, "It is a tradition now.")
        await refresh(h["id"])
    await form("A new tradition", [Box("what", "What does everybody do from now on?", "long")], done)(interaction)


# ---------- the Smuggler ----------

def taunt_form(h):
    async def done(interaction, got):
        d, week = B.store.hap(h["id"])["data"], logic.week_key(now().date())
        if d.get("taunted") == week:
            return await tell(interaction, "You have left this week's taunt. There is another on Monday.")
        d.setdefault("taunts", []).append(words(got["what"]))
        d["taunted"] = week
        B.store.set_hap(h["id"], data=d)
        await B.say(B.BOARD_CHANNEL, content=f"A note, left where **{h['title']}** used to be: *“{words(got['what'])}”*",
                    allowed_mentions=discord.AllowedMentions.none())
        await tell(interaction, "It is on the Board, with no name on it.")
        await refresh(h["id"])
    return form("Leave a taunt", [Box("what", "What does the note say?", hint="Nobody sees who left it.")], done)


def caught_form(h):
    async def done(interaction, got):
        by, d = got["by"], B.store.hap(h["id"])["data"]
        if d.get("catcher") or by.id == h["author"] or by.id in d.get("helpers", []) or not plays(by):
            return await tell(interaction, "Name the player who caught you, who was not in on it.")
        d["catcher"] = by.id
        B.store.set_hap(h["id"], data=d)
        await tell(interaction, "Fair enough. They decide what happens to it now.")
        await refresh(h["id"])
        await announce(f"{tag(by.id)} has caught {tag(h['author'])}, who took **{h['title']}**. **It is yours to decide what "
                       "happens to it: press the button under the theft's post on the Board.**", [by.id])
    return form("I was caught", [Box("by", "Who caught you?", "people")], done)


@act
async def do_fate(interaction, h, n):
    if interaction.user.id != h["data"].get("catcher"):
        return await tell(interaction, "This is for whoever caught them.")

    async def done(inner, got):
        d = B.store.hap(h["id"])["data"]
        d["fate"] = words(got["what"], 280)
        B.store.set_hap(h["id"], data=d, status="over")
        keep(inner.user.id, h, f"Caught the thief who took {h['title']}")
        await tell(inner, "So be it.")
        await refresh(h["id"])
    await form("What happens to it", [Box("what", "What happens to it?", "long")], done)(interaction)


# ---------- the Fixer ----------

async def ask_price(interaction, who, title, npc=False):
    c = B.sheet.get()
    hid = B.store.add_hap("Fixer", interaction.user.id, title, "", "", this_season(c), "", "asked",
                          {"for": who.id, "npc": npc})
    view = discord.ui.View(timeout=None)
    view.add_item(HapButton("price", hid, "Pay with a secret", GREEN))
    view.add_item(HapButton("no", hid, "No thanks", GREY))
    if not await B.dm(who.id, (
            f"{tag(interaction.user.id)} can do the impossible for you: **{title}**. It will be done, and nobody learns how.\n"
            "The price is one secret about your Trainer. They keep it, and once, whenever they like, they may ask you "
            "for one scene. If you refuse that scene, your secret goes on the Board.\n\n**Answer with a button below.**"),
            view):
        B.store.drop_hap(hid)
        return await tell(interaction, "I can't message them privately. **Ask them to allow direct messages from this "
                                       "server, then try again.** Nothing was used up.")
    await tell(interaction, "I've told them the price, privately. It is done once they pay.")


@act
async def do_price(interaction, h, n):
    if interaction.user.id != h["data"]["for"] or h["status"] != "asked":
        return await tell(interaction, "This is already settled.")

    async def done(inner, got):
        now_h = B.store.hap(h["id"])
        if now_h["status"] != "asked":
            return await tell(inner, "This is already settled.")
        guild = B.bot.get_guild(B.GUILD_ID)
        fixer = guild.get_member(h["author"]) or await guild.fetch_member(h["author"])
        j = B.jobsheet.get().job("Fixer")
        npc = now_h["data"].get("npc", False)
        block = "" if npc else B.master_block(B.sheet.get(), fixer, j, B.jobsheet.get())    # used on somebody else meanwhile
        if block:
            B.store.drop_hap(h["id"])
            return await tell(inner, "They can't do it any more. Your secret was not passed on.")
        now_h["data"]["secret"] = words(got["what"], 280)
        B.store.set_hap(h["id"], data=now_h["data"], status="open")
        await tell(inner, "It is done. They have your secret, and nobody else does.")
        if not npc:
            B.record_use(B.sheet.get(), fixer, j, h["data"]["for"], h["title"])
        await put_up(B.store.hap(h["id"]))
        await B.dm(h["author"], f"{tag(inner.user.id)} paid. It is on the Board as done. Their secret: {got['what']}\n**When "
                                "you want your scene from them, run `/job` and press “Call in a secret”.**")
    await form("The price", [Box("what", "One secret about your Trainer", "long",
                                 hint="It goes on the Board if you ever refuse them.")], done)(interaction)


@act
async def do_no(interaction, h, n):
    """The Trainer turns down the Fixer: the offer, or later the scene."""
    d = h["data"]
    if interaction.user.id != d["for"]:
        return await tell(interaction, "This one is not for you to answer.")
    if h["status"] == "asked":
        B.store.drop_hap(h["id"])
        await B.dm(h["author"], f"They would rather not pay for **{h['title']}**. Nothing was used up.")
        return await tell(interaction, "Noted. Nobody else is told.")
    if not d.get("called") or d.get("settled"):
        return await tell(interaction, "This is already settled.")
    d.update(settled="refused", told=True)
    B.store.set_hap(h["id"], data=d, status="over")
    await tell(interaction, "Your secret is on the Board.")
    await refresh(h["id"])
    await B.say(B.BOARD_CHANNEL, content=f"{tag(d['for'])} would not pay what they owed. **Their secret:** {d['secret']}",
                allowed_mentions=discord.AllowedMentions.none())


@act
async def do_yes(interaction, h, n):
    d = h["data"]
    if interaction.user.id != d["for"] or not d.get("called") or d.get("settled"):
        return await tell(interaction, "This is already settled.")
    d["settled"] = "paid"
    B.store.set_hap(h["id"], data=d, status="over")
    await tell(interaction, "Good. **Play it with them in a scene.** Your secret is safe.")
    await B.dm(h["author"], f"{tag(d['for'])} will play your scene. That debt is paid, so keep their secret.")


def call_in_form(h):
    async def done(interaction, got):
        d = B.store.hap(h["id"])["data"]
        if d.get("called"):
            return await tell(interaction, "You have already called this one in.")
        view = discord.ui.View(timeout=None)
        view.add_item(HapButton("yes", h["id"], "I'll play it", GREEN))
        view.add_item(HapButton("no", h["id"], "I refuse", discord.ButtonStyle.danger))
        if not await B.dm(d["for"], f"{tag(h['author'])} is calling in what you owe for **{h['title']}**. They want one scene: "
                                    f"{got['what']}\n\n**Answer below.** If you refuse, your secret goes on the Board.", view):
            return await tell(interaction, "I can't message them privately. Ask them to allow direct messages first.")
        d["called"] = words(got["what"])
        B.store.set_hap(h["id"], data=d)
        await tell(interaction, "They have been asked. I'll tell you what they say.")
    return form("Call in a secret", [Box("what", "What scene do you want?", "long",
                                         hint="It never harms a Pokémon or touches a Contest.")], done)


# ---------- the Vigilante's trial ----------

async def open_trial(interaction, h):
    d, who = h["data"], ids(h["id"], "in")
    if d.get("stage"):
        return await tell(interaction, "The trial is already open.")
    if len(who) < SUSPECTS:
        return await tell(interaction, f"It takes at least {SUSPECTS} suspects. You have {len(who)}.")
    d.update(stage="trial", culprit=random.choice(who), opened=now().date().isoformat())
    s = B.season_now(B.sheet.get())
    # Too late to finish before the Season does: the truth waits for the end of the next one.
    late = s.end and (s.end - now().date()).days < 7 * (TRIAL_WEEKS + 1)
    B.store.set_hap(h["id"], data=d, season=s.number + 1 if late else max(1, s.number))
    await tell(interaction, "The trial is open. One of them did it, and even you don't know who.")
    for u in who:
        if u == d["culprit"]:
            view = discord.ui.View(timeout=None)
            view.add_item(HapButton("clue", h["id"], "Leave this week's clue", GREEN))
            await B.dm(u, f"**{h['title']}: you did it.** Tell nobody. Each week, leave one true clue with the button below. "
                          "I post it with no name on it. Give an alibi each week too, like every other suspect.", view)
        else:
            await B.dm(u, f"**{h['title']}: you are innocent.** Give an alibi each week, under the post on the Board.")
    await refresh(h["id"])
    await announce(f"The trial of **{h['title']}** has begun. {names(who)} **Give an alibi each week, under its post on the "
                   "Board.**", who)


def trial_week(h):
    return (now().date() - date.fromisoformat(h["data"]["opened"])).days // 7 + 1


async def say_in_trial(interaction, h, clue):
    d, uid = h["data"], interaction.user.id
    if d.get("stage") != "trial" or uid not in ids(h["id"], "in") or (clue and uid != d["culprit"]):
        return await tell(interaction, "This is for the suspects, while the trial is on.")

    async def done(inner, got):
        now_d = B.store.hap(h["id"])["data"]
        week = min(trial_week(h), TRIAL_WEEKS)
        if now_d.get("stage") != "trial" or any(
                x["week"] == week and x["clue"] == clue and x["by"] == uid for x in now_d.get("said", [])):
            return await tell(inner, "You have already given this week's.")
        now_d.setdefault("said", []).append(dict(week=week, by=uid, clue=clue, text=words(got["what"], 200)))
        B.store.set_hap(h["id"], data=now_d)
        await tell(inner, "It is on the Board, with no name on it." if clue else "Your alibi is on the Board.")
        await refresh(h["id"])
    await form("A true clue" if clue else "My alibi", [Box(
        "what", "What was left behind?" if clue else "Where were you?", "long",
        hint="It must be true, and point at you." if clue else None)], done, {"what": (2, 200)})(interaction)


@act
async def do_clue(interaction, h, n):
    await say_in_trial(interaction, h, True)


@act
async def do_alibi(interaction, h, n):
    await say_in_trial(interaction, h, False)


@act
async def do_vote(interaction, h, n):
    who = ids(h["id"], "in")
    if h["data"].get("stage") != "vote":
        return await tell(interaction, "The vote is not open.")
    if interaction.user.id in who:
        return await tell(interaction, "Suspects don't get a vote.")

    async def done(inner, got):
        if B.store.hap(h["id"])["data"].get("stage") != "vote":
            return await tell(inner, "The vote has closed.")
        B.store.set_join(h["id"], inner.user.id, "vote", dict(on=int(got["pick"])))
        await tell(inner, "Noted. You can change it until the vote closes.")
    await pick("Vote", "Who did it?", [(B.name_of(interaction.guild, u), str(u)) for u in who], done)(interaction)


async def verdict(h):
    votes = [p["data"]["on"] for p in people(h["id"], "vote")]
    tally = {u: votes.count(u) for u in dict.fromkeys(votes)}
    best = max(tally.values(), default=0)
    top = [u for u, n in tally.items() if n == best]
    d = h["data"]
    d.update(stage="done", convicted=top[0] if len(top) == 1 else None)       # a tie convicts nobody
    B.store.set_hap(h["id"], data=d)
    if d["convicted"]:
        keep(d["convicted"], h, f"Convicted by the island: {h['title']}")
    await refresh(h["id"])
    await announce(f"**{h['title']}:** the island has " + (f"convicted {tag(d['convicted'])}." if d["convicted"] else
                   "convicted nobody.") + " The truth comes out on the last day of the Season.")


# ---------- the Envoy ----------

async def answer_law(interaction, h, role):
    uid = interaction.user.id
    if h["status"] != "open":
        return await tell(interaction, "It has already been decided.")
    if role == "broke":
        if not B.store.join(h["id"], uid, "broke"):
            return await tell(interaction, "Everybody knows.")
    else:
        B.store.unjoin(h["id"], uid, "refuse" if role == "sign" else "sign")
        B.store.join(h["id"], uid, role)
    await tell(interaction, {"sign": "Signed.", "refuse": "Refused, in public.", "broke": "Noted, in public. That is a "
                             "story too."}[role])
    await refresh(h["id"])


for _role in ("sign", "refuse", "broke"):
    ACTS[_role] = (lambda role: lambda interaction, h, n: answer_law(interaction, h, role))(_role)


# ---------- the Daredevil's race ----------

def courses():
    """{name: the race that last set its record}, for a course to be run again."""
    out = {}
    for h in B.store.haps(job="Daredevil", status="over"):
        name = h["data"].get("course") or h["data"].get("old")
        if name and h["data"].get("winner"):
            best = out.get(name)
            if not best or h["data"]["score"] > best["data"]["score"]:
                out[name] = h
    return out


def record_of(h):
    return f"{h['data']['score']} points, by {tag(h['data']['winner'])} with {h['data']['mon']}"


@act
async def do_race(interaction, h, n):
    if h["status"] == "over" or h["data"].get("leg", 0):
        return await tell(interaction, "The race has already set off.")

    async def done(inner, got):
        if not B.store.join(h["id"], inner.user.id, "in", dict(mon=words(got["mon"], 60), how=words(got["how"]), score=0)):
            return await tell(inner, "You are already in the race.")
        await tell(inner, "You are in. **Before each stop, choose whether to play it safe or risk it.** If you don't, you "
                          "play it safe.")
        await refresh(h["id"])
    await form("Join the race", [Box("mon", "Which Pokémon are you racing with?"),
                                 Box("how", "How do you race?", hint="Any way you like.")], done)(interaction)


async def choose(interaction, h, risk):
    leg = h["data"].get("leg", 0)
    if interaction.user.id not in ids(h["id"], "in"):
        return await tell(interaction, "Join the race first.")
    if h["status"] == "over" or leg >= 3:
        return await tell(interaction, "The race is over.")
    B.store.set_join(h["id"], interaction.user.id, "in", {f"leg{leg}": risk})
    await tell(interaction, f"Noted for {LEGS[leg]}: you {'risk it' if risk else 'play it safe'}. You can change it until "
                            "I say who is ahead.")


ACTS["safe"] = lambda interaction, h, n: choose(interaction, h, False)
ACTS["risk"] = lambda interaction, h, n: choose(interaction, h, True)


async def run_leg(h):
    """Safe is steady. A risk pays double, or nothing, half the time each."""
    d, leg, racers = h["data"], h["data"].get("leg", 0), people(h["id"], "in")
    came = []
    for p in racers:
        risk = bool(p["data"].get(f"leg{leg}"))
        won = random.random() < 0.5
        p["data"]["score"] += (4 if won else 0) if risk else 2
        B.store.set_join(h["id"], p["user_id"], "in", dict(score=p["data"]["score"]))
        if risk:
            came.append(f"{tag(p['user_id'])} took a risk and {'pulled ahead' if won else 'came unstuck'}")
    d["leg"] = leg + 1
    text = f"**{LEGS[leg][0].upper()}{LEGS[leg][1:]}:** " + ("; ".join(came) or "everybody played it safe") + "."
    if racers:
        best = max(p["data"]["score"] for p in racers)
        front = [p for p in racers if p["data"]["score"] == best]
        text += f" In front: {names(p['user_id'] for p in front)}."
        if leg == 2:
            first = random.choice(front)           # level at the line: somebody gets there by a nose
            d.update(winner=first["user_id"], mon=first["data"]["mon"], score=best)
    d.setdefault("log", []).append(text)
    B.store.set_hap(h["id"], data=d)
    await refresh(h["id"])
    if racers:
        await announce(f"The race reaches {LEGS[leg]}. {text[text.index(':** ') + 4:]} **Play it out in a scene"
                       + ("." if leg == 2 else ", then choose how you go for the next one.") + "**", ids(h["id"], "in"))


@act
async def do_course(interaction, h, n):
    if interaction.user.id != h["data"].get("winner"):
        return await tell(interaction, "This is for the winner.")

    async def done(inner, got):
        name, d = words(got["name"], 80), B.store.hap(h["id"])["data"]
        if taken(name) or d.get("course"):
            return await tell(inner, f"There is already a place called **{name}** on the island.")
        d["course"] = name
        B.store.set_hap(h["id"], data=d)
        B.store.add_landmark(name, B.REGION_NAMES[-1], " → ".join(d["route"]), h["author"], h["season"], season.MAPPED,
                             own_terms=True)
        await tell(inner, f"**{name}** is on the map.")
        await refresh(h["id"])
    await form("Name the course", [Box("name", "What is the course called?")], done, {"name": (3, 80)})(interaction)


# ---------- the Bookmaker's Big One ----------

@act
async def do_back(interaction, h, n):
    uid = interaction.user.id
    if h["status"] != "open":
        return await tell(interaction, "It is too late to back anybody.")
    if uid == caller(h):
        return await tell(interaction, "You called it, so you can't back anybody.")

    async def done(inner, got):
        if B.store.hap(h["id"])["status"] != "open":
            return await tell(inner, "It is too late to back anybody.")
        if got["on"].id in (uid, caller(h)) or got["on"].bot:
            return await tell(inner, "Back another Trainer who is entered.")
        B.store.set_join(h["id"], uid, "back", dict(on=got["on"].id, dare=words(got["dare"], 150)))
        await tell(inner, f"You are backing {tag(got['on'].id)}. You can change it until the result is in.")
        await refresh(h["id"])
    await form("Back a Trainer", [Box("on", "Who will win?", "people", hint="Only if you are not entered yourself."),
                                  Box("dare", "What will you do if they don't?", hint="Such as: sing for the whole hall.")],
               done, {"dare": (3, 150)})(interaction)


async def settle_big_one(h, winner):
    if h["status"] != "open":
        return
    d, backs = h["data"], people(h["id"], "back")
    backs = [p for p in backs if p["user_id"] != winner]           # the winner was entered, so that one is void
    d.update(winner=winner, right=[p["user_id"] for p in backs if p["data"]["on"] == winner],
             lost=[p["user_id"] for p in backs if p["data"]["on"] != winner], picked=[])
    B.store.set_hap(h["id"], data=d, status="over")
    B.store.put("belt", f"{winner}|{h['title']}")
    keep(winner, h, f"Won the Big One: {h['title']}")
    await refresh(h["id"])
    text = f"{tag(winner)} has won **{h['title']}**, the Big One, and holds the Belt."
    if d["right"] and d["lost"]:
        text += f" {names(d['right'])} **You backed the winner. Pick who plays out their dare, under its post on the Board.**"
    await announce(text, [winner, *d["right"]])


@act
async def do_dare(interaction, h, n):
    uid, d = interaction.user.id, h["data"]
    if uid not in d.get("right", []) or any(a == uid for a, _b in d.get("picked", [])):
        return await tell(interaction, "This is for those who backed the winner, once each.")
    dares = {p["user_id"]: p["data"]["dare"] for p in people(h["id"], "back")}

    async def done(inner, got):
        now_d, who = B.store.hap(h["id"])["data"], int(got["pick"])
        if any(a == uid for a, _b in now_d["picked"]):
            return await tell(inner, "You have already picked.")
        now_d["picked"].append([uid, who])
        B.store.set_hap(h["id"], data=now_d)
        await tell(inner, "They have been told.")
        await refresh(h["id"])
        await announce(f"{tag(who)}, {tag(uid)} picked you. **Play your dare out in a scene:** {dares[who]}", [who])
    await pick("Pick who plays their dare", "Who?", [
        (f"{B.name_of(interaction.guild, u)}: {dares[u]}"[:100], str(u)) for u in d["lost"]], done)(interaction)


def belt():
    who, _, name = (B.store.get("belt") or "").partition("|")
    return (int(who), name) if who else (None, "")


async def contest_result(message):
    """The Contest Bot says who won: closes the Big One if that was it. The Board is read back at
    start-up, so a result from before the Big One was called is left alone."""
    m = WON.match(message.content or "")
    if not m:
        return False
    low, winner = m["name"].strip().lower(), int(m["who"])
    for h in B.store.haps(job="Bookmaker", status="open"):
        t = h["title"].lower()
        if (t in low or low in t) and message.created_at > datetime.fromisoformat(h["at"]) and winner != caller(h):
            await settle_big_one(h, winner)
    return True


# ---------- the Matchmaker's pairs ----------

def draw_pairs(users, shared):
    """Pairs of those who have shared the fewest scenes. An odd one out makes a three."""
    left, pairs = list(users), []
    random.shuffle(left)
    while len(left) > 1:
        # whoever has the fewest strangers left to choose from goes first
        a, b = min(((x, y) for i, x in enumerate(left) for y in left[i + 1:]), key=lambda p: shared(*p))
        pairs.append([a, b])
        left.remove(a)
        left.remove(b)
    if left and pairs:
        min(pairs, key=lambda p: sum(shared(left[0], x) for x in p)).append(left[0])
    return pairs


def task_form(interaction, h):
    d = h["data"]
    waiting = [(" and ".join(B.name_of(interaction.guild, u) for u in p), str(n)) for n, p in enumerate(d["pairs"])
               if str(n) not in d.get("tasks", {})]

    async def done(inner, got):
        now_d = B.store.hap(h["id"])["data"]
        now_d.setdefault("tasks", {})[got["pick"]] = words(got["what"], 200)
        B.store.set_hap(h["id"], data=now_d)
        pair = now_d["pairs"][int(got["pick"])]
        await tell(inner, "They have been told.")
        await refresh(h["id"])
        await announce(f"{names(pair)} {tag(h['author'])} has one thing for you to do together: {words(got['what'])}\n**You have "
                       "until Sunday night. Then say what you are to each other now, under the post on the Board.**", pair)
    return form("Give a pair their task", [Box("pick", "Which pair?", "list", options=waiting[:menus.LIST_MAX]),
                                           Box("what", "What do they do together?", "long")], done)


@act
async def do_bond(interaction, h, n):
    uid, d = interaction.user.id, h["data"]
    n = next((k for k, p in enumerate(d["pairs"]) if uid in p), None)
    if n is None:
        return await tell(interaction, "You were not in the hat this time.")
    if d.get("bonds", {}).get(str(n)):
        return await tell(interaction, "You have already said.")
    others = [u for u in d["pairs"][n] if u != uid]

    async def done(inner, got):
        cid = B.store.add_hap_claim(h["id"], uid, dict(only=others, pair=n, what=words(got["what"], 60)), 0)
        view = discord.ui.View(timeout=None)
        view.add_item(ClaimButton(cid, "I agree"))
        await inner.response.send_message(
            f"{names(others)} {tag(uid)} says you are **{words(got['what'], 60)}** now. **If that's right, press below.** If it "
            "isn't, write your own.", view=view,
            allowed_mentions=discord.AllowedMentions(users=[discord.Object(u) for u in others]))
    await form("What we are now", [Box("what", "You are now", hint="Such as: friends, partners in crime, rivals in love.")],
               done, {"what": (3, 60)})(interaction)


async def bonded(h, x):
    d, n, what = B.store.hap(h["id"])["data"], x["data"]["pair"], x["data"]["what"]
    if d.get("bonds", {}).get(str(n)):
        return "That was already settled."
    d.setdefault("bonds", {})[str(n)] = what
    B.store.set_hap(h["id"], data=d)
    for u in d["pairs"][n]:
        keep(u, h, f"{what[0].upper()}{what[1:]} with {names(v for v in d['pairs'][n] if v != u)}")
    await refresh(h["id"])
    return f"They are **{what}** now."


# ---------- the Ranger and the Rancher: one Pokémon each, for the two of them ----------

def parents(d):
    return list(dict.fromkeys(p["species"] for p in d["picks"].values()))


def owners_left(d):
    """The owners of the two parents who have not agreed yet. The two breeding them already have."""
    return [u for u in dict.fromkeys(p["owner"] for p in d["picks"].values() if p.get("owner"))
            if u not in d["for"] and u not in d.get("agreed", [])]


def met_block(c, users):
    """A Trainer can have one Pokémon a Season from a Ranger or a Rancher, never both."""
    for u in users:
        if any(B.store.master_uses(None, n, B.season_now(c).number, u) for n in season.CHOSEN_POKEMON_JOBS):
            return (f"{tag(u)} has already had a Pokémon from a Ranger or a Rancher this Season. Each Trainer can "
                    "have one.")
    return ""


async def which(interaction, job, text, then, biome=None):
    """Finds the Pokémon somebody typed and passes it on, or shows a list of the near ones."""
    await hold(interaction)
    try:
        rows = await asyncio.to_thread(B.dexsheet.choices, job)
    except Exception:
        return await tell(interaction, "I can't read the Pokémon list right now. Try again in a few minutes.")
    if biome:
        rows = [r for r in rows if r[2] == biome]
    low = " ".join(text.lower().split())
    hit = [r for r in rows if r[0].lower() == low] or [r for r in rows if r[1].lower() == low]
    if len(hit) == 1:
        return await then(interaction, hit[0])
    near = hit or sorted((r for r in rows if low in r[0].lower()),
                         key=lambda r: (not r[0].lower().startswith(low), r[0]))
    if not near:
        return await tell(interaction, f"I don't know a Pokémon called **{text}**" + (
            f" in {logic.SUBREGION[biome]}" if biome else "") + ". Check the spelling and try again.")

    def picks(row):
        async def go(inner):
            await then(inner, row)
        return go
    await tell(interaction, "**Which one do you mean?**", menus.add_choices(
        discord.ui.View(timeout=menus.MENU_SECONDS), [(r[0], picks(r)) for r in near[:menus.LIST_MAX]]))


def pick_boxes(job):
    if job == "Ranger":
        return [Box("what", "Your wild Pokémon", hint="Type its name."),
                Box("tale", "What do the locals tell about it?", required=False)]
    return [Box("what", "One of the two parents", hint="Type its name."),
            Box("owner", "Who owns it?", "people", hint="They have to agree, if it is not one of you two.")]


def pair_form(job, npc=False):
    async def done(interaction, got):
        c, me, who = B.sheet.get(), interaction.user, got["mate"]
        try:
            data = B.jobsheet.get()
        except Exception:
            return await tell(interaction, "I can't read the Job list from the Character Sheet right now. Try again in "
                                           "a few minutes.")
        for_npc = B.exempt(c, me, npc)

        def block():
            if not B.BOARD_CHANNEL:
                return "The Board channel is not set up yet. Ask a member of staff."
            if who.id == me.id or not plays(who):
                return "Name another player's Trainer."
            if got.get("owner") and got["owner"].bot:
                return "Name the player who owns it."
            if any(h["status"] in ("asked", "owners") for h in B.store.haps(job=job, author=me.id)
                   if not h["data"].get("npc")) and not for_npc:
                return "You have already asked somebody, and it is not settled yet. It lapses after a week."
            return B.master_block(c, me, data.job(job), data, npc=for_npc) or met_block(
                c, [who.id] if for_npc else [me.id, who.id])

        async def then(inner, row):
            why = block()
            if why:
                return await tell(inner, why)
            pick = dict(label=row[0], species=row[1], tale=words(got.get("tale")),
                        owner=got["owner"].id if got.get("owner") else None)
            await hold(inner)
            where = f" in {logic.SUBREGION[row[2]]}" if row[2] else ""
            hid = B.store.add_hap(job, me.id, f"{B.name_of(inner.guild, me.id)} and {B.name_of(inner.guild, who.id)}{where}",
                                  "", "", this_season(c), "", "asked", {
                                      "npc": for_npc, "for": [me.id, who.id], "takes": [who.id] if for_npc else [me.id, who.id],
                                      "mate": who.id, "biome": row[2], "picks": {str(me.id): pick}})
            try:
                msg = await put_up(B.store.hap(hid), f"<@{who.id}> **Name your Pokémon below.**", [who.id])
            except Exception:
                B.store.drop_hap(hid)
                raise
            await tell(inner, f"Asked. {msg.jump_url} Nothing is used up until it is settled.")
        why = block()
        if why:
            return await tell(interaction, why)
        await which(interaction, job, got["what"], then)
    return form(WORDS[job][0], [Box("mate", "Who is with you?", "people"), *pick_boxes(job)], done)


@act
async def do_name(interaction, h, n):
    job, d = h["job"], h["data"]
    if h["status"] != "asked" or interaction.user.id != d["mate"]:
        return await tell(interaction, f"This is for {tag(d['mate'])} to answer." if h["status"] == "asked" else
                          "This is already settled.")

    async def done(inner, got):
        async def then(last, row):
            now_h = B.store.hap(h["id"])
            if now_h["status"] != "asked":
                return await tell(last, "This is already settled.")
            now_h["data"]["picks"][str(d["mate"])] = dict(
                label=row[0], species=row[1], tale=words(got.get("tale")),
                owner=got["owner"].id if got.get("owner") else None)
            await hold(last)
            left = owners_left(now_h["data"])
            B.store.set_hap(h["id"], data=now_h["data"], status="owners")
            if left:
                await refresh(h["id"])
                await B.say(B.BOARD_CHANNEL, content=(
                    f"{names(left)} {tag(h['author'])} and {tag(d['mate'])} would like to breed from your Pokémon. **Answer "
                    "under their post on the Board.** You can say no without a reason."),
                    allowed_mentions=discord.AllowedMentions(users=[discord.Object(u) for u in left]))
                return await tell(last, "Noted. It goes ahead once the owners agree.")
            await tell(last, await pair_agreed(h["id"]))
        if got.get("owner") and got["owner"].bot:
            return await tell(inner, "Name the player who owns it.")
        await which(inner, job, got["what"], then, d["biome"] or None)
    await form("Name mine", pick_boxes(job), done)(interaction)


@act
async def do_lend(interaction, h, n):
    d, uid = h["data"], interaction.user.id
    if h["status"] != "owners" or uid not in owners_left(d):
        return await tell(interaction, "This one is not for you to answer.")
    d.setdefault("agreed", []).append(uid)
    B.store.set_hap(h["id"], data=d)
    await hold(interaction)
    if owners_left(d):
        await refresh(h["id"])
        return await tell(interaction, "Noted. It goes ahead once the other owner agrees.")
    await tell(interaction, await pair_agreed(h["id"]))


@act
async def do_decline(interaction, h, n):
    d = h["data"]
    if h["status"] not in ("asked", "owners") or interaction.user.id not in (
            d["mate"], h["author"], *(owners_left(d) if h["status"] == "owners" else [])):
        return await tell(interaction, "This one is not for you to answer.")
    d["off"] = True
    B.store.set_hap(h["id"], data=d, status="over")
    await tell(interaction, "Noted. Nothing was used up.")
    await refresh(h["id"])


async def pair_agreed(hid):
    """Everybody has said yes. The effect is used up here, and not before."""
    h, c = B.store.hap(hid), B.sheet.get()
    d, job, data = h["data"], h["job"], B.jobsheet.get()
    guild = B.bot.get_guild(B.GUILD_ID)
    master = guild.get_member(h["author"]) or await guild.fetch_member(h["author"])
    why = (not d.get("npc") and B.master_block(c, master, data.job(job), data)) or met_block(c, d["takes"])
    if why:
        d["off"] = True
        B.store.set_hap(hid, data=d, status="over")
        await refresh(hid)
        return f"It can't go ahead now. {why}"
    for u in d["takes"]:          # each is counted, so neither can have another this Season
        B.store.add_master_use(0 if d.get("npc") else h["author"], job, B.season_now(c).number, u, d["picks"][str(u)]["species"])
    if job == "Rancher":
        B.store.set_hap(hid, status="open")
        await refresh(hid)
        await B.say(B.BOARD_CHANNEL, content=f"{names(d['takes'])} **Choose your young, under your post on the Board.**",
                    allowed_mentions=discord.AllowedMentions(users=[discord.Object(u) for u in d["takes"]]))
        return "It is going ahead."
    B.store.set_hap(hid, status="over")
    await refresh(hid)
    for u in d["takes"]:
        await B.post_invite(h["author"], job, d["picks"][str(u)]["label"], u, d["mate"])
    return "Noted. Your invitations are on the Board, and the Contest Bot offers them at `/encounter`."


@act
async def do_young(interaction, h, n):
    uid, d = interaction.user.id, h["data"]
    if h["status"] != "open" or uid not in d["takes"] or str(uid) in d.get("took", {}):
        return await tell(interaction, "This is for the two who bred them, one young each.")
    species = parents(d)[n]
    await hold(interaction)
    await B.post_invite(h["author"], "Rancher", species, uid, d["mate"])
    d = B.store.hap(h["id"])["data"]
    d.setdefault("took", {})[str(uid)] = species
    B.store.set_hap(h["id"], data=d, status="over" if len(d["took"]) == len(d["takes"]) else "open")
    await tell(interaction, f"A young of **{species}**'s line is yours. The Contest Bot offers it when you spend a "
                            "Wandering Encounter.")
    await refresh(h["id"])


# ---------- /job: what a player still has to do ----------

def mine(member):
    """What this player's happenings need from them now, as (label, what it opens)."""
    uid, out = member.id, []

    def later(make, h):
        async def go(interaction):
            await make(interaction, B.store.hap(h["id"]))
        return go

    def opens(make, h):
        async def go(interaction):
            await make(interaction, B.store.hap(h["id"]))(interaction)
        return go
    for h in B.store.haps(author=uid):
        job, st, d = h["job"], h["status"], h["data"]
        if job == "Costumer" and st != "over" and len(masked(h["id"])) < len(people(h["id"], "in")):
            out.append(("Make a mask", opens(mask_form, h)))
        elif job == "Smuggler" and st == "open" and not d.get("catcher"):
            out += [("Leave a taunt", taunt_form(h)), ("I was caught", caught_form(h))]
        elif job == "Fixer" and st == "open" and not d.get("called"):
            out.append((f"Call in a secret: {h['title']}", call_in_form(h)))
        elif job == "Captain" and st == "over" and not d.get("found"):
            out.append(("Name what we found", found_form(h)))
        elif job == "Vigilante" and st == "open" and not d.get("stage"):
            out.append(("Open the trial", later(open_trial, h)))
        elif job == "Matchmaker" and len(d.get("tasks", {})) < len(d.get("pairs", [])):
            out.append(("Give a pair their task", opens(task_form, h)))
        elif job == "Bookmaker" and st == "open":
            out.append((f"Who won {h['title']}?", winner_form(h)))
    for h in B.store.haps(job="Shrinewarden", status="open"):
        for p in people(h["id"], "scene"):
            if p["user_id"] == uid and "kept" not in p["data"]:
                out.append(("My vow", vow_form(h, p["data"]["what"])))
    return out


def winner_form(h):
    async def done(interaction, got):
        if not plays(got["who"]) or got["who"].id == caller(h):
            return await tell(interaction, "Name the player whose Trainer won.")
        await tell(interaction, "Noted.")
        await settle_big_one(B.store.hap(h["id"]), got["who"].id)
    return form("Who won?", [Box("who", "Who won the Big One?", "people")], done)


def vow_form(h, vow):
    async def done(interaction, got):
        kept = got["pick"] == "kept"
        B.store.set_join(h["id"], interaction.user.id, "scene", dict(kept=kept))
        keep(interaction.user.id, h, f"A vow {'kept' if kept else 'broken'}: {vow}")
        await tell(interaction, "The shrine has it recorded.")
        await refresh(h["id"])
    return pick("My vow", "What became of it?", [("I kept it", "kept"), ("I broke it", "broken")], done, vow[:100])


def to_write(member_id, job):
    """The oldest happening of theirs whose Chronicle entry can be written now, or None."""
    for h in B.store.haps(job=job, author=member_id):
        if h["data"].get("off"):
            continue
        done = h["status"] == "over" or (h["job"] == "Fixer" and h["status"] == "open") or (
            h["job"] == "Builder" and h["data"].get("found")) or h["data"].get("stays")
        if done and not h["data"].get("entry"):
            return h
    return None


def in_the_halls():
    """What Builders and Artists have left for good, for the list of places."""
    return [f"- **{h['title']}**, {h['region']}: {words(h['body'], 150)}" for h in B.store.haps()
            if h["job"] in season.HALL_JOBS and h["status"] != "booked"]


def customs():
    """The crazes that stayed: everyday customs that earn a Stamp."""
    return [h for h in B.store.haps(job="Writer") if h["data"].get("stays")]


# ---------- the clock ----------

async def step(c, at):
    """Every minute: starts and ends what is due. A day begins at the usual post time, and anything
    missed while the bot was offline is caught up in order."""
    day = at.date() if (at.hour, at.minute) >= B.post_time(c) else at.date() - timedelta(days=1)
    s = B.season_now(c)
    for h in B.store.haps():
        if h["status"] == "over" and h["job"] != "Caller":
            continue
        try:
            await step_one(h, day, s)
        except discord.HTTPException:
            log.exception("could not move happening %s on", h["id"])


def season_done(h, day, s):
    return h["season"] > 0 and (h["season"] < s.number or (h["season"] == s.number and day >= s.end))


async def step_one(h, day, s):
    hid, job = h["id"], h["job"]
    if h["status"] in ("asked", "owners"):       # a request nobody answered costs nothing
        if datetime.now(timezone.utc) - datetime.fromisoformat(h["at"]) > timedelta(days=logic.PRESS_DAYS):
            if job == "Fixer":
                return B.store.drop_hap(hid)
            B.store.set_hap(hid, data={**h["data"], "off": True}, status="over")
            await refresh(hid)
        return
    first = monday(h)
    if first and h["status"] == "booked" and day >= first:
        await begin(h)
        h = B.store.hap(hid)
    if job == "Daredevil" and h["status"] == "open":
        while h["data"].get("leg", 0) < 3 and day >= first + timedelta(days=LEG_DAYS[h["data"].get("leg", 0)]):
            await run_leg(h)
            h = B.store.hap(hid)
    if first and h["status"] == "open" and day >= first + timedelta(days=7) and not (
            job == "Shrinewarden" and not h["data"].get("walking")):
        await finish(h)
        h = B.store.hap(hid)
    if job == "Caller" and h["status"] == "over":
        await come_back(h, day)
    if job == "Vigilante":
        await move_trial(h, day, s)
    elif job == "Shrinewarden" and h["status"] == "open" and s.last_week and h["season"] == s.number \
            and not h["data"].get("asked"):
        h["data"]["asked"] = True
        B.store.set_hap(hid, data=h["data"])
        left = [p["user_id"] for p in people(hid, "scene") if "kept" not in p["data"]]
        if left:
            await announce(f"{names(left)} The Season ends on Sunday. **Run `/job`, press “My vow”, and say whether you "
                           "kept it.** If you don't, the shrine records it as broken.", left)
    if season_done(h, day, s) and h["status"] == "open" and not (first and day < first + timedelta(days=7)):
        await season_end(h)


async def begin(h):
    hid, job, d = h["id"], h["job"], h["data"]
    if job in OPENS_PLACE and not taken(h["title"]):
        B.store.add_landmark(h["title"], h["region"], h["body"], h["author"], h["season"], season.MAPPED, own_terms=True)
    if job == "Shrinewarden":
        d["walking"] = True
        if d.get("wayshrine") and not taken(d["wayshrine"]):
            B.store.add_landmark(d["wayshrine"], h["region"], f"A wayshrine, where the walk {h['title']} begins.",
                                 h["author"], h["season"], season.MAPPED, own_terms=True)
    if job == "Caller":
        d["occasion"] = open_stamp(h, monday(h))
        d["years"] = [monday(h).year]
    if job == "Costumer":
        d["made"] = bool(masked(hid))
    pairs = []
    if job == "Matchmaker":
        pairs = d["pairs"] = draw_pairs(ids(hid, "in"), B.store.scenes_shared)
    # A week can be booked for the Season after, and it belongs to the one it runs in.
    B.store.set_hap(hid, data=d, status="open", season=this_season(B.sheet.get()))
    await refresh(hid)
    text = (f"**This week on the island: {WORDS[job][1].lower()}, {h['title']}.** {h['body']}\n\n**Play a scene in it "
            "before Sunday night.** Its post on the Board says what you can do there.")
    if job == "Matchmaker":
        drawn = "\n".join(f"- {names(p)}" for p in pairs)
        text = (f"**The names are out of the hat.**\n{drawn}\n\n{tag(h['author'])} **Run `/job` and give each pair one thing "
                "to do together.**") if pairs else "**Too few names went into the hat this week, so nobody was drawn.**"
    await announce(text, [h["author"]] if pairs else [])


def open_stamp(h, start):
    """The Stamp for one year of a festival: scenes begun in its week count."""
    end = datetime.combine(start + timedelta(days=6), datetime.max.time(), tzinfo=B.zone(B.sheet.get()))
    return B.store.add_occasion(h["title"], end.astimezone(timezone.utc).isoformat(), h["author"])


async def finish(h):
    """The Sunday has passed. Says how it went, and who has something left to do."""
    hid, job, d, me = h["id"], h["job"], h["data"], h["author"]
    text, users = f"**{h['title']}** is over.", [me]
    status = "over"
    if job == "Costumer":
        wore = masked(hid)
        right = {p["user_id"] for p in B.store.joined_like(hid, "guess") if p["data"]["who"] == p["user_id"]}
        d["fooled"] = [p["user_id"] for p in wore if p["user_id"] not in right]
        text = f"**The masks are off at {h['title']}.**\n" + "\n".join(
            f"- **{p['data']['mask']}** was {tag(p['user_id'])}" + (", and fooled the whole island." if p["user_id"] in
            d["fooled"] else ".") for p in wore)
        if d["fooled"]:
            text += "\n**Fooled everybody? Take your mask's name as a Byname, under the post on the Board.**"
        for p in wore:
            keep(p["user_id"], h, f"The mask of {p['data']['mask']}: {p['data']['look']}")
    elif job == "Artist":
        given = people(hid, "truth")
        for p in given:
            keep(p["user_id"], h, f"In {h['title']}, by {tag(me)}: {p['data']['what']}")
        text = f"**{h['title']} is finished, and it stays there for good.**\n" + "\n".join(
            f"- {tag(p['user_id'])}: {p['data']['what']}" for p in given)
    elif job == "Captain":
        text = f"**{h['title']}** has made land. {tag(me)} **Run `/job` and press “Name what we found”.**"
    elif job == "Caller":
        d["asking"] = d["years"][-1]
        text = f"**{h['title']} is over for this year.** Were you there? **Add one new tradition to it, under its post on the Board.**"
    elif job == "Shrinewarden":
        d["walking"], status = False, "open"          # the vows run on to the end of the Season
        text = f"**The pilgrimage {h['title']} is over.** Those who made a vow have until the Season ends to keep it."
    elif job == "Daredevil":
        text = (f"**{tag(d['winner'])} and {d['mon']} won the great race.** " + (
            "**Name the course, under the race's post on the Board.**" if not d.get("old") else
            f"They ran **{d['old']}** for {d['score']} points. The record was {d['old_record']}.")
            if d.get("winner") else "**Nobody turned up for the great race.**")
        users += [d["winner"]] if d.get("winner") else []
        if d.get("winner"):
            keep(d["winner"], h, f"Won the great race with {d['mon']}")
    B.store.set_hap(hid, data=d, status=status)
    await refresh(hid)
    if status == "over":
        text += f"\n{tag(me)} **When you're ready, run `/chronicle` and write what came of it.**"
    await announce(text, users)


async def come_back(h, day):
    """A festival returns in the same week every year, with a new Stamp and room for one more tradition."""
    d, first = h["data"], monday(h)
    start = first
    while start + timedelta(days=364) <= day:
        start += timedelta(days=364)             # 52 weeks on, so it is always a Monday to a Sunday
    n = (start - first).days // 364
    if n and len(d["years"]) <= n:
        d["years"] += [None] * (n - len(d["years"])) + [(first + timedelta(days=364 * n)).year]
        if day < start + timedelta(days=7):
            d.update(occasion=open_stamp(h, start), asking=None, again=start.isoformat())
            B.store.set_hap(h["id"], data=d)
            kept = "\n".join(f"- {t['text']}" for t in d.get("traditions", []))
            await announce(f"**{h['title']} is back, in {h['region']}.** {h['body']}" + (f"\n**Its traditions:**\n{kept}" if kept
                           else "") + "\n**Start a scene there this week, then run `/scene` in its thread to earn a Stamp.**")
        B.store.set_hap(h["id"], data=d)
    if d.get("again") and day >= date.fromisoformat(d["again"]) + timedelta(days=7):
        d.update(asking=date.fromisoformat(d["again"]).year, again=None)
        B.store.set_hap(h["id"], data=d)
        await refresh(h["id"])
        await announce(f"**{h['title']} is over for this year.** Were you there? **Add one new tradition to it, under its post on "
                       "the Board.**")


async def move_trial(h, day, s):
    d = h["data"]
    ends = season_done(h, day, s)
    if d.get("stage") == "trial" and (day >= date.fromisoformat(d["opened"]) + timedelta(weeks=TRIAL_WEEKS)):
        d.update(stage="vote", closes=(day + timedelta(days=7)).isoformat())
        B.store.set_hap(h["id"], data=d)
        await refresh(h["id"])
        await announce(f"The clues are in on **{h['title']}**. **Vote on who did it, under its post on the Board.** You have a week.")
    elif d.get("stage") == "trial" and trial_week(h) > d.get("told_week", 1) and trial_week(h) <= TRIAL_WEEKS:
        d["told_week"] = trial_week(h)
        B.store.set_hap(h["id"], data=d)
        who = ids(h["id"], "in")
        await announce(f"Week {d['told_week']} of the trial of **{h['title']}**. {names(who)} **Give this week's alibi, under its post on the "
                       "Board.** One of you owes a clue too.", who)
    if d.get("stage") in ("trial", "vote") and (ends or (d.get("closes") and day >= date.fromisoformat(d["closes"]))):
        await verdict(h)
        h = B.store.hap(h["id"])
    if ends and h["status"] != "over":
        d = h["data"]
        d["truth"] = bool(d.get("culprit"))
        B.store.set_hap(h["id"], data=d, status="over")
        await refresh(h["id"])
        if d["truth"]:
            right = d.get("convicted") == d["culprit"]
            await announce(f"**The truth about {h['title']}: {tag(d['culprit'])} did it.** The island got it {'right' if right else 'wrong'}. "
                           f"{tag(h['author'])} **Run `/chronicle` and write what came of it.**", [h["author"]])


async def season_end(h):
    """The last day of the Season, for whatever runs until then."""
    hid, job, d, me = h["id"], h["job"], h["data"], h["author"]
    if job == "Smuggler":
        if d.get("catcher"):
            d["fate"] = d.get("fate") or "It went back where it came from."
        else:
            if caller(h):
                keep(me, h, f"Stole {h['title']} from {d['place']}, and got away with it")
            for u in d.get("helpers", []):
                keep(u, h, f"Helped steal {h['title']} from {d['place']}")
        text = (f"**Nobody caught the thief.** {tag(me)} took **{h['title']}**, and it is theirs now." if not d.get("catcher")
                else f"**{h['title']}:** {d['fate']}")
    elif job == "Envoy":
        yes, no = len(ids(hid, "sign")), len(ids(hid, "refuse"))
        d["stands"] = yes > no
        text = f"**{h['title']}:** {yes} signed and {no} refused. " + ("**It stands for good.**" if yes > no else "**It lapses.**")
    elif job == "Shrinewarden":
        for p in people(hid, "scene"):
            if "kept" not in p["data"]:
                B.store.set_join(hid, p["user_id"], "scene", dict(kept=False))
                keep(p["user_id"], h, f"A vow broken: {p['data']['what']}")
        kept = [p["user_id"] for p in people(hid, "scene") if p["data"]["kept"]]
        text = f"**The vows of the pilgrimage {h['title']} are settled.** Kept by: {names(kept) or 'nobody'}."
    elif job == "Writer":
        text = "" if d.get("stays") else f"**{h['title']}** has gone out of fashion."
    else:
        return                                    # the Builder's secret, a debt and the Big One wait as long as it takes
    B.store.set_hap(hid, data=d, status="over")
    await refresh(hid)
    if text:
        await announce(f"{text}\n{tag(me)} **Run `/chronicle` and write what came of it.**", [me])


async def retire(user):
    """A Trainer's entrance theme goes with them, so their player's next Trainer starts without one."""
    if any(h["job"] == "Musician" and user in ids(h["id"], "scene") for h in B.store.haps()):
        await B.say(B.BOARD_CHANNEL, allowed_mentions=discord.AllowedMentions.none(), content=(
            f"{ENTRANCE_HEAD}\n<@{user}> has a new Trainer, who has none yet.\n-# none"))


def setup(bot_module):
    global B
    B = bot_module
