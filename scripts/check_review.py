#!/usr/bin/env python3
"""Check the value tokens of prreview review files against the schema.

Usage: check_review.py <review file or audit-log.md>...

We run this on every review file the skill writes, before the summary prints.
A reviewer that reads a round-1 file in the older spellings tends to copy its
tokens, and nothing else would catch that in a real review session. The schema
holds the allowed values, so we read them from it and keep one definition of a
valid token. The Counts form and the Tests row have no schema constraint, so we
take those two forms from the record grammar in references/review-file-template.md.

A review quotes older records verbatim in fenced blocks, so we skip fenced lines.
A fence closes only with its own character, at least its own length, and nothing
after it, as CommonMark reads it. So a quoted fence line of another kind stays content.
A backtick fence's info string holds no backtick, so a wrapped line that starts with a
code span opens no fence. A fence inside a list item ends when its item ends, at the
first line indented less than the item's content column, as CommonMark reads it, even
when no closing fence line follows. We keep the content column of every item that still
holds the current line, so a nested item does not drop the outer one. A lazy line, an
unindented line that continues the paragraph above it, stays in its item too. When 5 or
more spaces follow a marker, or the marker line holds no text, the content column sits
one space past the marker.
Given an audit-log.md, we check only its last "## Review findings" section, the
pointer this round appended. The log's earlier sections stay on record as written.

Prints one line per violation and exits 1, or prints nothing and exits 0.
"""
import json
import os
import re
import sys

SCHEMA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "schemas", "pr-review.schema.json")
FIELD = re.compile(r"^\s*[-*+]\s+\*\*([^*]+?):\*\*\s*(.*)$")
LEDGER = re.compile(r"^\s*[-*+]\s+\*\*PR-[A-Z]+-\d+\s+CLOSED\s+\d{4}-\d{2}-\d{2}\s*→\s*(\S+?)\.?\*\*")
COUNTS = re.compile(r"^MUST \d+ / SHOULD \d+ / QUESTION \d+ / NIT \d+")
NONE = ("", "—", "-")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
POINTER = "## Review findings"
ITEM = re.compile(r"^(\s*)([-*+]|\d+[.)])(\s+)")


def indent(line):
    return len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())


def rules(schema_path=SCHEMA):
    with open(schema_path, encoding="utf8") as f:
        s = json.load(f)
    target = s["properties"]["target"]["properties"]
    d = s["$defs"]
    return {
        "schema": s["properties"]["schema"]["const"],
        "basis": re.compile(d["basisLine"]["pattern"]),
        "confidence": d["confidence"]["enum"],
        "record_source": target["record_source"]["enum"],
        "mode": target["mode"]["enum"],
        "verdict": s["properties"]["verdict"]["properties"]["verdict"]["enum"],
        "severity": d["finding"]["properties"]["severity"]["enum"],
        "previous_round": re.compile(target["previous_round"]["pattern"]),
        "outcome": d["ledgerLine"]["properties"]["outcome"]["enum"],
    }


def lead(value):
    # A value may carry a note after its token, as in "MED — one contract was unreadable".
    # We judge only the token, which is the part a reader matches.
    word = value.split()[0] if value.split() else ""
    return word.rstrip(".,;")


def check_text(text, r=None):
    r = r or rules()
    out = []
    section = ""

    def bad(n, label, value, want):
        out.append(f"line {n}: {label}: {value[:80]!r} is not {want}")

    # items holds the content column of each list item that still holds the current line,
    # outermost first. A fence opened inside an item records the innermost column and ends
    # where that item ends. in_para says the line above was paragraph text, which a lazy
    # line may continue.
    fence, fence_col, items, in_para = "", 0, [], False
    for n, line in enumerate(text.splitlines(), 1):
        m = FENCE.match(line)
        if fence:
            if fence_col and line.strip() and indent(line) < fence_col:
                fence = ""
            else:
                if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2).strip():
                    fence = ""
                continue
        opens = bool(m) and not (m.group(1)[0] == "`" and "`" in m.group(2))
        if not line.strip():
            in_para = False
        else:
            item = ITEM.match(line.expandtabs(4))
            lazy = in_para and not item and not opens and not line.lstrip().startswith("#")
            if not lazy:
                col = len(item.group(1)) if item else indent(line)
                while items and items[-1] > col:
                    items.pop()
            if item:
                # CommonMark reads 5 or more spaces after a marker as 1 space and an indented code block,
                # and puts the column 1 space past a marker whose line holds no text.
                empty = not line.expandtabs(4)[len(item.group(0)):].strip()
                gap = 1 if empty or len(item.group(3)) >= 5 else len(item.group(3))
                items.append(len(item.group(1)) + len(item.group(2)) + gap)
            in_para = not opens and not line.lstrip().startswith("#")
        if opens:
            fence = m.group(1)
            fence_col = items[-1] if items else 0
            continue
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        if section == "Prior Findings" and re.match(r"^\s*[-*+]\s+\*\*PR-", line):
            m = LEDGER.match(line)
            if not m or m.group(1) not in r["outcome"]:
                bad(n, "ledger line", line.strip(), f"a closure line with an outcome in {r['outcome']}")
            continue
        if section == "Inspected" and re.match(r"^\|\s*Tests\s*\|", line):
            value = line.split("|")[2].strip()
            if value.upper().startswith("NOT") and not value.startswith("NOT-RUN"):
                bad(n, "Tests", value, "NOT-RUN")
            continue
        m = FIELD.match(line)
        if not m:
            continue
        label, value = m.group(1).strip(), m.group(2).strip()
        if label == "Schema" and value != r["schema"]:
            bad(n, label, value, r["schema"])
        elif label in ("Task resolution", "Confidence basis") and not r["basis"].match(value):
            bad(n, label, value, f"led by a token that matches {r['basis'].pattern}")
        elif label == "Confidence" and lead(value) not in r["confidence"]:
            bad(n, label, value, f"one of {r['confidence']}")
        elif label == "Record source" and lead(value) not in r["record_source"]:
            bad(n, label, value, f"one of {r['record_source']}")
        elif label == "Mode" and lead(value) not in r["mode"]:
            bad(n, label, value, f"one of {r['mode']}")
        elif label == "Verdict" and lead(value) not in r["verdict"]:
            bad(n, label, value, f"one of {r['verdict']}")
        elif label == "Severity" and lead(value) not in r["severity"]:
            bad(n, label, value, f"one of {r['severity']}")
        elif label == "Counts" and not COUNTS.match(value):
            bad(n, label, value, "MUST <n> / SHOULD <n> / QUESTION <n> / NIT <n>")
        elif label == "Previous round" and value not in NONE and not r["previous_round"].match(value.strip("`")):
            bad(n, label, value, "a review file name or —")
    return out


def check_file(path, r=None):
    with open(path, encoding="utf8") as f:
        text = f.read()
    if os.path.basename(path) == "audit-log.md":
        start = text.rfind("\n" + POINTER)
        text = text[start + 1:] if start >= 0 else ""
    return check_text(text, r)


def main(paths):
    r = rules()
    failed = False
    for p in paths:
        for v in check_file(p, r):
            print(f"{p}: {v}")
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: check_review.py <review file or audit-log.md>...")
    sys.exit(main(sys.argv[1:]))
