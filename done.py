"""fium done: can this change merge? Every How we know row, measured where it left the base branch and now."""
import contextlib, hashlib, json, os, re, shutil, signal, statistics, subprocess, sys, tempfile, time
from fnmatch import fnmatch
from pathlib import Path

from check import CODE_EXT, SKIP_DIRS, base_branch, columns, git, metrics_table
from compare import DEFAULT_REL, NOISY, cap_for, cap_overrides, caps_line, change, env_row, globs, judge, new_limits, noise_file, parse_caps, runs_dir


def how_we_know(goals):
    # Each row's Run cell: `cmd` runs here and at the base; costly: `cmd` too, but only with --costly (an agent eval
    # spends tokens); live: `cmd` reads live state, so it runs only here. Anything else is for the user to check by
    # hand. A table without a Run column still lists its rows, so none goes missing.
    lines = metrics_table(goals)[1]
    if not lines:
        return []
    # A cell may hold a pipe written \|, as in a shell command.
    split = lambda l: [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", l.strip().strip("|"))]
    where_at, run_at = columns([c.lower() for c in split(lines[0])])
    cell = lambda cells, i: cells[i] if i is not None and len(cells) > i else ""
    rows = []
    for l in lines[2:]:
        cells = split(l)
        run = cell(cells, run_at)
        # when <glob> …: before it runs the row only when the change touches a file a glob matches (L5).
        m = re.fullmatch(r"(?:when\s+(.+?):\s+)?(?:(live|costly):\s*)?`(.+)`", run)
        # blocked: <reason> is a promise nothing can measure yet; it is listed, never holding done.
        blocked = re.match(r"blocked:\s*(.*)", run, re.I)
        rows.append({"goal": cells[0], "metric": cells[1] if len(cells) > 1 else "", "cmd": m[3] if m else None,
                     "kind": m[2] if m else "blocked" if blocked else None, "by_hand": run, "text": l,
                     "where": cell(cells, where_at), "when": m[1].split() if m and m[1] else None})
    return rows


# What judges a change, unless bench/judge names it: the benches, their baselines and noise bands. A test file is the
# change's own to write (W2), so done leaves tests out; fium try's loop holds them too.
JUDGE = ["bench/*", "test/*", "tests/*", "*noise.json", "*baseline.json"]


# Seconds a row's command may run before it and everything it started are stopped (fium done --timeout).
TIMEOUT = 3600


def execute(cmd, cwd):
    # What a command printed, kept raw so a cached base is read the same way as a fresh one.
    t = time.monotonic()
    p = subprocess.Popen(cmd, shell=True, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        (out, err), hung = p.communicate(timeout=TIMEOUT), None
    except BaseException as e:
        # Its own session holds whatever it started, so a server or an eval it left behind goes too, also when done
        # itself is stopped (a timeout's SIGTERM, ^C).
        os.killpg(p.pid, signal.SIGKILL)
        if not isinstance(e, subprocess.TimeoutExpired):
            raise
        (out, err), hung = p.communicate(), TIMEOUT
    raw = {"code": 124 if hung else p.returncode, "s": round(time.monotonic() - t, 2), "out": out[-20000:], "err": err[-20000:], "timeout": hung}
    lines = out.strip().splitlines()
    last = lines[-1].strip() if lines else ""
    if last.endswith(".json") and (Path(cwd) / last).is_file():
        raw["run"] = json.loads((Path(cwd) / last).read_text())
    return raw


def measure(raw, name):
    # A command's last line is either a run file (RULES.md K1), whose metrics count, or a number, named after its row.
    out = {"ok": raw["code"] == 0, "s": raw["s"], "metrics": {}, "limits": {}, "fails": f"timed out after {raw['timeout']}s" if raw.get("timeout") else "fails",
           "code": raw["code"], "stderr": next((l.strip() for l in reversed(raw["err"].splitlines()) if l.strip()), "")[:160]}
    lines = raw["out"].strip().splitlines()
    last = lines[-1].strip() if lines else ""
    if "run" in raw:
        out["metrics"], out["limits"] = dict(raw["run"].get("metrics", {})), raw["run"].get("limits", {})
        out["env"] = raw["run"].get("env")
        # A metric with a sample that isn't a number (a bench that wrote null) measured nothing; it's named, not judged.
        num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
        out["no_number"] = [n for n, m in out["metrics"].items() if not (m.get("samples") and all(map(num, m["samples"])))]
        for n in out["no_number"]:
            del out["metrics"][n]
    elif re.match(r"-?\d+(\.\d+)?(\s|$)", last) and not re.match(r"\d+ passed", last):
        # Its kind, for the row's cap, comes from the row's words: bytes, time, tokens, lines of code, else a count.
        kind = next((k for k, w in (("bytes", r"bytes|\bKB\b|\bMB\b"), ("time", r"\bms\b|seconds|\btime\b"), ("tokens", r"tokens"), ("loc", r"lines of code|\bloc\b"))
                     if re.search(w, name, re.I)), "count")
        out["metrics"] = {name: {"dir": "lower", "kind": kind, "samples": [float(last.split()[0])]}}
    else:
        out["last"] = last[:80]
    # A test runner's count of passing tests (node --test, unittest, pytest): fewer tests means less checked.
    text = raw["out"] + raw["err"]
    tests = re.findall(r"^[ℹ#] pass (\d+)$|^Ran (\d+) tests?|(\d+) passed", text, re.M)
    if tests:
        # A command may run several runners; their counts add up. unittest's "Ran N" counts every test it ran or
        # skipped, so its summary's skips, failures and errors come off: a skipped test checks nothing.
        not_passing = re.findall(r"(?:skipped|failures|errors)=(\d+)", " ".join(re.findall(r"^(?:OK|FAILED) \((.*)\)$", text, re.M)))
        passing = sum(int(next(x for x in t if x)) for t in tests) - sum(map(int, not_passing))
        out["metrics"]["tests passing"] = {"dir": "higher", "kind": "count", "samples": [float(passing)]}
    return out


def linked(repo):
    # Dependencies linked from another repo (file:../shared): node_modules holds a link, the same at the base and now,
    # so what changed over there is in neither side's tree. Each as (name, that repo's top).
    nm = Path(repo) / "node_modules"
    out = []
    for p in sorted([*nm.glob("*"), *nm.glob("@*/*")]) if nm.is_dir() else []:
        # A link into node_modules (pnpm's store, a worktree sharing the main checkout's) is installed, not a sibling's source.
        if p.is_symlink() and p.is_dir() and "node_modules" not in p.resolve().parts:
            top = git(p.resolve(), "rev-parse", "--show-toplevel").stdout.strip()
            if top and Path(top).resolve() != Path(repo).resolve():
                out.append((str(p.relative_to(nm)), Path(top)))
    return out


def siblings_key(repo):
    # Each linked repo's commit and what it has uncommitted, so a run of this tree or the base is read again once they move.
    h, links = hashlib.sha256(), linked(repo)
    for name, top in links:
        h.update(name.encode() + git(top, "rev-parse", "HEAD").stdout.encode() + git(top, "status", "--porcelain").stdout.encode()
                 + git(top, "diff", "HEAD").stdout.encode())
    return h.hexdigest()[:12] if links else ""


def base_cache(repo, sha):
    key = siblings_key(repo)
    return runs_dir(repo) / f"done-{sha}{'-' + key if key else ''}.raw.json"


def unmeasured_siblings(repo):
    # A linked repo with work its base branch doesn't have: uncommitted, or commits its base lacks.
    for name, top in linked(repo):
        ahead = git(top, "merge-base", "--is-ancestor", "HEAD", base_branch(top)).returncode
        if git(top, "status", "--porcelain").stdout.strip() or ahead:
            yield name, os.path.relpath(top, repo)


@contextlib.contextmanager
def copy_of(repo, sha):
    # A throwaway worktree of sha beside the repo, so a test that looks for a sibling checkout finds it.
    clear_left(repo)
    # A timeout stops done or try with SIGTERM; exiting instead of dying lets it remove its copy on the way out.
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda n, _: sys.exit(128 + n))
    wt = Path(tempfile.mkdtemp(prefix=f".fium-done-{repo.name}-{os.getpid()}-", dir=repo.parent))
    wt.rmdir()
    git(repo, "worktree", "add", "--detach", "-q", str(wt), sha)
    try:
        for dep in ("node_modules", ".venv"):
            if (repo / dep).is_dir():
                (wt / dep).symlink_to(repo / dep)
        yield wt
    finally:
        git(repo, "worktree", "remove", "--force", str(wt))
        shutil.rmtree(wt, ignore_errors=True)


def at_base(repo, sha, cmds, fresh=(), now=None, beside=lambda c, x: False, again=(), work=None):
    # The base is measured once per commit and kept only so the next done needn't redo it.
    cache = base_cache(repo, sha)
    have = json.loads(cache.read_text()) if cache.exists() else {}
    # A costly row runs against the live world (a browser's tabs, a model), so its base is measured now, beside the
    # current tree, never read back from an earlier run.
    # A confirmed keep's runs (fium try --confirm) are its measurement, costly ones included.
    # A command beside says so runs here right after (into now), so the load both see is the same.
    # A command in again is measured anew and kept, unlike a fresh one.
    need = [c for c in cmds if c not in have or not have[c].get("confirmed") and (c in fresh or c in again)]
    if need:
        with copy_of(repo, sha) as wt:
            for c in need:
                have[c] = execute(c, wt)
                if now is not None and beside(c, have[c]):
                    now[c] = execute(c, work or repo)
        cache.parent.mkdir(parents=True, exist_ok=True)
        # A failed measurement isn't kept, so the next done tries it again.
        cache.write_text(json.dumps({c: x for c, x in have.items() if x["code"] == 0 and (c not in fresh or x.get("confirmed"))}))
    return have


def clear_left(repo):
    # A done killed outright (SIGKILL) leaves its copy of the base; its name holds its pid, so one still running stays.
    prefix = str(repo.parent.resolve() / f".fium-done-{repo.name}-")
    for wt in re.findall(r"^worktree (.+)$", git(repo, "worktree", "list", "--porcelain").stdout, re.M):
        pid = wt[len(prefix):].split("-")[0] if wt.startswith(prefix) else ""
        try:
            pid.isdigit() and os.kill(int(pid), 0)
        except ProcessLookupError:
            git(repo, "worktree", "remove", "--force", wt)
        except PermissionError:
            pass


def live_before(repo, sha):
    # Live state has no commit to read it at, so a change's before for its live rows is read once, when the plan is
    # frozen (K3), and kept beside the base's cache.
    f = runs_dir(repo) / f"done-{sha}.live.json"
    return f, (json.loads(f.read_text()) if f.exists() else {})


def keep_live(repo, base, res):
    # A keep's own live readings are the before of what comes after it; a row it didn't run keeps the one it had.
    f = live_before(repo, git(repo, "rev-parse", "HEAD").stdout.strip())[0]
    f.write_text(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "raw": {**live_before(repo, base)[1].get("raw", {}), **res["live"]}}))


def checkout(repo):
    return hashlib.sha256(str(Path(repo).resolve()).encode()).hexdigest()[:8]


def contract_file(repo, sha):
    # What this change set out to do, agreed when the plan was frozen (W1), kept beside the base's cache, never in the repo (K3).
    # A checkout's own: another session's change from the same commit agreed something else.
    f = runs_dir(repo) / f"done-{sha}-{checkout(repo)}.contract.json"
    shared = runs_dir(repo) / f"done-{sha}.contract.json"
    return shared if shared.exists() and not f.exists() else f


def agree(repo, sha, expect, left_out, print=print):
    f = contract_file(repo, sha)
    have = json.loads(f.read_text()) if f.exists() else {}
    # Bugs recorded before the plan (--bug) stay owed beside it.
    bugs = [i for i in have.get("items", []) if i.get("bug")]
    if len(bugs) < len(have.get("items", [])):
        print(f"contract_set: this change's contract was agreed at {have['at']}: {'; '.join(i['what'] for i in have['items'])}. "
              f"Changing it is the user's call: on their word, delete {f} and --start again")
        return 1
    retry = "fium done --start " + " ".join(f'--expect "{w}" "{c}"' for w, c in expect)
    if not left_out:
        print(f"no_left_out: say what this plan leaves out or simulates, as the user was told: {retry} --left-out \"<what>\" for each, or --left-out none")
        return 1
    # Each test runs once before any code is written (W2): one that already passes can't show the new behaviour. Any
    # failure counts as red, an import of code not written yet included.
    green = [(w, c) for w, c in expect if execute(c, repo)["code"] == 0]
    if green and tree(repo, sha)["change"]:
        # Agreed once its code is written: the test still has to fail on the code the change started from.
        green = passing_at_start(repo, sha, green)
    if green:
        print(f"already_passes: {'; '.join(f'`{c}` ({w})' for w, c in green)} passes before any code is written, so it doesn't "
              f"test the new behaviour: make it fail first, then: {retry}")
        return 1
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "items": [{"what": w, "cmd": c} for w, c in expect] + bugs,
                             "left_out": [x for x in left_out if x.lower() != "none"],
                             # The tests as agreed: one changed later still has to pass as it was.
                             "tests": as_agreed(repo, sha, [c for _, c in expect])}))
    save_verdict(repo, None, [], unmet=[w for w, _ in expect] + [i["what"] for i in bugs], base=sha)
    print(f"fium done --start: the contract, against {sha[:7]}: {'; '.join(w for w, _ in expect)}")
    return 0


def bug(repo, sha, pairs, print=print):
    # A bug found while working (W3) is one more result the change owes, with the test that fails on it. Nobody agreed
    # it, so it is no plan for what the change adds, and it is never the user's to settle.
    f = contract_file(repo, sha)
    have = json.loads(f.read_text()) if f.exists() else {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "items": [], "left_out": [], "tests": {}}
    if green := [f"`{c}` ({w})" for w, c in pairs if execute(c, repo)["code"] == 0]:
        print(f"already_passes: {'; '.join(green)} passes now, so it doesn't fail on the bug: write the test that does, then fium done --bug again")
        return 1
    new = [w for w, _ in pairs]
    if taken := [i["what"] for i in have["items"] if i["what"] in new and not i.get("bug")]:
        print(f"name_taken: {'; '.join(taken)} is a result this change already agreed: give the bug its own words")
        return 1
    # Its test as it reads now: changed later, it still has to pass as recorded. Recorded again, its command is replaced.
    tests = as_agreed(repo, sha, [c for _, c in pairs])
    have["items"] = [i for i in have["items"] if i["what"] not in new] + [{"what": w, "cmd": c, "bug": True, "tests": tests} for w, c in pairs]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(have))
    was = saved_verdict(repo) or {}
    was = was if was.get("base") == sha else {}
    said = f"Not done: {'; '.join(new)}, a bug found on the way, isn't fixed yet. Fix it."
    # The last verdict stands, with one more thing owed: the turn end reads it before fium done runs again.
    save_verdict(repo, 1, [*(was.get("said") or []), said], unmet=list(dict.fromkeys([*(was.get("unmet") or []), *new])), base=sha,
                 full=[*(was.get("lines") or []), said], key=was.get("tree"), broke=was.get("broke") or ())
    print(f"fium done --bug: held until fixed, against {sha[:7]}: {'; '.join(new)}")
    return 0


def lost(repo, tests):
    # The agreed files that no longer hold every line they were agreed with. One that gained lines is a test being written.
    return {t: {"text": text} for t, text in tests.items() if not (repo / t).is_file() or set(text.splitlines()) - set((repo / t).read_text(errors="ignore").splitlines())}


def as_agreed(repo, sha, cmds):
    # What judges a result, as agreed: the test files this change touched and, of the files a command names (by path or
    # dotted module), those in a test folder or new with the change. Code that was already there is what a change edits.
    words = [w for c in cmds for w in re.findall(r"[\w./-]+", c)]
    words += ["/".join(w.split(".")[:n]) + ".py" for w in words for n in range(1, w.count(".") + 2)]
    judges = {l for a in (("diff", "--name-only", "--diff-filter=A", sha), ("ls-files", "--others", "--exclude-standard"), ("ls-files", "--", *TESTS))
              for l in git(repo, *a).stdout.splitlines()}
    return {t: (repo / t).read_text(errors="ignore") for t in dict.fromkeys([*changed_files(repo, sha, TESTS), *words]) if t in judges and (repo / t).is_file()}


def owed(repo, sha):
    # The results this change agreed that don't pass here now, but for one the user agreed can wait.
    f, yes = contract_file(repo, sha), agreed(repo, sha)[1]
    waits = lambda i: not i.get("bug") and f"{i['what']}: {yes['needs'].get(i['what'])}" in yes["given"]
    return [i["what"] for i in (json.loads(f.read_text())["items"] if f.exists() else []) if not waits(i) and execute(i["cmd"], repo)["code"]]


def changed_files(repo, sha, specs=(".",)):
    # What differs from sha now, files not yet added included.
    return (git(repo, "diff", "--name-only", "--no-renames", sha, "--", *specs).stdout
            + git(repo, "ls-files", "--others", "--exclude-standard", "--", *specs).stdout).splitlines()


def bring(repo, wt, files):
    # What's gone goes first: a folder may have become a file, or a file a folder.
    for f in sorted(files, key=lambda f: os.path.lexists(repo / f)):
        if (wt / f).is_dir() and not (wt / f).is_symlink():
            shutil.rmtree(wt / f)
        elif os.path.lexists(wt / f):
            (wt / f).unlink()
        if not os.path.lexists(repo / f):
            continue
        (wt / f).parent.mkdir(parents=True, exist_ok=True)
        if (repo / f).is_dir() and not (repo / f).is_symlink():
            # A submodule, or a repo inside this one.
            shutil.copytree(repo / f, wt / f, symlinks=True, ignore=shutil.ignore_patterns(".git", "node_modules"))
        else:
            shutil.copy2(repo / f, wt / f, follow_symlinks=False)


def passing_at_start(repo, sha, expect):
    # Those whose command passes in a copy of sha that has today's tests, so what fails is the code, not a missing test.
    with copy_of(repo, sha) as wt:
        bring(repo, wt, changed_files(repo, sha, TESTS))
        return [(w, c) for w, c in expect if execute(c, wt)["code"] == 0]


@contextlib.contextmanager
def with_old(repo, old):
    # The tree as it is now, in a copy where each file in old reads as it did: {path: its text, or the commit to take it from}.
    with copy_of(repo, "HEAD") as wt:
        bring(repo, wt, changed_files(repo, "HEAD"))
        for f, was in old.items():
            (wt / f).parent.mkdir(parents=True, exist_ok=True)
            if isinstance(was, dict):
                (wt / f).write_text(was["text"])
            else:
                git(wt, "checkout", "-q", was, "--", f)
        yield wt


# bench/ files that set how a project is judged, not benches a row runs: an edit to one is always the user's to OK.
SETS = {f"bench/{n}" for n in ("judge", "inert", "checks", "improve", "affects.json", "learn.json")}


def judge_edits(repo, sha, rows, cmds, fixed, agreed_to):
    # The judge files this change edited, as (those to judge with as they were, those only the user can OK). A row that runs
    # can be judged with the old file; an agent eval or a live row (fixed) isn't run twice, so what they use is the user's.
    judges = globs(repo, "judge", [g for g in JUDGE if not g.startswith("test")])
    tests = {l.split("\t")[2]: l.split("\t")[1] for l in git(repo, "diff", "--numstat", "--no-renames", sha, "--", *TESTS).stdout.splitlines()}
    # A test that only gains lines checks more, unless a row runs that file as its bench.
    named_in = lambda f: f.startswith("bench/") or any(r["cmd"] and f in r["cmd"] for r in rows)
    changed = [f for st, f in (l.split("\t", 1) for l in git(repo, "diff", "--name-status", "--no-renames", sha).stdout.splitlines() if "\t" in l)
               if st != "A" and any(fnmatch(f, g) for g in judges) and not (tests.get(f) == "0" and not named_in(f)) and f not in agreed_to]
    def words(c):
        # A command and what the scripts it names say, package.json's too for npm and its kin.
        named = [w for w in re.findall(r"[\w./-]+", c) if (repo / w).is_file()] + ["package.json"] * bool(re.match(r"\s*(npm|pnpm|yarn|bun)\b", c))
        return " ".join([c] + [(repo / w).read_text(errors="ignore") for w in named if (repo / w).is_file()])
    uses = lambda f, cs: any(re.search(rf"(?<![\w-]){re.escape(Path(f).parts[0])}(?![\w-])", words(c)) for c in cs)
    ask = [f for f in changed if f in SETS or uses(f, fixed) or not (uses(f, cmds) or cmds and (f in tests or f.endswith("noise.json")))]
    return [f for f in changed if f not in ask], ask


def start(repo, sha, expect=(), left_out=(), print=print):
    if expect and agree(repo, sha, expect, left_out, print):
        return 1
    goals = (repo / "GOALS.md").read_text() if (repo / "GOALS.md").exists() else ""
    rows = [r for r in how_we_know(goals) if r["kind"] == "live"]
    f, have = live_before(repo, sha)
    if have and expect:
        # The contract was all that was missing; the live rows' before already stands.
        return 0
    if have:
        print(f"before_read: this change's before was read at {have['at']}; delete {f} to read it again")
        return 1
    raw = {c: execute(c, repo) for c in dict.fromkeys(r["cmd"] for r in rows)}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "raw": raw}))
    print(f"fium done --start: before of {len(rows)} live rows, against {sha[:7]}")
    for r in rows:
        print(f"  {r['metric']}: " + reading(measure(raw[r["cmd"]], r["metric"]), r))
    return 0


def named(name, text):
    return bool(re.search(r"(?<![\w.])" + re.escape(name) + r"(?!\w)", text, re.I))


def claims(name, text):
    # A row names a metric by its exact name, or by a pattern in backticks where <...> stands for any part.
    return bool(named(name, text) or any(
        re.fullmatch(re.sub(r"<[^>]+>", ".+", re.escape(p).replace("\\<", "<").replace("\\>", ">")), name)
        for p in re.findall(r"`([^`]*<[^`>]+>[^`]*)`", text)))


def reading(m, row):
    # What a row read: its one number, or a run file's metrics, those the row names first.
    ms = m["metrics"]
    if not ms:
        return m.get("last") or "no output"
    mine = [n for n in ms if claims(n, row["where"]) or claims(n, row["text"])] or list(ms)
    return ", ".join((f"{n}: " if len(ms) > 1 or n != row["metric"] else "") + f"{statistics.median(ms[n]['samples']):g}" for n in mine)


# Fewer net lines than this is a fix or a tweak; at this many a change adds something a user can do.
ADDS = 20


def code(f):
    # Tests, benches and docs aren't code here.
    return Path(f).suffix in CODE_EXT and not Path(f).name.startswith(".") and not (SKIP_DIRS | {"bench"}) & set(Path(f).parts)


def added_code(repo, sha):
    # Net lines of code the change adds since sha, files not yet added included.
    n = 0
    for l in git(repo, "diff", "--numstat", sha).stdout.splitlines():
        a, d, f = l.split("\t", 2)
        if a != "-" and code(f):
            n += int(a) - int(d)
    for f in git(repo, "ls-files", "--others", "--exclude-standard").stdout.splitlines():
        if code(f):
            n += len((repo / f).read_text(errors="ignore").splitlines()) if (repo / f).is_file() else 0
    return n


# A test shows nobody anything new, so a change only to tests keeps what was looked at by hand (W6).
TESTS = [f":(glob){g}" for g in ("**/test/**", "**/tests/**", "**/test_*", "**/*_test.*", "**/*.test.*", "**/*.spec.*")]
NOT_TESTS = [t.replace("(", "(exclude,") for t in TESTS]


def tree(repo, sha=None):
    # The tree as it stands, read before any row runs and without writing to the repo.
    #   key: HEAD, what's uncommitted or untracked and the repos it links: this tree's last run is read back while it holds;
    #   change: the change since sha, tests aside, the same before a commit and after it, None when nothing changed. Code not yet
    #     added counts; other untracked files don't, since a bench leaves its run files there;
    #   dirty: anything uncommitted or untracked at all.
    untracked = git(repo, "ls-files", "--others", "--exclude-standard").stdout
    new = [f for f in untracked.splitlines() if code(f) and (repo / f).is_file()]
    diff = git(repo, "diff", sha, "--", ".", *NOT_TESTS).stdout + "".join(f + (repo / f).read_text(errors="ignore") for f in new) if sha else ""
    return {"key": tree_key(repo, untracked), "change": hashlib.sha256(diff.encode()).hexdigest()[:16] if diff else None,
            "dirty": bool(git(repo, "status", "--porcelain").stdout.strip())}


def tree_key(repo, untracked=None):
    untracked = git(repo, "ls-files", "--others", "--exclude-standard").stdout if untracked is None else untracked
    h = hashlib.sha256(git(repo, "rev-parse", "HEAD").stdout.encode() + git(repo, "diff", "HEAD", "--binary").stdout.encode())
    if untracked.strip():
        h.update(untracked.encode() + subprocess.run(["git", "hash-object", "--stdin-paths"], cwd=repo, input=untracked,
                                                     capture_output=True, text=True).stdout.encode())
    h.update(siblings_key(repo).encode())
    return h.hexdigest()


def paths(where):
    # The files a by-hand row covers: its Where cell's backticked paths or globs. A command (it has a space) isn't one.
    return [w for w in re.findall(r"`([^`]+)`", where) if " " not in w]


def touched(repo, sha, globs):
    # Whether the change since sha, files not yet added included, touches any of globs.
    files = git(repo, "diff", "--name-only", sha).stdout.splitlines() + git(repo, "ls-files", "--others", "--exclude-standard").stdout.splitlines()
    return any(fnmatch(f, g) for f in files for g in globs)


def looked(repo, sha):
    # What was looked at for each by-hand row of this change (W6), kept beside the base's cache, never in the repo (K3).
    f = runs_dir(repo) / f"done-{sha}.hand.json"
    return f, (json.loads(f.read_text()) if f.exists() else {})


def look(repo, sha, notes):
    f, have = looked(repo, sha)
    by_hand = [r["metric"] for r in how_we_know((repo / "GOALS.md").read_text() if (repo / "GOALS.md").exists() else "")
               if not r["cmd"] and r["kind"] != "blocked"]
    for words, saw in notes:
        rows = [m for m in by_hand if words.lower() in m.lower()]
        if len(rows) != 1 or not saw.strip():
            sys.exit(f'no_such_row: fium done --by-hand "{words}": name one row checked by hand by words from its metric, then what you looked at. '
                     f"The rows: {'; '.join(by_hand) or 'none'}")
        have[rows[0]] = {"saw": saw.strip(), "change": tree(repo, sha)["change"]}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(have))


def agreed(repo, sha):
    # What the user agreed to for this change (--ok), and what only they can give (--needs), kept beside the base's cache
    # (K3, K5), per checkout: another session's change from the same commit is another question.
    f = runs_dir(repo) / f"done-{sha}-{checkout(repo)}.agreed.json"
    have = {"grew": {}, "limits": {}, "dropped": [], "judge": [], "pending": [], "unjudged": [], "given": [], "needs": {}, **(json.loads(f.read_text()) if f.exists() else {})}
    return f, have


def keep_agreed(repo, sha, res):
    f, have = agreed(repo, sha)
    have["grew"].update({n: res["verdicts"][n]["run"] for n in res["grew"]})
    for k in ("dropped", "pending", "unjudged"):
        have[k] = sorted({*have[k], *res[k]})
    have["judge"] = sorted({*have["judge"], *res["judge"].values()})
    # Raising a limit lets the number reach where it stood when the user saw it.
    have["limits"].update(res["raised"])
    have["grew"].update({n: res["verdicts"][n]["run"] for n in res["raised"]})
    have["given"] = sorted({*have["given"], *res["needs"]})
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(have))


# What --needs calls code no row can reach.
LINES = "lines of code"


def need(repo, sha, pairs):
    # A result or a row that waits on a credential, a device or a fact only the user has: theirs to settle, not the agent's.
    f, have = agreed(repo, sha)
    c = contract_file(repo, sha)
    can = [i["what"] for i in (json.loads(c.read_text())["items"] if c.exists() else []) if not i.get("bug")] + \
        [r["metric"] for r in how_we_know((repo / "GOALS.md").read_text() if (repo / "GOALS.md").exists() else "")]
    can = [*dict.fromkeys(can), LINES]
    for words, what in pairs:
        hit = [x for x in can if x == words] or [x for x in can if words.lower() in x.lower()]
        if len(hit) != 1 or not what.strip():
            sys.exit(f'no_such_item: fium done --needs "{words}": name one result or row by its words, then the credential, device or fact '
                     f"only the user can give. The items: {'; '.join(can) or 'none'}")
        have["needs"][hit[0]] = what.strip()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(have))


def short(cmd):
    return cmd if len(cmd) <= 60 else cmd[:57] + "..."


MERGES = "Nothing got worse past its cap and nothing broke: it can merge."


def started_file(repo):
    return runs_dir(repo) / "started.json"


def on_branch(repo):
    return git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()


def change_base(repo, branch, carry="pin"):
    # Where this change started. On the base branch itself, merge-base is HEAD, so a commit would drop the contract, the
    # by-hand notes and the live befores kept for the old one: the base --start saw holds while it's an ancestor of HEAD,
    # until a verdict says the change can merge.
    mb = git(repo, "merge-base", branch, "HEAD").stdout.strip()
    f = started_file(repo)
    have = json.loads(f.read_text()) if f.exists() else {}
    pin = have.get(str(repo))
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    if pin and mb == head and not git(repo, "merge-base", "--is-ancestor", pin, "HEAD").returncode:
        return pin
    if carry and pin and pin != mb and have.get(f"{repo}:branch") == on_branch(repo) and (carry == "copy" or not git(repo, "merge-base", "--is-ancestor", pin, mb).returncode):
        # The base moved on under an open change on its own branch (merged in, or a later one named): what it agreed, was
        # OK'd and was looked at moves with it, and so does where it started unless the later base was only named (--base).
        for kind in (f"-{checkout(repo)}.contract.json", ".contract.json", f"-{checkout(repo)}.agreed.json", ".hand.json", ".live.json"):
            was, now = (runs_dir(repo) / f"done-{s}{kind}" for s in (pin, mb)); was.exists() and not now.exists() and now.write_text(was.read_text())
        carry == "pin" and pin_base(repo, mb)
    return mb


def pin_base(repo, sha):
    f = started_file(repo)
    have = json.loads(f.read_text()) if f.exists() else {}
    if sha:
        have.update({str(repo): sha, f"{repo}:branch": on_branch(repo)})
    else:
        have.pop(str(repo), None), have.pop(f"{repo}:branch", None)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(have))


def done_main(a):
    global TIMEOUT
    TIMEOUT = a.timeout
    repo = Path(git(".", "rev-parse", "--show-toplevel").stdout.strip() or ".").resolve()
    branch = base_branch(repo, a.base)
    if a.last:
        sys.exit(reprint(repo))
    if a.ok is not None and (not a.ok.strip() or a.start):
        sys.exit('bad_args: --ok takes the user\'s own words on what a fium done held, never with --start: fium done --ok "<what they said>"')
    if a.start and a.bug:
        sys.exit("bad_args: --bug records a bug and nothing else: run it alone, then fium done")
    if a.start and a.skip_live:
        sys.exit("bad_args: --start measures live rows; run done --skip-live without --start")
    sha = change_base(repo, branch, "copy" if a.base else "pin")
    if a.start:
        pin_base(repo, sha)
        sys.exit(start(repo, sha, a.expect or (), a.left_out or ()))
    if a.bug:
        if a.by_hand or a.needs or a.ok is not None:
            sys.exit("bad_args: --bug records a bug and nothing else: run it alone, then fium done")
        pin_base(repo, sha)
        sys.exit(bug(repo, sha, a.bug))
    if a.by_hand:
        look(repo, sha, a.by_hand)
    if a.needs:
        need(repo, sha, a.needs)
    pinned = started_file(repo).exists() and str(repo) in json.loads(started_file(repo).read_text())
    said = []
    def tee(*x, **kw):
        said.append(" ".join(map(str, x)))
        a.json or print(*x, **kw)
    res = done(repo, sha, branch, a.costly, print=tee, skip_live=a.skip_live, need_contract=True, full=a.full, reread=bool(a.by_hand) and not a.costly)
    code, ok = whose_move(res), None
    if not pinned and not res["dirty"] and sha == git(repo, "rev-parse", "HEAD").stdout.strip():
        # Judged against itself, a clean tree says nothing about a change; the verdict its change went in on stays.
        tee(f"nothing_to_judge: the tree is clean and is where a change would start ({sha[:7]}). To judge commits already on "
            f"{branch}, name the one before them: fium done --base <commit>")
        a.json and print(json.dumps({"code": 1, "base": sha, "holds": holds(res), "rows": res["rows"]}))
        sys.exit(1)
    if res["improve"] and not git(repo, "status", "--porcelain").stdout.strip() and not any(res[k] for k, _, w in HOLDS if w == "agent" and k != "unimproved"):
        # Where the feature first worked: what fium try measures an improvement from.
        f = contract_file(repo, sha)
        had = json.loads(f.read_text()) if f.exists() else {}
        had and not had.get("worked") and f.write_text(json.dumps({**had, "worked": git(repo, "rev-parse", "HEAD").stdout.strip()}))
    left = lambda whose: "; ".join(dict.fromkeys(f"{h['what']} ({h['state']})" for h in holds(res) if h["whose"] == whose))
    if code and a.ok:
        # The user's OK settles what only they decide (K3), never what the agent must fix.
        if code == 1:
            tee(f"fix_first: {left('agent')}. The user's OK covers only what's theirs to decide: fix these, then fium done --ok again")
        else:
            tee(f"The user OKs what was left: {', '.join(dict.fromkeys(h['state'] for h in holds(res)))}. Their words: \"{a.ok.strip()}\". It can merge.")
            keep_agreed(repo, sha, res)
            code, ok = 0, a.ok.strip()
    elif code == 1:
        tee(f"Your move: {left('agent')}. Keep going until these are settled, without asking: the user's OK can't clear them."
            + (" What's theirs to decide waits until then." if left("user") else ""))
    elif code:
        tee(f"Only the user's decisions are left. Ask them once, all together: {left('user')}. On their yes: fium done --ok \"<their words>\"")
    save_verdict(repo, code, [l for l in "\n".join(said).splitlines() if not l.startswith(" ")], unmet=res["unmet"], base=sha,
                 full="\n".join(said).splitlines(), key=res["tree"], ok=ok, broke=res["blocked"])
    if a.json:
        print(json.dumps({"code": code, "base": sha, "holds": holds(res), "rows": res["rows"]}))
    if code:
        sys.exit(code)
    pin_base(repo, None)
    ok or a.json or print(MERGES)


# Seconds a run stays good for recording a look on the same tree (fium done --by-hand).
REREAD = 1800


# Each list done returns, as the state it leaves a change in and whose move it is: the agent's to fix, or the user's to decide.
HOLDS = [("unmet", "result not met", "agent"), ("uncontracted", "adds code with no contract", "agent"), ("blocked", "broke or crossed a limit", "agent"), ("hard", "got worse, held hard", "agent"), ("unmeasured", "couldn't measure", "agent"), ("unseen", "not checked by hand", "agent"), ("unshown", "adds code no number shows", "agent"),
         ("unbuilt", "marked blocked, not built", "agent"), ("unimproved", "not better than before", "agent"),
         ("grew", "got worse past its margin", "user"), ("pending", "costly, not run", "user"), ("judge", "edits what judges it", "user"), ("dropped", "dropped from How we know", "user"),
         ("unjudged", "nothing to compare it with", "user"),
         ("needs", "waits on something only the user can give", "user")]


# Where bench/improve asks for it: how far a number has to move to count as better, and the measured tries that miss
# before it's the user's to settle.
IMPROVES, TRIES = 0.01, 3


def misses(repo, sha):
    # The ideas fium try measured for this change and dropped.
    log = runs_dir(repo) / "tries.jsonl"
    rows = [json.loads(l) for l in log.read_text().splitlines() if l.strip()] if log.exists() else []
    return [r["idea"] for r in rows if r.get("change") == f"{sha}-{checkout(repo)}" and r["status"] in ("discard", "crash")]


def whose_move(res):
    # fium done's exit code: 1 while anything is the agent's to do, 3 once only the user's decisions are left, 0 to land it.
    return min((1 if whose == "agent" else 3 for key, _, whose in HOLDS if res[key]), default=0)


def holds(res):
    # Everything keeping a change open, each with the goal and row it came from and, for a number, its before, after and cap.
    out = []
    for key, state, whose in HOLDS:
        for w in res[key]:
            v = res["verdicts"].get(w) or next((t for t in res["rows"] if w in (t["row"], t["cmd"]) or w.startswith(t["row"] + " (")), {})
            out.append({"state": state, "what": w, "whose": whose, "key": key, "goal": v.get("goal"),
                        "row": v.get("row"), **{k: v[k] for k in ("base", "run", "cap") if k in v}})
    return out


def verdict_file(repo):
    return runs_dir(repo) / "verdicts.json"


def save_verdict(repo, code, lines, unmet=(), base=None, full=None, key=None, ok=None, broke=()):
    # The last verdict per checkout, kept outside the repo (K3): what a turn-end check reads when the output was filtered.
    f = verdict_file(repo)
    have = json.loads(f.read_text()) if f.exists() else {}
    old = have.get(str(Path(repo).resolve())) or {}
    have[str(Path(repo).resolve())] = {"code": code, "head": git(repo, "rev-parse", "HEAD").stdout.strip(),
                                       "at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()), "said": [l for l in lines if not l.startswith(("fium done:", "  "))][-8:],
                                       "unmet": list(unmet), "broke": list(broke), "session": os.environ.get("CLAUDE_CODE_SESSION_ID"), "base": base, "lines": full, "tree": key, "ok": ok,
                                       # earlier verdicts, newest first: a turn-end check judges a landing on the one it went in on
                                       "past": ([{k: old.get(k) for k in ("code", "said", "at", "ok")}] if old else []) + old.get("past", [])[:3]}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(have))


def saved_verdict(repo):
    f = verdict_file(repo)
    return (json.loads(f.read_text()) if f.exists() else {}).get(str(Path(repo).resolve()))


def reprint(repo):
    # The last verdict, as fium done printed it, for an agent that filtered or lost the output: nothing runs again.
    v = saved_verdict(repo)
    if not v or not v.get("lines") or v.get("code") is None:
        print("no_verdict: fium done hasn't judged this checkout yet; run fium done")
        return 1
    print("\n".join(v["lines"] + ([MERGES] if v["code"] == 0 and not v.get("ok") else [])))
    if v.get("tree") != tree_key(repo):
        print(f"stale_verdict: the tree changed since this verdict ({v['at']}); run fium done to judge it as it is now")
        return v["code"] or 3
    return v["code"]


def done(repo, sha, branch, with_costly=False, print=print, skip_live=False, need_contract=False, full=False, reread=False):
    # Every How we know row at sha and now, printed under its goal; returns what blocks, what grew and each verdict.
    goals = (repo / "GOALS.md").read_text() if (repo / "GOALS.md").exists() else ""
    rows = how_we_know(goals)
    # Read before any row runs: a bench may write into the tree.
    now_tree = tree(repo, sha)
    now_change, saw, unseen, still_open = now_tree["change"], looked(repo, sha)[1], [], []
    label = {}
    for r in rows:
        label.setdefault(r["cmd"], r["metric"])
    # A row the change adds (neither its metric nor its command was in the base's table) has no base to fail at: what
    # it reads is new. Rewording one of the two keeps a row what it was.
    base_goals = git(repo, "show", f"{sha}:GOALS.md").stdout
    then = how_we_know(base_goals)
    was, ran = {r["metric"] for r in then}, {r["cmd"] for r in then if r["cmd"]}
    old = lambda r: r["metric"] in was or r["cmd"] in ran
    fresh = {r["cmd"] for r in rows if r["cmd"]} - {r["cmd"] for r in rows if old(r)}
    # A live row whose before was read (start) is held to it like any row; a new one is read like a new row.
    live = {r["cmd"] for r in rows if r["kind"] == "live"}
    read = {c: x for c, x in live_before(repo, sha)[1].get("raw", {}).items() if c in label and measure(x, label[c])["metrics"]}
    for r in rows:
        if skip_live and r["kind"] == "live":
            r["kind"] = "skipped"
        elif r["kind"] == "live" and (r["cmd"] in read or r["cmd"] in fresh):
            r["kind"] = None
    # A row whose when-globs the change doesn't touch sits out, here and at the base, unless another row runs its command.
    idle = lambda r: r["when"] and not touched(repo, sha, r["when"])
    for r in rows:
        r["idle"] = bool(idle(r))
    rows_run = [r for r in rows if not r["idle"]]
    cmds = list(dict.fromkeys(r["cmd"] for r in rows_run if r["cmd"] and (not r["kind"] or r["kind"] == "costly" and with_costly)))
    costly = {r["cmd"] for r in rows if r["kind"] == "costly"}
    noisy = lambda c, x: [n for n, m in measure(x, label[c])["metrics"].items() if m.get("noisy", m.get("kind", "time") in NOISY)]
    # A tree measured last time reads the same again: its commands are read from that run. Not a timing, which measures
    # the machine as it is now, nor live state or an agent eval, whose base is measured fresh each time (at_base).
    here_file = runs_dir(repo) / "done-here.raw.json"
    kept_here = json.loads(here_file.read_text()) if here_file.exists() else {}
    # Each edit to what judges, with a stamp of what it left: agreed to once, it's asked again only when it changes.
    yes = agreed(repo, sha)[1]
    stamp = lambda e: hashlib.sha256((e + ((repo / e).read_text(errors="ignore") if (repo / e).is_file() else "")).encode()).hexdigest()[:16]
    # Held to what the project asked for before the change, like its caps.
    improve = not git(repo, "cat-file", "-e", f"{sha}:bench/improve").returncode
    redo = [c for c in cmds if c not in costly and c not in live and c not in fresh]
    swapped, judge_ask = judge_edits(repo, sha, rows, redo, {c for c in costly | live if c}, [e for e in changed_files(repo, sha) if stamp(e) in yes["judge"]])
    # A saved run reads the same only if the same version of each judge took it.
    by = [sha, swapped] if swapped else None
    same = kept_here.get("tree") == now_tree["key"] and kept_here.get("by") == by
    # Recording a look changes no file: on the tree this checkout just measured every row but a live one is read from that
    # run, timings too. Not later: a row can read what the tree doesn't hold (a build's output, the machine).
    reread = reread and same and kept_here.get("from") == checkout(repo) and time.time() - kept_here.get("at", 0) < REREAD
    reused = {c: x for c, x in kept_here.get("raw", {}).items() if c in label and c not in costly and c not in live and (reread or not noisy(c, x))} if same else {}
    # An edited judge never judges its own change: the rows run in a copy of this tree with it as the change found it, and
    # here too, for what the edit adds.
    with with_old(repo, {f: sha for f in swapped}) if swapped else contextlib.nullcontext(repo) as work:
        nf = noise_file(work)
        noise = json.loads(Path(nf).read_text()) if nf else {}
        rel = lambda name: noise.get("rel", {}).get(name, DEFAULT_REL)
        now = {}
        cache = base_cache(repo, sha)
        kept = json.loads(cache.read_text()) if cache.exists() else {}
        at = [c for c in cmds if c not in read and c not in fresh]
        # An agent eval's base runs every time anyway, so a timing in it is read here right after.
        have = {**at_base(repo, sha, at, costly, now, lambda c, x: c in costly and noisy(c, x)), **read}
        raw = {c: now.get(c) or reused.get(c) or execute(c, work if c in redo else repo)
               for c in dict.fromkeys(cmds + [r["cmd"] for r in rows_run if r["kind"] == "live"])}
        # A crash that doesn't come back says nothing about the base: what failed there and runs now runs there once more.
        # Never an agent eval, for its cost, nor what timed out, for the wait.
        crashed = [c for c in at if c in have and have[c]["code"] and not have[c].get("timeout") and not raw[c]["code"] and c not in costly]
        if crashed:
            have.update(at_base(repo, sha, crashed))
        # A timing is judged against the kept base first. Only one that reads worse or too close to call, or better where
        # that's what the change has to show, has the base timed
        # again, with now right after it, so the load both see is the same: a machine's load drifts over a day.
        def off(c):
            b, h = measure(have[c], label[c]), measure(raw[c], label[c])
            return any(judge(n, b["metrics"][n], h["metrics"].get(n), rel(n), None)["verdict"] in ("worse", "inconclusive", *(["better"] if improve else []))
                       for n in noisy(c, have[c]) if n in h["metrics"])
        again = [c for c in at if c in have and c not in now and not have[c].get("confirmed") and not (reread and c in reused) and have[c]["code"] == 0 and raw[c]["code"] == 0 and off(c)]
        if again:
            have.update(at_base(repo, sha, again, (), now, lambda c, x: True, again, work))
            raw.update({c: now[c] for c in again if c in now})
    # A command that failed at the base and runs now was fixed, if it runs in a copy of this tree too. If it doesn't, no copy
    # can run it (it reads what a build left), so nothing judged it. Nor did anything judge its numbers, fixed or not.
    mended, uncopied = [c for c in redo if have[c]["code"] and not raw[c]["code"]], []
    if mended and not swapped:
        with with_old(repo, {}) as wt:
            uncopied = [c for c in mended if execute(c, wt)["code"]]
        mended = [c for c in mended if c not in uncopied]
    edited = {c: kept_here.get("edited", {}).get(c) if c in reused else None for c in redo} if swapped else {}
    edited = {c: x or execute(c, repo) for c, x in edited.items()}
    # An old judge the new code can't run with says nothing: the edited one's numbers show, and the user OKs the edit.
    cant = {c: raw[c] for c in edited if raw[c]["code"] and not edited[c]["code"]}
    raw.update({c: edited[c] for c in cant})
    base = {c: measure(raw, label[c]) for c, raw in have.items() if c in cmds}
    new_row = {c for c in cmds if c in fresh and c not in base}
    base.update({c: {"ok": True, "s": 0, "metrics": {}, "limits": {}} for c in new_row})
    here_file.parent.mkdir(parents=True, exist_ok=True)
    # Saved as the tree stands after its rows ran, run files they left included, so the next run on it matches.
    after = tree_key(repo)
    here_file.write_text(json.dumps({"tree": after, "by": by, "from": checkout(repo), "at": kept_here["at"] if reread else time.time(), "raw": {c: x for c, x in raw.items() if c not in live and c not in cant and x["code"] == 0},
                                     "edited": {c: x for c, x in edited.items() if x["code"] == 0}}))
    here = {c: measure(x, label[c]) for c, x in raw.items()}
    # A limit the edited judge loosens: the old one still judges, and past its limit the raise is the user's to OK (K5).
    raised, newer = {}, {}
    for c in edited:
        # What only the edited judge reads is new; a row it breaks is broken; its count of passing tests is the tests' own.
        mine = measure(edited[c], label[c])
        counted = {n: m for n, m in mine["metrics"].items() if n == "tests passing"}
        here[c] = {**here[c], "metrics": {**mine["metrics"], **here[c]["metrics"], **counted}, "limits": {**mine["limits"], **here[c]["limits"]}} if mine["ok"] else mine
        limit, newer[c] = here[c]["limits"], mine
        raised.update({n: v for n, v in mine["limits"].items() if c not in cant and n in limit and n in mine["metrics"]
                       and (v > limit[n] if mine["metrics"][n].get("dir", "lower") == "lower" else v < limit[n])})
    # A change is held to the base's caps, never to ones it wrote itself (K5): a new Caps line waits on the user's word.
    caps, wrote = (parse_caps(base_goals) if base_goals else parse_caps(goals)), parse_caps(goals)
    let = yes["grew"]
    over, past_old = [], []
    print(f"fium done: {'this tree' if now_tree['dirty'] else 'HEAD'} against {branch} at {sha[:7]}")
    if reread and all(c in reused for c in redo):
        print("Nothing changed since the last run: its rows are read from the last run, not run again.")
    for name, rel_path in unmeasured_siblings(repo):
        print(f"{name} is linked from {rel_path}: its changes aren't measured here; judge them in that repo.")
    # The contract comes first: what the change set out to do, each result met once its command passes here.
    contract = json.loads(contract_file(repo, sha).read_text()) if contract_file(repo, sha).exists() else {}
    items = contract.get("items", [])
    if items:
        print("What this change set out to do")
    unmet, results, needs = [], {}, []
    for i in items:
        # A command a row ran here already says the same thing again.
        x = results[i["what"]] = edited.get(i["cmd"]) or raw.get(i["cmd"]) or execute(i["cmd"], repo)
        if not x["code"] and i.get("bug") and (edited_since := lost(repo, i.get("tests", {}))):
            # A bug's test changed since it was recorded: it passes as it was, or the bug isn't fixed.
            with with_old(repo, edited_since) as wt:
                x = results[i["what"]] = execute(i["cmd"], wt)
        tail = (x["out"] + x["err"]).strip().splitlines()[-1:] or [""]
        print(f"  {'met' if not x['code'] else 'not met':>9}  {i['what']}" + (f": {tail[0][:80]}" if x["code"] else ""))
        unmet += [i["what"]] if x["code"] else []
    if "left_out" in contract:
        print(f"  Left out or simulated, as agreed: {'; '.join(contract['left_out'])}" if contract["left_out"] else "  Left out or simulated: nothing, by the agreed plan")
    # Each row shows under its goal's name from the Goals list, so nobody has to look a number up.
    titles = dict(re.findall(r"^(\d+)\.\s+\*\*(.+?)\.?\*\*", metrics_table(goals)[0], re.M))
    # A number a row moved to a command of its own (L5), or a bare number its command now names in a run file, is the
    # same number, judged where it is now, not missing.
    for c in cmds:
        # Only from a command that still ran: one that broke lost its numbers.
        for n in [n for n in base[c]["metrics"] if n not in here[c]["metrics"] and n != "tests passing" and here[c]["ok"]]:
            to = next((d for d in cmds if d != c and n in here[d]["metrics"]), None)
            if to:
                base[to]["metrics"].setdefault(n, base[c]["metrics"].pop(n))
                if n in base[c]["limits"]:
                    base[to]["limits"] = {**base[to]["limits"], n: base[c]["limits"][n]}
    for c in cmds:
        b, h = base[c], here[c]
        named_now = [n for n in h["metrics"] if n != "tests passing"]
        if label[c] in b["metrics"] and label[c] not in h["metrics"] and len(named_now) == 1:
            b["metrics"].setdefault(named_now[0], b["metrics"][label[c]])
            del b["metrics"][label[c]]
    # A command's metrics show under the row whose Where names them, else whose text does, else its first row.
    owner = {}
    for c in cmds:
        users = [i for i, r in enumerate(rows) if r["cmd"] == c and r["kind"] != "live"]
        for name in {**base[c]["metrics"], **here[c]["metrics"]}:
            owner[(c, name)] = ([i for i in users if claims(name, rows[i]["where"])] or
                                [i for i in users if claims(name, rows[i]["text"])] or users)[0]
    # A new row that runs a stand-in shows nothing real, unless the plan agreed to simulate something.
    stand_in = lambda r: not old(r) and re.search(r"\b(dry|stub|fake|mock)\b", f"{r['cmd'] or ''} {r['where']}", re.I)
    blocked, hard, grew, pending, unmeasured, unjudged, no_base, failed, verdicts, news, table = [], [], [], [], [], [], [], [], {}, [], []
    broke = {}
    # By default a row shows only when something in it moved or needs doing, and then without its unchanged numbers;
    # --full shows them all. Each line is loud (shows the row), context (shown with it) or quiet (--full only).
    buf, shown, hid = [], [None], []
    say = lambda text, kind="ctx": buf.append((text, kind))

    def flush(r):
        if buf and (full or any(k == "loud" for _, k in buf)):
            if r["goal"] != shown[0]:
                print(titles.get(r["goal"], f"Goal {r['goal']}"))
                shown[0] = r["goal"]
            print(f"  {r['metric']}")
            for text, kind in buf:
                if full or kind != "quiet":
                    print(text)
        hid.extend(k for _, k in buf if k == "quiet" or not full and not any(k == "loud" for _, k in buf))
        buf.clear()
    for at_row, r in enumerate(rows):
        at_row and flush(rows[at_row - 1])
        c = r["cmd"]
        if r["idle"] and c not in cmds:
            say(f"       {r['by_hand']}: nothing changed in {', '.join(r['when'])}", "quiet")
            table.append({"goal": titles.get(r["goal"], f"Goal {r['goal']}"), "row": r["metric"], "cmd": c, "from": "not touched"})
            continue
        # Where the row's number came from; a base read back from an earlier done is kept, not measured again.
        table.append({"goal": titles.get(r["goal"], f"Goal {r['goal']}"), "row": r["metric"], "cmd": c, "from": "blocked" if r["kind"] == "blocked" else "by hand" if not c else
                      "live" if r["kind"] == "live" or c in read else "not run" if c not in here else "new" if c in new_row else
                      "kept base" if kept.get(c) == have.get(c) else "measured now"})
        if r["kind"] == "skipped":
            table[-1]["from"] = "not run"
            say(f"       live `{short(c)}`: not run (--skip-live)", "loud")
            unmeasured.append(f"{r['metric']} (live skipped)")
            continue
        if r["kind"] == "blocked":
            say(f"       {r['by_hand']}", "loud")
            still_open.append(r["metric"])
            continue
        if not c:
            # A row nobody can run is satisfied only by what was looked at for this change, shown here (W6).
            s = saw.get(r["metric"])
            how = r["by_hand"] or "no Run cell"
            covers = paths(r["where"])
            if not now_change:
                say(f"       {how}: nothing changed since {branch}", "quiet")
            elif covers and not touched(repo, sha, covers):
                say(f"       {how}: nothing changed in {', '.join(covers)}", "quiet")
            elif s:
                fresh_look = s["change"] == now_change
                say(f"       {how}{'' if fresh_look else ', before the tree changed'}: " + s["saw"].replace("\n", "\n         "), "ctx" if fresh_look else "loud")
                unseen += [] if fresh_look else [r["metric"]]
            else:
                say(f"       {how}: nothing recorded", "loud")
                unseen.append(r["metric"])
            continue
        if r["kind"] == "live":
            got = here[c]["metrics"]
            say(f"       live `{short(c)}`: " + (reading(here[c], r) + " now" if got else ("" if here[c]["ok"] else here[c]["fails"] + ", ")
                                                     + (here[c].get("last") or "no output")), "loud")
            # Live state is the row's only reading, so a row that read no number measured nothing. A before nobody read can't
            # be read any more, so it's said, never held.
            (no_base if got else unmeasured).append(f"{r['metric']} (live: {'no before' if got else 'printed no number' if here[c]['ok'] else 'fails'})")
            here[c]["ok"] or broke.setdefault(c, (here[c], ""))
            continue
        if c not in here:
            say(f"       costly `{short(c)}`: not run" + (", as the user agreed" if r["metric"] in yes["pending"] else "; state its cost, then fium done --costly"), "loud")
            pending += [] if r["metric"] in yes["pending"] else [r["metric"]]
            continue
        b, h = base[c], here[c]
        i = rows.index(r)
        first = i == min(j for j, x in enumerate(rows) if x["cmd"] == c and x["kind"] != "live")
        state = ("ok" if b["ok"] else "ok now, failed at the base") if h["ok"] else h["fails"] + ("" if b["ok"] else " (failed at the base too)")
        if first and c in new_row:
            say(f"       `{short(c)}`: new row, {'ok' if h['ok'] else h['fails']}, {h['s']:g}s", "loud")
            if h["ok"] and not h["metrics"]:
                unmeasured += [f"{x['metric']} (new row printed no number)" for x in rows if x["cmd"] == c]
        elif first:
            say(f"       `{short(c)}`: {state}, {b['s']:g}s -> {h['s']:g}s", "ctx" if b["ok"] and h["ok"] else "loud")
            env = env_row(b, h)
            if env:
                say(f"     {env['verdict']:>9}  model: {change(env['base'], env['run'])}", "loud")
            if not b["ok"]:
                # A command that failed at the base has nothing to hold now against, for every row that runs it: fixed if
                # it runs now, still the agent's to fix if it doesn't.
                why = "fails before and after" if not h["ok"] else "failed at the base"
                (no_base if h["ok"] else unmeasured).extend(f"{x['metric']} ({why})" for x in rows if x["cmd"] == c and x["kind"] != "live")
                unjudged += [x["metric"] for x in rows if x["cmd"] == c and x["kind"] != "live" and h["ok"] and (c not in mended or set(h["metrics"]) - {"tests passing"}) and x["metric"] not in yes["unjudged"]]
                broke[c] = (h, "") if not h["ok"] else (b, " at the base")
        else:
            say(f"       `{short(c)}`: {state}, as above", "ctx" if h["ok"] else "loud")
        if first and b["ok"] and not h["ok"]:
            # A new row's base is ok by definition, so one that fails now broke too.
            blocked.append(c)
            failed.append(short(c))
        if first:
            for v in new_limits(b, h):
                say(f"     {v['verdict']:>9}  {v['metric']}: {v['run']} (limit {v['limit']})", "loud")
                blocked.append(v["metric"])
            for n in h.get("no_number", []):
                say(f"     {'no number':>9}  {n}", "loud")
                unmeasured.append(f"{n} (`{short(c)}` wrote no number)")
        mine = [n for n in {**b["metrics"], **h["metrics"]} if owner[(c, n)] == i]
        for name in mine:
            if name not in b["metrics"]:
                say(f"     {'new':>9}  {name}: {statistics.median(h['metrics'][name]['samples']):g}", "loud")
                news += [name] if b["ok"] and not (stand_in(r) and not contract.get("left_out")) else []
        same = 0
        for name, m in b["metrics"].items():
            if name not in mine:
                continue
            v = judge(name, m, h["metrics"].get(name), rel(name), yes["limits"].get(name, {**h["limits"], **b["limits"]}.get(name)), noise.get("abs", {}).get(name, 0),
                      cap_for(name, m.get("kind", "time"), caps))
            verdicts[name] = {**v, "kind": m.get("kind", "time"), "dir": m.get("dir", "lower"), "goal": table[-1]["goal"], "row": r["metric"]}
            # An unchanged number still shows when its row or a Caps override names it: those are the ones watched.
            if v["verdict"] == "same" and len(mine) > 3 and not (
                    named(name, r["text"]) or any(fnmatch(name, g) for g in cap_overrides(caps))):
                same += 1
                continue
            lower = m.get("dir", "lower") == "lower"
            past = v["verdict"] == "worse" or v["verdict"] == "inconclusive" and v["base"] and (
                v["run"] / v["base"] > 1 + rel(name) if lower else v["run"] / v["base"] < 1 - rel(name))
            # A number the user let grow (fium done --ok) passes up to where they said; a hard cap or a limit never does.
            if past and v["cap"] != "hard" and name in let and (v["run"] <= let[name] if lower else v["run"] >= let[name]):
                say(f"     {'accepted':>9}  {name}: {v['base']:g} -> {v['run']:g} (the user let it reach {let[name]:g})", "loud")
                continue
            word = "dropped" if v["verdict"] == "grew" and not lower else v["verdict"]
            say(f"     {word + ('?' if v.get('low_n') else ''):>9}  {name}: {change(v.get('base'), v.get('run'))}", "quiet" if word == "same" else "loud")
            if judge_ask and name in h["limits"] and name in b["limits"] and \
                    (h["limits"][name] > b["limits"][name] if lower else h["limits"][name] < b["limits"][name]):
                raised[name] = h["limits"][name]
            if v["verdict"] == "limit" and name in raised and (v["run"] <= raised[name] if lower else v["run"] >= raised[name]):
                over.append(name)
            elif v["verdict"] == "limit" and c in newer and name in newer[c]["metrics"] and \
                    judge(name, m, newer[c]["metrics"][name], rel(name), v["limit"])["verdict"] != "limit":
                # The edited judge reads it within its limit: what it checks changed, which is the user's to OK.
                past_old.append(name)
            elif v["verdict"] in ("limit", "missing", "no number"):
                blocked.append(name)
            elif past:
                # Inconclusive counts only when its median moved past the noise band the wrong way.
                (hard if v["cap"] == "hard" else grew).append(name)
        if same:
            say(f"     {same} same", "quiet")
    rows and flush(rows[-1])
    if hid and not full:
        print("Unchanged rows and numbers aren't shown: fium done --full shows them.")
    # Caps (GOALS.md): a hard number that got worse isn't done until it's the same or better, or the user agrees it
    # can't get there without lowering quality; an ask one past its margin merges only if the user lets it.
    blocked, hard, grew = (list(dict.fromkeys(x)) for x in (blocked, hard, grew))
    bugs = [i["what"] for i in items if i.get("bug") and i["what"] in unmet]
    if bugs:
        print(f"Not done: {', '.join(bugs)}, a bug found on the way, isn't fixed yet. Fix it.")
    if open_now := [u for u in unmet if u not in yes["needs"] and u not in bugs]:
        print(f"Not done: {', '.join(open_now)} isn't met yet. Keep going until it is. If one waits on a credential, a device or a fact only the user has: "
              'fium done --needs "<result>" "<what>"')
    if blocked:
        print(f"Not done: {', '.join(blocked)} broke or crossed a limit. Fix it.")
    if hard:
        print(f"Not done: {', '.join(hard)} (hard) got worse. Make it the same or better, or agree with the user it can't be without lowering quality.")
    if grew:
        print(f"{', '.join(grew)} got worse past its margin. Simplify it, or the user lets it pass.")
    # K4: what a change adds needs a better number or a new one; more passing tests isn't that number.
    shown_by = [n for n in news if n != "tests passing"] + [n for n, v in verdicts.items() if v["verdict"] == "better" and n != "tests passing"]
    added = added_code(repo, sha) if rows else 0
    unshown = [f"{added} lines of code"] if added >= ADDS and not shown_by else []
    if unshown:
        print(f"This change adds {added} lines of code no number shows. Add a How we know row that runs it the way the user does, "
              "from their action to what they see: each fallback, and what the screen shows after each. Use the cheapest run "
              "that gets there, headless; live: only when nothing cheaper reaches it. "
              'Ask the user only when no row can reach it: fium done --needs "lines of code" "<what the lines do and why nothing can measure them>"')
    # W1: code a change adds answers to a contract agreed before it was written. A fium try attempt is judged by its target instead.
    planned = [i for i in items if not i.get("bug")]
    uncontracted = [f"{added} lines of code"] if need_contract and added >= ADDS and not planned else []
    if uncontracted:
        print(f"no_contract: this change adds {added} lines of code and no contract says what they're for. Agree the plan's results "
              'with the user, each with a test that fails now, then: fium done --start --expect "<R>" "<test>" --left-out "<what it leaves out or simulates, or none>"')
    # A feature leaves the project better than it found it: an existing number better, and none slower or of lower quality.
    unimproved = []
    if improve and need_contract and added >= ADDS and planned and not unmet:
        slower = [n for n in hard + grew if verdicts[n]["kind"] in ("time", "quality")]
        better = [n for n, v in verdicts.items() if v["verdict"] == "better" and n != "tests passing" and abs(v["run"] - v["base"]) >= IMPROVES * abs(v["base"])]
        tried = misses(repo, sha)
        unimproved = [f"{', '.join(slower)} got worse"] if slower else [] if better else ["no number that was there improved"]
        if unimproved and len(tried) >= TRIES:
            unimproved = []
            needs.append(f"better than before, which three measured tries missed: {'; '.join(tried[-TRIES:])}")
        elif unimproved:
            print(f"Not better than before: {unimproved[0]}. Commit what works, then make one better: fium try \"<idea>\" --target <metric>. "
                  f"{len(tried)} of {TRIES} measured tries missed so far.")
    now, runs = {r["metric"] for r in rows}, {r["cmd"] for r in rows}
    dropped = list(dict.fromkeys(r["metric"] for r in then if r["metric"] not in now and r["cmd"] not in runs and r["metric"] not in yes["dropped"]))
    if dropped:
        print(f"Dropped from How we know: {', '.join(dropped)}. A cut nothing measures isn't kept: put it back, or the user says it can go.")
    for r in rows:
        w = stand_in(r)
        if w:
            print(f"{r['metric']}: its row says {w[1]}, so it doesn't run it the way the user does. Run the real thing, or say why it can't.")
    # What judges a change is out of its reach: a row whose command it edited, the Caps line, or a bench file it changed
    # (bench/judge, else bench/* and the baseline and noise files) is the user's to OK, or the change puts it back.
    edits = [f"{r['metric']} runs `{short(r['cmd'] or r['by_hand'])}`, was `{short(c)}`" for r in rows
             for c in [next((x["cmd"] for x in then if x["metric"] == r["metric"]), None)] if c and c != r["cmd"]]
    was_row = lambda r: next((x for x in then if x["metric"] == r["metric"]), {})
    # A row already blocked holds nothing (G2); one this change marks so, or gives a new reason, is work not built.
    # Reworded, a row that was blocked for the same reason is the same row.
    # Only a row new by name takes its place, under the same goal and Where.
    same = lambda r: (r["goal"], r["where"], r["by_hand"])
    spare = [same(x) for x in then if x["kind"] == "blocked" and not any(r["metric"] == x["metric"] for r in rows)]
    unbuilt = [r["metric"] for r in rows if r["kind"] == "blocked" and was_row(r).get("by_hand") != r["by_hand"]
               and not (not was_row(r) and same(r) in spare and not spare.remove(same(r)))]
    # So is running a row less often: a when-glob list it gained or changed, or a by-hand row waiting on fewer paths.
    edits += [f"{r['metric']} runs only when {', '.join(r['when'])} changes" for r in rows
              if r["when"] and was_row(r) and was_row(r)["when"] != r["when"]]
    edits += [f"{r['metric']} waits only on {', '.join(paths(r['where']))}" for r in rows
              if not r["cmd"] and r["kind"] != "blocked" and was_row(r) and not was_row(r)["cmd"] and paths(r["where"])
              and not set(paths(was_row(r)["where"]) or ["*"]) <= set(paths(r["where"]))]
    if wrote != caps:
        edits.append(f"the Caps line, now {caps_line(wrote) if wrote else 'none'}, held to the base's {caps_line(caps) if caps else 'none (all ask)'}")
    edits += judge_ask + [f for f in swapped if cant]
    edits += [f for f in swapped if (over or past_old) and not cant]
    edits += [f"the limit of {n}, raised to {raised[n]:g}" for n in over]
    edits += [f"{n}, past its limit only with the version this change started from" for n in past_old]
    if swapped and not cant and not over and not past_old:
        print(f"{', '.join(swapped)} changed, so this change is judged with the version it started from: not held.")
    for c, x in cant.items():
        print(f"With the version this change started from, `{short(c)}` exits {x['code']}: {measure(x, c)['stderr'] or 'nothing on stderr'}")
    # So is a test agreed for a result: changed since, it still has to pass as it was agreed.
    retested = lost(repo, contract.get("tests", {}))
    met = [i for i in planned if i["what"] not in unmet]
    if retested and met:
        with with_old(repo, retested) as wt:
            edits += [f"the test agreed for {i['what']}, which fails as it was agreed" for i in met if execute(i["cmd"], wt)["code"]]
    left = lambda e: stamp(e + "".join(t + stamp(t) for t in sorted(retested))) if e.startswith("the test agreed for ") else stamp(e)
    edits = {e: left(e) for e in edits if left(e) not in yes["judge"]}
    if edits:
        print(f"This change edits what judges it: {'; '.join(edits)}. The user OKs it, or put it back.")
    # What waits on something only the user can give is their move; what broke never is.
    for held in (unmet, pending, unmeasured, unseen, unshown, unbuilt):
        for item, what in yes["needs"].items():
            for x in [x for x in held if not (held is unmet and x in bugs) and (x == item or x.startswith(item + " (") or held is unshown and item == LINES)]:
                held.remove(x)
                # An OK on lines nothing shows covers that many, not the ones added after.
                needs.append(f"{x}: {what}" if held is unshown else f"{item}: {what}")
    agreed_lines = max([int(g.split()[0]) for g in yes["given"] if re.match(r"\d+ lines of code: ", g)], default=0)
    waits = [n for n in dict.fromkeys(needs) if n in yes["given"] or re.match(r"\d+ lines of code: ", n) and int(n.split()[0]) <= agreed_lines]
    needs = [n for n in dict.fromkeys(needs) if n not in waits]
    if waits:
        print(f"Waits on the user, as they agreed: {'; '.join(waits)}.")
    if unbuilt:
        print(f"Marked blocked, not built: {', '.join(unbuilt)}. Build and measure it. Only one waiting on a credential, a device or a fact the user "
              'alone has may stay blocked: fium done --needs "<row>" "<what>"')
    if pending and not (blocked or hard):
        print(f"Not measured yet: {', '.join(dict.fromkeys(pending))} (costly). Run them with --costly after stating their cost, or the user says they needn't.")
    if unmeasured:
        print(f"Couldn't measure: {', '.join(unmeasured)}. It isn't done until they run clean.")
    if no_base:
        print(f"Nothing to compare with: {', '.join(no_base)}. What they read now is shown, not judged.")
        if lone := [r["metric"] for r in rows if r["metric"] in unjudged and r["cmd"] in uncopied]:
            print(f"Not even a copy of this tree can run {', '.join(lone)}: it may read what a build left. Make its command build what it needs.")
        if any(u.endswith("(live: no before)") for u in no_base):
            print("A live row's before is read once, when the plan is frozen: fium done --start.")
    for c, (m, where) in broke.items() if unmeasured or no_base else ():
        print(f"`{short(c)}` exited {m['code']}{where}: {m['stderr'] or 'nothing on stderr'}")
    if still_open:
        print(f"Blocked, not measured: {', '.join(still_open)}. Measure it with a Run command once something can.")
    if unseen:
        print(f"Not checked by hand: {', '.join(unseen)}. List what the old one showed and every place and size it shows, look at "
              f'each one as it is now, then say what you saw: fium done --by-hand "{unseen[0]}" "<each case and what it shows>".')
    return {"unmet": unmet, "uncontracted": uncontracted, "unseen": unseen, "blocked": blocked, "hard": hard, "grew": grew, "pending": pending,
            "unmeasured": unmeasured, "unshown": unshown, "unbuilt": unbuilt, "unjudged": unjudged, "unimproved": unimproved, "improve": improve, "judge": edits, "raised": {n: raised[n] for n in over}, "dropped": dropped, "needs": needs, "failed": failed,
            "verdicts": verdicts, "rows": table, "raw": {c: raw[c] for c in costly & set(cmds)}, "live": {c: raw[c] for c in live & set(raw)}, "tree": after, "dirty": now_tree["dirty"]}
