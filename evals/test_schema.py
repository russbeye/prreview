"""Tests for the v2 schema values and scripts/check_review.py.

Usage: python3 evals/test_schema.py

We test the schema at the level the review files touch: its const, enums, and
patterns. No parser builds the whole adp-pr-review object, so a full JSON Schema
validation would test a shape that nothing produces.
"""
import json
import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import check_review

SCHEMA = json.load(open(os.path.join(HERE, "..", "schemas", "pr-review.schema.json"), encoding="utf8"))
DEFS = SCHEMA["$defs"]
TARGET = SCHEMA["properties"]["target"]["properties"]

V2 = """# PR Review — local round 2 · T-1

## Review Target
- **Schema:** adp-pr-review/2
- **Task:** T-1
- **Task resolution:** BRANCH-NAME — the branch is t-1
- **Record source:** GIT-HEAD
- **Mode:** LOCAL
- **Previous round:** pr-review-local-20261216-r1.md
- **Round:** 2

## Inspected
| Item | Value |
|------|-------|
| Tests | NOT-RUN — docs only: README.md. `git grep -nF README` found no reader. |

## Findings

### [PR-COR-002] Off by one
- **Severity:** MUST
- **Confidence:** HIGH
- **Confidence basis:** DIRECT-EVIDENCE — the repro printed 4 items
- **Status:** OPEN

## Prior Findings
- **PR-COR-001 CLOSED 2026-12-16 → RESOLVED.** The head fixes it.

## Review Verdict
- **Verdict:** REQUEST-CHANGES
- **Confidence:** MED — one contract was unreadable
- **Confidence basis:** INFERENCE-FROM-CONVENTION — the nearest contract did not load
- **Counts:** MUST 1 / SHOULD 0 / QUESTION 0 / NIT 0
"""

# Each pair is one v2 line and its v1 spelling, which the check must reject.
V1_LINES = [
    ("- **Schema:** adp-pr-review/2", "- **Schema:** adp-pr-review/1"),
    ("- **Task resolution:** BRANCH-NAME — the branch is t-1", "- **Task resolution:** BRANCH NAME — the branch is t-1"),
    ("- **Record source:** GIT-HEAD", "- **Record source:** GIT HEAD"),
    ("| Tests | NOT-RUN — docs only:", "| Tests | NOT RUN — docs only:"),
    ("- **Severity:** MUST", "- **Severity:** must"),
    ("- **Confidence basis:** DIRECT-EVIDENCE", "- **Confidence basis:** DIRECT EVIDENCE"),
    ("- **Verdict:** REQUEST-CHANGES", "- **Verdict:** REQUEST_CHANGES"),
    ("- **Confidence:** MED — one", "- **Confidence:** MEDIUM — one"),
    ("- **Counts:** MUST 1 / SHOULD 0 / QUESTION 0 / NIT 0", "- **Counts:** must 1 / should 0 / question 0 / nit 0"),
    ("→ RESOLVED.**", "→ Resolved.**"),
    ("- **Previous round:** pr-review-local-20261216-r1.md", "- **Previous round:** round 1"),
]


class SchemaValues(unittest.TestCase):
    def test_version(self):
        self.assertEqual(SCHEMA["properties"]["schema"]["const"], "adp-pr-review/2")
        self.assertEqual(SCHEMA["$id"], "adp-pr-review/2")

    def test_enums_hold_only_v2_spellings(self):
        cases = [
            (DEFS["confidence"]["enum"], ["HIGH", "MED", "LOW"], ["MEDIUM", "Medium", "med"]),
            (TARGET["record_source"]["enum"], ["GIT-HEAD", "WORKING-TREE"], ["GIT HEAD", "WORKING TREE"]),
            (SCHEMA["properties"]["verdict"]["properties"]["verdict"]["enum"], ["REQUEST-CHANGES", "COMMENT", "APPROVE"], ["REQUEST_CHANGES"]),
            (DEFS["finding"]["properties"]["severity"]["enum"], ["MUST", "SHOULD", "QUESTION", "NIT"], ["must", "should", "question", "nit"]),
        ]
        for enum, good, bad in cases:
            for v in good:
                self.assertIn(v, enum)
            for v in bad + ["BOGUS"]:
                self.assertNotIn(v, enum)

    def test_basis_pattern(self):
        p = re.compile(DEFS["basisLine"]["pattern"])
        for v in ("DIRECT-EVIDENCE", "INFERENCE-FROM-CONVENTION", "DEVELOPER-ASSERTION", "BRANCH-NAME", "DIFF-TOUCHES", "LOG-REFERENCE", "BASE-TASK"):
            self.assertTrue(p.match(v + " — evidence"), v)
        for v in ("DIRECT EVIDENCE", "INFERENCE FROM CONVENTION", "DEVELOPER ASSERTION", "BRANCH NAME", "DIFF TOUCHES",
                  "LOG REFERENCE", "BASE TASK", "Direct-Evidence", "HUNCH"):
            self.assertFalse(p.match(v + " — evidence"), v)

    def test_previous_round_matches_the_adp_file_name(self):
        p = re.compile(TARGET["previous_round"]["pattern"])
        for v in ("pr-review-PR12-20261012-r1.md", "pr-review-local-20261216-r10.md"):
            self.assertTrue(p.match(v), v)
        for v in ("pr-review-pr12-20261012-r1.md", "pr-review-local-2026121-r1.md", ".adp/T-1/pr-review-local-20261216-r1.md"):
            self.assertFalse(p.match(v), v)


class CheckReview(unittest.TestCase):
    def test_v2_file_is_clean(self):
        self.assertEqual(check_review.check_text(V2), [])

    def test_each_v1_spelling_is_reported(self):
        for good, bad in V1_LINES:
            self.assertEqual(V2.count(good), 1, good)
            found = check_review.check_text(V2.replace(good, bad))
            self.assertEqual(len(found), 1, (bad, found))

    def test_no_previous_round_is_allowed(self):
        text = V2.replace("- **Previous round:** pr-review-local-20261216-r1.md", "- **Previous round:** —")
        self.assertEqual(check_review.check_text(text), [])

    def test_v1_words_in_prose_are_not_flagged(self):
        # A review quotes the old file it read, so the check reads only the value fields.
        prose = ("- **Claim:** Round 1 wrote MEDIUM and REQUEST_CHANGES.\n"
                 "- **Evidence:** the r1 file reads `- **Severity:** must` and `NOT RUN`.\n")
        text = V2.replace("- **Status:** OPEN\n", "- **Status:** OPEN\n" + prose)
        text += "\n## Notes\n- The prior round declares adp-pr-review/1 and says DIRECT EVIDENCE.\n"
        self.assertEqual(check_review.check_text(text), [])

    def test_fenced_quote_is_not_flagged(self):
        quote = "- **Confidence:** MEDIUM\n- **Confidence basis:** DIRECT EVIDENCE — the old entry\n"
        for fence in ("```", "~~~"):
            fenced = V2 + f"\n## Notes\nDL-002 reads:\n{fence}markdown\n{quote}{fence}\n"
            self.assertEqual(check_review.check_text(fenced), [], fence)
        self.assertEqual(len(check_review.check_text(V2 + "\n## Notes\n" + quote)), 2)

    def test_an_inner_fence_line_does_not_close_the_block(self):
        # A fence closes only with its own character and at least its own length, as CommonMark reads it.
        after = "\n- **Verdict:** REQUEST_CHANGES\n- **Confidence:** MEDIUM\n"
        for opening, inner in (("~~~", "```"), ("````", "```"), ("```", "~~~"), ("````", "```python")):
            text = f"## Notes\n{opening}\nquoted prose\n{inner}\n{opening}\n\n## Review Verdict{after}"
            self.assertEqual(len(check_review.check_text(text)), 2, (opening, inner))

    def test_a_line_that_only_looks_like_a_fence_opens_none(self):
        # A backtick fence's info string holds no backtick, so a line that starts with a code span opens no fence.
        after = "\n## Review Verdict\n- **Verdict:** REQUEST_CHANGES\n- **Confidence:** MEDIUM\n"
        for line in ("  ```` ``` ```` line as content.", "``` a `span` here"):
            text = f"## Findings\n- **Evidence:** the template reads\n{line}\n{after}"
            self.assertEqual(len(check_review.check_text(text)), 2, line)

    def test_fences_in_list_items_are_skipped(self):
        quote = "- **Confidence:** MEDIUM\n"
        for opening, indent in (("  - ```", "    "), ("10. ```", "    "), ("-\t```", "\t"), ("  ```", "  ")):
            text = V2 + f"\n## Notes\n- DL-002 reads:\n{opening}\n{indent}{quote}{indent}```\n"
            self.assertEqual(check_review.check_text(text, kind="review"), [], opening)

    def test_a_close_at_another_indent_still_closes(self):
        text = V2.replace("- **Verdict:** REQUEST-CHANGES", "- **Verdict:** REQUEST_CHANGES")
        text = text.replace("## Review Verdict", "## Notes\n- Quote:\n  ```\n  - **Confidence:** MEDIUM\n    ```\n\n## Review Verdict")
        self.assertEqual(len(check_review.check_text(text, kind="review")), 1)

    def test_a_misread_fence_fails_closed(self):
        # A fence that never closes hides the Review Verdict, and the check reports it instead of passing.
        text = V2.replace("## Review Verdict", "## Notes\n````\n```\n\n## Review Verdict")
        found = check_review.check_text(text, kind="review")
        self.assertTrue(any("never closes" in v for v in found), found)
        self.assertTrue(any("no ## Review Verdict section" in v for v in found), found)

    def test_review_files_carry_the_required_fields(self):
        self.assertEqual(check_review.check_text(V2, kind="review"), [])
        for line in ("- **Schema:** adp-pr-review/2\n", "- **Counts:** MUST 1 / SHOULD 0 / QUESTION 0 / NIT 0\n",
                     "- **Severity:** MUST\n"):
            found = check_review.check_text(V2.replace(line, ""), kind="review")
            self.assertEqual(len(found), 1, (line, found))
            self.assertIn("field was found", found[0])

    def test_audit_log_checks_only_the_last_pointer(self):
        # An audit log holds older pointers and Decision Log entries in the older spellings, which stay on record.
        old = ("## Decision Log\n\n### [DL-001] One\n- **Confidence:** MEDIUM\n- **Confidence basis:** DIRECT EVIDENCE — read\n\n"
               "## Review findings — local round 1 (2026-10-10)\n- **Verdict:** REQUEST_CHANGES\n"
               "- **Counts:** must 1 / should 0 / question 0 / nit 0\n\n")
        new = ("## Review findings — local round 2 (2026-12-16)\n- **Verdict:** REQUEST-CHANGES\n"
               "- **Counts:** MUST 1 / SHOULD 0 / QUESTION 0 / NIT 0\n")
        copied = new.replace("REQUEST-CHANGES", "REQUEST_CHANGES").replace("MUST 1 / SHOULD 0 / QUESTION 0 / NIT 0", "must 1 / should 0 / question 0 / nit 0")
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "audit-log.md")
            no_counts = new.replace("- **Counts:** MUST 1 / SHOULD 0 / QUESTION 0 / NIT 0\n", "")
            for text, want in ((old + new, 0), (old + copied, 2), (old + no_counts, 1), ("## Decision Log\n", 1)):
                with open(log, "w", encoding="utf8") as f:
                    f.write(text)
                self.assertEqual(len(check_review.check_file(log)), want, text[-120:])

    def test_letter_case_and_trailing_punctuation(self):
        line = "- **Confidence:** MED — one"
        for value, flagged in (("Med — one", True), ("med — one", True), ("MED, one", False),
                               ("MED.", False), ("MEDHIGH", True), ("MED-HIGH", True)):
            found = check_review.check_text(V2.replace(line, "- **Confidence:** " + value))
            self.assertEqual(len(found), int(flagged), (value, found))


if __name__ == "__main__":
    unittest.main()
