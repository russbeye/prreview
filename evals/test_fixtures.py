"""Tests that the fixture audit logs carry the gate slots that ADP writes.

Usage: python3 evals/test_fixtures.py

We read each slot form from the ADP skill's references/gate-slots.md, so a change to
ADP's slot grammar fails here before it turns every eval case into an ADP-11 finding.
When the ADP skill is not installed, the tests skip.
"""
import glob
import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "fixtures"))
import build_fixtures

GATE_SLOTS = os.path.expanduser("~/.claude/skills/auditable-dev-protocol/references/gate-slots.md")
# The one case that seeds a missing slot, and the phase it leaves out.
SEEDED = {"adp-missing-slot": {3}}
REACHED = range(1, 8)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def slot_patterns(path):
    """Turn each phase row of the gate-slots table into a regex for that phase's slot line."""
    pats = {}
    for m in re.finditer(r"^\| (\d) \| [^|]+ \| `([^`]+)` \|$", read(path), re.M):
        form = re.escape(m.group(2))
        form = form.replace(re.escape("[developer]"), r"\S.*?").replace(re.escape("[answer]"), r".*?")
        form = form.replace(re.escape("[date]"), r"\d{4}-\d{2}-\d{2}")
        pats[int(m.group(1))] = re.compile("^" + form + "$", re.M)
    return pats


@unittest.skipUnless(os.path.exists(GATE_SLOTS), "the ADP skill is not installed")
class FixtureSlots(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pats = slot_patterns(GATE_SLOTS)
        cls.tmp = tempfile.TemporaryDirectory()
        cls.logs = {}
        for name, build in build_fixtures.BUILDERS.items():
            repo = os.path.join(cls.tmp.name, name)
            build(repo)
            cls.logs[name] = sorted(glob.glob(os.path.join(repo, ".adp", "*", "audit-log.md")))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_table_gives_every_phase(self):
        self.assertEqual(sorted(self.pats), list(range(1, 10)))

    def test_each_reached_phase_has_its_slot(self):
        for name, logs in self.logs.items():
            self.assertTrue(logs, name)
            for log in logs:
                text = read(log)
                missing = {n for n in REACHED if not self.pats[n].search(text)}
                self.assertEqual(missing, SEEDED.get(name, set()), (name, log))

    def test_slots_come_in_phase_order(self):
        for name, logs in self.logs.items():
            for log in logs:
                text = read(log)
                at = [self.pats[n].search(text).start() for n in REACHED if n not in SEEDED.get(name, set())]
                self.assertEqual(at, sorted(at), (name, log))


if __name__ == "__main__":
    unittest.main()
