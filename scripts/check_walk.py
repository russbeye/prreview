#!/usr/bin/env python3
"""Check a walkthrough file against its schema, its review file, and git.

Usage: check_walk.py <walkthrough file>...
       check_walk.py --sizes <base> <head>

Run it inside the reviewed repository. The first form prints one line per
violation and exits 1, or prints nothing and exits 0. The second form prints the
class and the changed lines of each file in the diff, so the reviewer can fill
in the size part before the write.

A cleared step has no finding behind it, so nothing else on record would
contradict a wrong excerpt there. That is why we look for every excerpt in the
named commit. We search for the text and not for the line number, because a
reviewer's line number can be off by one.

We derive the class of each file from git alone. A comment in the diff could talk
a reviewer into calling a file generated, and a PR can edit its own .gitattributes.
So we read that attribute from the merge base.
"""
import glob
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA = os.path.join(HERE, "..", "schemas", "pr-walk.schema.json")
ID = r"PR-[A-Z]+-\d{3,}"
# A personal git setting or the PR's own .gitmodules can change the counts or drop a path, so we pin
# each one that does. GitHub counts with myers. We turn diff.relative off with a setting and not with
# --no-relative, because git before 2.28 rejects that option and ignores the unknown setting.
DIFF = ["-c", "diff.relative=false", "diff", "--no-renames", "--no-ext-diff", "--no-textconv", "--diff-algorithm=myers",
        "--ignore-submodules=none", "-z"]
TYPES = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool}


def git(*args, stdin=None, env=None):
    r = subprocess.run(["git", *args], input=stdin, capture_output=True, env=env)
    if r.returncode:
        raise LookupError(r.stderr.decode("utf8", "replace").strip().split("\n")[0])
    return r.stdout.decode("utf8", "surrogateescape")


def violations(value, rule, root, at="file"):
    """Yield each way that value breaks rule. We support only the keywords that our schema uses."""
    if "$ref" in rule:
        yield from violations(value, root["$defs"][rule["$ref"].rsplit("/", 1)[1]], root, at)
    if "const" in rule and value != rule["const"]:
        yield f"{at}: {value!r} is not {rule['const']!r}"
    if "enum" in rule and value not in rule["enum"]:
        yield f"{at}: {value!r} is not one of {', '.join(rule['enum'])}"
    if "type" in rule:
        kind = TYPES[rule["type"]]
        # Python counts True as an integer, and JSON Schema does not.
        if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
            yield f"{at}: {value!r:.60} is not of type {rule['type']}"
            return
    if isinstance(value, str):
        if len(value) < rule.get("minLength", 0):
            yield f"{at}: {len(value)} characters, at least {rule['minLength']} needed"
        if len(value) > rule.get("maxLength", len(value)):
            yield f"{at}: {len(value)} characters, at most {rule['maxLength']} allowed"
        if "pattern" in rule and not re.fullmatch(rule["pattern"], value):
            yield f"{at}: {value!r} does not match {rule['pattern']}"
    if isinstance(value, int) and value < rule.get("minimum", value):
        yield f"{at}: {value} is below {rule['minimum']}"
    if isinstance(value, list):
        if len(value) < rule.get("minItems", 0):
            yield f"{at}: {len(value)} items, at least {rule['minItems']} needed"
        if len(value) > rule.get("maxItems", len(value)):
            yield f"{at}: {len(value)} items, at most {rule['maxItems']} allowed"
        for i, item in enumerate(value, 1):
            yield from violations(item, rule.get("items", {}), root, f"{at}[{i}]")
    if isinstance(value, dict):
        for key in rule.get("required", []):
            if key not in value:
                yield f"{at}: {key} is missing"
        for key, needs in rule.get("dependentRequired", {}).items():
            for need in needs:
                if key in value and need not in value:
                    yield f"{at}: {key} needs {need} beside it"
        props = rule.get("properties", {})
        for key, item in value.items():
            if key in props:
                yield from violations(item, props[key], root, f"{at}.{key}")
            elif rule.get("additionalProperties") is False:
                yield f"{at}: unknown key {key}"
    for sub in rule.get("allOf", []):
        yield from violations(value, sub, root, at)
    if "oneOf" in rule:
        found = [list(violations(value, sub, root, at)) for sub in rule["oneOf"]]
        if sum(not f for f in found) != 1:
            why = " | ".join(f[0] for f in found if f) or "every form matches"
            yield f"{at}: exactly one form must hold ({why})"


def diff_files(base, head):
    """Return the class and the changed lines of each path in the diff, as GitHub shows the diff."""
    base = git("merge-base", base, head).strip()
    raw = git(*DIFF, "--raw", "--no-abbrev", base, head).split("\0")[:-1]
    gone, new, blobs = {}, {}, {}
    for meta, path in zip(raw[::2], raw[1::2]):
        old_mode, mode, old_blob, blob, status = meta.lstrip(":").split(" ")
        blobs[path] = [(b if b.strip("0") else None, m) for b, m in ((old_blob, old_mode), (blob, mode))]
        if status == "D":
            gone[path] = (old_mode, old_blob)
        elif status == "A":
            new[path] = (mode, blob)
    both = set(gone.values()) & set(new.values())
    moved = {p for p, key in [*gone.items(), *new.items()] if key in both}
    # A PR can mark its own file -diff, and so can a personal attributes file. Git then prints a dash in
    # place of the count, and --text does not change that. So we make the binary call with git's own
    # default test, and we count a text file that git calls binary again where no attribute applies.
    # A submodule entry names a commit, which is not a blob and may not be in this clone.
    binary = nul_blobs([b for pair in blobs.values() for b, m in pair if b and m != "160000"])
    sizes = {}
    for row in git(*DIFF, "--numstat", base, head).split("\0")[:-1]:
        added, removed, path = row.split("\t", 2)
        if binary.intersection(b for b, _ in blobs[path]):
            sizes[path] = 0
        elif added == "-":
            sizes[path] = plain_count(blobs[path])
        else:
            sizes[path] = int(added) + int(removed)
    attrs = base_attributes(base, list(sizes))
    generated = {p for p, v in zip(attrs[::3], attrs[2::3]) if v in ("set", "true")}
    with open(SCHEMA, encoding="utf8") as f:
        locks = json.load(f)["$defs"]["lockfileName"]["enum"]

    def kind(path):
        if path in moved:
            return "MOVED"
        if os.path.basename(path) in locks:
            return "LOCKFILE"
        return "GENERATED" if path in generated else "LEFT-TO-READ"
    return {p: (kind(p), n) for p, n in sizes.items()}


def nul_blobs(ids):
    """Return the ids among ids whose first 8000 bytes hold a NUL, which is how git spots a binary file."""
    r = subprocess.run(["git", "cat-file", "--batch"], input="".join(i + "\n" for i in ids).encode(), capture_output=True)
    out, at, found = r.stdout, 0, set()
    for i in ids:
        end = out.index(b"\n", at)
        head = out[at:end].split(b" ")
        if len(head) != 3:
            raise LookupError(out[at:end].decode("utf8", "replace"))
        size = int(head[2])
        if b"\0" in out[end + 1:end + 1 + min(size, 8000)]:
            found.add(i)
        at = end + 2 + size
    return found


def base_attributes(base, paths):
    """Return git check-attr output for linguist-generated, read from the .gitattributes of base alone.

    Git also reads core.attributesFile and .git/info/attributes, and no flag turns those off. So we
    ask an empty bare repository that borrows this clone's objects, where neither personal file exists.
    """
    try:
        objects = os.path.abspath(git("rev-parse", "--git-common-dir").strip()) + "/objects"
        with tempfile.TemporaryDirectory() as tmp:
            # A personal template could hold info/attributes, and a personal default could pick another hash.
            git("init", "-q", "--bare", "--template=", "--object-format=" + git("rev-parse", "--show-object-format").strip(), tmp)
            with open(os.path.join(tmp, "objects", "info", "alternates"), "w", encoding="utf8") as f:
                f.write(objects + "\n")
            return git("-c", "core.attributesFile=/dev/null", "--git-dir", tmp, "check-attr", "--source", base, "-z",
                       "--stdin", "linguist-generated", stdin="\0".join(paths).encode("utf8", "surrogateescape"),
                       env=dict(os.environ, GIT_ATTR_NOSYSTEM="1")).split("\0")
    except LookupError:
        # Git before 2.41 cannot read attributes from a commit, and git before 2.29 cannot pick the hash.
        # So we leave every file to read.
        return []


def plain_count(pair):
    """Return the changed lines between the two sides of a path, counted outside the repository with no attributes.

    Each side is an id and a mode. Git shows a submodule side as one line that names its commit, so we
    write that line in place of a blob.
    """
    with tempfile.TemporaryDirectory() as tmp:
        for name, (i, mode) in zip("ab", pair):
            if not i:
                text = b""
            elif mode == "160000":
                text = f"Subproject commit {i}\n".encode()
            else:
                text = subprocess.run(["git", "cat-file", "blob", i], capture_output=True, check=True).stdout
            with open(os.path.join(tmp, name), "wb") as f:
                f.write(text)
        env = dict(os.environ, GIT_ATTR_NOSYSTEM="1", GIT_CEILING_DIRECTORIES=os.path.dirname(tmp))
        # A low core.bigFileThreshold calls a text file binary for its size alone, so we lift it here.
        r = subprocess.run(["git", "-c", "core.attributesFile=/dev/null", "-c", "core.bigFileThreshold=64g", *DIFF,
                            "--no-index", "--numstat", "a", "b"], cwd=tmp, env=env, capture_output=True, text=True)
    # Git prints nothing for two equal files, which happens on a mode change or an empty new file.
    if not r.stdout:
        return 0
    added, removed = r.stdout.split("\t")[:2]
    if "-" in (added, removed):
        raise LookupError(f"git cannot count the lines of blob {pair[1][0] or pair[0][0]}")
    return int(added) + int(removed)


def blob(commit, path, kinds=("blob", "commit")):
    """Return the id of path at commit, or None when the commit holds no such entry of those kinds.

    A submodule is an entry of kind commit, and its id changes when the PR moves it.
    """
    # Git rejects a path outside the repository, and no commit can hold one.
    if os.path.isabs(path) or os.path.normpath(path).split("/")[0] == "..":
        return None
    for row in git("ls-tree", "--full-tree", "-z", commit, "--", ":(literal)" + path).split("\0")[:-1]:
        meta, name = row.split("\t", 1)
        if name == path and meta.split(" ")[1] in kinds:
            return meta.split(" ")[2]
    return None


def section(text, name):
    m = re.search(rf"^## {name}[ \t]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1) if m else ""


def field(text, name):
    m = re.search(rf"^- \*\*{name}:\*\*(.*)$", text, re.M)
    return m.group(1).strip() if m else ""


def read_review(path):
    with open(path, encoding="utf8") as f:
        text = f.read()
    target, verdict = section(text, "Review Target"), section(text, "Review Verdict")
    found = section(text, "Findings")
    # A re.split with one group gives the text before the first entry, then each id and its entry.
    parts = re.split(rf"^### \[({ID})\]", found, flags=re.M)
    return {"base": field(target, "Base"), "head": field(target, "Head"),
            "entries": dict(zip(parts[1::2], parts[2::2])),
            "open": set(re.findall(ID, field(verdict, "Opened") + field(verdict, "Carried open"))) | set(parts[1::2]),
            "closed": set(re.findall(ID, field(verdict, "Closed"))),
            "rows": [l for l in (section(text, "Quality Coverage") + section(text, "Prior Findings")).splitlines()
                     if l.startswith(("|", "- ")) and not re.match(r"\| Criterion \||\|[-| :]+$", l)],
            # A size part may also cite the line where the verdict says what the review covered.
            "basis": [field(verdict, "Confidence basis")]}


def siblings(path):
    """Return the review file of each round of the same PR up to this one, by round number."""
    folder, name = os.path.split(path)
    stem, last = re.match(r"(pr-review-(?:PR\d+|local)-)\d+-r(\d+)\.md$", name).groups()
    out = {}
    for other in os.listdir(folder or "."):
        m = re.match(re.escape(stem) + r"\d{8}-r(\d+)\.md$", other)
        if m and int(m.group(1)) <= int(last):
            out[int(m.group(1))] = os.path.join(folder, other)
    return int(last), out


def check_support(at, support, paths, now, rounds, review, basis=False):
    """Yield each problem with a citation that covers paths."""
    cited = rounds.get(support["round"])
    if not cited:
        yield f"{at}: no review file of this PR for round {support['round']}"
        return
    old = read_review(cited)
    if not any(support["quote"] in row for row in old["rows"] + (old["basis"] if basis else [])):
        also = ", or in the verdict's Confidence basis" if basis else ""
        yield f"{at}: the quote is not in a Quality Coverage row or a Prior Findings line of round {support['round']}{also}"
    if support["round"] == now:
        return
    # An old check says nothing about a file that changed after it.
    try:
        pairs = [(git("merge-base", old["base"], old["head"]).strip(), git("merge-base", review["base"], review["head"]).strip()),
                 (old["head"], review["head"])]
        changed = [p for p in paths if any(blob(a, p) != blob(b, p) for a, b in pairs)]
    except LookupError as e:
        # A force-push can take an earlier head out of the clone. Only the citations of that round fail.
        yield f"{at}: git cannot read a commit of round {support['round']}, so cite this round: {e}"
        return
    for path in changed:
        yield f"{at}: {path} changed after round {support['round']}"


def check_size(size, files, support):
    """Yield each difference between the size part and the diff."""
    taken = {}
    for i, part in enumerate(size["parts"], 1):
        at = f"size.parts[{i}] {part['name']!r}"
        if part["paths"] == "REST":
            continue
        for pattern in part["paths"]:
            # Only a star is special, because a path such as app/[id]/page.ts is common.
            star = re.compile(".*".join(map(re.escape, pattern.split("*"))))
            hits = [p for p in files if star.fullmatch(p)]
            if not hits:
                yield f"{at}: {pattern} matches no changed file"
            for p in hits:
                if taken.setdefault(p, i) != i:
                    yield f"{at}: {p} is also in part {taken[p]}"
    rest = [i for i, part in enumerate(size["parts"], 1) if part["paths"] == "REST"]
    left = [p for p in files if p not in taken]
    if len(rest) > 1:
        yield "size.parts: only one part can be REST"
    if left and not rest:
        yield f"size.parts: no part holds {', '.join(left[:5])}" + (f" and {len(left) - 5} more" if len(left) > 5 else "")
    for p in left:
        taken[p] = rest[0] if rest else 0
    for i, part in enumerate(size["parts"], 1):
        at = f"size.parts[{i}] {part['name']!r}"
        mine = [p for p in files if taken[p] == i]
        for p in mine:
            if files[p][0] != part["class"]:
                yield f"{at}: {p} is {files[p][0]}, not {part['class']}"
        want = (len(mine), sum(files[p][1] for p in mine))
        if (part["files"], part["lines"]) != want:
            yield f"{at}: says {part['files']} files and {part['lines']} lines, git says {want[0]} and {want[1]}"
        if part["paths"] == "REST" and part["checked"] not in ("READ", "NOT-READ"):
            yield f"{at}: a REST part is READ or NOT-READ"
        if "support" in part:
            yield from support(at, part["support"], mine, basis=True)
    want = (len(files), sum(n for _, n in files.values()))
    if (size["files"], size["lines"]) != want:
        yield f"size: says {size['files']} files and {size['lines']} lines, git says {want[0]} and {want[1]}"


def locations(ids, folder):
    """Return the paths that the Location lines of these findings name.

    We read every review file of the task, because a PR round can carry a finding that a local
    round opened.
    """
    out = set()
    for path in glob.glob(os.path.join(glob.escape(folder), "pr-review-*.md")):
        entries = read_review(path)["entries"]
        for i in ids:
            for token in re.findall(r"`([^`]+)`", field(entries.get(i, ""), "Location")):
                out.add(re.sub(r":\d[\d,:-]*$", "", token))
    return out


def check_steps(walk, review, folder, support):
    """Yield each problem with the flow, the steps, and the finding texts."""
    boxes = [b["id"] for b in walk["flow"]["boxes"]]
    for b in sorted({b for b in boxes if boxes.count(b) > 1}):
        yield f"flow.boxes: {b} appears twice"
    for i, e in enumerate(walk["flow"].get("edges", []), 1):
        for end in (e["from"], e["to"]):
            if end not in boxes:
                yield f"flow.edges[{i}]: no box {end}"
    base = git("merge-base", review["base"], review["head"]).strip()
    known = review["open"] | review["closed"]
    shown = set()
    for i, step in enumerate(walk["steps"], 1):
        at = f"steps[{i}] {step['headline']!r}"
        for b in step["boxes"]:
            if b not in boxes:
                yield f"{at}: no box {b}"
        ids = step.get("findings", [])
        shown.update(ids)
        for f in ids:
            if f not in known:
                yield f"{at}: {f} is not a finding that this round opens, carries, or closes"
        if "code" in step:
            code = step["code"]
            commit = review["head"] if code["side"] == "RIGHT" else base
            found = blob(commit, code["path"], ("blob",))
            lines = git("cat-file", "blob", found).replace("\r\n", "\n").split("\n") if found else []
            n = len(code["text"])
            if not found:
                yield f"{at}: {code['path']} is not in commit {commit[:7]}"
            elif not any("".join(code["text"])) or not any(lines[k:k + n] == code["text"] for k in range(len(lines) - n + 1)):
                yield f"{at}: the excerpt is not in {code['path']} at {commit[:7]}"
        else:
            # A folder or a submodule is not a line of code, so a Location that names only those has no file to
            # show. A path that is a file at either commit still has one, whatever the other commit holds there.
            sides = (review["head"], base)
            paths = {p for p in locations(ids, folder) if any(blob(c, p, ("blob",)) for c in sides)
                     or not any(blob(c, p.rstrip("/"), ("tree", "commit")) for c in sides)}
            for p in sorted(paths):
                if blob(review["head"], p) or blob(base, p):
                    yield f"{at}: {p} is committed, so the step needs an excerpt"
            want = "NOT-COMMITTED" if paths else "NO-LOCATION"
            if step["no_code"] != want:
                yield f"{at}: no_code must be {want}"
        if "support" in step:
            yield from support(at, step["support"], [step["code"]["path"]])
    for f in sorted(known - shown):
        yield f"steps: {f} is in no step"
    texts = [f["id"] for f in walk["findings"]]
    for f in sorted(known - set(texts)):
        yield f"findings: no entry for {f}"
    for i, f in enumerate(walk["findings"], 1):
        at = f"findings[{i}] {f['id']}"
        if f["id"] not in known or texts.count(f["id"]) > 1:
            yield f"{at}: not a finding of this round, or an entry that appears twice"
        elif (f["id"] in review["open"]) != ("asks" in f):
            yield f"{at}: " + ("asks is missing" if f["id"] in review["open"] else "a closed finding has no asks")
        if "comparison" in f:
            width = len(f["comparison"]["columns"])
            for n, row in enumerate(f["comparison"]["rows"], 1):
                if len(row["cells"]) != width or any(w >= width for w in row.get("wrong", [])):
                    yield f"{at}: comparison row {n} does not fit {width} columns"


def check_file(path):
    """Return every violation in one walkthrough file."""
    with open(SCHEMA, encoding="utf8") as f:
        schema = json.load(f)
    try:
        with open(path, encoding="utf8") as f:
            walk = json.load(f)
    except ValueError as e:
        return [f"not valid JSON: {e}"]
    bad = list(violations(walk, schema, schema))
    if bad:
        return bad
    if os.path.basename(path) != walk["review"][:-3] + ".walk.json":
        return [f"review: {walk['review']} does not match this file's name"]
    beside = os.path.join(os.path.dirname(path), walk["review"])
    if not os.path.exists(beside):
        return [f"review: {walk['review']} is not beside this file"]
    review = read_review(beside)
    now, rounds = siblings(beside)

    def support(at, value, paths, basis=False):
        return check_support(at, value, paths, now, rounds, review, basis)
    try:
        files = diff_files(review["base"], review["head"])
        return [*check_size(walk["size"], files, support), *check_steps(walk, review, os.path.dirname(beside), support)]
    except LookupError as e:
        return [f"git cannot read a commit that the review names: {e}"]


def main(args):
    if args[0] == "--sizes":
        try:
            files = diff_files(args[1], args[2])
        except LookupError as e:
            sys.exit(f"git cannot read the diff: {e}")
        for path, (kind, n) in sorted(files.items(), key=lambda x: -x[1][1]):
            print(f"{kind}\t{n}\t{path}")
        print(f"total\t{sum(n for _, n in files.values())}\t{len(files)} files")
        return 0
    failed = False
    for path in args:
        for v in check_file(path):
            print(f"{path}: {v}")
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) < 2 or (sys.argv[1] == "--sizes" and len(sys.argv) != 4):
        sys.exit("usage: check_walk.py <walkthrough file>... | --sizes <base> <head>")
    sys.exit(main(sys.argv[1:]))
