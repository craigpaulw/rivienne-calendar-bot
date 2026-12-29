"""Test helper: reads the bot's own source, so a test can prove no retired Job name is printed.
Comments and the RETIRED_JOBS and REPLACED_JOBS lists themselves are skipped."""
import io
import os
import re
import tokenize

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = ["bot.py", "jobs.py", "logic.py", "store.py", "content.py", "roster.py", "dex.py", "effects.py", "season.py"]


def _strings():
    for f in FILES:
        src = open(os.path.join(HERE, f), encoding="utf-8").read()
        src = re.sub(r"RETIRED_JOBS = \[.*?\]", "", src, flags=re.S)
        src = re.sub(r"REPLACED_JOBS = \{.*?\}", "", src, flags=re.S)
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.STRING:
                yield tok.string


def mentions(name):
    pat = re.compile(r"\b" + re.escape(name) + r"\b")
    return any(pat.search(s) for s in _strings())
