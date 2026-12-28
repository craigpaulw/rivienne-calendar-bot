"""Reads the species and the encounter tables from the master Character Sheet. Read-only.

Only the Ranger and the Rancher need them: each names a Pokémon in /effect, and the Contest Bot
hands it over at /encounter, so the name has to be one the Contest Bot knows.
"""
import csv
import io
import time
import urllib.parse
import urllib.request

import logic

TTL = 21600         # seconds. The tables hardly ever change.


class Dex:
    """Cached. Falls back to the last good copy if a read fails."""

    def __init__(self, sheet_id):
        self.sheet_id = sheet_id
        self._cache, self._at = None, 0

    def _fetch(self, tab, cells):
        query = urllib.parse.urlencode({"tqx": "out:csv", "sheet": tab, "range": cells, "headers": "1"})
        url = f"https://docs.google.com/spreadsheets/d/{self.sheet_id}/gviz/tq?{query}"
        with urllib.request.urlopen(url, timeout=30) as r:
            rows = list(csv.DictReader(io.StringIO(r.read().decode("utf-8"))))
        if not rows or "Species" not in rows[0]:
            raise RuntimeError(f"No Species column on the {tab} tab.")
        return rows

    def get(self):
        """(every species but the Megas, {biome: its species})"""
        if self._cache is None or time.time() - self._at > TTL:
            try:
                tables = {}
                for r in self._fetch("Game Data", "AH4:AJ1004"):
                    if r["Species"] and r.get("Biome") in logic.SUBREGION:
                        tables.setdefault(r["Biome"], set()).add(r["Species"])
                names = sorted({r["Species"] for r in self._fetch("Pokémon Data", "A4:A1196")
                                if r["Species"] and "(Mega" not in r["Species"]})
                self._cache, self._at = (names, {b: sorted(s) for b, s in tables.items()}), time.time()
            except Exception:
                if self._cache is None:
                    raise
                self._at = time.time() - TTL + 60   # keep the old copy, retry in a minute
        return self._cache

    def choices(self, job):
        """[(what the player picks, the species, its biome or '')] for one Job."""
        names, tables = self.get()
        if job == "Rancher":
            return [(n, n, "") for n in names]
        return sorted((f"{n} in {logic.SUBREGION[b]}", n, b) for b, ns in tables.items() for n in ns)

    def find(self, job, text):
        """(the choice this names, or None; why not). A bare name will do if only one place has it."""
        low = " ".join(text.lower().split())
        rows = self.choices(job)
        hit = [r for r in rows if r[0].lower() == low] or [r for r in rows if r[1].lower() == low]
        if len(hit) == 1:
            return hit[0], ""
        if hit:
            return None, "It lives in more than one place, so pick the one you mean: " + ", ".join(
                f"**{r[0]}**" for r in hit) + "."
        return None, f"I don't know a Pokémon called **{text}**. Start typing under `what`, and pick it from the list."
