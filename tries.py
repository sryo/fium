"""fium try: every attempt at a project's numbers, kept or dropped, and why, so no idea is tried twice blind."""
import json, sys
from fnmatch import fnmatch
from pathlib import Path

from check import git
from compare import change, globs, runs_dir
import done as done_module
from done import JUDGE, base_branch, done

STATUSES = ("keep", "discard", "crash", "retest", "park", "confirm", "review")
# What judges an attempt: an attempt may add to it (a new scorer checks more) but never change it.
STOP_AFTER = 5


def log_path(repo):
    return runs_dir(repo) / "tries.jsonl"


def read(repo):
    p = log_path(repo)
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.exists() else []


branch_of = lambda repo: git(repo, "branch", "--show-current").stdout.strip()


def touched(repo, commit):
    return git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "--root", commit).stdout.split()


def record(repo, idea, status, reason="", **more):
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    row = {"commit": sha, "parent": git(repo, "rev-parse", "-q", "--verify", "HEAD~1").stdout.strip() or None,
           "branch": branch_of(repo), "idea": idea, "status": status, "reason": reason, "files": touched(repo, sha), **more}
    log_path(repo).parent.mkdir(parents=True, exist_ok=True)
    with log_path(repo).open("a") as f:
        f.write(json.dumps(row) + "\n")
    return row


def stalled(rows):
    # Misses since the last keep, or since the first look at what blocks it (a review), and whether there was one.
    since = rows[max((i for i, r in enumerate(rows) if r["status"] == "keep"), default=-1) + 1:]
    looked = next((i for i, r in enumerate(since) if r["status"] == "review"), None)
    return sum(r["status"] not in ("retest", "confirm", "review") for r in since[0 if looked is None else looked + 1:]), looked is not None


CUTS = ("loc", "bytes", "count")


def moved(res):
    return "; ".join(f"{n}: {change(v.get('base'), v.get('run'))}" for n, v in res["verdicts"].items() if v["verdict"] != "same")


def outcome(res, target, cut=False):
    # The keep rule. A cut (fewer lines, bytes or a count) with nothing worse is kept; an addition must make the
    # target the plan named better. Deleting what nothing measures says nothing is safe, so it's parked.
    vs = res["verdicts"]
    if res["failed"]:
        return "crash", f"{', '.join(res['failed'])} fails now"
    if res["blocked"] or res["hard"] or res["grew"]:
        return "discard", moved(res)
    # What's looked at by hand waits for fium done. So does a costly row, or a live one that can't run now, unless
    # nothing else measured its goal here.
    judged = {v["goal"] for v in vs.values()} | {r["goal"] for r in res["rows"] if r["from"] in ("kept base", "measured now")}
    wait = {r["row"] for r in res["rows"] if r["goal"] in judged}
    late = [x for x in res["pending"] + [u for u in res["unmeasured"] if " (live: " in u] if x.split(" (live: ")[0] in wait]
    if owed := [x for k in ("unmet", "unmeasured", "unshown", "unbuilt", "judge", "dropped", "unjudged", "needs", "pending") for x in res[k] if x not in late]:
        return "park", f"still needs: {'; '.join(owed)}"
    if any(v["verdict"] == "inconclusive" and (v["run"] > v["base"]) == (v.get("dir", "lower") == "lower") for v in vs.values()):
        # Too close to call and moved the wrong way: more reps before anything is decided.
        return "retest", moved(res)
    better = [n for n, v in vs.items() if v["verdict"] == "better"]
    if target in better or cut and any(vs[n]["kind"] in CUTS for n in better):
        return "keep", moved(res)
    if cut:
        return "park", "it cut what no number measures; measure it or leave it"
    return "discard", "nothing got better" + (f" ({target} is {vs[target]['verdict']})" if target in vs else "")


def improving(repo, branch):
    # A feature that already works (done's bench/improve), as (its change, the commit it first worked at), else None.
    sha = done_module.change_base(repo, branch)
    f = done_module.contract_file(repo, sha)
    worked = json.loads(f.read_text()).get("worked") if f.exists() else None
    return (f"{sha}-{done_module.checkout(repo)}", worked) if worked and not git(repo, "merge-base", "--is-ancestor", worked, "HEAD").returncode else None


def attempt(repo, a, base, branch, anchor, changes, feature=None):
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    if head == base:
        sys.exit("no_attempt: HEAD is the last keep; commit the attempt first (`git commit -am \"<what it tries>\"`), then fium try again")
    size = lambda rev, f: int(git(repo, "cat-file", "-s", f"{rev}:{f}").stdout.strip() or 0)
    cut = sum(size("HEAD", f) - size(base, f) for _, f in changes) < 0
    res = done(repo, base, branch, a.costly)
    if (sha := done_module.change_base(repo, branch)) != base:
        # Judged against the last keep, an attempt still answers for what its change agreed and hasn't reached.
        res["unmet"] = [*res["unmet"], *(owe := done_module.owed(repo, sha))]
        owe and print(f"This change still owes: {'; '.join(owe)}.")
    if feature:
        # fium done still holds the whole change for what's costly; an idea for it isn't parked on them.
        res.update(pending=[], unshown=[])
    status, reason = outcome(res, a.target, cut)
    if status == "keep" and anchor != base and not feature:
        # Small rises that each pass against the last keep can't add up: the branch is held to where it left main too.
        since = done(repo, anchor, branch, print=lambda *_: None)
        if since["blocked"] or since["hard"] or since["grew"]:
            status, reason = "discard", f"since {branch}: {moved(since)}"
    if status == "keep" and res["raw"]:
        # An agent eval's lucky run is how a keep gets picked, so the numbers logged come from fresh reps.
        status = "confirm"
    if status == "keep":
        done_module.keep_live(repo, base, res)
    row = record(repo, a.idea, status, reason, target=a.target, base=base, cut=cut, **({"change": feature[0]} if feature else {}))
    print(f"{row['idea']}: {reason}")
    if status == "confirm":
        print("Measure it again before it counts: fium try --confirm --costly")
    print(status)
    sys.exit(0 if status in ("keep", "confirm") else 1)


def confirm(repo, rows, a):
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    last = rows[-1] if rows else {}
    if last.get("status") != "confirm" or last.get("commit") != head:
        sys.exit("nothing_to_confirm: HEAD isn't an attempt fium try marked confirm; run `fium try \"<idea>\"` on it first")
    res = done(repo, last["base"], base_branch(repo), True)
    status, reason = outcome(res, last.get("target"), last.get("cut", False))
    if status == "keep":
        done_module.keep_live(repo, last["base"], res)
        cache = done_module.base_cache(repo, head)
        have = json.loads(cache.read_text()) if cache.exists() else {}
        cache.write_text(json.dumps({**have, **{c: {**x, "confirmed": True} for c, x in res["raw"].items() if x["code"] == 0}}))
    else:
        status, reason = "discard", f"didn't hold on fresh reps: {reason}"
    record(repo, last["idea"], status, reason, target=last.get("target"), base=last["base"])
    print(f"{last['idea']}: {reason}")
    print(status)
    sys.exit(0 if status == "keep" else 1)


def try_main(a):
    done_module.TIMEOUT = a.timeout
    repo = Path(git(".", "rev-parse", "--show-toplevel").stdout.strip() or ".").resolve()
    every = read(repo)
    # Every worktree of a repo logs to one file, so each loop reads only the attempts made on its own branch.
    here = branch_of(repo)
    rows = [r for r in every if r.get("branch") == here]
    if (a.confirm or a.idea and not a.record) and git(repo, "status", "--porcelain").stdout.strip():
        sys.exit("not_committed: commit the attempt first, so it can be measured and reverted: `git commit -am \"<what it tries>\"`, then fium try again")
    branch = base_branch(repo)
    anchor = git(repo, "merge-base", branch, "HEAD").stdout.strip()
    keeps = [r["commit"] for r in rows if r["status"] == "keep"]
    feature = improving(repo, branch)
    base = keeps[-1] if keeps else anchor
    if feature and not (keeps and not git(repo, "merge-base", "--is-ancestor", feature[1], keeps[-1]).returncode):
        base = feature[1]
    # Check the same diff we measure, even before this branch has its first keep.
    diff = git(repo, "diff", "--name-status", "-z", "--no-renames", base)
    if not base or diff.returncode:
        sys.exit("missing_base: cannot compare this attempt; run git log and check the last keep")
    fields = iter(diff.stdout.split("\0"))
    changes = list(zip(fields, fields))
    js = globs(repo, "judge", JUDGE)
    judges = [f for st, f in changes if f == "bench/judge" or st != "A" and any(fnmatch(f, g) for g in js)]
    if judges:
        sys.exit(f"judge_changed: this attempt changes the judge: {', '.join(judges)}. Revert it; an attempt can't change how it's judged (bench/judge).")
    if a.confirm:
        return confirm(repo, rows, a)
    if a.idea and not a.record:
        return attempt(repo, a, base, branch, anchor, changes, feature)
    if a.record == "keep":
        sys.exit(f'keep_unmeasured: a keep is what a measured try finds, never a record. Commit the attempt, then: fium try "{a.idea or "<idea>"}". '
                 f"With no keep yet, an attempt is judged against where this branch left {branch}.")
    if a.record:
        row = record(repo, a.idea or "", a.record, a.reason or "")
        return print(f"{row['status']}  {row['commit'][:7]}  {row['idea']}")
    kept = sum(r["status"] == "keep" for r in rows)
    decided = sum(r["status"] in ("keep", "discard", "crash") for r in rows)
    print(f"fium try: {repo.name}, {len(rows)} attempts, {kept} of {decided} kept")
    for r in rows:
        print(f"  {r['status']:<8} {r['commit'][:7]}  {r['idea']}" + (f": {r['reason']}" if r.get("reason") else ""))
    n, looked = stalled(rows)
    if n >= STOP_AFTER:
        print(f"{n} in a row with no keep since the review: stop." if looked else f"{n} in a row with no keep: find what blocks it before "
              'trying more. Profile it and work out the best this design can reach, then log it: fium try "<what you found>" --record review')
    mine = {f for _, f in changes}
    # Another loop's drops still teach this one what failed on the same files.
    seen = [r for r in every if r["status"] in ("discard", "crash", "park") and mine & set(r.get("files", []))]
    if seen:
        print("Dropped before, touching what you changed:")
        for r in seen:
            print(f"  {r['commit'][:7]}  {r['idea']}: {r.get('reason') or r['status']}")
