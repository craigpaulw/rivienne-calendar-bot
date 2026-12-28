"""The bot's little database. Nothing here needs hand maintenance."""
import glob
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS stamps(
  id INTEGER PRIMARY KEY, user_id INTEGER, kind TEXT, key TEXT, year INTEGER,
  label TEXT, ref TEXT, granted_at TEXT, UNIQUE(user_id, key, year));
CREATE TABLE IF NOT EXISTS claims(
  id INTEGER PRIMARY KEY, message_id INTEGER, thread_id INTEGER, claimant INTEGER,
  kind TEXT, key TEXT, year INTEGER, label TEXT, created_at TEXT,
  passed INTEGER DEFAULT 0, public INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS presses(
  claim_id INTEGER, user_id INTEGER, counts INTEGER, PRIMARY KEY(claim_id, user_id));
CREATE TABLE IF NOT EXISTS occasions(
  id INTEGER PRIMARY KEY, name TEXT, created_at TEXT, closes_at TEXT, created_by INTEGER);
CREATE TABLE IF NOT EXISTS scenes(
  thread_id INTEGER, key TEXT, year INTEGER, PRIMARY KEY(thread_id, key, year));
CREATE TABLE IF NOT EXISTS scene_players(
  thread_id INTEGER, user_id INTEGER, PRIMARY KEY(thread_id, user_id));
CREATE TABLE IF NOT EXISTS chronicle(
  key TEXT, year INTEGER, status TEXT, vote_close TEXT, winner_thread INTEGER,
  ask_message INTEGER, ask_deadline TEXT, line TEXT, PRIMARY KEY(key, year));
CREATE TABLE IF NOT EXISTS vote_posts(
  key TEXT, year INTEGER, thread_id INTEGER, channel_id INTEGER, message_id INTEGER);
CREATE TABLE IF NOT EXISTS bynames(
  user_id INTEGER, byname TEXT, awarded_at TEXT, PRIMARY KEY(user_id, byname));
CREATE TABLE IF NOT EXISTS entries(
  id INTEGER PRIMARY KEY, kind TEXT, text TEXT, author INTEGER, named TEXT, message_id INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS resets(
  user_id INTEGER, by_user INTEGER, stamps INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS retired(
  id INTEGER PRIMARY KEY, user_id INTEGER, name TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS job_choice(
  user_id INTEGER PRIMARY KEY, job TEXT, biome TEXT, chosen_at TEXT);
CREATE TABLE IF NOT EXISTS job_scenes(
  id INTEGER PRIMARY KEY, user_id INTEGER, job TEXT, partner_id INTEGER, week TEXT,
  thread_id INTEGER, shrine TEXT, at TEXT, legacy INTEGER DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS job_scenes_one_a_week ON job_scenes(user_id, week)
  WHERE legacy = 0;
CREATE TABLE IF NOT EXISTS job_claims(
  id INTEGER PRIMARY KEY, message_id INTEGER, thread_id INTEGER, claimant INTEGER,
  job TEXT, created_at TEXT, passed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS job_presses(
  claim_id INTEGER, user_id INTEGER, counts INTEGER, PRIMARY KEY(claim_id, user_id));
CREATE TABLE IF NOT EXISTS job_tells(
  user_id INTEGER, shrine TEXT, tell_id TEXT, rank INTEGER, at TEXT,
  PRIMARY KEY(user_id, shrine, tell_id));
CREATE TABLE IF NOT EXISTS rivalries(
  id INTEGER PRIMARY KEY, asker INTEGER, other INTEGER, status TEXT,
  created_at TEXT, closed_at TEXT, ended_by INTEGER);
CREATE TABLE IF NOT EXISTS rival_results(
  message_id INTEGER, winner INTEGER, loser INTEGER, draw INTEGER, at TEXT,
  UNIQUE(message_id, winner, loser));
CREATE TABLE IF NOT EXISTS keepsakes(
  message_id INTEGER, user_id INTEGER, emoji TEXT, item TEXT, judge TEXT,
  colour TEXT, at TEXT, UNIQUE(message_id, user_id, item, judge));
CREATE TABLE IF NOT EXISTS awards(
  message_id INTEGER, user_id INTEGER, award TEXT, at TEXT,
  UNIQUE(message_id, user_id, award));
CREATE TABLE IF NOT EXISTS debts(
  id INTEGER PRIMARY KEY, fixer INTEGER, debtor INTEGER, helped TEXT, status TEXT,
  handed_to INTEGER, channel_id INTEGER, message_id INTEGER, created_at TEXT, closed_at TEXT);
CREATE TABLE IF NOT EXISTS master_uses(
  id INTEGER PRIMARY KEY, user_id INTEGER, job TEXT, season INTEGER, target INTEGER,
  what TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS landmarks(
  id INTEGER PRIMARY KEY, name TEXT, region TEXT, what TEXT, proposer INTEGER,
  proposed_season INTEGER, stage TEXT, founded_season INTEGER DEFAULT 0,
  own_terms INTEGER DEFAULT 0, recorded INTEGER DEFAULT 0, epitaph INTEGER DEFAULT 0, at TEXT);
CREATE TABLE IF NOT EXISTS landmark_scenes(
  landmark_id INTEGER, thread_id INTEGER, setter INTEGER, witness INTEGER, kind TEXT,
  season INTEGER, at TEXT, PRIMARY KEY(landmark_id, thread_id));
CREATE TABLE IF NOT EXISTS landmark_claims(
  id INTEGER PRIMARY KEY, landmark_id INTEGER, thread_id INTEGER, claimant INTEGER,
  unmaking INTEGER DEFAULT 0, created_at TEXT, passed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS asks(
  id INTEGER PRIMARY KEY, what TEXT, author INTEGER, data TEXT, needs TEXT, agreed TEXT DEFAULT '',
  status TEXT DEFAULT 'open', at TEXT);
CREATE TABLE IF NOT EXISTS happenings(
  id INTEGER PRIMARY KEY, job TEXT, author INTEGER, title TEXT, body TEXT, region TEXT, season INTEGER,
  week TEXT, status TEXT, channel_id INTEGER, message_id INTEGER, data TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS joins(
  hid INTEGER, user_id INTEGER, role TEXT, data TEXT, at TEXT, PRIMARY KEY(hid, user_id, role));
CREATE TABLE IF NOT EXISTS marks(
  id INTEGER PRIMARY KEY, user_id INTEGER, hid INTEGER, text TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS hap_claims(
  id INTEGER PRIMARY KEY, hid INTEGER, user_id INTEGER, data TEXT, thread_id INTEGER, passed INTEGER DEFAULT 0,
  at TEXT);
CREATE TABLE IF NOT EXISTS landmark_agreed(
  landmark_id INTEGER, user_id INTEGER, PRIMARY KEY(landmark_id, user_id));
"""

# Columns added after the database was already live. CREATE TABLE IF NOT EXISTS will not add a
# column to a table that already exists, so these are applied by hand on every start.
ADDED_COLUMNS = [
    ("job_choice", "shrine", "TEXT"),
    ("job_scenes", "shrine", "TEXT"),
    ("job_claims", "shrine", "TEXT"),
    ("job_tells", "job", "TEXT"),
    ("job_tells", "text", "TEXT"),       # a tell the player wrote; empty for a listed one
    ("job_tells", "kind", "TEXT"),
]


# Jobs replaced on 28 December 2026. Scenes already counted carry over to the new Job.
REPLACED_JOBS = {"Coastguard": "Captain", "Officer": "Vigilante",
                 "Skywatcher": "Daredevil", "Nurse": "Matchmaker"}


def now_iso():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path):
        self.path = path
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self._rebuild_job_scenes()
        self.db.executescript(SCHEMA)
        self.db.commit()
        self._migrate()

    def _rebuild_job_scenes(self):
        """v5 keyed job_scenes on (user, Job, partner, week): one scene a week per partner.
        The rule is now one witnessed Job scene a week for the character, whichever Job, so
        the key is (user, week). A key cannot be changed with ALTER TABLE, so the old table is
        rebuilt, in one transaction, and no row is lost: the first scene of each week keeps
        the week, and any other scene already counted that week is kept as legacy, so
        progress a player has already earned stands."""
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(job_scenes)")}
        if not cols or "legacy" in cols:
            return
        has_shrine = "shrine" in cols
        with self.db:
            self.db.execute("ALTER TABLE job_scenes RENAME TO job_scenes_v5")
            self.db.execute(
                "CREATE TABLE job_scenes(id INTEGER PRIMARY KEY, user_id INTEGER, job TEXT, "
                "partner_id INTEGER, week TEXT, thread_id INTEGER, shrine TEXT, at TEXT, "
                "legacy INTEGER DEFAULT 0)")
            self.db.execute(
                "INSERT INTO job_scenes(user_id,job,partner_id,week,thread_id,shrine,at,legacy) "
                f"SELECT user_id,job,partner_id,week,thread_id,{'shrine' if has_shrine else "''"},"
                "at,1 FROM job_scenes_v5 ORDER BY at")
            self.db.execute(
                "UPDATE job_scenes SET legacy=0 WHERE id IN "
                "(SELECT MIN(id) FROM job_scenes GROUP BY user_id, week)")
            self.db.execute("DROP TABLE job_scenes_v5")

    def _migrate(self):
        for table, column, decl in ADDED_COLUMNS:
            cols = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}
            if column not in cols:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
        for old, new in REPLACED_JOBS.items():
            for table in ("job_choice", "job_scenes", "job_claims", "job_tells", "master_uses"):
                self.db.execute(f"UPDATE {table} SET job=? WHERE job=?", (new, old))
        self.db.commit()

    # meta
    def get(self, k, default=None):
        r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r["v"] if r else default

    def put(self, k, v):
        self.db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", (k, v))
        self.db.commit()

    def drop(self, k):
        self.db.execute("DELETE FROM meta WHERE k=?", (k,))
        self.db.commit()

    # stamps
    def has_stamp(self, user, key, year):
        return self.db.execute("SELECT 1 FROM stamps WHERE user_id=? AND key=? AND year=?",
                               (user, key, year)).fetchone() is not None

    def add_stamp(self, user, kind, key, year, label, ref=""):
        try:
            self.db.execute(
                "INSERT INTO stamps(user_id,kind,key,year,label,ref,granted_at) VALUES(?,?,?,?,?,?,?)",
                (user, kind, key, year, label, ref, now_iso()))
            self.db.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def count(self, user):
        return self.db.execute("SELECT COUNT(*) c FROM stamps WHERE user_id=?", (user,)).fetchone()["c"]

    def stamps(self, user):
        return self.db.execute("SELECT * FROM stamps WHERE user_id=? ORDER BY granted_at", (user,)).fetchall()

    def dated_set(self, user):
        return {(r["key"], r["year"]) for r in self.db.execute(
            "SELECT key,year FROM stamps WHERE user_id=? AND kind='dated'", (user,))}

    def standing_set(self, user):
        return {r["key"].split(":", 1)[1] for r in self.db.execute(
            "SELECT key FROM stamps WHERE user_id=? AND kind='standing'", (user,))}

    # claims
    def new_claim(self, thread_id, claimant, kind, key, year, label, public):
        cur = self.db.execute(
            "INSERT INTO claims(thread_id,claimant,kind,key,year,label,created_at,public) VALUES(?,?,?,?,?,?,?,?)",
            (thread_id, claimant, kind, key, year, label, now_iso(), 1 if public else 0))
        self.db.commit()
        return cur.lastrowid

    def set_claim_message(self, cid, mid):
        self.db.execute("UPDATE claims SET message_id=? WHERE id=?", (mid, cid))
        self.db.commit()

    def claim(self, cid):
        return self.db.execute("SELECT * FROM claims WHERE id=?", (cid,)).fetchone()

    def open_claim(self, thread_id, claimant, key, year, max_age_days):
        cutoff = datetime.now(timezone.utc).timestamp() - max_age_days * 86400
        for r in self.db.execute(
                "SELECT * FROM claims WHERE thread_id=? AND claimant=? AND key=? AND year=? AND passed=0",
                (thread_id, claimant, key, year)):
            if datetime.fromisoformat(r["created_at"]).timestamp() >= cutoff:
                return r
        return None

    def mark_passed(self, cid):
        self.db.execute("UPDATE claims SET passed=1 WHERE id=?", (cid,))
        self.db.commit()

    def add_press(self, cid, user, counts):
        try:
            self.db.execute("INSERT INTO presses(claim_id,user_id,counts) VALUES(?,?,?)", (cid, user, 1 if counts else 0))
            self.db.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def presses(self, cid):
        return [(r["user_id"], bool(r["counts"])) for r in
                self.db.execute("SELECT user_id,counts FROM presses WHERE claim_id=?", (cid,))]

    # scenes
    def add_scene(self, thread_id, key, year):
        self.db.execute("INSERT OR IGNORE INTO scenes(thread_id,key,year) VALUES(?,?,?)", (thread_id, key, year))
        self.db.commit()

    def add_scene_player(self, thread_id, user):
        self.db.execute("INSERT OR IGNORE INTO scene_players(thread_id,user_id) VALUES(?,?)", (thread_id, user))
        self.db.commit()

    def scenes_for(self, key, year):
        return [r["thread_id"] for r in self.db.execute(
            "SELECT thread_id FROM scenes WHERE key=? AND year=? ORDER BY rowid", (key, year))]

    def scene_players(self, thread_id):
        return [r["user_id"] for r in self.db.execute(
            "SELECT user_id FROM scene_players WHERE thread_id=?", (thread_id,))]

    # occasions
    def add_occasion(self, name, closes_at, by):
        cur = self.db.execute("INSERT INTO occasions(name,created_at,closes_at,created_by) VALUES(?,?,?,?)",
                              (name, now_iso(), closes_at, by))
        self.db.commit()
        return cur.lastrowid

    def occasions(self):
        return self.db.execute("SELECT * FROM occasions ORDER BY id").fetchall()

    # chronicle
    def chron(self, key, year):
        return self.db.execute("SELECT * FROM chronicle WHERE key=? AND year=?", (key, year)).fetchone()

    def chron_set(self, key, year, **fields):
        if not self.chron(key, year):
            self.db.execute("INSERT INTO chronicle(key,year,status) VALUES(?,?,?)", (key, year, fields.get("status", "new")))
        for k, v in fields.items():
            self.db.execute(f"UPDATE chronicle SET {k}=? WHERE key=? AND year=?", (v, key, year))
        self.db.commit()

    def chron_by_ask(self, message_id):
        return self.db.execute("SELECT * FROM chronicle WHERE ask_message=? AND status='asking'", (message_id,)).fetchone()

    def add_vote_post(self, key, year, thread_id, channel_id, message_id):
        self.db.execute("INSERT INTO vote_posts VALUES(?,?,?,?,?)", (key, year, thread_id, channel_id, message_id))
        self.db.commit()

    def vote_posts(self, key, year):
        return self.db.execute("SELECT * FROM vote_posts WHERE key=? AND year=?", (key, year)).fetchall()

    # Chronicle entries (every entry ever posted is kept here)
    def add_entry(self, kind, text, author, named, message_id):
        self.db.execute("INSERT INTO entries(kind,text,author,named,message_id,at) VALUES(?,?,?,?,?,?)",
                        (kind, text, author, ",".join(str(n) for n in named), message_id, now_iso()))
        self.db.commit()

    # bynames
    def has_byname(self, user, byname):
        return self.db.execute("SELECT 1 FROM bynames WHERE user_id=? AND byname=?", (user, byname)).fetchone() is not None

    def add_byname(self, user, byname):
        self.db.execute("INSERT OR IGNORE INTO bynames VALUES(?,?,?)", (user, byname, now_iso()))
        self.db.commit()

    def bynames(self, user):
        return [r["byname"] for r in self.db.execute("SELECT byname FROM bynames WHERE user_id=? ORDER BY awarded_at", (user,))]

    # ---------- Jobs ----------

    def set_job(self, user, job, biome="", shrine=""):
        self.db.execute(
            "INSERT OR REPLACE INTO job_choice(user_id,job,biome,shrine,chosen_at) VALUES(?,?,?,?,?)",
            (user, job, biome or "", shrine or "", now_iso()))
        self.db.commit()

    def set_shrine(self, user, shrine):
        self.db.execute("UPDATE job_choice SET shrine=? WHERE user_id=?", (shrine or "", user))
        self.db.commit()

    def job_choice(self, user):
        return self.db.execute("SELECT * FROM job_choice WHERE user_id=?", (user,)).fetchone()

    def clear_job(self, user):
        self.db.execute("DELETE FROM job_choice WHERE user_id=?", (user,))
        self.db.commit()

    def job_scene_count(self, user, job, shrine=None):
        """Witnessed Job scenes in this Job. One scene thread is one scene, however many
        players witnessed it. Pass shrine to count only the scenes credited to one shrine."""
        q = "SELECT COUNT(DISTINCT thread_id) c FROM job_scenes WHERE user_id=? AND job=?"
        args = [user, job]
        if shrine is not None:
            q += " AND shrine=?"
            args.append(shrine)
        return self.db.execute(q, args).fetchone()["c"]

    def week_used(self, user, week):
        """The Job scene this character already counted this week, or None."""
        return self.db.execute(
            "SELECT * FROM job_scenes WHERE user_id=? AND week=? AND legacy=0",
            (user, week)).fetchone()

    def thread_counted(self, user, thread_id):
        return self.db.execute(
            "SELECT 1 FROM job_scenes WHERE user_id=? AND thread_id=?",
            (user, thread_id)).fetchone() is not None

    def add_job_scene(self, user, job, partner, week, thread_id, shrine=""):
        """True if the character's week was free, False if it already counted a Job scene.

        One witnessed Job scene a week for the character, whichever Job it counts towards and
        whoever witnessed it. The shrine is deliberately not part of the key either, so a
        Warden who switches shrine mid-week cannot count twice. The partner, Job and shrine
        are still recorded, for showing progress and crediting the right track."""
        try:
            self.db.execute(
                "INSERT INTO job_scenes(user_id,job,partner_id,week,thread_id,shrine,at) "
                "VALUES(?,?,?,?,?,?,?)",
                (user, job, partner, week, thread_id, shrine or "", now_iso()))
            self.db.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def shrine_history(self, user, job):
        """Scenes per shrine, so a Warden's other tracks keep their rank."""
        return {r["shrine"]: r["c"] for r in self.db.execute(
            f"SELECT shrine, COUNT(DISTINCT thread_id) c FROM job_scenes WHERE user_id=? AND job=? "
            f"AND shrine IS NOT NULL AND shrine != '' GROUP BY shrine", (user, job))}

    # tells
    def add_tell(self, user, shrine, tell_id, rank, job=""):
        """A tell, for good. shrine is set for a Shrinewarden tell, job for any other Job's."""
        try:
            self.db.execute(
                "INSERT INTO job_tells(user_id,shrine,tell_id,rank,at,job) VALUES(?,?,?,?,?,?)",
                (user, shrine or "", tell_id, rank, now_iso(), job or ""))
            self.db.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def add_own_tell(self, user, shrine, text, kind, rank, job=""):
        """A tell the player wrote. It is not on the sheet, so its words are kept here, under an
        id no listed tell can have."""
        self.db.execute(
            "INSERT INTO job_tells(user_id,shrine,tell_id,rank,at,job,text,kind) VALUES(?,?,?,?,?,?,?,?)",
            (user, shrine or "", f"own:{uuid.uuid4().hex}", rank, now_iso(), job or "", text, kind))
        self.db.commit()

    def tells(self, user, shrine=None, job=None):
        q = "SELECT * FROM job_tells WHERE user_id=?"
        args = [user]
        if shrine is not None:
            q += " AND shrine=?"
            args.append(shrine)
        if job is not None:
            q += " AND job=?"
            args.append(job)
        return self.db.execute(q + " ORDER BY at", args).fetchall()

    def job_history(self, user):
        """Every Job this Trainer has scenes in, so progress in a Job they left is kept."""
        return self.db.execute(
            "SELECT job, COUNT(DISTINCT thread_id) scenes "
            "FROM job_scenes WHERE user_id=? GROUP BY job ORDER BY job", (user,)).fetchall()

    def new_job_claim(self, thread_id, claimant, job, shrine=""):
        """The shrine is captured on the claim, not read when somebody presses: a Warden who
        switches shrine while a claim is open must not have the scene credited to the new one."""
        cur = self.db.execute(
            "INSERT INTO job_claims(thread_id,claimant,job,shrine,created_at) VALUES(?,?,?,?,?)",
            (thread_id, claimant, job, shrine or "", now_iso()))
        self.db.commit()
        return cur.lastrowid

    def job_claim(self, cid):
        return self.db.execute("SELECT * FROM job_claims WHERE id=?", (cid,)).fetchone()

    def set_job_claim_message(self, cid, mid):
        self.db.execute("UPDATE job_claims SET message_id=? WHERE id=?", (mid, cid))
        self.db.commit()

    def open_job_claim(self, thread_id, claimant, job, max_age_days):
        cutoff = datetime.now(timezone.utc).timestamp() - max_age_days * 86400
        for r in self.db.execute(
                "SELECT * FROM job_claims WHERE thread_id=? AND claimant=? AND job=? AND passed=0",
                (thread_id, claimant, job)):
            if datetime.fromisoformat(r["created_at"]).timestamp() >= cutoff:
                return r
        return None

    def mark_job_passed(self, cid):
        self.db.execute("UPDATE job_claims SET passed=1 WHERE id=?", (cid,))
        self.db.commit()

    def add_job_press(self, cid, user, counts):
        try:
            self.db.execute("INSERT INTO job_presses(claim_id,user_id,counts) VALUES(?,?,?)",
                            (cid, user, 1 if counts else 0))
            self.db.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def job_presses(self, cid):
        return [(r["user_id"], bool(r["counts"])) for r in
                self.db.execute("SELECT user_id,counts FROM job_presses WHERE claim_id=?", (cid,))]

    # Rivals: mutual, declared by one Trainer and accepted by the other (Handbook, Rivals).
    # status: asked -> rivals, or declined / withdrawn / ended.
    def rivalry_between(self, a, b, statuses=("asked", "rivals")):
        marks = ",".join("?" * len(statuses))
        return self.db.execute(
            f"SELECT * FROM rivalries WHERE status IN ({marks}) AND "
            "((asker=? AND other=?) OR (asker=? AND other=?)) ORDER BY id DESC",
            (*statuses, a, b, b, a)).fetchone()

    def ask_rivalry(self, asker, other):
        cur = self.db.execute(
            "INSERT INTO rivalries(asker,other,status,created_at) VALUES(?,?,?,?)",
            (asker, other, "asked", now_iso()))
        self.db.commit()
        return cur.lastrowid

    def rivalry(self, rid):
        return self.db.execute("SELECT * FROM rivalries WHERE id=?", (rid,)).fetchone()

    def set_rivalry(self, rid, status, by=None):
        closed = None if status == "rivals" else now_iso()
        self.db.execute("UPDATE rivalries SET status=?, closed_at=?, ended_by=? WHERE id=?",
                        (status, closed, by, rid))
        self.db.commit()

    def restore_rivalry(self, a, b):
        """A Rivalry read back from its Board announcement, only when this
        pair has no Rivalry on record at all (a lost database). True if added."""
        if self.db.execute(
                "SELECT 1 FROM rivalries WHERE (asker=? AND other=?) OR (asker=? AND other=?)",
                (a, b, b, a)).fetchone():
            return False
        self.db.execute(
            "INSERT INTO rivalries(asker,other,status,created_at) VALUES(?,?,?,?)",
            (a, b, "rivals", now_iso()))
        self.db.commit()
        return True

    def all_rivalries(self):
        return [(r["asker"], r["other"]) for r in self.db.execute(
            "SELECT asker, other FROM rivalries WHERE status='rivals' ORDER BY id")]

    def rivals_of(self, user):
        """Everyone this Trainer is Rivals with now, oldest first."""
        rows = self.db.execute(
            "SELECT * FROM rivalries WHERE status='rivals' AND (asker=? OR other=?) ORDER BY id",
            (user, user)).fetchall()
        return [r["other"] if r["asker"] == user else r["asker"] for r in rows]

    def past_rivals(self, user):
        """The Rivalries this Trainer still had when one of the two retired."""
        return self.db.execute(
            "SELECT * FROM rivalries WHERE status='retired' AND (asker=? OR other=?) ORDER BY id",
            (user, user)).fetchall()

    def rivalry_rows(self, user):
        """This Trainer's live Rivalries and open requests, oldest first."""
        return self.db.execute(
            "SELECT * FROM rivalries WHERE status IN ('rivals','asked') AND (asker=? OR other=?) "
            "ORDER BY id", (user, user)).fetchall()

    def add_rival_result(self, message_id, winner, loser, draw=False):
        """One head-to-head result from the Contest Bot's post. Counted once per post."""
        self.db.execute(
            "INSERT OR IGNORE INTO rival_results(message_id,winner,loser,draw,at) "
            "VALUES(?,?,?,?,?)", (message_id, winner, loser, int(bool(draw)), now_iso()))
        self.db.commit()

    def rival_record(self, me, them):
        """(wins, losses, draws) for me against them, across every Rivalry they have had."""
        wins = losses = draws = 0
        for r in self.db.execute(
                "SELECT * FROM rival_results WHERE (winner=? AND loser=?) OR (winner=? AND loser=?)",
                (me, them, them, me)):
            if r["draw"]:
                draws += 1
            elif r["winner"] == me:
                wins += 1
            else:
                losses += 1
        return wins, losses, draws

    def add_award(self, message_id, user, award):
        """One award from the Contest Bot's post. Counted once per post."""
        self.db.execute(
            "INSERT OR IGNORE INTO awards(message_id,user_id,award,at) VALUES(?,?,?,?)",
            (message_id, user, award, now_iso()))
        self.db.commit()

    def award_counts(self, user):
        """[(award, times won)], most won first."""
        return [(r["award"], r["n"]) for r in self.db.execute(
            "SELECT award, COUNT(*) AS n FROM awards WHERE user_id=? GROUP BY award "
            "ORDER BY n DESC, award", (user,))]

    def add_keepsake(self, message_id, user, emoji, item, judge, colour):
        """One Keepsake from the Contest Bot's post. Counted once per post."""
        self.db.execute(
            "INSERT OR IGNORE INTO keepsakes(message_id,user_id,emoji,item,judge,colour,at) "
            "VALUES(?,?,?,?,?,?,?)", (message_id, user, emoji, item, judge, colour, now_iso()))
        self.db.commit()

    def keepsakes_of(self, user):
        """[(emoji, item, judge, [(colour, times)])], one per Keepsake, oldest
        first; colours in the order first won."""
        rows = self.db.execute(
            "SELECT emoji, item, judge, colour FROM keepsakes WHERE user_id=? "
            "ORDER BY at, rowid", (user,)).fetchall()
        out = {}
        for r in rows:
            key = (r["item"], r["judge"])
            if key not in out:
                out[key] = [r["emoji"], r["item"], r["judge"], {}]
            out[key][3][r["colour"]] = out[key][3].get(r["colour"], 0) + 1
        return [(e, i, j, list(c.items())) for e, i, j, c in out.values()]

    def keepsake_judges(self):
        return [r["judge"] for r in self.db.execute(
            "SELECT DISTINCT judge FROM keepsakes ORDER BY judge")]

    def keepsake_holders(self, judge):
        """[user ids] holding a Keepsake from this Judge, most first."""
        return [r["user_id"] for r in self.db.execute(
            "SELECT user_id, COUNT(*) AS n FROM keepsakes WHERE judge=? "
            "GROUP BY user_id ORDER BY n DESC, user_id", (judge,))]

    # Fixer debts, posted to the Board
    def add_debt(self, fixer, debtor, helped):
        cur = self.db.execute(
            "INSERT INTO debts(fixer,debtor,helped,status,created_at) VALUES(?,?,?,?,?)",
            (fixer, debtor, helped, "owed", now_iso()))
        self.db.commit()
        return cur.lastrowid

    def set_debt_message(self, did, channel_id, message_id):
        self.db.execute("UPDATE debts SET channel_id=?, message_id=? WHERE id=?",
                        (channel_id, message_id, did))
        self.db.commit()

    def debt(self, did):
        return self.db.execute("SELECT * FROM debts WHERE id=?", (did,)).fetchone()

    def close_debt(self, did, status, handed_to=None):
        self.db.execute("UPDATE debts SET status=?, handed_to=?, closed_at=? WHERE id=?",
                        (status, handed_to, now_iso(), did))
        self.db.commit()

    def hand_on_debt(self, did, new_holder):
        """The Fixer repays someone by handing on a debt owed to them: the new holder is the
        one now owed, and the debt stays open."""
        self.db.execute("UPDATE debts SET handed_to=? WHERE id=?", (new_holder, did))
        self.db.commit()

    def debts_held(self, user):
        """Open debts owed to this player: ones they brokered and still hold, and ones handed
        on to them."""
        return self.db.execute(
            "SELECT * FROM debts WHERE status='owed' AND "
            "((fixer=? AND handed_to IS NULL) OR handed_to=?) ORDER BY id", (user, user)).fetchall()

    def open_debts(self):
        return self.db.execute("SELECT * FROM debts WHERE status='owed' ORDER BY id").fetchall()

    def debts_owed_by(self, user):
        return self.db.execute(
            "SELECT * FROM debts WHERE status='owed' AND debtor=? ORDER BY id", (user,)).fetchall()

    # Master effects: one row for each use, so the once-a-Season and once-ever limits hold
    def add_master_use(self, user, job, season, target=None, what=""):
        self.db.execute(
            "INSERT INTO master_uses(user_id,job,season,target,what,at) VALUES(?,?,?,?,?,?)",
            (user, job, season, target, what, now_iso()))
        self.db.commit()

    def master_uses(self, user=None, job=None, season=None, target=None):
        q, args = "SELECT * FROM master_uses WHERE 1=1", []
        for col, v in (("user_id", user), ("job", job), ("season", season), ("target", target)):
            if v is not None:
                q += f" AND {col}=?"
                args.append(v)
        return self.db.execute(q + " ORDER BY id", args).fetchall()

    # Agreements: something that names other players waits here until each has agreed
    def add_ask(self, what, author, data, needs):
        cur = self.db.execute(
            "INSERT INTO asks(what,author,data,needs,at) VALUES(?,?,?,?,?)",
            (what, author, json.dumps(data), ",".join(str(n) for n in needs), now_iso()))
        self.db.commit()
        return cur.lastrowid

    def ask(self, aid):
        """The ask as a dict, with its data and its lists of players unpacked. None if unknown."""
        r = self.db.execute("SELECT * FROM asks WHERE id=?", (aid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["data"] = json.loads(d["data"])
        for k in ("needs", "agreed"):
            d[k] = [int(x) for x in d[k].split(",") if x]
        return d

    def agree_ask(self, aid, user):
        agreed = self.ask(aid)["agreed"]
        if user not in agreed:
            self.db.execute("UPDATE asks SET agreed=? WHERE id=?",
                            (",".join(str(n) for n in agreed + [user]), aid))
            self.db.commit()

    def close_ask(self, aid, status):
        """True for the one caller that closes it, so two presses can't both act on it."""
        cur = self.db.execute("UPDATE asks SET status=? WHERE id=? AND status='open'", (status, aid))
        self.db.commit()
        return cur.rowcount == 1

    # Happenings: the Master effects that others join (effects.py)
    @staticmethod
    def _open(row):
        return {**dict(row), "data": json.loads(row["data"] or "{}")} if row else None

    def add_hap(self, job, author, title, body, region, season, week, status, data):
        cur = self.db.execute(
            "INSERT INTO happenings(job,author,title,body,region,season,week,status,data,at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (job, author, title, body, region, season, week, status, json.dumps(data), now_iso()))
        self.db.commit()
        return cur.lastrowid

    def hap(self, hid):
        return self._open(self.db.execute("SELECT * FROM happenings WHERE id=?", (hid,)).fetchone())

    def set_hap(self, hid, **fields):
        if "data" in fields:
            fields["data"] = json.dumps(fields["data"])
        self.db.execute(f"UPDATE happenings SET {','.join(k + '=?' for k in fields)} WHERE id=?",
                        (*fields.values(), hid))
        self.db.commit()

    def drop_hap(self, hid):
        """One that never went ahead."""
        self.db.execute("DELETE FROM happenings WHERE id=?", (hid,))
        self.db.commit()

    def haps(self, job=None, author=None, status=None):
        q, args = "SELECT * FROM happenings WHERE 1=1", []
        for col, v in (("job", job), ("author", author), ("status", status)):
            if v is not None:
                q += f" AND {col}=?"
                args.append(v)
        return [self._open(r) for r in self.db.execute(q + " ORDER BY id", args).fetchall()]

    def hap_in_week(self, week):
        return self._open(self.db.execute("SELECT * FROM happenings WHERE week=?", (week,)).fetchone())

    def join(self, hid, user, role, data=None):
        """False when they are already in."""
        cur = self.db.execute("INSERT OR IGNORE INTO joins VALUES(?,?,?,?,?)",
                              (hid, user, role, json.dumps(data or {}), now_iso()))
        self.db.commit()
        return cur.rowcount == 1

    def set_join(self, hid, user, role, data):
        """Adds to what is kept about one player, and puts them in if they are not yet."""
        if not self.join(hid, user, role, data):
            had = json.loads(self.db.execute("SELECT data FROM joins WHERE hid=? AND user_id=? AND role=?",
                                             (hid, user, role)).fetchone()["data"])
            self.db.execute("UPDATE joins SET data=? WHERE hid=? AND user_id=? AND role=?",
                            (json.dumps({**had, **data}), hid, user, role))
            self.db.commit()

    def unjoin(self, hid, user, role):
        self.db.execute("DELETE FROM joins WHERE hid=? AND user_id=? AND role=?", (hid, user, role))
        self.db.commit()

    def joined(self, hid, role):
        return [self._open(r) for r in self.db.execute(
            "SELECT * FROM joins WHERE hid=? AND role=? ORDER BY rowid", (hid, role)).fetchall()]

    def joined_like(self, hid, start):
        return [self._open(r) for r in self.db.execute(
            "SELECT * FROM joins WHERE hid=? AND substr(role,1,?)=? ORDER BY rowid",
            (hid, len(start), start)).fetchall()]

    def add_mark(self, user, hid, text):
        self.db.execute("INSERT INTO marks(user_id,hid,text,at) VALUES(?,?,?,?)", (user, hid, text, now_iso()))
        self.db.commit()

    def marks(self, user):
        """What this Trainer kept from other Trainers' Master effects, newest first."""
        return [r["text"] for r in self.db.execute(
            "SELECT text FROM marks WHERE user_id=? ORDER BY id DESC", (user,))]

    def add_hap_claim(self, hid, user, data, thread):
        cur = self.db.execute("INSERT INTO hap_claims(hid,user_id,data,thread_id,at) VALUES(?,?,?,?,?)",
                              (hid, user, json.dumps(data), thread, now_iso()))
        self.db.commit()
        return cur.lastrowid

    def hap_claim(self, cid):
        return self._open(self.db.execute("SELECT * FROM hap_claims WHERE id=?", (cid,)).fetchone())

    def pass_hap_claim(self, cid):
        """True for the one press that settles it."""
        cur = self.db.execute("UPDATE hap_claims SET passed=1 WHERE id=? AND passed=0", (cid,))
        self.db.commit()
        return cur.rowcount == 1

    def scenes_shared(self, a, b):
        """How many scene threads these two have both been counted in."""
        both = {r["thread_id"] for r in self.db.execute(
            "SELECT x.thread_id FROM scene_players x JOIN scene_players y ON x.thread_id=y.thread_id "
            "WHERE x.user_id=? AND y.user_id=?", (a, b))}
        both |= {r["thread_id"] for r in self.db.execute(
            "SELECT thread_id FROM job_scenes WHERE (user_id=? AND partner_id=?) OR (user_id=? AND partner_id=?)",
            (a, b, b, a))}
        return len(both)

    # Landmarks
    def add_landmark(self, name, region, what, proposer, season, stage, own_terms=False):
        cur = self.db.execute(
            "INSERT INTO landmarks(name,region,what,proposer,proposed_season,stage,"
            "founded_season,own_terms,recorded,at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (name, region, what, proposer, season, stage, season if own_terms else 0,
             int(own_terms), int(own_terms), now_iso()))
        self.db.commit()
        return cur.lastrowid

    def landmark(self, lid):
        return self.db.execute("SELECT * FROM landmarks WHERE id=?", (lid,)).fetchone()

    def landmark_named(self, name):
        """The live Landmark with this name. A forgotten one gives its name up."""
        return self.db.execute(
            "SELECT * FROM landmarks WHERE LOWER(name)=LOWER(?) "
            "ORDER BY stage='forgotten', id DESC", ((name or "").strip(),)).fetchone()

    def landmarks(self):
        return self.db.execute("SELECT * FROM landmarks ORDER BY id").fetchall()

    def set_landmark(self, lid, **fields):
        for k, v in fields.items():
            self.db.execute(f"UPDATE landmarks SET {k}=? WHERE id=?", (v, lid))
        self.db.commit()

    def founders(self, lid):
        return [r["setter"] for r in self.db.execute(
            "SELECT setter FROM landmark_scenes WHERE landmark_id=? AND kind='founding' "
            "ORDER BY at", (lid,))]

    def add_landmark_scene(self, lid, thread_id, setter, witness, kind, season):
        """False when this thread has already counted for this Landmark."""
        try:
            self.db.execute(
                "INSERT INTO landmark_scenes VALUES(?,?,?,?,?,?,?)",
                (lid, thread_id, setter, witness, kind, season, now_iso()))
            self.db.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def landmark_scene_count(self, lid, season=None, kind=None):
        q, args = "SELECT COUNT(*) c FROM landmark_scenes WHERE landmark_id=?", [lid]
        for col, v in (("season", season), ("kind", kind)):
            if v is not None:
                q += f" AND {col}=?"
                args.append(v)
        return self.db.execute(q, args).fetchone()["c"]

    def landmark_thread_counted(self, lid, thread_id):
        return self.db.execute(
            "SELECT 1 FROM landmark_scenes WHERE landmark_id=? AND thread_id=?",
            (lid, thread_id)).fetchone() is not None

    def landmark_effort(self, user, season):
        """What this Trainer has already put their one Landmark of the Season into: the row
        they proposed, or somebody else's that they set a founding scene at. None if free."""
        return self.db.execute(
            "SELECT * FROM landmarks WHERE proposer=? AND proposed_season=? AND own_terms=0",
            (user, season)).fetchone() or self.db.execute(
            "SELECT l.* FROM landmarks l JOIN landmark_scenes s ON s.landmark_id=l.id "
            "WHERE s.setter=? AND s.season=? AND s.kind='founding' AND l.proposer != ?",
            (user, season, user)).fetchone()

    def new_landmark_claim(self, lid, thread_id, claimant, unmaking=False):
        cur = self.db.execute(
            "INSERT INTO landmark_claims(landmark_id,thread_id,claimant,unmaking,created_at) "
            "VALUES(?,?,?,?,?)", (lid, thread_id, claimant, int(unmaking), now_iso()))
        self.db.commit()
        return cur.lastrowid

    def landmark_claim(self, cid):
        return self.db.execute("SELECT * FROM landmark_claims WHERE id=?", (cid,)).fetchone()

    def pass_landmark_claim(self, cid):
        self.db.execute("UPDATE landmark_claims SET passed=1 WHERE id=?", (cid,))
        self.db.commit()

    def agree_unmaking(self, lid, user):
        self.db.execute("INSERT OR IGNORE INTO landmark_agreed VALUES(?,?)", (lid, user))
        self.db.commit()

    def agreed_unmaking(self, lid):
        return {r["user_id"] for r in self.db.execute(
            "SELECT user_id FROM landmark_agreed WHERE landmark_id=?", (lid,))}

    # Retired Trainers. A player's record is kept under their Discord ID, which is never
    # negative, so a retired Trainer's record moves to minus their number in `retired`. Every
    # lookup by player then works for them too, and the player's next Trainer starts clean.
    def retired(self, user):
        """The retired Trainer behind a negative id, or None."""
        return self.db.execute("SELECT * FROM retired WHERE id=?", (-user,)).fetchone()

    def retired_all(self):
        return self.db.execute("SELECT * FROM retired ORDER BY id DESC").fetchall()

    def owner_at(self, user, message_id):
        """Whose record a Board post about this player belongs to: the Trainer they played when
        it was posted. The Board is read again at every start, so old posts must not reach the
        player's next Trainer. A Discord message id holds the time it was sent."""
        sent = datetime.fromtimestamp(((message_id >> 22) + 1420070400000) / 1000, timezone.utc)
        for r in self.db.execute("SELECT id, at FROM retired WHERE user_id=? ORDER BY id", (user,)):
            if sent <= datetime.fromisoformat(r["at"]):
                return -r["id"]
        return user

    def reset_user(self, user, by, name=""):
        """Retire this player's Trainer: keep their record under their own name, and leave the
        player with none. Returns how many Stamps they had."""
        n = self.count(user)
        d = self.db
        with d:
            old = -d.execute("INSERT INTO retired(user_id,name,at) VALUES(?,?,?)",
                             (user, name or "A retired Trainer", now_iso())).lastrowid
            for table, col in (("stamps", "user_id"), ("bynames", "user_id"), ("awards", "user_id"),
                               ("keepsakes", "user_id"), ("job_choice", "user_id"),
                               ("job_scenes", "user_id"), ("job_tells", "user_id"),
                               ("rival_results", "winner"), ("rival_results", "loser"),
                               # Their next Trainer earns Master effects afresh and was never in
                               # these works of art. The halls still show both.
                               ("master_uses", "user_id"), ("master_uses", "target"),
                               ("happenings", "author"),
                               ("joins", "user_id"), ("marks", "user_id")):
                d.execute(f"UPDATE {table} SET {col}=? WHERE {col}=?", (old, user))
            d.execute("UPDATE rivalries SET status=CASE status WHEN 'rivals' THEN 'retired' ELSE 'withdrawn' END, "
                      "closed_at=?, ended_by=? WHERE status IN ('rivals','asked') AND (asker=? OR other=?)",
                      (now_iso(), user, user, user))
            d.execute("UPDATE rivalries SET asker=? WHERE asker=?", (old, user))
            d.execute("UPDATE rivalries SET other=? WHERE other=?", (old, user))
            d.execute("DELETE FROM presses WHERE user_id=?", (user,))
            d.execute("DELETE FROM scene_players WHERE user_id=?", (user,))
            d.execute("DELETE FROM claims WHERE claimant=? AND passed=0", (user,))
            d.execute("DELETE FROM meta WHERE k=?", (f"rung:{user}",))
            d.execute("DELETE FROM job_presses WHERE user_id=?", (user,))
            d.execute("DELETE FROM job_claims WHERE claimant=? AND passed=0", (user,))
            d.execute("DELETE FROM meta WHERE k LIKE ?", (f"jobrank:{user}:%",))
            d.execute("DELETE FROM meta WHERE k=?", (f"wayshrine:{user}",))
            d.execute("DELETE FROM landmark_claims WHERE claimant=? AND passed=0", (user,))
            d.execute("DELETE FROM asks WHERE author=? AND status='open'", (user,))
            d.execute("DELETE FROM hap_claims WHERE user_id=? AND passed=0", (user,))
            d.execute("INSERT INTO resets VALUES(?,?,?,?)", (user, by, n, now_iso()))
        return n

    # weekly backup, keeps the last 8
    def backup(self, folder):
        os.makedirs(folder, exist_ok=True)
        dest = os.path.join(folder, "stamps-" + datetime.now().strftime("%Y%m%d") + ".db")
        out = sqlite3.connect(dest)
        self.db.backup(out)
        out.close()
        for old in sorted(glob.glob(os.path.join(folder, "stamps-*.db")))[:-8]:
            os.remove(old)
        return dest
