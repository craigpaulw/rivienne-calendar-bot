"""Reads PCE_Bot_Roster, which says which Trainer belongs to which Discord account.

Only what a profile needs. Nothing competitive is read from here: no Moves, no stats, no
Contest scores. Columns are found by their header text, so a new column can go anywhere.
"""
import csv
import io
import re
import time
import urllib.request
from dataclasses import dataclass

TTL = 900          # seconds
MAX_ROWS = 200


@dataclass
class Trainer:
    sheet_id: str = ""
    name: str = ""
    cls: str = ""
    archetype: str = ""
    level: str = ""
    discord_id: int = 0
    commitment: str = ""
    path: str = ""

    @property
    def committed(self) -> str:
        """What the class committed to, from 'Typecast - L1 - Type: Ice (Winter's Breath)':
        'Ice'. The last 'Label: value' part, without anything in brackets."""
        parts = re.findall(r":\s*([^:\-(]+)", self.commitment or "")
        return parts[-1].strip() if parts else ""

    @property
    def region(self) -> str:
        """The Homegrown's declared home region, from 'Homegrown - L1 - Region: Greenland'."""
        m = re.search(r"region\s*:\s*([A-Za-z]+)", self.commitment or "", re.I)
        return m.group(1).strip().title() if m else ""


def _cell(row, i):
    if i is None or i < 0 or i >= len(row):
        return ""
    return (row[i] or "").strip()


def parse(rows):
    """Finds the header row by its first cell, so the notes above it do not matter."""
    start, idx = None, {}
    for i, r in enumerate(rows):
        if _cell(r, 0).lower() == "sheet id":
            idx = {_cell(r, k).lower(): k for k in range(len(r)) if _cell(r, k)}
            start = i + 1
            break
    if start is None:
        raise RuntimeError("Could not find the roster header row (Sheet ID).")
    out = []
    for r in rows[start:start + MAX_ROWS]:
        if not _cell(r, 0):
            continue
        raw = _cell(r, idx.get("discord id", -1))
        found = re.findall(r"\d{15,}", raw)
        out.append(Trainer(
            sheet_id=_cell(r, 0),
            name=_cell(r, idx.get("trainer", 1)),
            cls=_cell(r, idx.get("class", 2)),
            archetype=_cell(r, idx.get("archetype", 3)),
            level=_cell(r, idx.get("class level", 4)),
            discord_id=int(found[0]) if found else 0,
            commitment=_cell(r, idx.get("commitment", -1)),
            path=_cell(r, idx.get("path", -1)),
        ))
    return out


class Roster:
    def __init__(self, sheet_id):
        self.sheet_id = sheet_id
        self._cache, self._at = None, 0

    def _fetch(self):
        # No gid: the roster has one tab, so the default export is the right one.
        url = f"https://docs.google.com/spreadsheets/d/{self.sheet_id}/export?format=csv"
        with urllib.request.urlopen(url, timeout=30) as r:
            data = r.read().decode("utf-8")
        if data.lstrip().lower().startswith("<"):
            raise RuntimeError("The roster is not shared as 'Anyone with the link: Viewer'.")
        return list(csv.reader(io.StringIO(data)))

    def get(self):
        if not self.sheet_id:
            raise RuntimeError("ROSTER_SHEET_ID is not set.")
        if self._cache is None or time.time() - self._at > TTL:
            try:
                self._cache = parse(self._fetch())
                self._at = time.time()
            except Exception:
                if self._cache is None:
                    raise
                self._at = time.time() - TTL + 60
        return self._cache

    def by_discord(self, user_id):
        for t in self.get():
            if t.discord_id == user_id:
                return t
        return None
