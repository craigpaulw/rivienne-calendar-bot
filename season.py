"""The Season, Landmarks and the limits on Master effects. Pure rules: no Discord, no network."""
import re
from dataclasses import dataclass
from datetime import date, timedelta

SEASON_WEEKS = 12
FOUNDING_SCENES = 3       # witnessed scenes, each by a different Trainer
UNMAKING_SCENES = 5       # witnessed scenes to unmake a Landmark, with its founders' agreement

# Landmark stages, in order.
PROPOSED, FOUNDED, READY, MAPPED, QUIET, FORGOTTEN = (
    "proposed", "founded", "ready", "mapped", "quiet", "forgotten")
STAGE_WORDS = {
    PROPOSED: "Proposed", FOUNDED: "Founded", READY: "Founded, and joins the map next Season",
    MAPPED: "Mapped", QUIET: "Mapped, but quiet", FORGOTTEN: "Forgotten"}
ON_MAP = (MAPPED, QUIET)

# Jobs whose Master effect puts a place on the map on its own terms, and the kind of place.
PLACE_JOBS = {"Captain": "new place", "Gravekeeper": "place of rest",
              "Innkeeper": "house", "Shrinewarden": "wayshrine"}

# Jobs whose Master effect leaves something in a hall or square for good.
HALL_JOBS = {"Builder": "feature", "Artist": "work of art"}

GATHERING_DAYS = 7        # how long a Caller's gathering lasts, and earns Stamps
WEEKS_AHEAD = 12          # how far ahead a Master can book a big week

# Jobs whose Master effect fills a week. Only one runs at a time, so its Master books the week.
BIG_WEEK_JOBS = ("Caller", "Costumer", "Artist", "Musician", "Mystic", "Shrinewarden", "Gravekeeper",
                 "Captain", "Daredevil", "Matchmaker", "Innkeeper")

# A Trainer can use only one of these a Season to choose the Pokémon they meet.
CHOSEN_POKEMON_JOBS = ("Ranger", "Rancher")

# Jobs whose Chronicle entry can have a later part: who came, what the crew found, who
# broke the truce, how the scandal ended, who found the secret, who set the piece of music
# straight, who was brought together, how the fear or wish was faced, who won the race. Adding one never uses the effect again.
FOLLOW_UP_JOBS = ("Caller", "Captain", "Envoy", "Vigilante", "Builder", "Musician", "Matchmaker",
                  "Mystic", "Daredevil")


@dataclass
class Season:
    number: int           # 1 for the first; 0 before a start date is set or reached
    start: date | None
    end: date | None      # the last day, a Sunday
    week: int             # 1 to 12; 0 when number is 0

    @property
    def last_week(self):
        return self.week == SEASON_WEEKS


def season_on(first: date | None, today: date) -> Season:
    if first is None or today < first:
        return Season(0, None, None, 0)
    n = (today - first).days // (7 * SEASON_WEEKS)
    start = first + timedelta(weeks=SEASON_WEEKS * n)
    return Season(n + 1, start, start + timedelta(weeks=SEASON_WEEKS, days=-1),
                  (today - start).days // 7 + 1)


def next_monday(d: date) -> date:
    """d itself when it is a Monday, otherwise the Monday after it."""
    return d + timedelta(days=-d.weekday() % 7)


def big_weeks(today: date) -> list:
    """The Mondays a Master can book: next Monday and the weeks after it."""
    first = next_monday(today + timedelta(days=1))
    return [first + timedelta(weeks=n) for n in range(WEEKS_AHEAD)]


def effect_limit(effect: str) -> str:
    """'ever', 'trainer' (once per Trainer, ever), 'season', 'other' (once every other
    Season), 'season_trainer', or '' when the
    effect text sets no limit. Read off the sheet, so a reworded Job follows it. Both 'Once per
    Season' and 'Once a Season' are read."""
    e = re.sub(r"[*,.]", " ", (effect or "").lower())
    e = re.sub(r"\s+", " ", e).strip()
    if re.match(r"once (per|a|each|every) season (for each|per) trainer", e):
        return "season_trainer"
    if re.match(r"once every (other|second) season", e):
        return "other"
    if re.match(r"once (per|a|each|every) season", e):
        return "season"
    if re.match(r"once (per|for each|for every) trainer", e):
        return "trainer"
    if e.startswith("once ever"):
        return "ever"
    return ""


def used_up(limit: str, used: list, number: int) -> bool:
    """Whether an effect last used in the Seasons `used` is still used up in Season `number`."""
    if limit == "ever":
        return bool(used)
    if limit == "season":
        return number in used
    if limit == "other":
        return number in used or number - 1 in used
    return False


def after_turn(stage: str, founded_season: int, ended: int, active: bool, own_terms: bool) -> str:
    """The stage a Landmark moves to when Season `ended` closes. `active` is whether any
    witnessed scene was set there in that Season."""
    if own_terms or stage in (PROPOSED, FOUNDED, FORGOTTEN):
        return stage
    if stage == READY:
        return MAPPED
    if active or founded_season == ended:
        return MAPPED
    return FORGOTTEN if stage == QUIET else QUIET
