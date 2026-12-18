"""fium status, grep and new: the repos under a folder, read at each one's base, and new ones from the templates."""
import json, sys
from pathlib import Path

from check import git, repos_under


HOME = Path(__file__).resolve().parent


def new(name):
    # The templates with NAME filled in, a git repo, and CLAUDE.md -> AGENTS.md (F1, F2). DESIGN.md is only for a UI.
    root = Path(name).resolve()
    if root.exists():
        sys.exit(f"already_exists: fium new: {root} exists; pick another name, or bring it in with `fium check {root}`")
    root.mkdir(parents=True)
    for src in [*(HOME / "templates").iterdir(), HOME / "LICENSE"]:
        if src.name != "DESIGN.md":
            dst = root / ("bench/baseline.json" if src.name == "baseline.json" else src.name)
            dst.parent.mkdir(exist_ok=True)
            dst.write_text(src.read_text().replace("NAME", root.name))
    (root / "CLAUDE.md").symlink_to("AGENTS.md")
    git(root, "init", "-q")
    print(f"{root}: write GOALS.md first, then the README (SKILL.md). Its Caps: line is the template's default; ask the user how firm each kind of number is (K5)")



def new_main(a):
    new(a.name)


def worktrees(repo):
    # [(path, branch)] from git worktree list; the first is the main checkout, whose branch is the base.
    out, path = [], None
    for l in git(repo, "worktree", "list", "--porcelain").stdout.splitlines():
        if l.startswith("worktree "):
            path = str(Path(l[9:]).resolve())
        elif l.startswith("branch "):
            out.append((path, l[18:]))
        elif l == "detached":
            out.append((path, None))
    return out


def status(base):
    res = {}
    for repo in repos_under(base):
        wts = worktrees(repo)
        head = wts[0][1] if wts else None
        wt_of = {b: p for p, b in wts[1:] if b}
        branches = {}
        for b in git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/").stdout.split():
            if b == head:
                continue
            ahead = int(git(repo, "rev-list", "--count", f"{head}..{b}").stdout or 0) if head else 0
            info = {"merged": True} if head and not ahead else {"merged": False, "ahead": ahead}
            if b in wt_of:
                info["worktree"] = wt_of[b]
            branches[b] = info
        dirty = len(git(repo, "status", "--porcelain").stdout.splitlines())
        res[repo.name] = {"base": head, "dirty": dirty, "branches": branches}
    return res


def status_main(a):
    res = status(a.path)
    if a.json:
        return print(json.dumps(res))
    for name, r in res.items():
        print(f"{name} ({r['base'] or 'detached'})" + (f": {r['dirty']} dirty" if r["dirty"] else ""))
        for b, i in r["branches"].items():
            print(f"  {b}: {'merged' if i['merged'] else '+' + str(i['ahead'])}" + (f"  {i['worktree']}" if "worktree" in i else ""))


def grep_main(a):
    hit = False
    for repo in repos_under(a.path):
        wts = worktrees(repo)
        head = wts[0][1] if wts else "HEAD"
        r = git(repo, "grep", "-n", "-E", a.pattern, head)
        for l in r.stdout.splitlines():
            hit = True
            print(f"{repo.name} {l}")
    sys.exit(0 if hit else 1)

