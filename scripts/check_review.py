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
A fence opens and closes at any indent and after list markers, because a review
nests fences in list items.
It closes only with its own character, at least its own length, and nothing after
it, so a quoted fence line of another kind stays content. A backtick fence's info
string holds no backtick, so a wrapped line that starts with a code span opens none.

We do not track every CommonMark rule for fences, so a fence can hide a line that
CommonMark would show. We make that loud instead of silent. A review file must
carry its Schema field, the four Review Verdict fields, and Severity, Confidence,
and Confidence basis on each finding card, and a fence that never closes is itself
a violation. A misread fence then reports a missing field and never passes clean.

Given an audit-log.md, we check only its last "## Review findings" section, the
pointer this round appended, and it must carry Verdict and Counts. The log's
earlier sections stay on record as written.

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
FENCE = re.compile(r"^\s*(?:(?:[-*+]|\d+[.)])\s+)*(`{3,}|~{3,})(.*)$")
POINTER = "## Review findings"
CARD = re.compile(r"^### \[(PR-[A-Z]+-\d+)\]")
REQUIRED = {
    "Review Target": ("Schema",),
    "Review Verdict": ("Verdict", "Confidence", "Confidence basis", "Counts"),
    "card": ("Severity", "Confidence", "Confidence basis"),
    "pointer": ("Verdict", "Counts"),
}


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


def check_text(text, r=None, kind=None):
    """Check every value field in text. kind "review" or "pointer" also requires the fields that kind carries."""
    r = r or rules()
    out = []
    section = ""
    units = []  # [name, line, required labels, labels seen]

    def start(name, n, key):
        units.append([name, n, REQUIRED[key], set()]) if kind else None

    def bad(n, label, value, want):
        out.append(f"line {n}: {label}: {value[:80]!r} is not {want}")

    fence, fence_line, current = "", 0, None
    for n, line in enumerate(text.splitlines(), 1):
        m = FENCE.match(line)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2).strip():
                fence = ""
            continue
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            fence, fence_line = m.group(1), n
            continue
        if line.startswith("## ") or line.startswith("### "):
            current = None
        if line.startswith("## "):
            section = line[3:].strip()
            if kind == "review" and section in ("Review Target", "Review Verdict"):
                start(section, n, section)
                current = units[-1]
            elif kind == "pointer" and line.startswith(POINTER):
                start("pointer", n, "pointer")
                current = units[-1]
            continue
        c = CARD.match(line)
        if kind == "review" and section == "Findings" and c:
            start(c.group(1), n, "card")
            current = units[-1]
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
        if current is not None:
            current[3].add(label)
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
    if fence:
        out.append(f"line {fence_line}: the fence {fence!r} opened here never closes, so the check skipped every later line")
    names = [u[0] for u in units]
    for need in {"review": ("Review Target", "Review Verdict"), "pointer": ("pointer",)}.get(kind, ()):
        if need not in names:
            out.append(f"line 0: no {POINTER if need == 'pointer' else '## ' + need} section was found")
    for name, n, required, seen in units:
        for label in required:
            if label not in seen:
                out.append(f"line {n}: {name}: no {label} field was found")
    return out


def check_file(path, r=None):
    with open(path, encoding="utf8") as f:
        text = f.read()
    if os.path.basename(path) == "audit-log.md":
        start = text.rfind("\n" + POINTER)
        return check_text(text[start + 1:] if start >= 0 else "", r, "pointer")
    return check_text(text, r, "review")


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
