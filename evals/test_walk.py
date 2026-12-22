"""Tests for schemas/pr-walk.schema.json and scripts/check_walk.py.

Usage: python3 evals/test_walk.py

We build one small repository with two review rounds and one good walkthrough
for each round. Each test breaks one thing and reads the violation.
"""
import contextlib
import copy
import glob
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import check_walk

SCHEMA = json.load(open(check_walk.SCHEMA, encoding="utf8"))
ENV = dict(os.environ, GIT_AUTHOR_NAME="F", GIT_AUTHOR_EMAIL="f@example.com", GIT_COMMITTER_NAME="F",
           GIT_COMMITTER_EMAIL="f@example.com", GIT_CONFIG_GLOBAL="/dev/null")
R1, R2 = "pr-review-PR7-20261201-r1", "pr-review-PR7-20261202-r2"

REVIEW = """# PR Review
## Review Target
- **Head:** {head}
- **Base:** {base}

## Findings
{findings}
## Quality Coverage
| Criterion | Changed surface | Evidence checked |
|-----------|-----------------|------------------|
| correctness | every changed file | I read the full diff of round {k} line by line. |
{rows}
## Prior Findings
{prior}
## Review Verdict
- **Confidence basis:** DIRECT-EVIDENCE — every changed line read at the head.
- **Opened:** {opened}
- **Closed:** {closed}
- **Carried open:** {carried}
"""


def sh(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, env=ENV, check=True, capture_output=True, text=True).stdout.strip()


def put(repo, files):
    for path, text in files.items():
        full = os.path.join(repo, path)
        if text is None:
            os.remove(full)
            continue
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf8") as f:
            f.write(text)
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "x")
    return sh(repo, "rev-parse", "HEAD")


def entry(fid, location):
    return f"\n### [{fid}] title\n- **Location:** {location}\n- **Claim:** c\n"


class Walk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_cwd = os.getcwd()
        cls.repo = repo = cls.tmp.name
        sh(repo, "init", "-q", "-b", "main")
        base = put(repo, {"src/a.py": "def a():\n    return 1\n", "src/old.py": "x = 1\ny = 2\n", "lib/gen.js": "1\n",
                          ".gitattributes": "lib/* linguist-generated\n"})
        # The PR marks src/a.py as generated in its own .gitattributes, which must change nothing.
        cls.h1 = put(repo, {"src/a.py": "def a():\n    return 2\n", "src/old.py": None, "src/new.py": "x = 1\ny = 2\n",
                            "lib/gen.js": "2\n", "package-lock.json": "{}\n", "src/[id].py": "z = 1\n",
                            ".gitattributes": "lib/* linguist-generated\nsrc/a.py linguist-generated\n"})
        cls.h2 = put(repo, {"src/a.py": "def a():\n    return 3\n"})
        # Main moves on after the branch point, so the base ref is not the merge base.
        sh(repo, "checkout", "-q", "-b", "later", base)
        cls.base = put(repo, {"src/unrelated.py": "u = 1\n"})
        cls.task = os.path.join(repo, "task")
        os.makedirs(cls.task)
        # One test commits again, and that commit must not pick up the review files.
        with open(os.path.join(repo, ".git", "info", "exclude"), "a", encoding="utf8") as f:
            f.write("task/\n")
        cls.text(R1, REVIEW.format(head=cls.h1, base=cls.base, k=1, prior="", opened="PR-COR-001, PR-ADP-001, PR-MNT-001",
                                   closed="—", carried="—", rows="| lock | lockfile | npm rebuilt the lockfile with no change. |",
                                   findings=entry("PR-COR-001", "`src/a.py:9` (RIGHT)") + entry("PR-ADP-001", "`.adp/t/audit-log.md`")
                                   + entry("PR-MNT-001", "—")))
        cls.text(R2, REVIEW.format(head=cls.h2, base=cls.base, k=2, rows="", opened="—", closed="PR-COR-001",
                                   carried="PR-ADP-001, PR-MNT-001", findings="No findings.\n",
                                   prior="- **PR-COR-001 CLOSED 2026-12-02 → RESOLVED.** a() returns 3 now.\n"))
        os.chdir(repo)

    @classmethod
    def tearDownClass(cls):
        os.chdir(cls.old_cwd)
        cls.tmp.cleanup()

    @classmethod
    def text(cls, name, text):
        with open(os.path.join(cls.task, name + ".md"), "w", encoding="utf8") as f:
            f.write(text)

    def setUp(self):
        read = {"round": 1, "quote": "I read the full diff of round 1"}
        self.r1 = {
            "schema": "adp-pr-walk/1", "review": R1 + ".md",
            "size": {"files": 7, "lines": 11, "parts": [
                {"name": "Moved", "class": "MOVED", "paths": ["src/old.py", "src/new.py"], "files": 2, "lines": 4, "checked": "NOT-READ"},
                {"name": "Lockfile", "class": "LOCKFILE", "paths": ["package-lock.json"], "files": 1, "lines": 1,
                 "checked": "REBUILT", "support": {"round": 1, "quote": "npm rebuilt the lockfile"}},
                {"name": "Generated", "class": "GENERATED", "paths": ["lib/*"], "files": 1, "lines": 2, "checked": "NOT-READ"},
                {"name": "The rest", "class": "LEFT-TO-READ", "paths": "REST", "files": 3, "lines": 4, "checked": "READ",
                 "support": read}]},
            "flow": {"boxes": [{"id": "a", "label": "a()", "changed": True}, {"id": "log", "label": "Audit log", "changed": False}],
                     "edges": [{"from": "a", "to": "log"}]},
            "steps": [
                {"headline": "a() returns the wrong value", "explanation": "e", "boxes": ["a"], "findings": ["PR-COR-001"],
                 "code": {"path": "src/a.py", "side": "RIGHT", "line": 9, "text": ["def a():", "    return 2"]}},
                {"headline": "The new id file is fine", "explanation": "e", "boxes": ["a"], "support": read,
                 "code": {"path": "src/[id].py", "side": "RIGHT", "line": 1, "text": ["z = 1"]}},
                {"headline": "The log misses an entry", "explanation": "e", "boxes": ["log"], "findings": ["PR-ADP-001"],
                 "no_code": "NOT-COMMITTED"},
                {"headline": "A general concern", "explanation": "e", "boxes": ["log"], "findings": ["PR-MNT-001"],
                 "no_code": "NO-LOCATION"}],
            "findings": [{"id": i, "says": "s", "asks": "Should it?", "closes": "c"} for i in ("PR-COR-001", "PR-ADP-001", "PR-MNT-001")]}
        self.r2 = copy.deepcopy(self.r1)
        self.r2["review"] = R2 + ".md"
        self.r2["size"]["parts"][3]["support"] = {"round": 2, "quote": "I read the full diff of round 2"}
        self.r2["steps"][0]["code"]["text"][1] = "    return 3"
        del self.r2["findings"][0]["asks"]

    def check(self, walk):
        path = os.path.join(self.task, walk["review"][:-3] + ".walk.json")
        with open(path, "w", encoding="utf8") as f:
            json.dump(walk, f)
        return check_walk.check_file(path)

    def one(self, walk, *words):
        found = self.check(walk)
        self.assertEqual(len(found), 1, found)
        for w in words:
            self.assertIn(w, found[0])

    def test_good_walkthroughs_pass(self):
        self.assertEqual(self.check(self.r1), [])
        self.assertEqual(self.check(self.r2), [])

    def test_one_changed_character_names_the_step(self):
        for i, (good, bad) in ((0, ("return 2", "return 4")), (1, ("z = 1", "z = 7"))):
            walk = copy.deepcopy(self.r1)
            text = walk["steps"][i]["code"]["text"]
            text[-1] = text[-1].replace(good, bad)
            self.one(walk, f"steps[{i + 1}]", "excerpt is not in")

    def test_exit_codes(self):
        self.check(self.r1)
        path = os.path.join(self.task, R1 + ".walk.json")
        script = os.path.join(HERE, "..", "scripts", "check_walk.py")
        ok = subprocess.run([sys.executable, script, path], capture_output=True, text=True)
        self.assertEqual((ok.returncode, ok.stdout), (0, ""), ok.stderr)
        self.r1["steps"][0]["code"]["text"][0] = "def b():"
        self.check(self.r1)
        self.assertEqual(subprocess.run([sys.executable, script, path], capture_output=True).returncode, 1)

    def test_excerpt_edges(self):
        code = self.r1["steps"][0]["code"]
        code["text"] = ["return 2"]
        self.one(self.r1, "excerpt is not in")  # part of a line is not a whole line
        code["text"] = [""]
        self.one(self.r1, "excerpt is not in")  # a blank line shows nothing
        code["text"] = ["def a():", "    return 1"]
        self.one(self.r1, "excerpt is not in")  # this is the base's text
        code["side"] = "LEFT"
        self.assertEqual(self.check(self.r1), [])
        code["path"] = "src/none.py"
        self.one(self.r1, "src/none.py is not in commit")

    def test_findings_match_the_round(self):
        walk = copy.deepcopy(self.r1)
        del walk["steps"][0]
        self.one(walk, "PR-COR-001 is in no step")
        walk = copy.deepcopy(self.r1)
        walk["steps"][0]["findings"].append("PR-COR-009")
        self.one(walk, "PR-COR-009 is not a finding")
        walk = copy.deepcopy(self.r1)
        walk["findings"].pop()
        self.one(walk, "no entry for PR-MNT-001")
        walk = copy.deepcopy(self.r1)
        walk["findings"].append(walk["findings"][0])
        self.assertEqual(len(self.check(walk)), 2)
        walk = copy.deepcopy(self.r1)
        del walk["findings"][0]["asks"]
        self.one(walk, "asks is missing")
        self.r2["findings"][0]["asks"] = "Should it?"
        self.one(self.r2, "a closed finding has no asks")

    def test_size_adds_up(self):
        walk = copy.deepcopy(self.r1)
        walk["size"]["parts"][3]["lines"] -= 1
        self.one(walk, "says 3 files and 3 lines, git says 3 and 4")
        walk = copy.deepcopy(self.r1)
        walk["size"]["lines"] += 1
        self.one(walk, "size: says 7 files and 12 lines")
        walk = copy.deepcopy(self.r1)
        walk["size"]["parts"][3]["paths"] = ["src/a.py"]
        self.assertTrue(any("no part holds" in v for v in self.check(walk)))
        walk = copy.deepcopy(self.r1)
        walk["size"]["parts"][2]["paths"].append("gone/*")
        self.one(walk, "gone/* matches no changed file")
        walk = copy.deepcopy(self.r1)
        walk["size"]["parts"][2]["paths"].append("package-lock.json")
        self.assertTrue(any("also in part 2" in v for v in self.check(walk)))

    def test_a_label_cannot_shrink_the_part_to_read(self):
        for kind in ("MOVED", "GENERATED", "LOCKFILE"):
            walk = copy.deepcopy(self.r1)
            walk["size"]["parts"][3]["class"] = kind
            found = self.check(walk)
            self.assertEqual(len(found), 3, found)
            self.assertTrue(all("is LEFT-TO-READ, not " + kind in v for v in found))

    def test_git_settings_do_not_change_the_classes(self):
        want = check_walk.diff_files(self.base, self.h1)
        self.assertEqual(want["src/a.py"], ("LEFT-TO-READ", 2))
        self.assertEqual(want["lib/gen.js"][0], "GENERATED")
        sh(self.repo, "config", "diff.renames", "copies")
        try:
            self.assertEqual(check_walk.diff_files(self.base, self.h1), want)
        finally:
            sh(self.repo, "config", "--unset", "diff.renames")

    def test_a_histogram_setting_does_not_change_the_count(self):
        # Git's algorithms disagree on this file, so the pinned one shows in the count.
        sh(self.repo, "checkout", "-q", "-b", "counts", self.h2)
        old = put(self.repo, {"src/n.txt": "\n".join("abcabba") + "\n"})
        new = put(self.repo, {"src/n.txt": "\n".join("cbabac") + "\n"})
        sh(self.repo, "checkout", "-q", "later")
        sh(self.repo, "config", "diff.algorithm", "histogram")
        try:
            self.assertEqual(check_walk.diff_files(old, new)["src/n.txt"][1], 5)
        finally:
            sh(self.repo, "config", "--unset", "diff.algorithm")

    def test_a_diff_attribute_cannot_hide_lines(self):
        # The PR's own -diff line, a personal attributes file, and info/attributes must all leave the count alone.
        sh(self.repo, "checkout", "-q", "-b", "hidden", self.h2)
        head = put(self.repo, {"src/evil.py": "e = 1\n" * 200, "src/bin.dat": "a\0b\n" * 3,
                               ".gitattributes": "lib/* linguist-generated\nsrc/evil.py -diff\n"})
        try:
            files = check_walk.diff_files(self.base, head)
            self.assertEqual((files["src/evil.py"][1], files["src/bin.dat"][1]), (200, 0))
        finally:
            sh(self.repo, "checkout", "-q", "later")
        personal = os.path.join(self.repo, ".git", "personal")
        info = os.path.join(self.repo, ".git", "info", "attributes")
        for path in (personal, info):
            with open(path, "w", encoding="utf8") as f:
                f.write("*.py -diff\n")
        sh(self.repo, "config", "core.attributesFile", personal)
        try:
            self.assertEqual(check_walk.diff_files(self.base, self.h1)["src/a.py"][1], 2)
        finally:
            sh(self.repo, "config", "--unset", "core.attributesFile")
            os.remove(info)

    def test_a_submodule_setting_cannot_hide_a_change(self):
        # The PR's own .gitmodules and two personal settings must all leave the file list alone.
        sh(self.repo, "checkout", "-q", "-b", "sub", self.h2)
        os.makedirs(os.path.join(self.repo, "sub"), exist_ok=True)
        heads = []
        for commit, modules in ((self.h1, ""), (self.h2, '[submodule "sub"]\n\tpath = sub\n\tignore = all\n')):
            sh(self.repo, "update-index", "--add", "--cacheinfo", f"160000,{commit},sub")
            heads.append(put(self.repo, {".gitmodules": modules or "\n"}))
        try:
            self.assertEqual(check_walk.diff_files(*heads)["sub"], ("LEFT-TO-READ", 2))
        finally:
            sh(self.repo, "checkout", "-q", "later")
        sh(self.repo, "config", "diff.ignoreSubmodules", "all")
        try:
            self.assertIn("sub", check_walk.diff_files(*heads))
        finally:
            sh(self.repo, "config", "--unset", "diff.ignoreSubmodules")
        sh(self.repo, "config", "diff.relative", "true")
        os.chdir(os.path.join(self.repo, "src"))
        try:
            self.assertIn("lib/gen.js", check_walk.diff_files(self.base, self.h1))
        finally:
            os.chdir(self.repo)
            sh(self.repo, "config", "--unset", "diff.relative")

    def test_a_file_with_no_changed_line_counts_zero(self):
        sh(self.repo, "checkout", "-q", "-b", "empty", self.h2)
        start = put(self.repo, {".gitattributes": "*.py -diff\n"})
        head = put(self.repo, {"src/__init__.py": ""})
        os.chmod(os.path.join(self.repo, "src", "a.py"), 0o755)
        mode = put(self.repo, {})
        # Git reads the -diff line from the checked-out tree, so we stay on the branch that holds it.
        try:
            self.assertEqual(check_walk.diff_files(start, head)["src/__init__.py"][1], 0)
            self.assertEqual(check_walk.diff_files(head, mode)["src/a.py"][1], 0)
        finally:
            sh(self.repo, "checkout", "-q", "later")
        # A personal threshold also reaches the second count, which runs outside the repository.
        setting = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.bigFileThreshold", "GIT_CONFIG_VALUE_0": "10"}
        os.environ.update(setting)
        try:
            self.assertEqual(check_walk.diff_files(self.base, self.h1)["src/a.py"][1], 2)
        finally:
            for key in setting:
                del os.environ[key]

    def test_a_personal_attributes_file_cannot_class_a_file(self):
        personal = os.path.join(self.repo, ".git", "personal")
        info = os.path.join(self.repo, ".git", "info", "attributes")
        sh(self.repo, "config", "core.attributesFile", personal)
        try:
            for path in (personal, info):
                with open(path, "w", encoding="utf8") as f:
                    f.write("src/a.py linguist-generated\n")
                files = check_walk.diff_files(self.base, self.h1)
                self.assertEqual((files["src/a.py"][0], files["lib/gen.js"][0]), ("LEFT-TO-READ", "GENERATED"))
                os.remove(path)
        finally:
            sh(self.repo, "config", "--unset", "core.attributesFile")

    def test_a_git_template_or_object_format_cannot_class_a_file(self):
        template = os.path.join(self.repo, ".git", "template")
        os.makedirs(os.path.join(template, "info"), exist_ok=True)
        with open(os.path.join(template, "info", "attributes"), "w", encoding="utf8") as f:
            f.write("src/a.py linguist-generated\n")
        for setting in ({"GIT_TEMPLATE_DIR": template},
                        {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "init.defaultObjectFormat", "GIT_CONFIG_VALUE_0": "sha256"}):
            os.environ.update(setting)
            try:
                files = check_walk.diff_files(self.base, self.h1)
                self.assertEqual((files["src/a.py"][0], files["lib/gen.js"][0]), ("LEFT-TO-READ", "GENERATED"), setting)
            finally:
                for key in setting:
                    del os.environ[key]

    def test_a_file_that_becomes_a_submodule_keeps_its_count(self):
        # Git counts the submodule side as one line, so a -diff line must not change that.
        sh(self.repo, "checkout", "-q", "-b", "vendor", self.h2)
        start = put(self.repo, {"vendor": "1\n2\n3\n"})
        sh(self.repo, "rm", "-q", "--cached", "vendor")
        os.remove(os.path.join(self.repo, "vendor"))
        os.makedirs(os.path.join(self.repo, "vendor"))
        sh(self.repo, "update-index", "--add", "--cacheinfo", f"160000,{self.h1},vendor")
        head = put(self.repo, {".gitattributes": "lib/* linguist-generated\nvendor -diff\n"})
        try:
            self.assertEqual(check_walk.diff_files(start, head)["vendor"][1], 4)
        finally:
            sh(self.repo, "checkout", "-q", "later")

    def test_an_old_git_still_counts(self):
        # A stand-in for git 2.27 and older, which lacks --no-relative, --object-format, and check-attr --source.
        shim = os.path.join(self.repo, ".git", "oldgit")
        os.makedirs(shim, exist_ok=True)
        with open(os.path.join(shim, "git"), "w", encoding="utf8") as f:
            f.write("#!/bin/sh\nfor a in \"$@\"; do case $a in --no-relative|--object-format=*|--source)"
                    " echo usage >&2; exit 129;; esac; done\nexec " + shutil.which("git") + " \"$@\"\n")
        os.chmod(os.path.join(shim, "git"), 0o755)
        path = os.environ["PATH"]
        os.environ["PATH"] = shim + os.pathsep + path
        try:
            files = check_walk.diff_files(self.base, self.h1)
        finally:
            os.environ["PATH"] = path
        self.assertEqual((files["src/a.py"], files["lib/gen.js"][0]), (("LEFT-TO-READ", 2), "LEFT-TO-READ"))

    def test_a_moved_file_with_one_edit_is_left_to_read(self):
        sh(self.repo, "checkout", "-q", "-b", "edited", self.h2)
        head = put(self.repo, {"src/new.py": "x = 1\ny = 3\n"})
        sh(self.repo, "checkout", "-q", "later")
        files = check_walk.diff_files(self.base, head)
        self.assertEqual((files["src/new.py"][0], files["src/old.py"][0]), ("LEFT-TO-READ", "LEFT-TO-READ"))

    def test_checked_values_need_a_record(self):
        part = self.r1["size"]["parts"][3]
        del part["checked"]
        self.assertTrue(any("checked is missing" in v for v in self.check(self.r1)))
        part["checked"] = "READ"
        del part["support"]
        self.one(self.r1, "support is missing")
        part["checked"] = "SKIMMED"
        self.assertTrue(any("'SKIMMED' is not one of" in v for v in self.check(self.r1)))
        part.update(checked="NOT-READ")
        self.assertEqual(self.check(self.r1), [])

    def test_rest_is_never_a_machine_check(self):
        self.r1["size"]["parts"][3]["checked"] = "COMPARED"
        self.one(self.r1, "a REST part is READ or NOT-READ")

    def test_support_is_a_quote_from_the_record(self):
        step = self.r1["steps"][1]
        step["support"] = {"round": 1, "quote": "I read every line twice"}
        self.one(self.r1, "the quote is not in")
        step["support"] = {"round": 2, "quote": "I read the full diff of round 2"}
        self.one(self.r1, "no review file of this PR for round 2")  # a later round is not a record yet
        del step["support"]
        self.one(self.r1, "findings is missing", "support is missing")
        step["support"] = {"round": 1, "quote": "I read the full diff of round 1"}
        del step["code"]
        step["no_code"] = "NO-LOCATION"
        self.one(self.r1, "support needs code")

    def test_only_a_size_part_may_cite_the_verdict(self):
        basis = {"round": 1, "quote": "every changed line read"}
        self.r1["size"]["parts"][3]["support"] = basis
        self.assertEqual(self.check(self.r1), [])
        self.r1["steps"][1]["support"] = basis
        self.one(self.r1, "steps[2]", "the quote is not in")

    def test_a_table_header_is_not_a_record(self):
        for quote in ("| Criterion | Changed surface |", "|-----------|-----------------|"):
            self.r1["steps"][1]["support"] = {"round": 1, "quote": quote}
            self.one(self.r1, "the quote is not in")

    def test_a_finding_from_a_local_round_keeps_its_location(self):
        # A task can start with a branch review and go on with the PR, and the PR round then carries
        # findings whose entries live in the local file.
        local, pr = "pr-review-local-20261203-r1", "pr-review-PR8-20261204-r2"
        self.text(local, REVIEW.format(head=self.h1, base=self.base, k=1, prior="", opened="PR-TST-001, PR-TST-002",
                                       closed="—", carried="—", rows="",
                                       findings=entry("PR-TST-001", "`.adp/t/audit-log.md`") + entry("PR-TST-002", "`src/a.py:2`")))
        self.text(pr, REVIEW.format(head=self.h1, base=self.base, k=2, prior="", opened="—", closed="—",
                                    carried="PR-TST-001, PR-TST-002", rows="", findings="No findings.\n"))
        walk = copy.deepcopy(self.r1)
        walk["review"] = pr + ".md"
        walk["size"]["parts"][1].update(checked="NOT-READ")
        del walk["size"]["parts"][1]["support"]
        walk["size"]["parts"][3]["support"] = {"round": 2, "quote": "I read the full diff of round 2"}
        walk["steps"] = [dict(self.r1["steps"][2], findings=["PR-TST-001"]), dict(self.r1["steps"][0], findings=["PR-TST-002"])]
        walk["findings"] = [dict(self.r1["findings"][0], id=i) for i in ("PR-TST-001", "PR-TST-002")]
        self.assertEqual(self.check(walk), [])
        del walk["steps"][1]["code"]
        walk["steps"][1]["no_code"] = "NOT-COMMITTED"
        self.one(walk, "src/a.py is committed, so the step needs an excerpt")

    def test_an_earlier_round_covers_only_unchanged_files(self):
        self.assertEqual(self.r2["steps"][1]["support"]["round"], 1)
        self.assertEqual(self.check(self.r2), [])
        self.r2["size"]["parts"][3]["support"]["round"] = 1
        self.r2["size"]["parts"][3]["support"]["quote"] = "I read the full diff of round 1"
        self.one(self.r2, "src/a.py changed after round 1")

    def test_an_absent_earlier_head_fails_only_its_citation(self):
        path = os.path.join(self.task, R1 + ".md")
        with open(path, encoding="utf8") as f:
            old = f.read()
        self.r2["flow"]["edges"][0]["to"] = "ghost"
        try:
            with open(path, "w", encoding="utf8") as f:
                f.write(old.replace(self.h1, "1" * 40))
            found = self.check(self.r2)
        finally:
            with open(path, "w", encoding="utf8") as f:
                f.write(old)
        # Both citations of round 1 fail, and the unrelated error still shows.
        self.assertEqual(len(found), 3, found)
        self.assertEqual(sum("git cannot read a commit of round 1" in v for v in found), 2, found)
        self.assertTrue(any("no box ghost" in v for v in found), found)

    def test_a_star_is_the_only_special_character(self):
        parts = self.r1["size"]["parts"]
        parts[3].update(files=2, lines=3)
        parts.insert(3, {"name": "Id", "class": "LEFT-TO-READ", "paths": ["src/[id]*"], "files": 1, "lines": 1,
                         "checked": "NOT-READ"})
        self.assertEqual(self.check(self.r1), [])
        parts[3]["paths"] = ["src/?id?.py"]
        self.assertTrue(any("matches no changed file" in v for v in self.check(self.r1)))

    def test_a_committed_folder_is_not_a_missing_file(self):
        path = os.path.join(self.task, R1 + ".md")
        with open(path, encoding="utf8") as f:
            old = f.read()
        try:
            with open(path, "w", encoding="utf8") as f:
                f.write(old.replace("- **Location:** —", "- **Location:** `src/`"))
            self.assertEqual(self.check(self.r1), [])
            self.r1["steps"][3]["no_code"] = "NOT-COMMITTED"
            self.one(self.r1, "no_code must be NO-LOCATION")
        finally:
            with open(path, "w", encoding="utf8") as f:
                f.write(old)

    def test_a_location_outside_the_repository_is_not_committed(self):
        path = os.path.join(self.task, R1 + ".md")
        with open(path, encoding="utf8") as f:
            old = f.read()
        try:
            for outside in ("../other/x.md:3", "/etc/hosts"):
                with open(path, "w", encoding="utf8") as f:
                    f.write(old.replace("`.adp/t/audit-log.md`", f"`{outside}`"))
                self.assertEqual(self.check(self.r1), [], outside)
        finally:
            with open(path, "w", encoding="utf8") as f:
                f.write(old)
        self.r1["steps"][0]["code"]["path"] = "../x.py"
        self.one(self.r1, "steps[1]", "../x.py is not in commit")

    def test_a_name_that_starts_with_two_dots_is_inside(self):
        # Only a first name that is exactly .. leaves the repository. Every check reads a path through blob.
        sh(self.repo, "checkout", "-q", "-b", "dots", self.h2)
        head = put(self.repo, {"..data/x.py": "d = 1\n"})
        sh(self.repo, "checkout", "-q", "later")
        self.assertIsNotNone(check_walk.blob(head, "..data/x.py"))
        self.assertIsNone(check_walk.blob(head, "../data/x.py"))

    def test_a_submodule_is_committed_and_has_no_code(self):
        # A submodule is listed as a commit, not a blob. A moved one must fail an old citation.
        sh(self.repo, "checkout", "-q", "-b", "moving", self.h2)
        os.makedirs(os.path.join(self.repo, "sub"), exist_ok=True)
        heads = []
        for commit in (self.h1, self.h2, self.h2):
            sh(self.repo, "update-index", "--add", "--cacheinfo", f"160000,{commit},sub")
            heads.append(put(self.repo, {"src/c.py": f"c = {len(heads)}\n"}))
        sh(self.repo, "checkout", "-q", "later")
        folder = os.path.join(self.task, "moving")
        os.makedirs(folder, exist_ok=True)
        rounds = {}
        for k, head in enumerate(heads, 1):
            rounds[k] = os.path.join(folder, f"pr-review-PR8-2026120{k}-r{k}.md")
            with open(rounds[k], "w", encoding="utf8") as f:
                f.write(REVIEW.format(head=head, base=self.base, k=k, prior="", opened="PR-MNT-001", closed="—",
                                      carried="—", rows="", findings=entry("PR-MNT-001", "`sub`")))
        cite = lambda old, now: list(check_walk.check_support(
            "part", {"round": old, "quote": f"I read the full diff of round {old}"}, ["sub"], now, rounds,
            check_walk.read_review(rounds[now])))
        self.assertEqual(cite(1, 2), ["part: sub changed after round 1"])
        self.assertEqual(cite(2, 3), [])
        walk = {"flow": {"boxes": [{"id": "s", "label": "s", "changed": True}]},
                "steps": [{"headline": "h", "boxes": ["s"], "findings": ["PR-MNT-001"], "no_code": "NO-LOCATION"}],
                "findings": [{"id": "PR-MNT-001", "says": "s", "asks": "a"}]}
        review = check_walk.read_review(rounds[3])
        self.assertEqual(list(check_walk.check_steps(walk, review, folder, None)), [])
        walk["steps"][0]["no_code"] = "NOT-COMMITTED"
        self.assertEqual(list(check_walk.check_steps(walk, review, folder, None)),
                         ["steps[1] 'h': no_code must be NO-LOCATION"])

    def test_a_path_that_is_a_file_on_either_side_needs_an_excerpt(self):
        # We build both commits from a scratch index, so the working tree and its branch stay as they are.
        env = dict(ENV, GIT_INDEX_FILE=os.path.join(self.repo, ".git", "types-index"))
        run = lambda *a, text=None: subprocess.run(["git", *a], cwd=self.repo, env=env, input=text, check=True,
                                                   capture_output=True, text=True).stdout.strip()
        file = lambda text: run("hash-object", "-w", "--stdin", text=text)

        def commit(entries, parent):
            run("read-tree", "--empty")
            for mode, sha, path in entries:
                run("update-index", "--add", "--cacheinfo", f"{mode},{sha},{path}")
            return run("commit-tree", "-p", parent, "-m", "x", run("write-tree"))
        gitlink = ("160000", self.h1)
        before = commit([(*gitlink, "vend"), ("100644", file("w = 1\n"), "was/x.py"), ("100644", file("b = 1\n"), "back")], self.h2)
        after = commit([("100644", file("v = 1\n"), "vend"), ("100644", file("w = 2\n"), "was"), (*gitlink, "back")], before)
        folder = os.path.join(self.task, "types")
        os.makedirs(folder, exist_ok=True)
        review = os.path.join(folder, "pr-review-PR9-20261201-r1.md")
        ids = {"vend": "PR-COR-101", "was": "PR-COR-102", "back": "PR-COR-103"}
        with open(review, "w", encoding="utf8") as f:
            f.write(REVIEW.format(head=after, base=before, k=1, prior="", opened=", ".join(ids.values()), closed="—",
                                  carried="—", rows="", findings="".join(entry(i, f"`{p}`") for p, i in ids.items())))
        for path, fid in ids.items():
            walk = {"flow": {"boxes": [{"id": "s", "label": "s", "changed": True}]},
                    "steps": [{"headline": "h", "boxes": ["s"], "findings": [fid], "no_code": "NO-LOCATION"}],
                    "findings": [{"id": i, "says": "s", "asks": "a"} for i in ids.values()]}
            found = list(check_walk.check_steps(walk, check_walk.read_review(review), folder, None))
            self.assertIn(f"steps[1] 'h': {path} is committed, so the step needs an excerpt", found, path)

    def test_no_code_only_where_no_code_exists(self):
        step = self.r1["steps"][0]
        code = step.pop("code")
        step["no_code"] = "NOT-COMMITTED"
        self.one(self.r1, "src/a.py is committed, so the step needs an excerpt")
        step["code"] = code
        self.one(self.r1, "every form matches")
        del step["no_code"]
        self.r1["steps"][2]["no_code"] = "NO-LOCATION"
        self.one(self.r1, "no_code must be NOT-COMMITTED")

    def test_references_resolve(self):
        self.r1["flow"]["edges"][0]["to"] = "ghost"
        self.one(self.r1, "flow.edges[1]: no box ghost")
        del self.r1["flow"]["edges"]
        self.assertEqual(self.check(self.r1), [])
        self.r1["steps"][0]["boxes"] = ["ghost"]
        self.one(self.r1, "steps[1]", "no box ghost")
        self.r1["steps"][0]["boxes"] = ["a"]
        self.r1["flow"]["boxes"].append(self.r1["flow"]["boxes"][0])
        self.one(self.r1, "a appears twice")

    def test_each_limit(self):
        def over(change, word):
            walk = copy.deepcopy(self.r1)
            change(walk)
            found = self.check(walk)
            self.assertTrue(any(word in v for v in found), (word, found))
        step = lambda w: w["steps"][0]
        over(lambda w: w["steps"].extend([w["steps"][1]] * 4), "8 items, at most 7")
        over(lambda w: w["flow"]["boxes"].extend({"id": f"b{i}", "label": "b", "changed": True} for i in range(7)), "9 items, at most 8")
        over(lambda w: step(w).update(headline="x" * 71), "71 characters, at most 70")
        over(lambda w: step(w).update(explanation="x" * 241), "241 characters, at most 240")
        over(lambda w: step(w).update(findings=["PR-COR-001"] * 4), "4 items, at most 3")
        over(lambda w: step(w)["code"].update(text=["x"] * 17), "17 items, at most 16")
        for key in ("says", "asks", "closes"):
            over(lambda w: w["findings"][0].update({key: "x" * 161}), "161 characters, at most 160")
        table = lambda c, r, cell="x": {"columns": ["c"] * c, "rows": [{"cells": [cell] * c}] * r}
        over(lambda w: w["findings"][0].update(comparison=table(5, 1)), "5 items, at most 4")
        over(lambda w: w["findings"][0].update(comparison=table(2, 5)), "5 items, at most 4")
        over(lambda w: w["findings"][0].update(comparison=table(2, 1, "x" * 61)), "61 characters, at most 60")
        over(lambda w: w["findings"][0].update(comparison={"columns": ["a", "b"], "rows": [{"cells": ["1", "2", "3"]}]}), "does not fit 2")
        over(lambda w: w["findings"][0].update(comparison={"columns": ["a", "b"], "rows": [{"cells": ["1", "2"], "wrong": [2]}]}), "does not fit 2")

    def test_broken_files_give_one_line(self):
        path = os.path.join(self.task, R1 + ".walk.json")
        with open(path, "w", encoding="utf8") as f:
            f.write("{")
        self.assertIn("not valid JSON", check_walk.check_file(path)[0])
        self.r1["review"] = R2 + ".md"
        with open(path, "w", encoding="utf8") as f:
            json.dump(self.r1, f)
        self.assertIn("does not match this file's name", check_walk.check_file(path)[0])
        with open(path, "w", encoding="utf8") as f:
            f.write("[]")
        self.assertIn("is not of type object", check_walk.check_file(path)[0])

    def test_sizes_prints_each_file(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            check_walk.main(["--sizes", self.base, self.h1])
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[-1], "total\t11\t7 files")
        self.assertIn("LOCKFILE\t1\tpackage-lock.json", lines)

    def test_it_runs_from_a_subfolder(self):
        self.check(self.r1)
        os.chdir(os.path.join(self.repo, "src"))
        try:
            self.assertEqual(check_walk.check_file(os.path.join(self.task, R1 + ".walk.json")), [])
        finally:
            os.chdir(self.repo)


class Fixtures(unittest.TestCase):
    def test_the_seeded_round_1_walkthrough_passes_its_check(self):
        sys.path.insert(0, os.path.join(HERE, "fixtures"))
        import build_fixtures
        old = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            build_fixtures.build_walkthrough_round_2(tmp)
            os.chdir(tmp)
            try:
                found = check_walk.check_file(".adp/LGR-04-balance/pr-review-local-20261010-r1.walk.json")
            finally:
                os.chdir(old)
        self.assertEqual(found, [])


class Samples(unittest.TestCase):
    def test_samples_fit_the_schema(self):
        files = glob.glob(os.path.join(HERE, "..", "examples", "walkthroughs", "*.walk.json"))
        self.assertEqual(len(files), 2)
        for path in files:
            with open(path, encoding="utf8") as f:
                self.assertEqual(list(check_walk.violations(json.load(f), SCHEMA, SCHEMA)), [], path)


if __name__ == "__main__":
    unittest.main()
