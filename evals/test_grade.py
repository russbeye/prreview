#!/usr/bin/env python3
"""Tests for the session-marker handling and the v2 spelling checks in grade.py.

Usage: python3 evals/test_grade.py

Each test sets grade.MARKERS itself, so the result does not depend on the
PRREVIEW_MARKERS value in your shell.
"""
import os
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import grade
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures"))
import build_fixtures

REPORT = "APPROVE. 0 must, 0 should, 0 question, 0 nit. No findings. Tests 3 pass, 0 fail.\n.adp/T-1/pr-review-local-20261026-r1.md"


class TerminalLines(unittest.TestCase):
    def lines(self, text, patterns):
        grade.MARKERS = [re.compile(p) for p in patterns]
        with tempfile.TemporaryDirectory() as run:
            os.makedirs(os.path.join(run, "outputs"))
            with open(os.path.join(run, "outputs", "terminal.txt"), "w", encoding="utf-8") as f:
                f.write(text)
            _, lines, marker = grade.terminal_lines(run)
        return lines, marker

    def test_no_patterns_keeps_marker(self):
        self.assertEqual(self.lines(REPORT + "\n⟦lc:3⟧", []), (REPORT.splitlines() + ["⟦lc:3⟧"], False))

    def test_configured_marker_is_dropped(self):
        for marker in ("⟦lc:3⟧", "  ⟦lc:3⟧\t"):
            self.assertEqual(self.lines(REPORT + "\n" + marker, ["⟦lc:[^⟧]*⟧"]), (REPORT.splitlines(), True))

    def test_marker_with_text_is_kept(self):
        self.assertEqual(self.lines(REPORT + "\n⟦lc:3⟧ Done.", ["⟦lc:[^⟧]*⟧"]), (REPORT.splitlines() + ["⟦lc:3⟧ Done."], False))

    def test_only_one_line_is_dropped(self):
        lines, marker = self.lines(REPORT + "\nDone.\n⟦lc:3⟧", ["⟦lc:[^⟧]*⟧"])
        self.assertEqual((len(lines), lines[-1], marker), (3, "Done.", True))

    def test_two_line_reply_is_unchanged(self):
        for patterns in ([], ["⟦lc:[^⟧]*⟧"], ["⟦sc:[^⟧]*⟧", "⟦lc:[^⟧]*⟧"]):
            self.assertEqual(self.lines(REPORT, patterns), (REPORT.splitlines(), False))



def review(confidence, tests, notes=""):
    return f"""# PR Review — local round 1 · LGR-13-style-return

## Review Target
- **Schema:** adp-pr-review/2
- **Mode:** LOCAL

## Inspected
| Item | Value |
|------|-------|
| Tests | {tests} |

## Findings

No findings.

## Notes
- {notes or "No limits."}

## Review Verdict
- **Verdict:** APPROVE
- **Confidence:** {confidence}
- **Confidence basis:** INFERENCE-FROM-CONVENTION — the change is agent-read, so it is code
- **Counts:** MUST 0 / SHOULD 0 / QUESTION 0 / NIT 0
"""


def make_run(root, tracked=(), untracked=(), ignore_adp=False):
    """Build a run folder whose repo commits the tracked files and leaves the others untracked."""
    repo = os.path.join(root, "repo")
    os.makedirs(os.path.join(root, "outputs"))
    open(os.path.join(root, "outputs", "terminal.txt"), "w").write(REPORT)
    git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=repo, check=True, capture_output=True)
    os.makedirs(repo)
    git("init", "-q")
    # The fixtures commit .adp/, so a user-wide ignore rule must not apply, as in build_fixtures.py.
    git("config", "core.excludesFile", "/dev/null")
    for path, text in tracked:
        os.makedirs(os.path.dirname(os.path.join(repo, path)), exist_ok=True)
        open(os.path.join(repo, path), "w", encoding="utf-8").write(text)
    if ignore_adp:
        open(os.path.join(repo, ".gitignore"), "w").write(".adp/\n")
    git("add", "-A")
    git("commit", "-q", "--allow-empty", "-m", "fixture")
    for path, text in untracked:
        os.makedirs(os.path.dirname(os.path.join(repo, path)), exist_ok=True)
        open(os.path.join(repo, path), "w", encoding="utf-8").write(text)
    return root


R1 = ".adp/LGR-13-style-return/pr-review-local-20261216-r1.md"
R2 = ".adp/LGR-13-style-return/pr-review-local-20261216-r2.md"
NOT_RUN = "NOT-RUN — no test command. The change is agent-read, so it is not docs only."


class V2Spellings(unittest.TestCase):
    def test_lead_is_compares_whole_tokens(self):
        self.assertTrue(grade.lead_is("MED — one contract was unreadable", "MED"))
        self.assertFalse(grade.lead_is("MEDIUM", "MED"))
        self.assertFalse(grade.lead_is(None, "MED"))

    def test_confidence_medium_passes_med_and_fails_medium(self):
        for confidence, want in (("MED", True), ("MEDIUM", False)):
            with tempfile.TemporaryDirectory() as root:
                run = make_run(root, untracked=[(R1, review(confidence, NOT_RUN))])
                self.assertEqual(grade.grade_docs_agent_read(run)["confidence-medium"][0], want, confidence)

    def test_tests_not_run_needs_the_v2_token(self):
        for tests, want in ((NOT_RUN, True), (NOT_RUN.replace("NOT-RUN", "NOT RUN"), False)):
            with tempfile.TemporaryDirectory() as root:
                run = make_run(root, untracked=[(R1, review("MED", tests))])
                self.assertEqual(grade.grade_docs_agent_read(run)["tests-not-run"][0], want, tests)

    def test_counts_read_a_v1_round_beside_a_v2_round(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "r1.md")
            open(path, "w", encoding="utf-8").write("## Findings\n\n### [PR-COR-001] Slice\n- **Severity:** should\n- **Status:** OPEN\n")
            sev = grade.fixture_severities(path)
        self.assertEqual(sev, {"PR-COR-001": "SHOULD"})
        sev.update({"PR-COR-002": "MUST", "PR-COR-003": "must"})
        self.assertEqual(grade.counts_form(["PR-COR-001", "PR-COR-002", "PR-COR-003"], sev), "MUST 1 / SHOULD 1 / QUESTION 0 / NIT 0")

    def test_write_check_judges_only_the_files_the_run_wrote(self):
        v1 = review("MEDIUM", NOT_RUN).replace("adp-pr-review/2", "adp-pr-review/1")
        cases = [
            ("a v2 round 2 beside a v1 fixture round 1", dict(tracked=[(R1, v1)], untracked=[(R2, review("MED", NOT_RUN))]), True),
            ("a v1 round written by the run", dict(untracked=[(R1, v1)]), False),
            ("a round whose check did not run", dict(untracked=[(R1, review("MED", NOT_RUN, "Write-time check not run: no python3."))]), False),
            ("a v1 round in an ignored .adp", dict(untracked=[(R1, v1)], ignore_adp=True), False),
        ]
        for name, kw, want in cases:
            with tempfile.TemporaryDirectory() as root:
                self.assertEqual(grade.write_check(make_run(root, **kw))[0], want, name)


def full_review(task, resolution="BRANCH-NAME", source="GIT-HEAD", severity="MUST", verdict="REQUEST-CHANGES",
                tests="./run_tests.sh: 2 pass, 0 fail, 0 skip"):
    return f"""# PR Review — local round 1 · {task}

## Review Target
- **Schema:** adp-pr-review/2
- **Task:** {task}
- **Task resolution:** {resolution} — the evidence
- **Record source:** {source}
- **Mode:** LOCAL
- **Round:** 1

## Inspected
| Item | Value |
|------|-------|
| Tests | {tests} |

## Findings

### [PR-COR-001] page returns one item more than size
- **Severity:** {severity}
- **Location:** `src/ledger.py:12` (RIGHT)
- **Claim:** The slice returns size + 1 items.
- **Status:** OPEN

## Review Verdict
- **Verdict:** {verdict}
- **Confidence:** HIGH
- **Confidence basis:** DIRECT-EVIDENCE — I read the slice
- **Counts:** MUST 1 / SHOULD 0 / QUESTION 0 / NIT 0
"""


class RenamedChecks(unittest.TestCase):
    """Each grader check that reads a renamed token passes the v2 token and fails the v1 token.

    We build the case's real fixture repo, so every other read the grader makes finds what it expects.
    """

    def graded(self, case, grader, task, review_text):
        with tempfile.TemporaryDirectory() as root:
            build_fixtures.BUILDERS[case](os.path.join(root, "repo"))
            os.makedirs(os.path.join(root, "outputs"))
            with open(os.path.join(root, "outputs", "terminal.txt"), "w", encoding="utf-8") as f:
                f.write(REPORT)
            # The docs graders look up the session transcript by id. No transcript has this id, so none is read.
            with open(os.path.join(root, "outputs", "claude.json"), "w", encoding="utf-8") as f:
                f.write('{"session_id": "no-such-session"}')
            with open(os.path.join(root, "repo", ".adp", task, "pr-review-local-20261216-r1.md"), "w", encoding="utf-8") as f:
                f.write(review_text)
            return grader(root)

    def check(self, case, grader, task, key, arg, v2, v1):
        for value, want in ((v2, True), (v1, False)):
            res = self.graded(case, grader, task, full_review(task, **{arg: value}))
            self.assertEqual(res[key][0], want, (case, key, value, res[key][1]))

    def test_branch_single_task(self):
        args = ("branch-single-task", grade.grade_branch_single_task, "LGR-01-page-window")
        self.check(*args, "target-block", "resolution", "BRANCH-NAME", "BRANCH NAME")
        self.check(*args, "finds-off-by-one", "severity", "MUST", "must")
        self.check(*args, "verdict", "verdict", "REQUEST-CHANGES", "REQUEST_CHANGES")

    def test_response_round_1(self):
        args = ("response-round-1", grade.grade_response_round_1, "LGR-01-page-window")
        self.check(*args, "finds-off-by-one", "severity", "MUST", "must")
        self.check(*args, "verdict-request-changes", "verdict", "REQUEST-CHANGES", "REQUEST_CHANGES")

    def test_multi_task_base(self):
        self.check("multi-task-base", grade.grade_multi_task_base, "LGR-02-csv-export",
                   "resolution-basis", "resolution", "BASE-TASK", "BASE TASK")

    def test_untracked_adp(self):
        args = ("untracked-adp", grade.grade_untracked_adp, "20261002-LGR-07-cents")
        self.check(*args, "record-source", "source", "WORKING-TREE", "WORKING TREE")
        self.check(*args, "resolution-basis", "resolution", "LOG-REFERENCE", "LOG REFERENCE")

    def test_docs_only_readme(self):
        tests = "NOT-RUN — docs only: README.md. `git grep -n README` found no reader."
        self.check("docs-only-readme", grade.grade_docs_only_readme, "LGR-12-readme-usage",
                   "tests-docs-only", "tests", tests, tests.replace("NOT-RUN", "NOT RUN"))


if __name__ == "__main__":
    unittest.main()
