"""Tests for the Job list, the rank thresholds and the one-scene-a-week cap."""
import csv
import io
import os
import tempfile
from datetime import date

import jobs
import logic
from store import Store

# A faithful slice of the Game Data tab: the note row, the header, the twenty-one Jobs,
# then a blank row and whatever follows. Only the columns the bot reads are filled in.
HEADER_NOTE = "Jobs - the twenty-one, fixed. Rank names are the Job's own;"
BOARD = "Post it to the Board; it does not go in the Chronicle."
JOB_ROWS = [
    ["Builder", "Anywhere", "Hand", "Rigger", "Master Builder", "e", "r", "Yes"],
    ["Costumer", "Anywhere", "Cutter", "Tailor", "Designer", "Post the stranger to the Board.", "r", "Yes"],
    ["Caller", "Anywhere", "Bell", "Voice", "Herald", "e", "r", "Yes"],
    ["Writer", "Anywhere", "Scribbler", "Author", "Biographer", "e", "r", "Yes"],
    ["Artist", "Anywhere", "Sketcher", "Maker", "Laureate", "e", "r", "Yes"],
    ["Musician", "Anywhere", "Strummer", "Accompanist", "Bandleader", "e", "r", "Yes"],
    ["Mystic", "Anywhere", "Reader", "Medium", "Oracle", "e", "r", "Yes"],
    ["Shrinewarden", "Hill, Beach, Glacier, Volcano, Desert", "Novice", "Tender", "Elder", "e", "r", "Yes"],
    ["Gravekeeper", "Anywhere", "Gravedigger", "Sexton", "Undertaker", "e", "r", "Yes"],
    ["Bookmaker", "Anywhere", "Chalker", "Layer", "Banker",
     "Post the odds to the Board. It does not go in the Chronicle.", "r", "No"],
    ["Smuggler", "Anywhere", "Mule", "Runner", "Free Trader", "Post it to the Board with no name on it.", "r", "Yes"],
    ["Fixer", "Anywhere", "Go-Between", "Associate", "Patron", BOARD, "r", "No"],
    ["Captain", "Beach, Glacier, Tropics, Marsh", "First Mate", "Skipper", "Admiral", "e", "r", "Yes"],
    ["Vigilante", "Anywhere", "Rumour", "Mask", "Legend", "e", "r", "Yes"],
    ["Envoy", "Anywhere", "Page", "Emissary", "Ambassador", "e", "r", "Yes"],
    ["Ranger", "Anywhere but City", "Apprentice", "Tracker", "Wayfinder", "Nothing is written down.", "r", "No"],
    ["Daredevil", "Anywhere", "Chancer", "Risk-taker", "Record-holder", "Post it to the Board.", "r", "Yes"],
    ["Researcher", "Anywhere", "Assistant", "Fellow", "Professor", "e", "r", "Yes"],
    ["Matchmaker", "Anywhere", "Friend of a Friend", "Introducer", "Connector", "e", "r", "Yes"],
    ["Rancher", "Woods, Hill, City", "Yardhand", "Drover", "Yardmaster", "Nothing is written down.", "r", "No"],
    ["Innkeeper", "One biome of your choice", "Doorkeeper", "Housekeeper", "Host", "e", "r", "Yes"],
]
SHRINE_TELLS = [
    ["Thunder", "T1", "In a storm, an Electric-type sometimes turns up nearby."],
    ["Thunder", "T2", "A faint crackling noise sometimes sounds around them."],
    ["Thunder", "T3", "Lightning rarely seems to land near them."],
    ["Thunder", "T4", "Door handles spark at them more than at anyone else."],
    ["Ice", "I1", "In cold weather they often find a frosted gift at their door."],
    ["Ice", "I2", "Their hands are always cold to the touch."],
    ["Ice", "I3", "Their breath fogs less than other people's."],
    ["Ice", "I4", "They rarely slip on ice."],
    ["Sea", "S1", "A seabird is often overhead, even in the Desert."],
    ["Sea", "S2", "They often seem to know which way the tide is turning."],
    ["Sea", "S3", "A faint salt smell clings to them, even in the Desert."],
    ["Sea", "S4", "Plain water tastes faintly of the sea to them."],
    ["Fire", "F1", "Their campfires rarely go out overnight."],
    ["Fire", "F2", "They sometimes glimpse a face in black glass."],
    ["Fire", "F3", "Their hands are always warm to the touch."],
    ["Fire", "F4", "Candles and lamps seem to burn brighter around them."],
]
CODES = {"Builder": "BLD", "Costumer": "COS", "Caller": "CAL", "Writer": "WRI", "Artist": "ART",
         "Musician": "MUS", "Mystic": "MYS", "Gravekeeper": "GRV", "Bookmaker": "BOK",
         "Smuggler": "SMU", "Fixer": "FIX", "Captain": "CAP", "Vigilante": "VIG",
         "Envoy": "ENV", "Ranger": "RAN", "Daredevil": "DAR", "Researcher": "RES",
         "Matchmaker": "MAT", "Rancher": "RCH", "Innkeeper": "INN"}
KINDS = ["Companion", "Sense", "World", "Mark"]
JOB_TELLS = [[job, f"{code}{n}", KINDS[n - 1], f"A {job} quirk, number {n}."]
             for job, code in CODES.items() for n in range(1, 5)]
JOB_TELLS[13][3] = "Their footprints often fill in behind them within minutes."   # WRI2

# The two tells blocks sit side by side, as on the sheet: shrine tells in A to C, Job tells
# in E to H, sharing rows.
TELL_ROWS = [["Shrine Tells - sixteen tiny quirks, four per shrine. Flavour only.", "", "", "",
              "Job Tells - four per Job, one of each of four different types.", "Tell id", "Type",
              "Tell"],
             ["Shrine", "Tell id", "Tell", "", "Job", "Tell id", "Type", "Tell"]]
for n in range(max(len(SHRINE_TELLS), len(JOB_TELLS))):
    left = SHRINE_TELLS[n] if n < len(SHRINE_TELLS) else ["", "", ""]
    TELL_ROWS.append(left + [""] + JOB_TELLS[n] if n < len(JOB_TELLS) else left)

ROWS = ([["", "", "", "", "", "", "", ""],
         [HEADER_NOTE, "", "", "", "", "", "", ""],
         ["Job", "Where", "Rank 1", "Rank 2", "Master", "Master effect", "Ways into a scene", "Chronicle entry"]]
        + JOB_ROWS
        + [[], ["Move Tags - the fourteen Tags", "", "", "", "", "", "", ""],
           ["Tag", "Effect"], ["Fast", "+2 Init Mod"], [], []]
        + TELL_ROWS)

# The four Jobs whose Master effect only posts to the Board, or writes nothing.
NOT_IN_CHRONICLE = {"Bookmaker", "Fixer", "Ranger", "Rancher"}
ON_THE_BOARD = {"Costumer", "Bookmaker", "Fixer", "Daredevil", "Smuggler"}


def via_csv(rows):
    """Round-trip through CSV, the way the bot really receives it."""
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return list(csv.reader(io.StringIO(buf.getvalue())))


def test_parse():
    d = jobs.parse(via_csv(ROWS))
    assert len(d.jobs) == 21, len(d.jobs)
    assert d.names()[0] == "Builder" and d.names()[-1] == "Innkeeper"
    assert d.job("writer").name == "Writer"            # case-insensitive lookup
    assert d.job("Nope") is None
    # it stopped at the blank row and did not swallow the Bond shapes below
    assert "Move Tags - the fourteen Tags" not in d.names()
    assert not any("Rival" in n for n in d.names())


def test_ranks_and_titles():
    d = jobs.parse(via_csv(ROWS))
    press = d.job("Writer")
    assert (press.title(1), press.title(2), press.title(3)) == ("Scribbler", "Author", "Biographer")
    assert not press.picks_biome
    assert d.job("Innkeeper").picks_biome


def test_where_values():
    d = jobs.parse(via_csv(ROWS))
    anywhere = [j.name for j in d.jobs if j.where == "Anywhere"]
    assert len(anywhere) == 16, anywhere          # sixteen plainly Anywhere
    rooted = [j.name for j in d.jobs if j.where != "Anywhere"]
    assert len(rooted) == 5, rooted               # the other five are constrained
    assert d.job("Captain").where == "Beach, Glacier, Tropics, Marsh"
    # every biome named in a Where is a real biome
    for j in d.jobs:
        if j.where in ("Anywhere", "Anywhere but City", "One biome of your choice"):
            continue
        for part in j.where.split(","):
            assert part.strip() in logic.BIOMES, (j.name, part)


def test_header_moves():
    """Inserting rows above the Job block must not break the read."""
    shifted = [["x"] * 7] * 15 + ROWS
    assert len(jobs.parse(via_csv(shifted)).jobs) == 21


def test_missing_header_is_loud():
    try:
        jobs.parse(via_csv([["a", "b"], ["c", "d"]]))
    except RuntimeError as e:
        assert "header" in str(e).lower()
    else:
        raise AssertionError("a missing header should raise, not return an empty list")


def test_tells_parse():
    d = jobs.parse(via_csv(ROWS))
    assert len(d.shrine_tells("Thunder") + d.shrine_tells("Ice") + d.shrine_tells("Sea")
               + d.shrine_tells("Fire")) == 16
    for shrine in ("Thunder", "Ice", "Sea", "Fire"):
        assert len(d.shrine_tells(shrine)) == 4, shrine
    assert d.tell("T1").shrine == "Thunder"
    assert d.tell("f4").shrine == "Fire"          # ids are matched case-insensitively
    assert d.tell("Z9") is None
    # every id is unique, since ids are the stable key and the wording is not
    assert len({t.tell_id for t in d.tells}) == len(d.tells) == 16 + 80
    # the Jobs block is untouched by the tells block below it
    assert len(d.jobs) == 21


def test_tells_are_found_even_if_rows_move():
    shifted = [["x"] * 8] * 12 + ROWS
    assert len(jobs.parse(via_csv(shifted)).tells) == 96


def test_job_tells_parse():
    d = jobs.parse(via_csv(ROWS))
    for j in d.jobs:
        want = 0 if j.name == "Shrinewarden" else 4
        assert len(d.job_tells(j.name)) == want, j.name
    w = d.job_tells("writer")
    assert [t.tell_id for t in w] == ["WRI1", "WRI2", "WRI3", "WRI4"]
    assert w[0].kind == "Companion" and w[0].job == "Writer" and w[0].shrine == ""
    assert d.tell("bld4").job == "Builder"
    # Job tells never leak into a shrine's list, and shrine tells never into a Job's
    assert all(t.shrine for t in d.shrine_tells("Thunder"))
    assert d.shrine_tells("") == []


def test_job_tells_found_in_any_column():
    """The block is found by its title cell, wherever it sits."""
    rows = [list(r) for r in ROWS]
    for r in rows:
        if len(r) > 4:
            r.insert(4, "")        # push the Job tells one column right
    assert len(jobs.parse(via_csv(rows)).job_tells("Fixer")) == 4


def test_board_kinds():
    d = jobs.parse(via_csv(ROWS))
    kinds = d.board_kinds()
    assert {k.split(" - ")[0] for k in kinds} == ON_THE_BOARD, kinds
    assert "Fixer - Patron" in kinds
    for name in ("Ranger", "Rancher"):
        assert not d.job(name).board and not d.job(name).chronicle, name


def test_no_retired_job_name_is_used():
    d = jobs.parse(via_csv(ROWS))
    for name in logic.RETIRED_JOBS:
        assert d.job(name) is None, name
    import bot_sources
    for name in logic.RETIRED_JOBS:
        assert not bot_sources.mentions(name), name


def test_groups():
    d = jobs.parse(via_csv(ROWS))
    grouped = [j for js in logic.JOB_GROUPS.values() for j in js]
    assert len(grouped) == 21 and set(grouped) == set(d.names())
    assert all(len(js) == 3 for js in logic.JOB_GROUPS.values())
    assert logic.job_group("builder") == "Stage"
    assert logic.job_group("Fixer") == "Shadows"
    assert logic.job_group("Plumber") == ""


def test_a_missing_tells_block_is_not_fatal():
    """The tells are flavour. The Job system must still work without them."""
    rows = [r for r in ROWS if not (r and str(r[0]).lower().startswith("shrine tells"))]
    rows = [r for r in rows if not (len(r) > 1 and r[1] in
                                    ("T1", "T2", "T3", "T4", "I1", "I2", "I3", "I4",
                                     "S1", "S2", "S3", "S4", "F1", "F2", "F3", "F4"))]
    rows = [r[:4] for r in rows]           # and the Job tells beside them
    d = jobs.parse(via_csv(rows))
    assert d.tells == []
    assert len(d.jobs) == 21
    assert d.shrine_tells("Thunder") == []


def test_shrine_map():
    assert set(logic.SHRINES) == {"Thunder", "Ice", "Sea", "Fire"}
    assert logic.shrine_biomes("Sea") == ["Beach", "Desert"]
    assert logic.shrine_biomes("Thunder") == ["Hill"]
    assert logic.shrine_biomes("Nope") == []
    # the union of the four tracks is exactly the Shrinewarden's Where on the sheet
    union = {b for s in logic.SHRINES for b in logic.shrine_biomes(s)}
    d = jobs.parse(via_csv(ROWS))
    assert union == {p.strip() for p in d.job("Shrinewarden").where.split(",")}
    assert logic.shrine_label("Sea") == "Sea Shrine (Saltreach, Chichenote)"
    assert logic.shrine_label("Ice") == "Ice Shrine (Cryonne)"


def test_tells_due_per_rank():
    # Novice gives none on purpose, so nobody takes the Job just for the quirks
    assert logic.tells_due(1) == 0
    assert logic.tells_due(2) == 1
    assert logic.tells_due(3) == 2


def test_shrinewarden_sits_where_the_shrines_are():
    """Four shrines, in five biomes: Thunder at Stormbrow, Ice at Cryonne,
    Sea at Saltreach and Chichenote, Fire at Cindermere."""
    d = jobs.parse(via_csv(ROWS))
    where = d.job("Shrinewarden").where
    assert set(p.strip() for p in where.split(",")) == {
        "Hill", "Beach", "Glacier", "Volcano", "Desert"}
    assert "Anywhere" not in where
    # the Ranger keeps its own broader Where
    assert d.job("Ranger").where == "Anywhere but City"


def test_where_label():
    # a plain biome list is expanded to its named places
    assert logic.where_label("Beach") == "Saltreach (Beach)"
    assert logic.where_label("Hill, Beach, Glacier, Volcano, Desert") == (
        "Stormbrow (Hill), Saltreach (Beach), Cryonne (Glacier), "
        "Cindermere (Volcano), Chichenote (Desert)")
    # anything the Handbook phrases as prose is left exactly as printed
    for as_printed in ("Anywhere", "Anywhere but City", "One biome of your choice"):
        assert logic.where_label(as_printed) == as_printed
    assert logic.where_label("") == ""
    # every biome has a named place, and no two share one
    assert set(logic.SUBREGION) == set(logic.BIOMES)
    assert len(set(logic.SUBREGION.values())) == 10


def test_every_where_renders():
    """No Job's Where comes out blank or half-translated."""
    d = jobs.parse(via_csv(ROWS))
    for j in d.jobs:
        out = logic.where_label(j.where)
        assert out and out.strip(), j.name
        parts = [p.strip() for p in j.where.split(",")]
        if all(p in logic.BIOMES for p in parts):
            for p in parts:
                assert logic.SUBREGION[p] in out, (j.name, p)


def test_chronicle_kinds():
    d = jobs.parse(via_csv(ROWS))
    kinds = d.chronicle_kinds()
    assert len(kinds) == 17, kinds
    assert "Writer - Biographer" in kinds
    assert "Innkeeper - Host" in kinds
    assert "Gravekeeper - Undertaker" in kinds
    for name in NOT_IN_CHRONICLE:
        assert not any(k.startswith(name + " -") for k in kinds), name
    # every kind is "Job - Master title", matching the sheet
    for j in d.jobs:
        assert (f"{j.name} - {j.master}" in kinds) == (j.name not in NOT_IN_CHRONICLE), j.name


def test_renaming_a_master_title_follows():
    """The whole point of reading the list: rename a Master title and the Chronicle follows."""
    rows = [list(r) for r in ROWS]
    for r in rows:
        if r and r[0] == "Writer":
            r[4] = "Biographer-in-Chief"
    kinds = jobs.parse(via_csv(rows)).chronicle_kinds()
    assert "Writer - Biographer-in-Chief" in kinds
    assert "Writer - Biographer" not in kinds


def test_flag_beats_the_effect_text():
    """An explicit Yes/No wins over whatever the effect text happens to say."""
    rows = [list(r) for r in ROWS]
    for r in rows:
        if r and r[0] == "Rancher":
            r[5] = "you record it in the Chronicle"   # text says yes
            r[7] = "No"                               # the column says no
        if r and r[0] == "Writer":
            r[5] = "Post it to the Board; it does not go in the Chronicle."
            r[7] = "Yes"
    kinds = jobs.parse(via_csv(rows)).chronicle_kinds()
    assert not any(k.startswith("Rancher") for k in kinds)
    assert "Writer - Biographer" in kinds


def test_blank_flag_falls_back_to_the_text():
    """A Job added without filling the column in still behaves sensibly."""
    rows = [list(r) for r in ROWS]
    for r in rows:
        if r and r[0] == "Writer":
            r[5], r[7] = "you publish an edition to the Chronicle", ""
        if r and r[0] == "Costumer":
            r[5], r[7] = "Post it to the Board; it does not go in the Chronicle.", ""
        if r and r[0] == "Caller":
            r[5], r[7] = "Nothing is written to the Chronicle.", ""
        if r and r[0] == "Mystic":
            r[5], r[7] = "you name the tune of the Season", ""   # no mention at all
    kinds = jobs.parse(via_csv(rows)).chronicle_kinds()
    assert "Writer - Biographer" in kinds
    assert not any(k.startswith("Costumer") for k in kinds)
    assert not any(k.startswith("Caller") for k in kinds)
    assert not any(k.startswith("Mystic") for k in kinds)


def test_writes_to_chronicle_helper():
    assert jobs.writes_to_chronicle("you record it in the Chronicle") is True
    assert jobs.writes_to_chronicle("Post it to the Board; it does not go in the Chronicle.") is False
    assert jobs.writes_to_chronicle("Nothing is written to the Chronicle.") is False
    assert jobs.writes_to_chronicle("you name the tune of the Season") is False
    assert jobs.writes_to_chronicle("") is False


def test_homegrown_thresholds_and_regions():
    assert logic.job_rank(6, (6, 24)) == 2 and logic.job_rank(5, (6, 24)) == 1
    assert logic.job_next(6, (6, 24)) == (18, 3)
    assert logic.settled_in("Homegrown", "3", "Greenland")
    assert not logic.settled_in("Homegrown", "2", "Greenland")
    assert not logic.settled_in("Tutor", "5", "Greenland")
    assert not logic.settled_in("Homegrown", "4", "")
    # a Job done anywhere is done in the home region too
    assert logic.job_in_region("Urban", "Anywhere")
    # rooted Jobs count only where they are rooted
    assert logic.job_in_region("Coastland", "Beach, Glacier, Tropics, Marsh")
    assert not logic.job_in_region("Hardland", "Beach, Glacier, Tropics, Marsh")
    assert logic.job_in_region("Greenland", "Anywhere but City")
    assert not logic.job_in_region("Urban", "Anywhere but City")
    # the Innkeeper by its chosen biome, the Warden by the shrine it tends
    assert logic.job_in_region("Greenland", "One biome of your choice", biome="Marsh")
    assert not logic.job_in_region("Greenland", "One biome of your choice")
    assert logic.job_in_region("Hardland", "Hill, Beach", shrine="Fire")
    assert not logic.job_in_region("Hardland", "Hill, Beach", shrine="Thunder")
    assert logic.job_in_region("Coastland", "x", shrine="Sea")       # Beach basin
    assert logic.job_in_region("Hardland", "x", shrine="Sea")        # Desert basin
    # the regions cover the ten biomes exactly once
    allb = [b for bs in logic.REGIONS.values() for b in bs]
    assert sorted(allb) == sorted(logic.BIOMES)


def test_rank_thresholds():
    assert [logic.job_rank(n) for n in (0, 1, 7, 8, 31, 32, 99)] == [1, 1, 1, 2, 2, 3, 3]
    assert logic.job_next(0) == (8, 2)
    assert logic.job_next(7) == (1, 2)
    assert logic.job_next(8) == (24, 3)
    assert logic.job_next(31) == (1, 3)
    assert logic.job_next(32) is None


def test_week_key():
    # Monday starts the week, so Sunday and the Monday after differ
    assert logic.week_key(date(2026, 11, 23)) == logic.week_key(date(2026, 11, 29))
    assert logic.week_key(date(2026, 11, 29)) != logic.week_key(date(2026, 11, 30))


def fresh_store():
    path = os.path.join(tempfile.mkdtemp(), "t.db")
    return Store(path)


def test_one_scene_a_week_for_the_character():
    s = fresh_store()
    CRAIG, NELL, FINN = 1, 2, 3
    w1, w2 = "2026-W48", "2026-W49"
    assert s.add_job_scene(CRAIG, "Writer", NELL, w1, 100) is True
    # a second scene the same week does not count, whoever the partner and whatever the Job
    assert s.add_job_scene(CRAIG, "Writer", NELL, w1, 101) is False
    assert s.add_job_scene(CRAIG, "Writer", FINN, w1, 101) is False
    assert s.add_job_scene(CRAIG, "Matchmaker", FINN, w1, 102) is False
    # the week after does
    assert s.add_job_scene(CRAIG, "Writer", NELL, w2, 102) is True
    # and another character's week is their own
    assert s.add_job_scene(NELL, "Writer", CRAIG, w1, 100) is True
    assert s.week_used(CRAIG, w1)["thread_id"] == 100
    assert s.week_used(CRAIG, "2026-W50") is None


def test_one_thread_is_one_scene():
    s = fresh_store()
    s.add_job_scene(1, "Writer", 2, "2026-W48", 100)
    assert s.thread_counted(1, 100) and not s.thread_counted(1, 101)
    assert s.job_scene_count(1, "Writer") == 1


V5_SCHEMA = """
CREATE TABLE job_scenes(
  user_id INTEGER, job TEXT, partner_id INTEGER, week TEXT, thread_id INTEGER, at TEXT,
  shrine TEXT, PRIMARY KEY(user_id, job, partner_id, week));
CREATE TABLE job_tells(
  user_id INTEGER, shrine TEXT, tell_id TEXT, rank INTEGER, at TEXT,
  PRIMARY KEY(user_id, shrine, tell_id));
"""


def test_a_v5_database_upgrades_without_losing_rows():
    import sqlite3
    path = os.path.join(tempfile.mkdtemp(), "v5.db")
    db = sqlite3.connect(path)
    db.executescript(V5_SCHEMA)
    rows = [  # Craig had two partners in week 48 under the old per-partner cap
        (1, "Press", 2, "2026-W48", 100, "2026-11-23T10:00:00", ""),
        (1, "Press", 3, "2026-W48", 101, "2026-11-24T10:00:00", ""),
        (1, "Shrinewarden", 2, "2026-W49", 102, "2026-12-01T10:00:00", "Sea"),
        (2, "Matchmaker", 1, "2026-W48", 103, "2026-11-25T10:00:00", ""),
    ]
    db.executemany("INSERT INTO job_scenes VALUES(?,?,?,?,?,?,?)", rows)
    db.execute("INSERT INTO job_tells VALUES(1,'Sea','S2',2,'x')")
    db.commit(); db.close()

    s = Store(path)
    assert s.db.execute("SELECT COUNT(*) FROM job_scenes").fetchone()[0] == 4
    # progress already earned stands
    assert s.job_scene_count(1, "Press") == 2
    assert s.job_scene_count(1, "Shrinewarden", shrine="Sea") == 1
    # the earlier scene of the doubled week holds the week; the other is kept as legacy
    assert s.week_used(1, "2026-W48")["thread_id"] == 100
    # and from now on, that week is full
    assert s.add_job_scene(1, "Press", 4, "2026-W48", 104) is False
    assert s.add_job_scene(1, "Press", 4, "2026-W50", 104) is True
    # tells survived, with the new job column
    assert s.tells(1, "Sea")[0]["tell_id"] == "S2"
    # opening it again is a no-op
    s2 = Store(path)
    assert s2.db.execute("SELECT COUNT(*) FROM job_scenes").fetchone()[0] == 5


def test_job_tells_are_kept_by_job():
    s = fresh_store()
    assert s.add_tell(1, "", "WRI2", 2, job="Writer") is True
    assert s.add_tell(1, "", "WRI2", 2, job="Writer") is False
    assert s.add_tell(1, "Sea", "S1", 2) is True
    assert [t["tell_id"] for t in s.tells(1, job="Writer")] == ["WRI2"]
    assert [t["tell_id"] for t in s.tells(1, "Sea")] == ["S1"]
    assert len(s.tells(1)) == 2


def test_progress_is_kept_per_job():
    s = fresh_store()
    CRAIG = 1
    s.add_job_scene(CRAIG, "Writer", 2, "2026-W48", 100)
    s.add_job_scene(CRAIG, "Writer", 3, "2026-W49", 101)
    s.add_job_scene(CRAIG, "Builder", 2, "2026-W50", 102)
    s.set_job(CRAIG, "Builder", "")
    assert s.job_choice(CRAIG)["job"] == "Builder"
    assert s.job_scene_count(CRAIG, "Writer") == 2    # kept after leaving Press
    assert s.job_scene_count(CRAIG, "Builder") == 1
    assert {r["job"]: r["scenes"] for r in s.job_history(CRAIG)} == {"Writer": 2, "Builder": 1}


def test_innkeeper_biome_is_stored():
    s = fresh_store()
    s.set_job(7, "Innkeeper", "Marsh")
    assert s.job_choice(7)["biome"] == "Marsh"
    s.set_job(7, "Writer", "")
    assert s.job_choice(7)["biome"] == ""


def test_job_claim_flow():
    s = fresh_store()
    cid = s.new_job_claim(500, 1, "Writer")
    assert s.job_claim(cid)["passed"] == 0
    assert s.open_job_claim(500, 1, "Writer", 7) is not None
    assert s.open_job_claim(500, 1, "Builder", 7) is None
    s.add_job_press(cid, 1, True)
    assert s.add_job_press(cid, 1, True) is False      # no double press
    s.add_job_press(cid, 2, True)
    assert sorted(u for u, _ in s.job_presses(cid)) == [1, 2]
    s.mark_job_passed(cid)
    assert s.job_claim(cid)["passed"] == 1
    assert s.open_job_claim(500, 1, "Writer", 7) is None


def test_reset_clears_jobs():
    s = fresh_store()
    s.set_job(1, "Writer", "")
    s.add_job_scene(1, "Writer", 2, "2026-W48", 100)
    s.put("jobrank:1:Writer", "2")
    s.reset_user(1, 99)
    assert s.job_choice(1) is None
    assert s.job_scene_count(1, "Writer") == 0
    assert s.get("jobrank:1:Writer") is None


def test_stamps_still_work():
    """The Job tables must not disturb the Stamp side."""
    s = fresh_store()
    assert s.add_stamp(1, "dated", "Sinking Day", 2027, "Sinking Day 2027") is True
    assert s.add_stamp(1, "dated", "Sinking Day", 2027, "Sinking Day 2027") is False
    assert s.count(1) == 1
    assert s.has_stamp(1, "Sinking Day", 2027)


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("pass", name)
            except Exception as e:
                fails += 1
                print("FAIL", name, "-", e)
    print("\n%d failed" % fails)
    raise SystemExit(1 if fails else 0)
