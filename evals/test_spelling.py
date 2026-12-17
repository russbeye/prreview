"""Find an older spelling left in the skill's own text.

Usage: python3 evals/test_spelling.py

The reviewer copies what the skill text shows it. So one stale MEDIUM or
DIRECT EVIDENCE in SKILL.md or a reference file would undo the rename in every
review that reads it. We match each old spelling in every letter case. Prose
such as "the working tree" stays allowed, because it names a thing in a
sentence and is not a value token.
"""
import glob
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
FILES = ["SKILL.md", "README.md"] + sorted(glob.glob(os.path.join(ROOT, "references", "*.md"))) + \
    sorted(glob.glob(os.path.join(ROOT, "schemas", "*.json")))

SPACED = ["DIRECT EVIDENCE", "INFERENCE FROM CONVENTION", "DEVELOPER ASSERTION", "BRANCH NAME", "DIFF TOUCHES",
          "LOG REFERENCE", "BASE TASK", "GIT HEAD", "WORKING TREE", "NOT RUN"]
OLD = [
    re.compile(r"\bmedium\b", re.I),
    re.compile(r"\brequest_changes\b", re.I),
    re.compile(r"`(must|should|question|nit)`"),
    re.compile(r"\*\*Severity:\*\* (must|should|question|nit)\b"),
    re.compile(r"\b(must|should|question|nit) (\d+|<n>) /"),
    re.compile(r"adp-pr-review/1"),
    re.compile(r"\bdl_ref\b"),
]

# Each entry names a file and a passage that may quote old spellings on purpose.
ALLOWED = {
    "SKILL.md": [
        "`adp-pr-review/1` uses the older spellings, which Step 8 rejects in a new file: MEDIUM, NOT RUN,\n"
        "   REQUEST_CHANGES, words joined by spaces such as DIRECT EVIDENCE or GIT HEAD, and lowercase",
        "such as MEDIUM in place of MED",
    ],
    "README.md": [
        "A file written before this format says `adp-pr-review/1` and uses the older spellings,\n"
        "such as MEDIUM, DIRECT EVIDENCE, and REQUEST_CHANGES.",
    ],
    "references/adp-checks.md": ["names that column `dl_ref`", "such as MEDIUM and MED or DIRECT EVIDENCE and DIRECT-EVIDENCE"],
}


def spaced(word):
    # "the working tree" and the rule name "Branch name" are prose. Any capital after the
    # first letter, as in "WORKING TREE" or "Direct Evidence", marks the old value token.
    first, rest = word.split(" ", 1)
    return re.compile(r"\b" + re.escape(first) + r" " + re.escape(rest).replace(r"\ ", " ") + r"\b", re.I)


class Spelling(unittest.TestCase):
    def test_no_old_spelling(self):
        hits = []
        for path in FILES:
            name = os.path.relpath(path, ROOT)
            with open(os.path.join(ROOT, path), encoding="utf8") as f:
                text = f.read()
            for passage in ALLOWED.get(name, []):
                self.assertIn(passage, text, f"{name}: an allowed passage no longer exists")
                text = text.replace(passage, "")
            for n, line in enumerate(text.splitlines(), 1):
                for p in OLD:
                    hits += [f"{name}:{n}: {m.group(0)}" for m in p.finditer(line)]
                for word in SPACED:
                    p = spaced(word)
                    for m in p.finditer(line):
                        if any(c.isupper() for c in m.group(0)[1:]):
                            hits.append(f"{name}:{n}: {m.group(0)}")
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
