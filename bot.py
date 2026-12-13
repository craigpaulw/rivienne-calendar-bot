"""Rivienne Calendar Bot: daily custom posts, Stamps, Bynames and the Chronicle."""
import logging
import os
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

import jobs
import logic
import roster
from content import Sheet
from store import Store

load_dotenv()
log = logging.getLogger("rivbot")


def env_int(name):
    v = os.getenv(name, "").strip()
    return int(v) if v.isdigit() else None


TOKEN = os.getenv("DISCORD_TOKEN", "")
GUILD_ID = env_int("GUILD_ID")
CALENDAR_CHANNEL = env_int("CALENDAR_CHANNEL_ID")
CHRONICLE_CHANNEL = env_int("CHRONICLE_CHANNEL_ID")
SCENES_CHANNEL = env_int("SCENES_CHANNEL_ID")
# The Board (Craig, 13 December: there is only one). BOARD_CHANNEL_ID overrides it.
BOARD_CHANNEL = env_int("BOARD_CHANNEL_ID") or 1580094008510783508
STAFF_ROLE = env_int("STAFF_ROLE_ID")
GUILD = discord.Object(id=GUILD_ID) if GUILD_ID else None

sheet = Sheet(os.getenv("SHEET_ID", ""))
jobsheet = jobs.Jobs(os.getenv("CHARACTER_SHEET_ID", ""))
rostersheet = roster.Roster(os.getenv("ROSTER_SHEET_ID", ""))
store = Store(os.getenv("DB_PATH", "stamps.db"))

intents = discord.Intents.default()
intents.message_content = True      # lets the bot read the one-line Chronicle replies
bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)

STAR = "⭐"


# ---------- helpers ----------

def zone(c):
    return ZoneInfo(c.settings.get("time zone") or "Europe/London")


def now_local(c):
    return datetime.now(zone(c))


def post_time(c):
    m = re.match(r"(\d{1,2}):(\d{2})", c.settings.get("post time", "08:00"))
    return (int(m.group(1)), int(m.group(2))) if m else (8, 0)


def plays_too(c) -> set:
    """Staff who also play: Discord user IDs listed in the sheet (Bot settings)."""
    raw = c.settings.get("staff who also play", "")
    return {int(x) for x in re.findall(r"\d{15,}", raw)}


def setting_int(c, name, default):
    m = re.search(r"\d+", c.settings.get(name, "") or "")
    return int(m.group(0)) if m else default


def trainer_for(user_id):
    try:
        return rostersheet.by_discord(user_id)
    except Exception:
        log.exception("could not read the roster")
        return None


def job_thresholds(c, user_id, j, row=None, shrine=None):
    """(rank 2, Master) for this player in this Job. 8 and 32 by default, from Bot settings.
    A Homegrown with Settled In (Class Level 3) reaches them at 6 and 24 in Jobs in their
    declared home region. The class, level and region come from the Bot Roster."""
    base = (setting_int(c, "job rank 2 scenes", logic.JOB_RANK2),
            setting_int(c, "job master scenes", logic.JOB_RANK3))
    if j is None:
        return base
    t = trainer_for(user_id)
    if not t or not logic.settled_in(t.cls, t.level, t.region):
        return base
    biome = rowget(row, "biome") if (j.picks_biome and rowget(row, "job") == j.name) else ""
    if shrine is None:
        shrine = rowget(row, "shrine") if is_warden(j) else ""
    if not logic.job_in_region(t.region, j.where, biome, shrine):
        return base
    return (setting_int(c, "homegrown rank 2 scenes", logic.HOMEGROWN_RANK2),
            setting_int(c, "homegrown master scenes", logic.HOMEGROWN_RANK3))


def job_rank_for(c, user_id, j, scenes, row=None, shrine=None):
    return logic.job_rank(scenes, job_thresholds(c, user_id, j, row, shrine))


def is_staff(member) -> bool:
    if member is None:
        return False
    perms = getattr(member, "guild_permissions", None)
    if perms and perms.administrator:
        return True
    return STAFF_ROLE is not None and any(r.id == STAFF_ROLE for r in getattr(member, "roles", []))


async def say(channel_id, **kw):
    ch = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
    return await ch.send(**kw)


def scene_is_public(thread) -> bool:
    if thread.is_private():
        return False
    parent = thread.parent
    if isinstance(parent, discord.ForumChannel):
        names = {t.name.lower() for t in getattr(thread, "applied_tags", [])}
        if "private" in names:
            return False
    return True


# ---------- the daily post ----------

def build_post(c, custom, year, start, end):
    n = logic.prompt_set(custom, year)
    prompts = c.prompts.get((custom.name, n), [])
    when = f"{start.day} {start.strftime('%B')}" + (f" to {end.day} {end.strftime('%B')}" if end != start else "")
    parts = [custom.post]
    last = store.chron(custom.name, year - custom.every)
    if last and last["status"] == "done" and last["line"]:
        parts.append(f"*Last time:* {last['line']}")
    if custom.twist:
        parts.append(f"*This year:* {custom.twist}")
    if prompts:
        parts.append("**Prompts**\n" + "\n".join(f"{i}. {p}" for i, p in enumerate(prompts, 1)))
    closing = c.settings.get("closing line", "")
    parts.append((closing + " " if closing else "") + "Play it in a scene with another player, then `/stamp` it.")
    emb = discord.Embed(title=f"{custom.name}", description="\n\n".join(parts)[:4000], colour=0x7B3FE4)
    emb.set_footer(text=f"{when} · {custom.where}")
    return emb


async def daily_post(c, now):
    today = now.date()
    h, m = post_time(c)
    if (now.hour, now.minute) < (h, m) or not CALENDAR_CHANNEL:
        return
    for cu in c.customs:
        if cu.status.lower() != c.settings.get("only post if status is", "Defined").lower():
            continue
        occ = logic.occurrence(cu, today.year)
        if not occ:
            continue
        s, e = occ
        if today == s and not store.get(f"posted:{cu.name}:{today.year}"):
            store.put(f"posted:{cu.name}:{today.year}", "1")
            await say(CALENDAR_CHANNEL, embed=build_post(c, cu, today.year, s, e))
        elif (today == e and e != s and c.settings.get("closing reminder", "").lower() in ("yes", "on", "true")
              and not store.get(f"closed:{cu.name}:{today.year}")):
            store.put(f"closed:{cu.name}:{today.year}", "1")
            await say(CALENDAR_CHANNEL, content=f"Last day of **{cu.name}**. Play it in a scene and `/stamp` it.")


# ---------- roles, Bynames, announcements ----------

async def get_role(guild, name, colour):
    role = discord.utils.get(guild.roles, name=name)
    if role is None:
        role = await guild.create_role(name=name, colour=discord.Colour(colour or 0), reason="Rivienne Byname")
    return role


async def sync_member(guild, user_id):
    """Fix the Island Byname role, and announce new Island and custom Bynames."""
    c = sheet.get()
    total = store.count(user_id)
    rung = logic.rung_for(total, c.ladder)
    try:
        member = guild.get_member(user_id) or await guild.fetch_member(user_id)
    except discord.NotFound:
        return
    ladder_names = {n for _, n in c.ladder}
    want = rung[1] if rung else None
    for r in list(member.roles):
        if r.name in ladder_names and r.name != want:
            await member.remove_roles(r, reason="Byname ladder")
    if want and not any(r.name == want for r in member.roles):
        await member.add_roles(await get_role(guild, want, c.colours.get(want)), reason="Byname ladder")
    prev = store.get(f"rung:{user_id}")
    if want and want != prev:
        store.put(f"rung:{user_id}", want)
        if CALENDAR_CHANNEL:
            await say(CALENDAR_CHANNEL, content=f"{member.mention} is now a **{want}**.")
    earned = logic.custom_bynames(store.dated_set(user_id), store.standing_set(user_id),
                                  c.standing_names(), c.rules)
    for b in sorted(earned):
        if not store.has_byname(user_id, b):
            store.add_byname(user_id, b)
            if CALENDAR_CHANNEL:
                await say(CALENDAR_CHANNEL, content=f"{member.mention} has earned the Byname **{b}**.")


# ---------- what a player can claim here ----------

def options_for(user_id, thread, c, today):
    """Each option: dict(label, value, kind, key, year)."""
    out = []
    tday = thread.created_at.astimezone(zone(c)).date()
    for cu, year, s, e in logic.active_occurrences(c.customs, today):
        if cu.status.lower() != "defined":
            continue
        if logic.thread_in_window(s, e, tday) and not store.has_stamp(user_id, cu.name, year):
            out.append(dict(label=f"{cu.name} {year}", value=f"d|{cu.name}|{year}", kind="dated", key=cu.name, year=year))
    for s in c.standing:
        if s["status"].lower() == "defined" and not store.has_stamp(user_id, "standing:" + s["name"], 0):
            out.append(dict(label=f"{s['name']} (standing custom)", value=f"s|{s['name']}", kind="standing",
                            key="standing:" + s["name"], year=0))
    for o in store.occasions():
        opened = datetime.fromisoformat(o["created_at"]).astimezone(zone(c)).date()
        closes = datetime.fromisoformat(o["closes_at"]).astimezone(zone(c)).date()
        key = f"occasion:{o['id']}"
        if opened <= tday <= closes and not store.has_stamp(user_id, key, 0):
            out.append(dict(label=f"{o['name']} (Stamp Event)", value=f"o|{o['id']}", kind="occasion", key=key, year=0))
    return out


def in_scenes(channel) -> bool:
    return isinstance(channel, discord.Thread) and (SCENES_CHANNEL is None or channel.parent_id == SCENES_CHANNEL)


async def grant(guild, user_id, claim):
    ok = store.add_stamp(user_id, claim["kind"], claim["key"], claim["year"], claim["label"], str(claim["id"]))
    if ok:
        store.add_scene_player(claim["thread_id"], user_id)
        await sync_member(guild, user_id)
    return ok


# ---------- the I was there button ----------

class PressButton(discord.ui.DynamicItem[discord.ui.Button], template=r"iwas:(?P<cid>\d+)"):
    def __init__(self, cid: int):
        super().__init__(discord.ui.Button(label="I was there", style=discord.ButtonStyle.success,
                                           custom_id=f"iwas:{cid}"))
        self.cid = cid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["cid"]))

    async def callback(self, interaction: discord.Interaction):
        await handle_press(interaction, self.cid)


def claim_text(claim, names):
    who = ", ".join(names)
    return f"**{claim['label']}** Stamp. Stamped: {who}"


async def handle_press(interaction, cid):
    await interaction.response.defer(ephemeral=True)
    claim = store.claim(cid)
    if not claim:
        return await interaction.followup.send("This claim is no longer open.", ephemeral=True)
    user = interaction.user
    age = datetime.now(timezone.utc) - datetime.fromisoformat(claim["created_at"])
    if not claim["passed"] and age > timedelta(days=logic.PRESS_DAYS):
        return await interaction.followup.send("This claim has lapsed. Ask for a new one with /stamp.", ephemeral=True)
    if store.has_stamp(user.id, claim["key"], claim["year"]):
        return await interaction.followup.send("You already hold this Stamp.", ephemeral=True)
    counts = (not is_staff(user)) or user.id in plays_too(sheet.get())
    store.add_press(cid, user.id, counts)
    guild = interaction.guild
    if claim["passed"]:
        await grant(guild, user.id, claim)
        await interaction.followup.send("Stamped. Welcome to the scene.", ephemeral=True)
    elif logic.claim_passes(store.presses(cid), claim["claimant"]):
        store.mark_passed(cid)
        if claim["kind"] == "dated" and claim["public"]:
            store.add_scene(claim["thread_id"], claim["key"], claim["year"])
        for uid, _ in store.presses(cid):
            await grant(guild, uid, claim)
        await interaction.followup.send("Stamped.", ephemeral=True)
    else:
        return await interaction.followup.send(
            "Noted. The Stamp is given once another player who was in the scene has pressed too. "
            "A Contest Master does not count for that.", ephemeral=True)
    names = [f"<@{u}>" for u, _ in store.presses(cid)]
    try:
        await interaction.message.edit(content=claim_text(claim, names))
    except discord.HTTPException:
        pass


# ---------- player commands ----------

async def custom_autocomplete(interaction: discord.Interaction, current: str):
    ch = interaction.channel
    if not isinstance(ch, discord.Thread):
        return []
    c = sheet.get()
    opts = options_for(interaction.user.id, ch, c, now_local(c).date())
    cur = current.lower()
    return [app_commands.Choice(name=o["label"][:100], value=o["value"]) for o in opts if cur in o["label"].lower()][:25]


@tree.command(name="stamp", description="Claim a Stamp for the scene in this thread", guild=GUILD)
@app_commands.describe(custom="The custom you played")
@app_commands.autocomplete(custom=custom_autocomplete)
async def stamp_cmd(interaction: discord.Interaction, custom: str):
    ch = interaction.channel
    if not in_scenes(ch):
        return await interaction.response.send_message("Use /stamp inside a scene thread in the Scenes channel.", ephemeral=True)
    c = sheet.get()
    opt = next((o for o in options_for(interaction.user.id, ch, c, now_local(c).date()) if o["value"] == custom), None)
    if not opt:
        return await interaction.response.send_message(
            "You can't claim that here. Either you already hold it, or this scene was started outside its window.", ephemeral=True)
    if store.open_claim(ch.id, interaction.user.id, opt["key"], opt["year"], logic.PRESS_DAYS):
        return await interaction.response.send_message("You already have an open claim for that in this thread.", ephemeral=True)
    cid = store.new_claim(ch.id, interaction.user.id, opt["kind"], opt["key"], opt["year"], opt["label"], scene_is_public(ch))
    claim = store.claim(cid)
    store.add_press(cid, interaction.user.id, True)
    view = discord.ui.View(timeout=None)
    view.add_item(PressButton(cid))
    await interaction.response.send_message(
        f"{interaction.user.mention} is claiming the **{opt['label']}** Stamp for this scene.\n"
        f"Another player who was in it, press the button. A Contest Master or NPC does not count. "
        f"The claim stays open for {logic.PRESS_DAYS} days.", view=view)
    msg = await interaction.original_response()
    store.set_claim_message(cid, msg.id)


@tree.command(name="passport", description="See your Stamps, Bynames and your next Byname", guild=GUILD)
async def passport_cmd(interaction: discord.Interaction):
    c = sheet.get()
    uid = interaction.user.id
    total = store.count(uid)
    rung = logic.rung_for(total, c.ladder)
    nxt = logic.next_rung(total, c.ladder)
    emb = discord.Embed(title=f"{interaction.user.display_name}'s passport", colour=c.colours.get(rung[1], 0x7B3FE4) if rung else 0x7B3FE4)
    emb.add_field(name="Stamps", value=str(total))
    emb.add_field(name="Byname", value=rung[1] if rung else "None yet")
    emb.add_field(name="Next", value=f"{nxt[0] - total} more for **{nxt[1]}**" if nxt else "You've reached the top")
    custom_b = store.bynames(uid)
    emb.add_field(name="Custom Bynames", value=", ".join(custom_b) if custom_b else "None yet", inline=False)
    st = store.standing_set(uid)
    emb.add_field(name="Standing customs", value=f"{len(st)} of {len(c.standing_names())}")
    rows = store.stamps(uid)
    dated = [f"{r['label']}" for r in rows if r["kind"] == "dated"][-10:]
    if dated:
        emb.add_field(name="Recent dated customs", value="\n".join(dated), inline=False)
    await interaction.response.send_message(embed=emb, ephemeral=True)


# ---------- Jobs ----------

def rowget(row, key, default=""):
    """sqlite3.Row raises on a column that is not there, which happens on an old database
    between a deploy and the migration."""
    if row is None:
        return default
    try:
        v = row[key]
    except (IndexError, KeyError):
        return default
    return default if v is None else v


def is_warden(j):
    return j is not None and j.name == logic.SHRINE_JOB


def where_text(j, biome, shrine):
    if is_warden(j):
        if shrine:
            return logic.where_label(", ".join(logic.shrine_biomes(shrine)))
        return "**No shrine yet.** Pick one from the menu."
    if j.picks_biome:
        if biome:
            return f"{logic.where_label(biome)}, the biome you chose"
        return "**Not set yet.** Pick it from the menu."
    return logic.where_label(j.where)


def tell_lines(user_id, data, shrine=None, job=None):
    out = []
    for t in store.tells(user_id, shrine, job):
        tl = data.tell(t["tell_id"]) if data else None
        out.append(f"- {tl.text}" if tl else f"- {t['tell_id']}")
    return out


def job_status(c, user_id, j, row=None):
    """(scenes, rank) in a Job, for the shrine being tended if it is the Warden's."""
    if is_warden(j):
        shrine = rowget(row, "shrine") if rowget(row, "job") == j.name else ""
        if not shrine:
            return 0, 1
        n = store.job_scene_count(user_id, j.name, shrine=shrine)
        return n, job_rank_for(c, user_id, j, n, row, shrine)
    n = store.job_scene_count(user_id, j.name)
    return n, job_rank_for(c, user_id, j, n, row)


def tells_owed(c, user_id, j, data, row=None):
    """The tells still to pick in a Job other than the Shrinewarden: one at rank 2, a second
    at Master. Returns (how many, the choices left)."""
    n = store.job_scene_count(user_id, j.name)
    rank = job_rank_for(c, user_id, j, n, row)
    held = {t["tell_id"] for t in store.tells(user_id, job=j.name)}
    due = logic.tells_due(rank) - len(held)
    left = [t for t in data.job_tells(j.name) if t.tell_id not in held] if data else []
    return max(0, due), left


def masters_held(c, user_id, data):
    """Every Job this Trainer has reached Master in, with its Master title. Kept for good,
    whatever Job they hold now. A Warden is a Master once any shrine reaches Elder."""
    out = []
    if not data:
        return out
    for r in store.job_history(user_id):
        j = data.job(r["job"])
        if not j:
            continue
        if is_warden(j):
            hist = store.shrine_history(user_id, j.name)
            if any(job_rank_for(c, user_id, j, n, None, s) >= 3 for s, n in hist.items()):
                out.append(j)
        elif job_rank_for(c, user_id, j, r["scenes"]) >= 3:
            out.append(j)
    return out


def job_line(c, user_id, j, scenes, row=None, shrine="", now=False):
    """One Job on /profile: 'Researcher - Assistant (now): 5 scenes, 3 more to Fellow'."""
    th = job_thresholds(c, user_id, j, row, shrine or None)
    rank = logic.job_rank(scenes, th)
    title = j.title(rank) + (f" of the {shrine} Shrine" if shrine else "")
    nxt = logic.job_next(scenes, th)
    done = f"{scenes} scene{'' if scenes == 1 else 's'}"
    left = f", {nxt[0]} more to {j.title(nxt[1])}" if nxt else ", Master"
    return f"{j.name} - {title}" + (" (now)" if now else "") + f": {done}{left}"


def job_lines(c, user_id, data, row=None):
    """/profile: every Job with witnessed scenes, plus the one held now. Jobs add up over a
    lifetime (Craig, 12 December), so each shows its rank and what the next one needs."""
    if not data:
        return rowget(row, "job") or "None yet. Pick one with `/job`."
    held = rowget(row, "job") if row else ""
    lines, seen = [], set()
    jobs = [(r["job"], r["scenes"]) for r in store.job_history(user_id)]
    if held and held not in {n for n, _s in jobs}:
        jobs.append((held, 0))
    jobs.sort(key=lambda js: (js[0] != held, js[0]))
    for name, scenes in jobs:
        j = data.job(name)
        if not j or name in seen:
            continue
        seen.add(name)
        if is_warden(j):
            hist = store.shrine_history(user_id, j.name)
            mine = rowget(row, "shrine") if name == held else ""
            shrines = sorted(hist, key=lambda s: (s != mine, s)) or ([mine] if mine else [])
            for s in shrines:
                lines.append(job_line(c, user_id, j, hist.get(s, 0), row, s,
                                      now=(name == held and s == mine)))
            if not shrines:
                lines.append(f"{j.name} (now): no shrine yet")
            continue
        lines.append(job_line(c, user_id, j, scenes, row if name == held else None,
                              now=(name == held)))
    return "\n".join(lines) or "None yet. Pick one with `/job`."


def job_embed(member, j, row, c, data=None):
    """The /job card. row is the job_choice row, or None."""
    biome, shrine = rowget(row, "biome"), rowget(row, "shrine")
    warden = is_warden(j)
    scenes, rank = job_status(c, member.id, j, row)
    th = job_thresholds(c, member.id, j, row)
    nxt = logic.job_next(scenes, th)

    title = f"{j.name} - {j.title(rank)}"
    if warden and shrine:
        title = f"{j.name} - {j.title(rank)} of the {shrine} Shrine"
    group = logic.job_group(j.name)
    desc = j.remit
    if group:
        desc = f"*{group} Job.* {logic.GROUP_LINES.get(group, '')}".rstrip() + "\n\n" + j.remit
    emb = discord.Embed(title=title, description=desc[:4000], colour=0x7B3FE4)

    # A Job whose Remit works everywhere says nothing useful here, so the line is left off.
    place = where_text(j, biome, shrine)
    if place.strip().lower() != "anywhere":
        emb.add_field(name="Where your Remit applies", value=place, inline=False)

    if warden and shrine:
        emb.add_field(name="Shrine you tend", value=logic.shrine_label(shrine), inline=False)
    if not warden or shrine:
        emb.add_field(name="Rank", value=f"{rank} of 3")
        emb.add_field(name="Witnessed Job scenes", value=str(scenes))
        emb.add_field(name="Next rank",
                      value=f"{nxt[0]} more for rank {nxt[1]}, **{j.title(nxt[1])}**"
                      if nxt else "You are a Master")
        if th != (logic.JOB_RANK2, logic.JOB_RANK3) and th[0] < logic.JOB_RANK2:
            emb.add_field(name="Settled In",
                          value=f"Your home region: this Job ranks up at {th[0]} and {th[1]} "
                                f"scenes.", inline=False)

    used = store.get(f"wayshrine:{member.id}")
    effect_note = ""
    if warden:
        if used:
            effect_note = f" (already used, at the {used} Shrine)"
        elif rank < 3:
            effect_note = " (locked until rank 3)"
    elif rank < 3:
        effect_note = " (locked until rank 3)"
    emb.add_field(name=f"Master effect - {j.master}{effect_note}", value=j.effect[:1024],
                  inline=False)

    if warden:
        if shrine:
            mine = tell_lines(member.id, data, shrine=shrine)
            due = logic.tells_due(rank) - len(mine)
            val = "\n".join(mine) if mine else "None yet"
            if due > 0:
                val += f"\n**{due} to pick.** Choose from the menu."
            emb.add_field(name=f"Your tells at the {shrine} Shrine", value=val, inline=False)
        hist = store.shrine_history(member.id, j.name)
        others = [s for s in logic.SHRINES if s != shrine and hist.get(s)]
        if others:
            emb.add_field(
                name="Your other shrines",
                value="\n".join(
                    f"- {s} Shrine: {j.title(job_rank_for(c, member.id, j, hist[s], row, s))}, "
                    f"{hist[s]} scenes" for s in others), inline=False)
    else:
        mine = tell_lines(member.id, data, job=j.name)
        due, _ = tells_owed(c, member.id, j, data, row)
        if mine or due:
            val = "\n".join(mine) if mine else "None yet"
            if due:
                val += f"\n**{due} to pick.** Choose from the menu."
            emb.add_field(name="Your tells", value=val, inline=False)
        elif rank < 2:
            emb.add_field(name="Your tells",
                          value="You pick one at rank 2 and a second at Master. They stay "
                                "with you for good, even if you change Job.", inline=False)

    other_jobs = [r for r in store.job_history(member.id) if r["job"] != j.name]
    if other_jobs:
        parts = []
        for r in other_jobs:
            oj = data.job(r["job"]) if data else None
            if oj and not is_warden(oj):
                parts.append(f"{oj.name} - {oj.title(job_rank_for(c, member.id, oj, r['scenes']))}"
                             f" ({r['scenes']})")
            else:
                parts.append(f"{r['job']} ({r['scenes']})")
        emb.add_field(name="Kept progress in other Jobs", value=", ".join(parts)[:1024],
                      inline=False)
    emb.set_footer(text=f"{member.display_name} · /job-scene in a scene thread to claim a scene")
    return emb


async def job_autocomplete(interaction: discord.Interaction, current: str):
    try:
        names = jobsheet.get().names()
    except Exception:
        return []
    cur = current.lower()
    return [app_commands.Choice(name=n, value=n) for n in names if cur in n.lower()][:25]


async def biome_autocomplete(interaction: discord.Interaction, current: str):
    cur = current.lower()
    return [app_commands.Choice(name=b, value=b) for b in logic.BIOMES if cur in b.lower()][:25]


async def shrine_autocomplete(interaction: discord.Interaction, current: str):
    cur = current.lower()
    return [app_commands.Choice(name=logic.shrine_label(s)[:100], value=s)
            for s in logic.SHRINES if cur in s.lower()][:25]


ROLE_TOO_LOW = ("I could not change your Job role on the server. A member of staff needs to "
                "give the bot Manage Roles and drag its own role above all the Job roles.")


async def sync_job_role(guild, user_id, job_name, data=None):
    """One Discord role per Job: given on taking it, removed on leaving. Created if missing, with
    no colour, so Craig can name and colour them in Discord afterwards. Roles named after a
    retired Job are taken off too. Never raises into a command - a missing permission must not
    stop a player picking a Job. Returns a line for the player when the roles could not be
    changed, or "" when all is well."""
    if guild is None:
        return ""
    try:
        names = set(data.names()) if data else set()
    except Exception:
        names = set()
    if not names:
        return ""
    names |= set(logic.RETIRED_JOBS)
    try:
        member = guild.get_member(user_id) or await guild.fetch_member(user_id)
    except Exception:
        return ""
    try:
        for r in list(getattr(member, "roles", [])):
            if r.name in names and r.name != job_name:
                await member.remove_roles(r, reason="Left the Job")
        if job_name and not any(r.name == job_name for r in getattr(member, "roles", [])):
            await member.add_roles(await get_role(guild, job_name, 0), reason="Took the Job")
    except discord.Forbidden:
        log.warning("cannot manage Job roles: the bot needs Manage Roles, with its own role "
                    "above the Job roles")
        return ROLE_TOO_LOW
    except Exception:
        log.exception("Job role sync failed")
    return ""


class PickerView(discord.ui.View):
    """Carries one select menu on an ephemeral /job card. The card is per-player and
    short-lived, so this does not need to survive a restart: if it times out, running /job
    again brings it back."""

    def __init__(self, owner, item):
        super().__init__(timeout=900)
        self.owner = owner
        self.add_item(item)


async def redraw(interaction, content):
    """Rewrite the /job card in place after a pick, with whatever menu is still due."""
    row = store.job_choice(interaction.user.id)
    c = sheet.get()
    try:
        data = jobsheet.get()
    except Exception:
        data = None
    j = data.job(rowget(row, "job")) if (data and row) else None
    if not j:
        return await interaction.response.send_message(
            "Saved. Run `/job` to see your card.", ephemeral=True)
    await interaction.response.edit_message(
        content=content, embed=job_embed(interaction.user, j, row, c, data),
        view=picker_for(interaction.user.id, j, row, c, data))


def owns(select, interaction):
    return interaction.user.id == select.view.owner


class BiomeSelect(discord.ui.Select):
    """The ten biomes. Shown by their place names, stored as the biome."""

    def __init__(self, job_name):
        super().__init__(
            placeholder="Pick where your house stands",
            min_values=1, max_values=1,
            options=[discord.SelectOption(label=f"{logic.SUBREGION[b]} ({b})", value=b)
                     for b in logic.BIOMES])
        self.job_name = job_name

    async def callback(self, interaction: discord.Interaction):
        if not owns(self, interaction):
            return await interaction.response.send_message("Not yours to pick.", ephemeral=True)
        row = store.job_choice(interaction.user.id)
        if not row or rowget(row, "job").lower() != self.job_name.lower():
            return await interaction.response.send_message(
                f"Your Job is no longer **{self.job_name}**, so there is no biome to set.",
                ephemeral=True)
        biome = self.values[0]
        store.set_job(interaction.user.id, rowget(row, "job"), biome, rowget(row, "shrine"))
        self.view.stop()
        await redraw(interaction, f"Your house stands in **{logic.SUBREGION[biome]} ({biome})**. "
                                  f"That is where your Remit lets you turn up uninvited.")


class ShrineSelect(discord.ui.Select):
    """The four shrines. A Warden tends one at a time and may switch whenever they like."""

    def __init__(self):
        super().__init__(
            placeholder="Pick the shrine you tend",
            min_values=1, max_values=1,
            options=[discord.SelectOption(label=logic.shrine_label(s)[:100], value=s)
                     for s in logic.SHRINES])

    async def callback(self, interaction: discord.Interaction):
        if not owns(self, interaction):
            return await interaction.response.send_message("Not yours to pick.", ephemeral=True)
        row = store.job_choice(interaction.user.id)
        if not row or rowget(row, "job") != logic.SHRINE_JOB:
            return await interaction.response.send_message(
                f"You are not a {logic.SHRINE_JOB}, so there is no shrine to tend.", ephemeral=True)
        shrine = self.values[0]
        store.set_shrine(interaction.user.id, shrine)
        self.view.stop()
        c = sheet.get()
        had = store.job_scene_count(interaction.user.id, logic.SHRINE_JOB, shrine=shrine)
        back = f" You pick up where you left off, at {had} scenes." if had else ""
        await redraw(interaction, f"You tend the **{logic.shrine_label(shrine)}**.{back}")


class TellSelect(discord.ui.Select):
    """A tell is a tiny quirk that follows a Warden for life. Flavour only, and permanent."""

    def __init__(self, shrine, choices, rank):
        super().__init__(
            placeholder=f"Pick a tell for the {shrine} Shrine",
            min_values=1, max_values=1,
            options=[discord.SelectOption(label=t.text[:100], value=t.tell_id) for t in choices])
        self.shrine, self.rank = shrine, rank

    async def callback(self, interaction: discord.Interaction):
        if not owns(self, interaction):
            return await interaction.response.send_message("Not yours to pick.", ephemeral=True)
        row = store.job_choice(interaction.user.id)
        if not row or rowget(row, "shrine") != self.shrine:
            return await interaction.response.send_message(
                f"You are no longer tending the {self.shrine} Shrine, so that tell is not yours "
                "to take.", ephemeral=True)
        tid = self.values[0]
        if not store.add_tell(interaction.user.id, self.shrine, tid, self.rank):
            return await interaction.response.send_message("You already have that tell.",
                                                           ephemeral=True)
        try:
            tl = jobsheet.get().tell(tid)
        except Exception:
            tl = None
        self.view.stop()
        await redraw(interaction, "That one is yours, and it stays with you. "
                                  + (tl.text if tl else ""))


class JobTellSelect(discord.ui.Select):
    """A Job's tells: one at rank 2, a second at Master, from that Job's four. Yours for good,
    even after you change Job. Flavour only."""

    def __init__(self, job_name, choices, rank):
        super().__init__(
            placeholder=f"Pick a {job_name} tell",
            min_values=1, max_values=1,
            options=[discord.SelectOption(label=t.text[:100], value=t.tell_id,
                                          description=(t.kind or None))
                     for t in choices])
        self.job_name, self.rank = job_name, rank

    async def callback(self, interaction: discord.Interaction):
        if not owns(self, interaction):
            return await interaction.response.send_message("Not yours to pick.", ephemeral=True)
        c = sheet.get()
        try:
            data = jobsheet.get()
        except Exception:
            data = None
        j = data.job(self.job_name) if data else None
        tid = self.values[0]
        if j is None or not data.tell(tid) or data.tell(tid).job != j.name:
            return await interaction.response.send_message("That tell is not available.",
                                                           ephemeral=True)
        due, _ = tells_owed(c, interaction.user.id, j, data, store.job_choice(interaction.user.id))
        if due <= 0:
            return await interaction.response.send_message(
                f"You have no {j.name} tell left to pick.", ephemeral=True)
        if not store.add_tell(interaction.user.id, "", tid, self.rank, job=j.name):
            return await interaction.response.send_message("You already have that tell.",
                                                           ephemeral=True)
        self.view.stop()
        await redraw(interaction, "That one is yours, and it stays with you, whatever Job you "
                                  "hold. " + data.tell(tid).text)


def picker_for(user_id, j, row, c, data=None):
    """The one menu a card still owes. A shrine comes before its tells, since the tells belong
    to the shrine."""
    biome, shrine = rowget(row, "biome"), rowget(row, "shrine")
    if is_warden(j):
        if not shrine:
            return PickerView(user_id, ShrineSelect())
        if data:
            scenes = store.job_scene_count(user_id, j.name, shrine=shrine)
            rank = job_rank_for(c, user_id, j, scenes, row, shrine)
            held = {t["tell_id"] for t in store.tells(user_id, shrine)}
            if logic.tells_due(rank) - len(held) > 0:
                left = [t for t in data.shrine_tells(shrine) if t.tell_id not in held]
                if left:
                    return PickerView(user_id, TellSelect(shrine, left, rank))
        return None
    if j.picks_biome and not biome:
        return PickerView(user_id, BiomeSelect(j.name))
    if data:
        due, left = tells_owed(c, user_id, j, data, row)
        if due and left:
            n = store.job_scene_count(user_id, j.name)
            return PickerView(user_id, JobTellSelect(j.name, left,
                                                     job_rank_for(c, user_id, j, n, row)))
    return None


@tree.command(name="job", description="Pick your Job, or see the one you have", guild=GUILD)
@app_commands.describe(job="Leave this empty to see the Job you already have",
                       biome="Only for a Job whose Remit applies in one biome of your choice",
                       shrine="Only for a Shrinewarden: the shrine you tend")
@app_commands.autocomplete(job=job_autocomplete, biome=biome_autocomplete,
                           shrine=shrine_autocomplete)
async def job_cmd(interaction: discord.Interaction, job: str = None, biome: str = None,
                  shrine: str = None):
    c = sheet.get()
    try:
        data = jobsheet.get()
    except Exception:
        log.exception("could not read the Jobs")
        return await interaction.response.send_message(
            "I can't read the Job list from the Character Sheet right now. Try again in a few minutes.",
            ephemeral=True)
    row = store.job_choice(interaction.user.id)
    if shrine:
        shrine = next((s for s in logic.SHRINES if s.lower() == shrine.strip().lower()), None)
        if shrine is None:
            return await interaction.response.send_message(
                "The shrines are " + ", ".join(logic.SHRINES) + ".", ephemeral=True)

    # Switching shrine without naming a Job, for a Warden who already has one.
    if job is None and shrine and rowget(row, "job") == logic.SHRINE_JOB:
        store.set_shrine(interaction.user.id, shrine)
        row = store.job_choice(interaction.user.id)
        j = data.job(logic.SHRINE_JOB)
        had = store.job_scene_count(interaction.user.id, logic.SHRINE_JOB, shrine=shrine)
        back = f" You pick up where you left off, at {had} scenes." if had else ""
        pick = picker_for(interaction.user.id, j, row, c, data)
        return await interaction.response.send_message(
            f"You tend the **{logic.shrine_label(shrine)}**.{back}",
            embed=job_embed(interaction.user, j, row, c, data), ephemeral=True,
            **({"view": pick} if pick else {}))

    if job is None:
        if not row:
            return await interaction.response.send_message(
                "You have no Job yet. Run `/job` again and pick one from the list. "
                "You can change it between Contests as often as you like, and progress in a Job "
                "you leave is kept.", ephemeral=True)
        j = data.job(rowget(row, "job"))
        if not j:
            return await interaction.response.send_message(
                f"Your Job is recorded as **{rowget(row, 'job')}**, which is no longer in the "
                "game data. Pick a Job again with `/job`.", ephemeral=True)
        pick = picker_for(interaction.user.id, j, row, c, data)
        return await interaction.response.send_message(
            embed=job_embed(interaction.user, j, row, c, data), ephemeral=True,
            **({"view": pick} if pick else {}))

    j = data.job(job)
    if not j:
        return await interaction.response.send_message(
            f"There is no Job called **{job}**. Pick one from the list.", ephemeral=True)
    if biome and not j.picks_biome:
        biome = ""
    if biome and biome not in logic.BIOMES:
        return await interaction.response.send_message(
            f"**{biome}** is not a biome. Pick one of " + ", ".join(logic.BIOMES) + ".", ephemeral=True)
    same = rowget(row, "job").lower() == j.name.lower()
    # Keep a biome or shrine already chosen, so re-running /job cannot wipe it.
    if j.picks_biome and not biome and same:
        biome = rowget(row, "biome")
    if is_warden(j) and not shrine and same:
        shrine = rowget(row, "shrine")
    if not is_warden(j):
        shrine = ""

    was = rowget(row, "job") or None
    store.set_job(interaction.user.id, j.name, biome or "", shrine or "")
    row = store.job_choice(interaction.user.id)
    role_note = await sync_job_role(interaction.guild, interaction.user.id, j.name, data)
    note = ""
    if was and was != j.name:
        note = f"You left **{was}**, and its scenes are kept for if you go back to it.\n"
    elif same:
        note = "That was already your Job.\n"
    # Never block on a pick. The menu below collects it in one click instead.
    if is_warden(j) and not shrine:
        note += ("A **Shrinewarden** tends one shrine at a time. Pick yours below - you can "
                 "switch whenever you like, and each shrine keeps its own rank.\n")
    elif j.picks_biome and not biome:
        note += f"**{j.name}**'s Remit applies in one biome. Pick where your house stands below.\n"
    pick = picker_for(interaction.user.id, j, row, c, data)
    if role_note:
        note += role_note + "\n"
    await interaction.response.send_message(
        note + f"Your Job is **{j.name}**.",
        embed=job_embed(interaction.user, j, row, c, data), ephemeral=True,
        **({"view": pick} if pick else {}))


class JobPressButton(discord.ui.DynamicItem[discord.ui.Button], template=r"jobwas:(?P<cid>\d+)"):
    def __init__(self, cid: int):
        super().__init__(discord.ui.Button(label="I was there", style=discord.ButtonStyle.success,
                                           custom_id=f"jobwas:{cid}"))
        self.cid = cid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["cid"]))

    async def callback(self, interaction: discord.Interaction):
        await handle_job_press(interaction, self.cid)


async def announce_job_rank(guild, user_id, j, rank, shrine=""):
    """Says so in the calendar channel the first time a Trainer reaches rank 2 or Master. For a
    Warden the marker is keyed per shrine, or Elder at a second shrine would be swallowed."""
    key = f"jobrank:{user_id}:{j.name}" + (f":{shrine}" if shrine else "")
    prev = int(store.get(key) or 1)
    if rank <= prev:
        return
    store.put(key, str(rank))
    if rank < 2:
        return

    # The wayshrine is once ever per Warden, not once per shrine. Recorded whether or not there
    # is a channel to announce it in.
    extra = ""
    if shrine and rank >= 3:
        if store.get(f"wayshrine:{user_id}"):
            extra = " Their wayshrine is already raised, from an earlier shrine."
        else:
            store.put(f"wayshrine:{user_id}", shrine)
            extra = (f" They may now raise a wayshrine to the {shrine} Shrine in another biome,"
                     " once ever.")
    if not CALENDAR_CHANNEL:
        return
    held = j.title(rank) + (f" of the {shrine} Shrine" if shrine else "")
    what = f"a **{held}**" if rank == 2 else f"the **{held}**, a Master of the Job"
    extra += " They pick a tell with `/job`."
    await say(CALENDAR_CHANNEL, content=f"<@{user_id}> is now {what} ({j.name}).{extra}")


@tree.command(name="job-scene", description="Claim a witnessed Job scene for the scene in this thread",
              guild=GUILD)
@app_commands.describe(job="Which Job the scene was. Leave empty if you have already picked one")
@app_commands.autocomplete(job=job_autocomplete)
async def jobscene_cmd(interaction: discord.Interaction, job: str = None):
    ch = interaction.channel
    if not in_scenes(ch):
        return await interaction.response.send_message(
            "Use /job-scene inside a scene thread in the Scenes channel.", ephemeral=True)
    try:
        data = jobsheet.get()
    except Exception:
        return await interaction.response.send_message(
            "I can't read the Job list from the Character Sheet right now. Try again in a few minutes.",
            ephemeral=True)
    row = store.job_choice(interaction.user.id)
    note = ""

    if job:
        j = data.job(job)
        if not j:
            return await interaction.response.send_message(
                f"There is no Job called **{job}**. Pick one from the list as you type.", ephemeral=True)
        if row and rowget(row, "job").lower() != j.name.lower():
            return await interaction.response.send_message(
                f"Your Job is **{rowget(row, 'job')}**, so that is the Job your scenes count "
                f"towards. If you have moved to **{j.name}**, change it with `/job job:{j.name}` "
                f"first - your {rowget(row, 'job')} scenes are kept either way.", ephemeral=True)
        if not row:
            store.set_job(interaction.user.id, j.name, "")
            role_note = await sync_job_role(interaction.guild, interaction.user.id, j.name, data)
            row = store.job_choice(interaction.user.id)
            note = f"Your Job is now **{j.name}**.\n" + (role_note + "\n" if role_note else "")
            if j.picks_biome:
                note += (f"**{j.name}**'s Remit applies in one biome - run `/job` when you get a "
                         f"moment and pick where your house stands.\n")
    else:
        if not row:
            return await interaction.response.send_message(
                "Which Job was the scene? Run `/job-scene` again and pick one in the **job** option, "
                "or pick your Job first with `/job`. You can change it between Contests as often as "
                "you like, and progress in a Job you leave is kept.", ephemeral=True)
        j = data.job(rowget(row, "job"))

    if not j:
        return await interaction.response.send_message(
            f"Your Job is recorded as **{rowget(row, 'job')}**, which is no longer in the game "
            "data. Pick a Job again with `/job`.", ephemeral=True)
    shrine = rowget(row, "shrine") if is_warden(j) else ""
    if is_warden(j) and not shrine:
        return await interaction.response.send_message(
            "A Shrinewarden's scenes count towards the shrine they tend, so pick one first with "
            "`/job` and then claim the scene.", ephemeral=True)
    if store.open_job_claim(ch.id, interaction.user.id, j.name, logic.PRESS_DAYS):
        return await interaction.response.send_message(
            "You already have an open Job scene claim in this thread.", ephemeral=True)
    if store.thread_counted(interaction.user.id, ch.id):
        return await interaction.response.send_message(
            "This scene has already counted as one of your Job scenes. One scene counts once.",
            ephemeral=True)
    week = logic.week_key(now_local(sheet.get()).date())
    if store.week_used(interaction.user.id, week):
        note += ("You have already counted your Job scene for this week, so this one can be "
                 "witnessed from Monday.\n")
    cid = store.new_job_claim(ch.id, interaction.user.id, j.name, shrine)
    store.add_job_press(cid, interaction.user.id, True)
    view = discord.ui.View(timeout=None)
    view.add_item(JobPressButton(cid))
    what = f"**{j.name}**" + (f" scene at the **{shrine} Shrine**" if shrine else " Job scene")
    where = ""
    if shrine:
        where = (" It counts if the scene is in "
                 + logic.where_label(", ".join(logic.shrine_biomes(shrine))) + ".")
    await interaction.response.send_message(
        note +
        f"{interaction.user.mention} is claiming a witnessed {what} for this scene.{where}\n"
        f"Another player who was in it, press the button. A Contest Master or NPC does not count. "
        f"One witnessed Job scene counts each week, whichever Job it is for. "
        f"The claim stays open for {logic.PRESS_DAYS} days.", view=view)
    msg = await interaction.original_response()
    store.set_job_claim_message(cid, msg.id)


async def handle_job_press(interaction, cid):
    await interaction.response.defer(ephemeral=True)
    claim = store.job_claim(cid)
    if not claim:
        return await interaction.followup.send("This claim is no longer open.", ephemeral=True)
    user = interaction.user
    if user.id == claim["claimant"]:
        return await interaction.followup.send(
            "This is your own claim. Another player who was in the scene needs to press.", ephemeral=True)
    age = datetime.now(timezone.utc) - datetime.fromisoformat(claim["created_at"])
    if age > timedelta(days=logic.PRESS_DAYS):
        return await interaction.followup.send(
            "This claim has lapsed. Ask for a new one with /job-scene.", ephemeral=True)
    c = sheet.get()
    counts = (not is_staff(user)) or user.id in plays_too(c)
    store.add_job_press(cid, user.id, counts)
    if not counts:
        return await interaction.followup.send(
            "Noted, but a Contest Master does not count as the witness. A player who was in the "
            "scene needs to press too.", ephemeral=True)
    try:
        j = jobsheet.get().job(claim["job"])
    except Exception:
        j = None
    week = logic.week_key(now_local(c).date())
    shrine = rowget(claim, "shrine")
    track = shrine if shrine else None
    before = store.job_scene_count(claim["claimant"], claim["job"], shrine=track)
    if store.thread_counted(claim["claimant"], claim["thread_id"]):
        store.mark_job_passed(cid)
        return await interaction.followup.send(
            f"Noted. This scene has already counted for <@{claim['claimant']}>, so the total "
            f"stays at {before}.", ephemeral=True)
    fresh = store.add_job_scene(claim["claimant"], claim["job"], user.id, week,
                                claim["thread_id"], shrine)
    if not fresh:
        return await interaction.followup.send(
            f"<@{claim['claimant']}> has already counted a Job scene this week. One witnessed Job "
            "scene counts a week, whichever Job it is for. The claim stays open, so press again "
            "from Monday and it will count then.", ephemeral=True)
    store.mark_job_passed(cid)
    after = store.job_scene_count(claim["claimant"], claim["job"], shrine=track)
    label = f"**{claim['job']}**" + (f" at the **{shrine} Shrine**" if shrine else "")
    if j and after > before:
        crow = store.job_choice(claim["claimant"])
        await announce_job_rank(interaction.guild, claim["claimant"], j,
                                job_rank_for(c, claim["claimant"], j, after, crow,
                                             shrine if shrine else None), shrine)
    if after > before:
        await interaction.followup.send(
            f"Witnessed. That is {after} witnessed {label} scenes for <@{claim['claimant']}>.",
            ephemeral=True)
    else:
        await interaction.followup.send(
            f"Witnessed. This scene was already counted, so the total stays at {after}.",
            ephemeral=True)
    names = [f"<@{u}>" for u, k in store.job_presses(cid) if k]
    try:
        await interaction.message.edit(
            content=f"{label} Job scene, witnessed. In the scene: {', '.join(names)}")
    except discord.HTTPException:
        pass


# ---------- the public profile ----------

@tree.command(name="profile", description="A Trainer's public profile", guild=GUILD)
@app_commands.describe(player="Whose profile to show. Leave empty for your own")
async def profile_cmd(interaction: discord.Interaction, player: discord.Member = None):
    """Only what anybody could learn from watching Contests and reading the Chronicle. No Moves,
    no stats, no builds, no Contest scores."""
    who = player or interaction.user
    c = sheet.get()
    try:
        data = jobsheet.get()
    except Exception:
        data = None
    try:
        t = rostersheet.by_discord(who.id)
    except Exception:
        log.exception("could not read the roster")
        t = None

    emb = discord.Embed(title=(t.name if (t and t.name) else who.display_name), colour=0x7B3FE4)
    if t and t.cls:
        # "Typecast (Ice)", "Homegrown (Greenland)": the class and what it committed to.
        emb.add_field(name="Class", value=t.cls + (f" ({t.committed})" if t.committed else ""))
    if t and t.level:
        emb.add_field(name="Class level", value=t.level)
    if t and t.path:
        emb.add_field(name="Path", value=t.path)

    row = store.job_choice(who.id)
    emb.add_field(name="Jobs", value=job_lines(c, who.id, data, row)[:1024], inline=False)
    mine = tell_lines(who.id, data)
    if mine:
        emb.add_field(name="Tells", value="\n".join(mine)[:1024], inline=False)

    emb.add_field(name="Rivals", value=rival_lines(who.id)[:1024], inline=False)
    emb.add_field(name="Awards", value=award_line(who.id)[:1024], inline=False)
    emb.add_field(name="Keepsakes", value=keepsake_line(who.id)[:1024], inline=False)
    stamps = store.count(who.id)
    rung = logic.rung_for(stamps, c.ladder)
    byn = ([rung[1]] if rung else []) + store.bynames(who.id)
    emb.add_field(name="Bynames", value=", ".join(byn) if byn else "None yet", inline=False)
    nxt = logic.next_rung(stamps, c.ladder)
    emb.add_field(name="Calendar Stamps",
                  value=str(stamps) + (f" (next Byname at {nxt[0]})" if nxt else ""))
    if not t:
        emb.set_footer(text="Trainer details come from the roster, which has no Discord ID for "
                            "this account yet.")
    await interaction.response.send_message(embed=emb)


# ---------- Rivals ----------
# Handbook, Rivals: any two Trainers may mutually declare each other Rivals, free, with no
# Contest Master involved. One asks, the other accepts; either can end it alone (Craig,
# 9 December). Finishing above a declared Rival pays +1 Renown.

class RivalryButton(discord.ui.DynamicItem[discord.ui.Button],
                    template=r"rivalry:(?P<act>accept|decline):(?P<rid>\d+)"):
    def __init__(self, act: str, rid: int):
        accept = act == "accept"
        super().__init__(discord.ui.Button(
            label="Accept" if accept else "Decline",
            style=discord.ButtonStyle.success if accept else discord.ButtonStyle.secondary,
            custom_id=f"rivalry:{act}:{rid}"))
        self.act, self.rid = act, rid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["act"], int(match["rid"]))

    async def callback(self, interaction: discord.Interaction):
        await handle_rivalry_answer(interaction, self.rid, self.act == "accept")


LEDGER_HEAD = "⚔️ **Rivals**"
RESULTS_HEAD = "⚔️ **Rival results**"


def record_text(wins, losses, draws):
    def n(k, word):
        return f"{k} {word}" + ("" if k == 1 else ("es" if word == "loss" else "s"))
    text = f"{n(wins, 'win')}, {n(losses, 'loss')}"
    return text + (f", {n(draws, 'draw')}" if draws else "")


def rival_lines(user):
    """/profile: each Rival with your head-to-head record, then open requests."""
    lines = []
    for r in store.rivalry_rows(user):
        them = r["other"] if r["asker"] == user else r["asker"]
        if r["status"] == "rivals":
            since = (r["closed_at"] or r["created_at"] or "")[:10]
            lines.append(f"<@{them}>: {record_text(*store.rival_record(user, them))}"
                         + (f" (since {pretty_day(since)})" if since else ""))
        elif r["asker"] == user:
            lines.append(f"<@{them}>: waiting for them to accept")
        else:
            lines.append(f"<@{them}>: asked you, answer on their request post")
    return "\n".join(lines) or "None. Start one with `/rivalry-start`."


def pretty_day(iso):
    try:
        return datetime.fromisoformat(iso).strftime("%-d %b %Y")
    except ValueError:
        return iso


def parse_results(text):
    """The Contest Bot's head-to-head post: [(winner, loser, draw)]."""
    out = []
    for line in (text or "").splitlines()[1:]:
        ids = [int(x) for x in re.findall(r"<@!?(\d+)>", line)]
        if len(ids) != 2:
            continue
        if " beat " in line:
            out.append((ids[0], ids[1], False))
        elif " drew with " in line:
            out.append((ids[0], ids[1], True))
    return out


def take_results(message):
    """Count a Rival results post from the Contest Bot. Only pairs who are Rivals now count."""
    added = 0
    for winner, loser, draw in parse_results(message.content):
        r = store.rivalry_between(winner, loser, ("rivals",))
        if r:
            store.add_rival_result(message.id, winner, loser, draw)
            added += 1
    return added


# The Contest Bot's awards post on the Board (Craig, 12 December): one
# "<@id> Award name" line per winner, under this heading.
AWARDS_HEAD = "🏅 **Awards**"


def parse_awards(text):
    """The Contest Bot's awards post: [(user id, award)]."""
    out = []
    for line in (text or "").splitlines()[1:]:
        m = re.match(r"\s*<@!?(\d+)>\s+(.+?)\s*$", line)
        if m:
            out.append((int(m.group(1)), m.group(2)))
    return out


def take_awards(message):
    """Count an awards post from the Contest Bot."""
    won = parse_awards(message.content)
    for user, award in won:
        store.add_award(message.id, user, award)
    return len(won)


def award_line(user):
    """/profile: one award a line, most won first, with the count from the second win on
    (one line each like Rivals, so a long list stays easy to read)."""
    won = store.award_counts(user)
    return "\n".join(a + (f" ×{n}" if n > 1 else "") for a, n in won) or "None yet"


# The Contest Bot's Keepsakes post on the Board (Craig, 12 December): the trinket a
# Judge gives whoever wins its Judge's Choice. Flavour only, never traded or given
# away. One "<@id> 🌼 wildflower that never wilts, from Phantump: lilac" line each.
KEEPSAKES_HEAD = "🎁 **Keepsakes**"


def parse_keepsakes(text):
    """The Contest Bot's Keepsakes post: [(user id, emoji, item, judge, colour)]."""
    out = []
    for line in (text or "").splitlines()[1:]:
        m = re.match(r"\s*<@!?(\d+)>\s+(\S+)\s+(.+), from (.+?):\s*(.+?)\s*$", line)
        if m:
            out.append((int(m.group(1)), m.group(2), m.group(3).strip(),
                        m.group(4).strip(), m.group(5)))
    return out


def take_keepsakes(message):
    got = parse_keepsakes(message.content)
    for user, emoji, item, judge, colour in got:
        store.add_keepsake(message.id, user, emoji, item, judge, colour)
    return len(got)


def keepsake_text(emoji, item, judge, colours):
    """'🌼 Wildflower that never wilts, from Phantump: crimson ×1, lilac ×2'."""
    shades = ", ".join(f"{c} ×{n}" for c, n in colours)
    return f"{emoji} {item[:1].upper()}{item[1:]}, from {judge}: {shades}"


def keepsake_line(user):
    """/profile: one line a Keepsake, its colours and counts on the line."""
    return "\n".join(keepsake_text(*k) for k in store.keepsakes_of(user)) or "None yet"


def ledger_text():
    """One pinned post on the Board listing every Rivalry. The Contest Bot reads it to work
    out the Rival line on /log, so keep the format: one '<@a> ⚔️ <@b>' pair per line."""
    pairs = store.all_rivalries()
    body = "\n".join(f"<@{a}> ⚔️ <@{b}>" for a, b in pairs) or "No Rivalries yet."
    return (f"{LEDGER_HEAD}\n{body}\n-# Start one with `/rivalry-start`, end one with "
            f"`/rivalry-end`.")[:2000]


async def refresh_ledger():
    if not BOARD_CHANNEL:
        return
    quiet = discord.AllowedMentions.none()
    try:
        ch = bot.get_channel(BOARD_CHANNEL) or await bot.fetch_channel(BOARD_CHANNEL)
        mid = store.get("rivals_ledger")
        if mid:
            try:
                msg = await ch.fetch_message(int(mid))
                await msg.edit(content=ledger_text(), allowed_mentions=quiet)
                return
            except discord.NotFound:
                pass
        msg = await ch.send(ledger_text(), allowed_mentions=quiet)
        store.put("rivals_ledger", str(msg.id))
        try:
            await msg.pin()
        except discord.HTTPException:
            log.warning("could not pin the Rivals post: the bot needs Manage Messages")
    except discord.HTTPException:
        log.warning("could not update the Rivals post on the Board")


def rivalry_view(rid):
    view = discord.ui.View(timeout=None)
    view.add_item(RivalryButton("accept", rid))
    view.add_item(RivalryButton("decline", rid))
    return view


async def handle_rivalry_answer(interaction, rid, accept):
    r = store.rivalry(rid)
    if not r or r["status"] != "asked":
        return await interaction.response.send_message(
            "This Rivalry request is no longer open.", ephemeral=True)
    if interaction.user.id != r["other"]:
        return await interaction.response.send_message(
            f"Only <@{r['other']}> can answer this.", ephemeral=True)
    if accept:
        store.set_rivalry(rid, "rivals", interaction.user.id)
        text = (f"⚔️ **<@{r['asker']}> and <@{r['other']}> are now Rivals.** Finish above your "
                f"Rival in a Contest for +1 Renown. Either of you can end it with "
                f"`/rivalry-end`.")
    else:
        store.set_rivalry(rid, "declined", interaction.user.id)
        text = f"<@{r['other']}> declined <@{r['asker']}>'s Rivalry."
    await interaction.response.edit_message(
        content=text, view=None, allowed_mentions=discord.AllowedMentions(users=True))
    if accept:
        await refresh_ledger()


@tree.command(name="rivalry-start", description="Ask another Trainer to be your Rival",
              guild=GUILD)
@app_commands.describe(player="The Trainer you want as your Rival")
async def rivalry_start(interaction: discord.Interaction, player: discord.Member):
    me = interaction.user.id
    if player.id == me or player.bot:
        return await interaction.response.send_message(
            "Pick another Trainer as your Rival.", ephemeral=True)
    open_one = store.rivalry_between(me, player.id)
    if open_one and open_one["status"] == "rivals":
        return await interaction.response.send_message(
            f"You and <@{player.id}> are already Rivals.", ephemeral=True)
    if open_one:
        return await interaction.response.send_message(
            f"A Rivalry request between you and <@{player.id}> is already waiting for an "
            f"answer.", ephemeral=True)
    rid = store.ask_rivalry(me, player.id)
    await interaction.response.send_message(
        f"👉 **<@{player.id}>: <@{me}> wants you as their Rival. Accept or Decline below.**\n"
        f"-# Only <@{player.id}> can answer. Anyone else who presses is told so privately.",
        view=rivalry_view(rid), allowed_mentions=discord.AllowedMentions(users=True))


@tree.command(name="rivalry-end", description="End a Rivalry, or withdraw a request",
              guild=GUILD)
@app_commands.describe(player="The Rival you are ending it with")
async def rivalry_end(interaction: discord.Interaction, player: discord.Member):
    me = interaction.user.id
    r = store.rivalry_between(me, player.id)
    if not r:
        return await interaction.response.send_message(
            f"You and <@{player.id}> are not Rivals.", ephemeral=True)
    if r["status"] == "asked":
        store.set_rivalry(r["id"], "withdrawn", me)
        return await interaction.response.send_message(
            f"The Rivalry request between you and <@{player.id}> is withdrawn.", ephemeral=True)
    store.set_rivalry(r["id"], "ended", me)
    await interaction.response.send_message(
        f"⚔️ **<@{player.id}>: <@{me}> has ended your Rivalry.**\n"
        f"Final record for <@{me}>: {record_text(*store.rival_record(me, player.id))}.",
        allowed_mentions=discord.AllowedMentions(users=True))
    await refresh_ledger()


# ---------- staff commands ----------

def staff_only(interaction):
    return is_staff(interaction.user)


@tree.command(name="award", description="Staff: give a Stamp directly to players", guild=GUILD)
@app_commands.describe(players="Mention the players, e.g. @Ash @Misty", reason="Why the Stamp is given")
async def award_cmd(interaction: discord.Interaction, players: str, reason: str):
    if not staff_only(interaction):
        return await interaction.response.send_message("Staff only.", ephemeral=True)
    ids = [int(x) for x in dict.fromkeys(re.findall(r"<@!?(\d+)>", players))]
    if not ids:
        return await interaction.response.send_message("Mention at least one player, like @Name.", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    key = "award:" + uuid.uuid4().hex[:8]
    for uid in ids:
        store.add_stamp(uid, "award", key, 0, reason[:100], "award")
        await sync_member(interaction.guild, uid)
    if CALENDAR_CHANNEL:
        await say(CALENDAR_CHANNEL, content=f"A Stamp for {' '.join(f'<@{u}>' for u in ids)}: {reason}")
    await interaction.followup.send(f"Stamp given to {len(ids)} player(s).", ephemeral=True)


async def judge_autocomplete(interaction: discord.Interaction, current: str):
    return [app_commands.Choice(name=j, value=j) for j in store.keepsake_judges()
            if current.lower() in j.lower()][:25]


def keepsakes_text(judge):
    holders = store.keepsake_holders(judge)
    if not holders:
        return f"Nobody holds a Keepsake from {judge} yet."
    lines = [f"<@{u}> " + keepsake_text(*k) for u in holders
             for k in store.keepsakes_of(u) if k[2] == judge]
    return (f"🎁 **Keepsakes from {judge}**\n" + "\n".join(lines))[:2000]


@tree.command(name="keepsakes", description="Staff: who holds a Judge's Keepsakes", guild=GUILD)
@app_commands.describe(judge="The Judge")
@app_commands.autocomplete(judge=judge_autocomplete)
async def keepsakes_cmd(interaction: discord.Interaction, judge: str):
    if not staff_only(interaction):
        return await interaction.response.send_message("Staff only.", ephemeral=True)
    await interaction.response.send_message(
        keepsakes_text(judge), ephemeral=True,
        allowed_mentions=discord.AllowedMentions.none())


@tree.command(name="occasion", description="Staff: open a Stamp Event for a major scene", guild=GUILD)
@app_commands.describe(name="Name of the event", days="How many days scenes can be started for it")
async def occasion_cmd(interaction: discord.Interaction, name: str, days: app_commands.Range[int, 1, 60] = 14):
    if not staff_only(interaction):
        return await interaction.response.send_message("Staff only.", ephemeral=True)
    closes = datetime.now(timezone.utc) + timedelta(days=days)
    store.add_occasion(name, closes.isoformat(), interaction.user.id)
    if CALENDAR_CHANNEL:
        await say(CALENDAR_CHANNEL, embed=discord.Embed(
            title=f"Stamp Event: {name}",
            description=f"Play a scene for this in the next {days} days and `/stamp` it to earn a Stamp.", colour=0xA68000))
    await interaction.response.send_message("Stamp Event opened.", ephemeral=True)


class ConfirmReset(discord.ui.View):
    def __init__(self, target, by):
        super().__init__(timeout=60)
        self.target, self.by = target, by

    @discord.ui.button(label="Reset to zero", style=discord.ButtonStyle.danger)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.by:
            return await interaction.response.send_message("Not yours to confirm.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        n = store.reset_user(self.target.id, self.by)
        c = sheet.get()
        names = {nm for _, nm in c.ladder} | {r.byname for r in c.rules}
        try:
            names |= set(jobsheet.get().names())      # the Job roles go too
        except Exception:
            log.exception("could not read the Jobs while resetting")
        member = interaction.guild.get_member(self.target.id)
        if member:
            for r in member.roles:
                if r.name in names:
                    await member.remove_roles(r, reason="Trainer retired")
        await interaction.followup.send(f"Reset {self.target.display_name}: {n} Stamps cleared.", ephemeral=True)
        self.stop()


@tree.command(name="stamp-reset", description="Staff: set a player's Stamps back to zero (retired Trainer)", guild=GUILD)
@app_commands.describe(player="The player whose Trainer has retired")
async def reset_cmd(interaction: discord.Interaction, player: discord.Member):
    if not staff_only(interaction):
        return await interaction.response.send_message("Staff only.", ephemeral=True)
    n = store.count(player.id)
    await interaction.response.send_message(
        f"This clears {player.display_name}'s {n} Stamps, Bynames and open claims. Chronicle lines stay. Sure?",
        view=ConfirmReset(player, interaction.user.id), ephemeral=True)


# ---------- the Chronicle: every entry goes through here ----------

ENTRY_MAX = 280

# These two are the Chronicle's own, not a Job's.
FIXED_ENTRY_TYPES = ["Landmark (founders)", "Master Contest win"]

# Only used if the Character Sheet cannot be read at the moment somebody runs /chronicle.
# The live list comes from the sheet, so this copy is a safety net, not the source of truth.
FALLBACK_ENTRY_TYPES = [
    "Costumer - Designer", "Caller - Herald", "Writer - Biographer", "Artist - Laureate",
    "Mystic - Oracle", "Shrinewarden - Elder", "Gravekeeper - Keeper", "Coastguard - Captain",
    "Officer - Inspector", "Envoy - Ambassador", "Researcher - Chair", "Nurse - Physician",
    "Innkeeper - Host",
]


def entry_types():
    """The Chronicle's entry kinds. The Job ones are read from the Character Sheet's
    Chronicle entry column, so renaming a Master title cannot leave this list stale."""
    try:
        return FIXED_ENTRY_TYPES + jobsheet.get().chronicle_kinds()
    except Exception:
        log.exception("could not read the Jobs for the Chronicle list")
        return FIXED_ENTRY_TYPES + FALLBACK_ENTRY_TYPES


async def entry_type_autocomplete(interaction: discord.Interaction, current: str):
    cur = current.lower()
    return [app_commands.Choice(name=n[:100], value=n) for n in entry_types() if cur in n.lower()][:25]


async def post_entry(kind, text, author_id, named_ids):
    """Posts one entry to the Chronicle channel. Entries are never edited or removed."""
    emb = discord.Embed(title=kind, description=text, colour=0x7B3FE4)
    if author_id:
        emb.set_footer(text="Written through the Chronicle command")
    named = [n for n in dict.fromkeys(named_ids)]
    content = None
    if named:
        content = ("Named in this entry: " + " ".join(f"<@{n}>" for n in named) +
                   ". You may take a Byname from it.")
    msg = await say(CHRONICLE_CHANNEL, content=content, embed=emb,
                    allowed_mentions=discord.AllowedMentions(users=True))
    store.add_entry(kind, text, author_id or 0, named, msg.id)
    return msg


class ConfirmEntry(discord.ui.View):
    def __init__(self, author, kind, text, named):
        super().__init__(timeout=180)
        self.author, self.kind, self.text, self.named = author, kind, text, named

    @discord.ui.button(label="Add to the Chronicle", style=discord.ButtonStyle.success)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author:
            return await interaction.response.send_message("Not yours to confirm.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        msg = await post_entry(self.kind, self.text, self.author, self.named)
        await interaction.followup.send(f"Written. {msg.jump_url}", ephemeral=True)
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("Cancelled. Nothing was written.", ephemeral=True)
        self.stop()


@tree.command(name="chronicle", description="Write an entry in the Chronicle", guild=GUILD)
@app_commands.describe(kind="What you are recording", entry="Your two lines. Entries are never edited, so read it twice",
                       named1="Someone named in the entry", named2="Another person named", named3="Another person named")
@app_commands.autocomplete(kind=entry_type_autocomplete)
async def chronicle_cmd(interaction: discord.Interaction, kind: str,
                        entry: app_commands.Range[str, 10, ENTRY_MAX],
                        named1: discord.Member = None, named2: discord.Member = None, named3: discord.Member = None):
    # The list is suggested, not enforced, by Discord, so check it here. An entry can never be
    # edited or removed, so a mistyped kind would be permanent.
    allowed = entry_types()
    kind = next((k for k in allowed if k.lower() == kind.strip().lower()), None)
    if kind is None:
        return await interaction.response.send_message(
            "That is not one of the Chronicle's entry kinds. Pick one from the list as you type:\n"
            + "\n".join(f"- {k}" for k in allowed), ephemeral=True)
    named = [m.id for m in (named1, named2, named3) if m and not m.bot]
    preview = f"**{kind}**\n{entry}\n\n" + (f"Named: {' '.join(f'<@{n}>' for n in named)}\n\n" if named else "")
    await interaction.response.send_message(
        preview + "This goes into the Chronicle for good. It can't be edited or removed afterwards.",
        view=ConfirmEntry(interaction.user.id, kind, entry, named), ephemeral=True,
        allowed_mentions=discord.AllowedMentions.none())


# ---------- the Board: Master effects that are posted, not recorded, and Fixer debts ----------
#
# Five Jobs' Master effects go to the Board rather than the Chronicle: Builder, Musician,
# Bookmaker, Skywatcher and Fixer. Which ones is read off the sheet (a Master effect that says
# "to the Board"), so a reworded Job follows. Smuggler, Ranger and Rancher write nothing.
# Unlike the Chronicle, the Board is a notice board: posts are current, not history.

def board_types():
    try:
        return jobsheet.get().board_kinds()
    except Exception:
        log.exception("could not read the Jobs for the Board list")
        return ["Builder - Master Builder", "Musician - Bandleader", "Bookmaker - Banker",
                "Fixer - Patron", "Skywatcher - Stormcaller"]


async def board_type_autocomplete(interaction: discord.Interaction, current: str):
    cur = current.lower()
    return [app_commands.Choice(name=n[:100], value=n) for n in board_types() if cur in n.lower()][:25]


@tree.command(name="board", description="Post a Master effect to the Board", guild=GUILD)
@app_commands.describe(kind="Which Master effect", post="What you are putting up")
@app_commands.autocomplete(kind=board_type_autocomplete)
async def board_cmd(interaction: discord.Interaction, kind: str,
                    post: app_commands.Range[str, 5, 600]):
    if not BOARD_CHANNEL:
        return await interaction.response.send_message(
            "The Board channel is not set up yet. Ask a member of staff.", ephemeral=True)
    allowed = board_types()
    kind = next((k for k in allowed if k.lower() == kind.strip().lower()), None)
    if kind is None:
        return await interaction.response.send_message(
            "That is not one of the Board's post kinds. Pick one from the list as you type:\n"
            + "\n".join(f"- {k}" for k in allowed), ephemeral=True)
    emb = discord.Embed(title=kind, description=post, colour=0xA68000)
    emb.set_footer(text=f"Posted by {interaction.user.display_name}")
    msg = await say(BOARD_CHANNEL, embed=emb)
    await interaction.response.send_message(f"Posted to the Board. {msg.jump_url}", ephemeral=True)


DEBT_WORDS = {"owed": "Owed", "repaid": "Repaid", "defaulted": "Defaulted"}


def debt_embed(d):
    holder = d["handed_to"] or d["fixer"]
    lines = [f"<@{d['debtor']}> owes <@{holder}> one favour, named later."]
    if d["helped"]:
        lines.append(f"For: {d['helped']}")
    if d["handed_to"]:
        lines.append(f"Brokered by <@{d['fixer']}> and handed on.")
    lines.append("A favour is one scene, never harms a Pokémon and never touches a Contest.")
    emb = discord.Embed(title=f"Debt #{d['id']} - {DEBT_WORDS.get(d['status'], d['status'])}",
                        description="\n".join(lines), colour=0x555555 if d["status"] != "owed"
                        else 0xA68000)
    return emb


async def refresh_debt(did):
    d = store.debt(did)
    if not d or not d["channel_id"] or not d["message_id"]:
        return
    try:
        ch = bot.get_channel(d["channel_id"]) or await bot.fetch_channel(d["channel_id"])
        msg = await ch.fetch_message(d["message_id"])
        await msg.edit(embed=debt_embed(d))
    except discord.HTTPException:
        log.warning("could not update debt %s on the Board", did)


def holds_fixer(user_id):
    return rowget(store.job_choice(user_id), "job") == logic.FIXER_JOB


debt_group = app_commands.Group(name="debt", description="Fixer debts on the Board",
                                guild_ids=[GUILD_ID] if GUILD_ID else None)


@debt_group.command(name="post", description="Fixer: post a debt to the Board")
@app_commands.describe(owed_by="The Trainer who got something through you",
                       helped_with="What you got them, in a few words")
async def debt_post(interaction: discord.Interaction, owed_by: discord.Member,
                    helped_with: app_commands.Range[str, 3, 200]):
    if not holds_fixer(interaction.user.id):
        return await interaction.response.send_message(
            "Only a Fixer posts debts. Take the Job with `/job` first.", ephemeral=True)
    if owed_by.id == interaction.user.id or owed_by.bot:
        return await interaction.response.send_message("Nobody owes themselves.", ephemeral=True)
    if not BOARD_CHANNEL:
        return await interaction.response.send_message(
            "The Board channel is not set up yet. Ask a member of staff.", ephemeral=True)
    did = store.add_debt(interaction.user.id, owed_by.id, helped_with)
    msg = await say(BOARD_CHANNEL, content=f"<@{owed_by.id}>", embed=debt_embed(store.debt(did)),
                    allowed_mentions=discord.AllowedMentions(users=True))
    store.set_debt_message(did, msg.channel.id, msg.id)
    await interaction.response.send_message(f"Debt #{did} is on the Board. {msg.jump_url}",
                                            ephemeral=True)


async def _close(interaction, did, status, verb):
    d = store.debt(did)
    holder = (d["handed_to"] or d["fixer"]) if d else None
    if not d or d["status"] != "owed":
        return await interaction.response.send_message("There is no open debt with that number.",
                                                       ephemeral=True)
    if interaction.user.id != holder and not is_staff(interaction.user):
        return await interaction.response.send_message(
            "Only the person the favour is owed to can mark it.", ephemeral=True)
    store.close_debt(did, status, d["handed_to"])
    await refresh_debt(did)
    await interaction.response.send_message(f"Debt #{did} marked {verb}.", ephemeral=True)


@debt_group.command(name="repaid", description="Mark a debt owed to you as repaid")
async def debt_repaid(interaction: discord.Interaction, number: int):
    await _close(interaction, number, "repaid", "repaid")


@debt_group.command(name="defaulted", description="Mark a debt owed to you as refused")
async def debt_defaulted(interaction: discord.Interaction, number: int):
    await _close(interaction, number, "defaulted", "defaulted")


@debt_group.command(name="handon", description="Fixer: repay someone by handing on a debt owed to you")
@app_commands.describe(number="The debt's number", to="Who it is now owed to")
async def debt_handon(interaction: discord.Interaction, number: int, to: discord.Member):
    d = store.debt(number)
    if not d or d["status"] != "owed":
        return await interaction.response.send_message("There is no open debt with that number.",
                                                       ephemeral=True)
    if interaction.user.id != (d["handed_to"] or d["fixer"]):
        return await interaction.response.send_message(
            "Only the person the favour is owed to can hand it on.", ephemeral=True)
    if to.id == d["debtor"] or to.bot:
        return await interaction.response.send_message("That would cancel itself out.",
                                                       ephemeral=True)
    store.hand_on_debt(number, to.id)
    await refresh_debt(number)
    await interaction.response.send_message(f"Debt #{number} is now owed to {to.display_name}.",
                                            ephemeral=True)


@debt_group.command(name="list", description="The open debts you hold and the ones you owe")
async def debt_list(interaction: discord.Interaction):
    held = store.debts_held(interaction.user.id)
    owed = store.debts_owed_by(interaction.user.id)
    lines = []
    if held:
        lines.append("**Owed to you**")
        lines += [f"- #{d['id']}: <@{d['debtor']}> - {d['helped']}" for d in held]
    if owed:
        lines.append("**You owe**")
        lines += [f"- #{d['id']}: <@{d['handed_to'] or d['fixer']}>" for d in owed]
    await interaction.response.send_message("\n".join(lines) or "No open debts.", ephemeral=True,
                                            allowed_mentions=discord.AllowedMentions.none())


tree.add_command(debt_group)


# ---------- the Chronicle loop ----------

def parse_dt(s):
    return datetime.fromisoformat(s) if s else None


async def chronicle_step(c, cu, year, s, e, now_utc):
    key = cu.name
    closes = datetime.combine(e + timedelta(days=logic.CLAIM_DAYS + logic.VOTE_DELAY_DAYS), datetime.min.time(),
                              tzinfo=zone(c)).astimezone(timezone.utc)
    row = store.chron(key, year)
    if not row:
        if now_utc < closes or not CHRONICLE_CHANNEL:
            return
        threads = store.scenes_for(key, year)
        if not threads:
            return store.chron_set(key, year, status="none")
        await say(CHRONICLE_CHANNEL, content=f"**{key}, {year}.** Which scene did you love most? Star it with a {STAR}. "
                  f"Voting is open for {logic.VOTE_DAYS} days. You can't star your own scene.")
        for tid in threads:
            th = bot.get_channel(tid) or await bot.fetch_channel(tid)
            msg = await say(CHRONICLE_CHANNEL, content=f"{th.jump_url}")
            await msg.add_reaction(STAR)
            store.add_vote_post(key, year, tid, msg.channel.id, msg.id)
        return store.chron_set(key, year, status="voting",
                               vote_close=(now_utc + timedelta(days=logic.VOTE_DAYS)).isoformat())
    if row["status"] == "voting" and now_utc >= parse_dt(row["vote_close"]):
        best, best_n = None, 0
        for vp in store.vote_posts(key, year):
            ch = bot.get_channel(vp["channel_id"]) or await bot.fetch_channel(vp["channel_id"])
            msg = await ch.fetch_message(vp["message_id"])
            players = set(store.scene_players(vp["thread_id"]))
            n = 0
            for r in msg.reactions:
                if str(r.emoji) == STAR:
                    async for u in r.users():
                        if not u.bot and u.id not in players:
                            n += 1
            if n > best_n:
                best, best_n = vp["thread_id"], n
        if best is None:
            return store.chron_set(key, year, status="none")
        th = bot.get_channel(best) or await bot.fetch_channel(best)
        ping = " ".join(f"<@{u}>" for u in store.scene_players(best))
        ask = await th.send(f"{ping} The island favoured your scene for **{key} {year}**! "
                            f"Reply to this message with a line or two that tells what happened, and it goes into the Chronicle. "
                            f"You have {logic.LINE_DAYS} days.")
        return store.chron_set(key, year, status="asking", winner_thread=best, ask_message=ask.id,
                               ask_deadline=(now_utc + timedelta(days=logic.LINE_DAYS)).isoformat())
    if row["status"] == "asking" and (row["line"] or now_utc >= parse_dt(row["ask_deadline"])):
        line = row["line"]
        if not line:
            th = bot.get_channel(row["winner_thread"]) or await bot.fetch_channel(row["winner_thread"])
            names = []
            guild = bot.get_guild(GUILD_ID)
            for u in store.scene_players(row["winner_thread"]):
                m = guild.get_member(u) if guild else None
                names.append(m.display_name if m else "a Trainer")
            line = f"In {year}, {', '.join(names)} played out \"{th.name}\" and the island remembered it."
        await post_entry("Favoured scene", f"**{key}, {year}.** {line}", None, store.scene_players(row["winner_thread"]))
        store.chron_set(key, year, status="done", line=line)


async def chronicle_all(c, now_utc):
    today = now_utc.astimezone(zone(c)).date()
    for cu in c.customs:
        for y in (today.year, today.year - 1):
            occ = logic.occurrence(cu, y)
            if occ:
                await chronicle_step(c, cu, y, occ[0], occ[1], now_utc)


@bot.event
async def on_message(message: discord.Message):
    # The Contest Bot's Rival results, awards and Keepsakes, on the Board,
    # for /profile.
    if BOARD_CHANNEL and take_board_post(message):
        return
    if message.author.bot or not message.reference or not message.reference.message_id:
        return
    row = store.chron_by_ask(message.reference.message_id)
    if not row or row["line"]:
        return
    if message.author.id not in store.scene_players(row["winner_thread"]):
        return
    text = message.content.strip()
    if 5 <= len(text) <= ENTRY_MAX:
        store.chron_set(row["key"], row["year"], line=text)
        await message.add_reaction("✅")


@tasks.loop(minutes=1)
async def tick():
    try:
        c = sheet.get()
        now = now_local(c)
        await daily_post(c, now)
        await chronicle_all(c, now.astimezone(timezone.utc))
        last = store.get("last_backup")
        if not last or datetime.now(timezone.utc) - datetime.fromisoformat(last) > timedelta(days=7):
            store.backup(os.getenv("BACKUP_DIR", "backups"))
            store.put("last_backup", datetime.now(timezone.utc).isoformat())
    except Exception:
        log.exception("tick failed")


@tick.before_loop
async def before_tick():
    await bot.wait_until_ready()


@bot.event
async def setup_hook():
    bot.add_dynamic_items(PressButton, JobPressButton, RivalryButton)
    if GUILD:
        await tree.sync(guild=GUILD)
    tick.start()


NOW_RIVALS = re.compile(r"<@!?(\d+)> and <@!?(\d+)> are now Rivals")


def take_rivalry_post(message):
    """This bot's own "are now Rivals" post: restores a Rivalry the database
    has no record of. Never touches a pair with any Rivalry on record."""
    m = NOW_RIVALS.search(message.content or "")
    return bool(m) and store.restore_rivalry(int(m.group(1)), int(m.group(2)))


BOARD_TAKERS = ((RESULTS_HEAD, take_results), (AWARDS_HEAD, take_awards),
                (KEEPSAKES_HEAD, take_keepsakes))


def take_board_post(message):
    """Count one Contest Bot post on the Board, if it is one /profile reads.
    Safe to run on the same post again: each is counted once by its id."""
    if (not message.author.bot or message.author == bot.user
            or message.channel.id != BOARD_CHANNEL):
        return False
    for head, take in BOARD_TAKERS:
        if (message.content or "").startswith(head):
            take(message)
            return True
    return False


async def catch_up_board():
    """Read back the Board's past Contest Bot posts at start-up (Craig,
    13 December), so a post made while this bot was offline, or for a pair
    who became Rivals after the Contest, still reaches /profile."""
    if not BOARD_CHANNEL:
        return
    try:
        ch = bot.get_channel(BOARD_CHANNEL) or await bot.fetch_channel(BOARD_CHANNEL)
        n = 0
        async for message in ch.history(limit=2000, oldest_first=True):
            if message.author == bot.user:
                take_rivalry_post(message)
            else:
                n += take_board_post(message)
        log.info("Board catch-up: %s Contest Bot posts read", n)
    except discord.HTTPException:
        log.warning("Board catch-up failed")
    # The Rivals post the Contest Bot reads for Rival results at every close:
    # make sure it is on the Board (Craig, 13 December: it never was).
    await refresh_ledger()


@bot.event
async def on_ready():
    log.info("Logged in as %s", bot.user)
    if not getattr(bot, "caught_up", False):
        bot.caught_up = True
        await catch_up_board()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if not TOKEN:
        raise SystemExit("Put DISCORD_TOKEN in the .env file first.")
    bot.run(TOKEN)
