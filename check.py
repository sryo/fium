"""fium check: a project against the ✓ rules in RULES.md. Each finding cites a rule id."""
import os, re, subprocess
from fnmatch import fnmatch
from pathlib import Path


def finding(rule, level, file, msg, fix):
    return {"rule": rule, "level": level, "file": file, "msg": msg, "fix": fix}


def check_files(root):
    out = []
    if not (root / "AGENTS.md").exists():
        fix = "git mv AGENT.md AGENTS.md" if (root / "AGENT.md").exists() else "write AGENTS.md (templates/AGENTS.md)"
        out.append(finding("F1", "error", "AGENTS.md", "missing", fix))
    claude = root / "CLAUDE.md"
    if not (claude.is_symlink() and claude.readlink().name == "AGENTS.md"):
        out.append(finding("F2", "error", "CLAUDE.md", *(("not a symlink to AGENTS.md", "move anything unique into AGENTS.md, then: ln -sf AGENTS.md CLAUDE.md")
                                                         if claude.exists() or claude.is_symlink() else ("missing", "ln -s AGENTS.md CLAUDE.md"))))
    for name, fix in (("README.md", "copy templates/README.md"), ("GOALS.md", "copy templates/GOALS.md"), ("LICENSE", "add your own, or copy fium's (LICENSE, beside templates/)")):
        if not (root / name).exists():
            out.append(finding("F1", "error", name, "missing", fix))
    ignore = root / ".gitignore"
    if not ignore.exists():
        out.append(finding("F1", "error", ".gitignore", "missing", "copy templates/.gitignore"))
    elif ".DS_Store" not in ignore.read_text():
        out.append(finding("F1", "error", ".gitignore", "lets Finder's .DS_Store into git", "add a .DS_Store line"))
    return out


# Header names fium knows for the metrics table's Where and Run columns; any other header falls back to the
# template's positions (Goal | Metric | Where | Run).
WHERE_COLS = {"where", "dónde", "donde"}
RUN_COLS = {"run", "correr", "comando", "command"}


def metrics_table(text):
    # GOALS.md's metrics table, found by shape so its headings may be in any language: the first Markdown table after
    # the numbered goals, with any table lines after it up to the next heading. Returns the text before it, holding the
    # goals, and the table's lines.
    lines = text.splitlines()
    first = next((i for i, l in enumerate(lines) if re.match(r"\d+\. ", l)), 0)
    start = next((i for i in range(first, len(lines)) if lines[i].startswith("|")), None)
    if start is None:
        return text, []
    stop = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    return "\n".join(lines[:start]), [l for l in lines[start:stop] if l.startswith("|")]


def row_cells(line):
    # A table row's cells; a cell may hold a pipe written \|, as in a shell command.
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def columns(head):
    # The Where and Run columns' indexes in a header's lowercased cells, by name, else by the template's position.
    def col(names, pos):
        named = [i for i, c in enumerate(head) if c in names]
        return named[0] if named else (pos if len(head) > pos and not set(head) & (WHERE_COLS | RUN_COLS) else None)
    return col(WHERE_COLS, 2), col(RUN_COLS, 3)


def check_goals(root):
    p = root / "GOALS.md"
    if not p.exists():
        return []
    text = p.read_text()
    out = []
    before, table = metrics_table(text)
    goals = set(re.findall(r"^(\d+)\. ", before, re.M))
    if not goals:
        out.append(finding("G2", "error", "GOALS.md", "no_goals: GOALS.md numbers no goals, so nothing is promised",
                           "list them in priority order under its goals heading: 1. **Goal.** One or two sentences."))
    if not table[2:]:
        out.append(finding("G2", "error", "GOALS.md", "no_rows: the How we know table has no rows, so nothing is measured",
                           "add one per goal after the goals: | Goal | Metric | Where | Run | (templates/GOALS.md)"))
    if table:
        covered = {c.split("|")[1].strip() for c in table}
        for g in sorted(goals - covered):
            out.append(finding("G2", "error", "GOALS.md", f"goal {g} has no row in the metrics table", f"add: | {g} | <what is counted> | <where it's measured> | `<the command that prints it>` |"))
        head = [c.strip().lower() for c in table[0].strip().strip("|").split("|")]
        run = columns(head)[1]
        if run is None:
            out.append(finding("G2", "warn", "GOALS.md", "the metrics table has no Run column, so fium done can't measure it",
                               "add | Run | to each row: `the command`, live: `a command on live state`, or by hand"))
        for r in table[2:]:
            cells = row_cells(r)
            if len(cells) < 3 or not cells[1] or not cells[2]:
                out.append(finding("G2", "error", "GOALS.md", f"metric row without a metric or a where: {r.strip()}",
                                   "name the command or file that measures it"))
            elif run is not None and not (cells[run] if len(cells) > run else ""):
                out.append(finding("G2", "warn", "GOALS.md", f"row without a Run cell: {r.strip()}",
                                   "`the command`, live: `a command on live state`, or by hand"))
            elif run is not None and misspelt_kind(cells[run]):
                out.append(finding("G2", "error", "GOALS.md", f"unknown_run_kind: fium done reads this Run cell as by hand: {cells[run]}",
                                   "spell it `cmd`, live: `cmd`, costly: `cmd` or blocked: why, optionally after when <glob>:"))
        out += check_promises(root, table, run)
    return out


# A Run cell fium done measures, as done.py reads it; anything else is by hand.
RUN_CELL = re.compile(r"(?:when\s+(.+?):\s+)?(?:(live|costly):\s*)?`(.+)`")


def misspelt_kind(cell):
    # A word and a colon before a command in backticks, or a known kind without them, reads as by hand: a typo
    # (`lvie:`) would quietly stop measuring the row.
    rest = re.sub(r"^when\s+.+?:\s+", "", cell)
    m = re.match(r"([A-Za-z]+):\s*(`?)", rest)
    return bool(m) and not RUN_CELL.fullmatch(cell) and m[1] != "blocked" and bool(m[2] or m[1].lower() in ("live", "costly"))


TEMPLATES = Path(__file__).resolve().parent / "templates"
# Template lines a project keeps as its own: headings, fences, the table's header, the Caps line, the goals' order.
KEPT = re.compile(r"\s*$|#|```|\|[-| ]*$|\| Goal \||Caps:|When two goals conflict")


def check_template_text(root):
    # A line fium new copied and nobody rewrote is a promise still unwritten. A fresh fium new, with no commit yet, may
    # still pass; once the project has a commit it's an error.
    out = []
    committed = None
    for name in ("GOALS.md", "README.md"):
        p, t = root / name, TEMPLATES / name
        if not (p.is_file() and t.is_file()):
            continue
        lines = p.read_text().splitlines()
        tmpl = [re.compile(re.escape(l).replace("NAME", r"\S+")) for l in t.read_text().splitlines() if not KEPT.match(l)]
        left = [x for x in lines if any(rx.fullmatch(x) for rx in tmpl)]
        if left:
            if committed is None:
                committed = not git(root, "rev-parse", "-q", "--verify", "HEAD").returncode
            out.append(finding("F1", "error" if committed else "warn", name,
                               "unfilled_template: still the template's: " + ", ".join(repr(l[:40]) for l in left),
                               "replace each with this project's own words, or cut it"))
    return out


USAGE = re.compile(r"^(#{2,3}) (?:use|usage|uso|using|how to use|commands|comandos)\b.*$", re.I | re.M)
TEST_RUN = re.compile(r"unittest|pytest|node --test|npm (?:run )?test|go test|cargo test|make test|bun test|vitest|jest")


def shebang(p):
    # Read two bytes, not the whole file: an extensionless file may be a large binary.
    with open(p, "rb") as f:
        return f.read(2) == b"#!"


def cli_entries(root):
    # Subcommands a CLI at the repo's root lists in its --help. Only a script that parses arguments is asked: running
    # one that ignores --help would do whatever it does.
    out = set()
    for p in sorted(root.iterdir()):
        if not (p.is_file() and os.access(p, os.X_OK)) or p.suffix not in ("", ".py", ".js", ".mjs"):
            continue
        if not shebang(p):
            continue
        text = p.read_text(errors="ignore")
        if not re.search(r"argparse|add_parser|commander|yargs|\bclick\b|--help", text):
            continue
        try:
            # A Python CLI would leave __pycache__ in the repo; a check never writes there.
            r = subprocess.run([str(p), "--help"], cwd=root, capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL,
                               env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        except (OSError, subprocess.TimeoutExpired):
            continue
        subs = re.search(r"\{([\w-]+(?:,[\w-]+)+)\}", r.stdout)
        out |= {f"{p.name} {s}" for s in subs[1].split(",")} if subs else set()
    return out


def readme_entries(root):
    # Commands the README's usage section shows: lines of its code blocks, and inline code that reads like a command.
    p = root / "README.md"
    text = p.read_text() if p.exists() else ""
    out = set()
    for m in USAGE.finditer(text):
        end = re.compile(rf"^#{{1,{len(m[1])}}} ", re.M).search(text, m.end())
        body = text[m.end():end.start() if end else len(text)]
        blocks = re.findall(r"```\w*\n(.*?)```", body, re.S)
        cmds = [l for b in blocks for l in b.splitlines()] + re.findall(r"(?<!`)`([a-z][\w.-]* [^`]+)`", re.sub(r"```.*?```", "", body, flags=re.S))
        for c in cmds:
            words = c.strip().removeprefix("$ ").removeprefix("./").split()
            if words and re.fullmatch(r"[a-z][\w.-]*", words[0]):
                out.add(" ".join(words[:2]) if len(words) > 1 and re.fullmatch(r"[a-z][\w-]*", words[1]) else words[0])
    return out


def check_promises(root, table, run):
    # G2: each entry point the repo promises runs in a Run cell, or in a test a Run cell runs, or a row names it and
    # says blocked: and why. A mention elsewhere in a row measures nothing.
    entries = cli_entries(root) | readme_entries(root)
    if not entries or run is None:
        return []
    cells = [[c.strip() for c in re.split(r"(?<!\\)\|", r.strip().strip("|"))] for r in table[2:]]
    runs = [c[run] if len(c) > run else "" for c in cells]
    text = "\n".join(runs + [r for r, x in zip(table[2:], runs) if x.lower().startswith("blocked:")]).lower()
    tests = []
    if TEST_RUN.search("\n".join(runs)):
        tests = [l for n, t in code_files(root, skip=SKIP_DIRS - {"test", "tests"}) if {"test", "tests"} & set(Path(n).parts) or "test" in Path(n).name
                 for l in t.splitlines()]

    def invoked(e):
        # A test runs a subcommand when it spells the command out ("demo stop"), or passes the word as an argument on a
        # line that names the CLI ([DEMO, "stop"]). The word alone, as in assertIn("stop", out), runs nothing.
        cli, _, word = e.partition(" ")
        arg = re.compile(rf"""[\[(,]\s*["']{re.escape(word)}["']\s*[,\])]""")
        return word and any(re.search(rf"\b{re.escape(e)}\b", l) or cli.lower() in l.lower() and arg.search(l) for l in tests)
    missing = sorted(e for e in entries if e.lower() not in text and not invoked(e))
    if not missing:
        return []
    return [finding("G2", "error", "GOALS.md", "unmeasured: promised but measured nowhere: " + ", ".join(f"`{e}`" for e in missing),
                    "add a How we know row whose Run cell runs it (or runs the tests that do), or a row naming it with Run "
                    "`blocked: <why it can't be measured yet>`")]


def repo_name(root):
    url = git(root, "remote", "get-url", "origin").stdout.strip()
    return (url.rstrip("/").split("/")[-1].removesuffix(".git") if url else root.name).lower()


def check_readme(root):
    p = root / "README.md"
    if not p.exists():
        return []
    text = p.read_text()
    name = repo_name(root)
    out = []
    lines = text.splitlines()
    # A logo (HTML or an image) may open the README; the title, if any, follows it.
    logo = next((i for i, l in enumerate(lines) if not re.match(r"\s*(<|!\[|$)", l)), len(lines))
    # A logo whose alt text is the name already says it, so the opener after it need not.
    named_logo = re.search(rf'alt="/?{re.escape(name)}"|!\[/?{re.escape(name)}\]', "\n".join(lines[:logo]), re.I)
    lines = lines[logo:]
    titled = bool(lines) and lines[0].startswith("# ")
    opener = next((l for l in lines[titled:] if l.strip()), "")
    if not (named_logo and not titled) and not re.match(rf"^/?{re.escape(name)}\b", opener, re.I):
        out.append(finding("R1", "warn", "README.md", "opener should start with the plain name and say what it does",
                           f"'{name} does X.' in one sentence"))
    dev = re.findall(r"^## (Development|Contributing|Architecture|Building|Build|How it works|Internals)\b", text, re.M | re.I)
    if dev:
        out.append(finding("R3", "warn", "README.md", "sections for builders, not users: " + ", ".join(dev),
                           "move build, dev and internals to AGENTS.md; the README says why it's useful and how to use it"))
    return out


def check_agent_docs(root):
    out = []
    agents = root / "AGENTS.md"
    # A project with goals tells its agents how a change is judged done, so no session falls back on an older way.
    goals = root / "GOALS.md"
    if agents.is_file() and goals.is_file() and metrics_table(goals.read_text())[1]:
        text = agents.read_text()
        old = sorted({w for t in re.findall(r"fium compare[^\n]*?(--since|--price)|(--house)\b|^(Price:)", text, re.M) for w in t if w})
        if old:
            out.append(finding("K3", "warn", "AGENTS.md", f"judges a change the old way ({', '.join(old)})",
                               "say a change is done when `fium done` says so, and drop the old way"))
        elif "fium done" not in text:
            out.append(finding("K3", "warn", "AGENTS.md", "doesn't say a change is judged with fium done",
                               "add where it says how to test: a change is done when `fium done` says so"))
    return out


def code_files(root, skip=None):
    # The repo's own code, tests, docs and vendored code left out unless skip says otherwise; a file with no extension
    # counts when it has a shebang.
    skip = SKIP_DIRS if skip is None else skip
    ls = git(root, "ls-files", "--cached", "--others", "--exclude-standard")
    names = ls.stdout.splitlines() if not ls.returncode else [str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()]
    for n in names:
        p = root / n
        if Path(n).suffix in CODE_EXT and not skip & set(Path(n).parts) and p.is_file() and not p.is_symlink() and (Path(n).suffix or shebang(p)):
            yield n, p.read_text(errors="ignore")


# Where a tool stops with a message: Python's exits, JS's console.error, Go's log.Fatal, a shell's echo to stderr. A
# throw is left out: most are caught inside and never reach an agent.
EXITS = re.compile(r"\b(?:sys\.exit|SystemExit|console\.error|log\.Fatalf?)\(|^\s*echo\b(?=.*>&2)", re.M)
LITERAL = re.compile(r"""[fr]?(["'`])((?:\\.|(?!\1).)*)\1""")
# A stable code, then a colon: no_config, stale_tab.
ERROR_CODE = re.compile(r"\s*[a-z][a-z0-9]*(?:_[a-z0-9]+)+:")
# The next step: a command in backticks, a flag, a path or a file, or a verb that says what to do.
REMEDY = re.compile(r"`[^`]+`|(?<![\w-])--[a-z]|\w/[\w.*<>-]|\.(?:py|js|ts|json|md|sh|toml|ya?ml|txt)\b|"
                    r"\b(?:run|rerun|pass|add|write|delete|set|install|commit|revert|use|fix|create|open|put|name|start|measure)\b", re.I)


def error_messages(text):
    # (line, message) for each place that stops with a string; a bare exit code says nothing, so it's skipped.
    for m in EXITS.finditer(text):
        if m[0].lstrip().startswith("echo"):
            stmt = text[m.start():text.find("\n", m.start())]
        else:
            depth, i = 1, m.end()
            while depth and i < min(len(text), m.end() + 800):
                depth += {"(": 1, ")": -1}.get(text[i], 0)
                i += 1
            stmt = text[m.end():i]
        # Only a message counts: an exit whose argument opens with a string, not a computed exit code.
        stmt = stmt.lstrip()[4:] if stmt.lstrip().startswith("echo") else stmt
        parts = [p[2] for p in LITERAL.finditer(stmt)]
        if parts and LITERAL.match(stmt.lstrip()):
            yield text.count("\n", 0, m.start()) + 1, "".join(parts)


def check_errors(root):
    # S2: an agent reads a tool's error and goes on alone only if it says which error it is and what to do next.
    bad = [(name, n, msg) for name, text in code_files(root) for n, msg in error_messages(text) if not (ERROR_CODE.match(msg) and REMEDY.search(msg))]
    if not bad:
        return []
    name, n, msg = bad[0]
    files = len({b[0] for b in bad})
    return [finding("S2", "warn", name, f"{len(bad)} error{'s' if len(bad) > 1 else ''} in {files} file{'s' if files > 1 else ''} without a code "
                                        f"or a next step, first at {name}:{n}: {msg[:80]!r}",
                    "start each with a snake_case code and give the exact command or path that fixes it, "
                    "like 'no_goals: GOALS.md is missing; copy templates/GOALS.md'")]


def own_checks(root):
    # A project's checks fium can't know about, one shell command per line, run from its root (F4).
    p = root / "bench" / "checks"
    out = []
    changed = None
    for cmd in [l.strip() for l in p.read_text().splitlines() if l.strip() and not l.startswith("#")] if p.is_file() else []:
        # "when <glob> …: <command>" runs only when the change since the base branch touches a file a glob matches.
        when = re.match(r"when\s+(.+?):\s+(.+)", cmd)
        if when:
            if changed is None:
                sha = git(root, "merge-base", base_branch(root), "HEAD").stdout.strip()
                changed = git(root, "diff", "--name-only", sha).stdout.split() + git(root, "ls-files", "--others", "--exclude-standard").stdout.split()
            if not any(fnmatch(f, g) for f in changed for g in when[1].split()):
                continue
            cmd = when[2]
        r = subprocess.run(cmd, shell=True, cwd=root, capture_output=True, text=True)
        if r.returncode:
            tail = (r.stderr or r.stdout).strip().splitlines()[-1:] or [f"exit {r.returncode}"]
            out.append(finding("F4", "error", "bench/checks", f"{cmd}: {tail[0]}", f"run it in {root.name} and fix what it reports"))
    return out


CODE_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".swift", ".go", ".rs", ".lua", ""}
SKIP_DIRS = {".git", "node_modules", "test", "tests", "docs", ".build", "dist", "build", "vendor"}


def repos_under(base, depth=3):
    # Repos sit under base or inside folders that group them, like an organization's. A repo's own insides aren't searched.
    # A hidden folder is never one of the user's repos: it's a copy, like the base fium done checks out beside a repo.
    found = set()
    def walk(d, left):
        for c in d.iterdir():
            if c.name.startswith(".") or c.name in SKIP_DIRS or not c.is_dir():
                continue
            if (c / ".git").exists():
                found.add(c.resolve())
            elif left > 1:
                walk(c, left - 1)
    walk(Path(base).expanduser(), depth)
    return sorted(found)


def git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True)


def base_branch(repo, base=None):
    return base or next((b for b in ("main", "master") if not git(repo, "rev-parse", "-q", "--verify", b).returncode), "HEAD")


def check_tested_fixes(root, n=20):
    # W2 asks for the failing test first; git can only see whether a fix shipped with any test at all.
    log = git(root, "log", "--no-merges", f"-{n}", "--name-only", "--format=%x00%h %s").stdout
    out = []
    for entry in log.split("\0")[1:]:
        head, *files = [l for l in entry.splitlines() if l]
        if not re.search(r"\bfix(e[sd])?\b", head, re.I):
            continue
        tested = any({"test", "tests"} & set(Path(f).parts) or "test" in Path(f).name for f in files)
        code = any(Path(f).suffix in CODE_EXT and not SKIP_DIRS & set(Path(f).parts) for f in files)
        if code and not tested:
            out.append(finding("W2", "warn", "git log", f"{head}: no test changed",
                               "land a fix with a test that fails on the bug without it"))
    return out


# What a project's pages use to make sound, and what a test's browser does so it stays silent. Playwright mutes
# Chromium (--mute-audio) but has no way to mute WebKit or Firefox, which play through the Mac's speakers even headless.
SOUNDS = {"speechSynthesis": (r"speechSynthesis", r"SpeechSynthesis\.prototype\.speak|speechSynthesis\.speak\s*="),
          "AudioContext": (r"\bAudioContext\b", r"AudioNode\.prototype\.connect|AudioContext\s*="),
          "audio and video": (r"new Audio\(|<(audio|video)\b", r"HTMLMediaElement\.prototype")}
SILENT_LAUNCH = re.compile(r"\b(webkit|firefox)\.(launch|launchPersistentContext)\(")
# A shell line, or a call that runs one, starting afplay or say (say -o writes a file instead).
PLAY = r"""(afplay|say)\b(?![^\n]*\s-o\s)"""
PLAYS = {".sh": re.compile(r"^\s*" + PLAY, re.M), "": re.compile(r"""\b(?:exec\w*|spawn\w*|run|call|Popen|system)\(\s*\[?\s*['"`]""" + PLAY)}


def check_quiet(root):
    # L5: a test or bench is never heard. A browser it drives starts with its pages' sounds silenced; it plays nothing itself.
    ls = git(root, "ls-files", "--cached", "--others", "--exclude-standard")
    listed = map(root.joinpath, ls.stdout.splitlines()) if ls.returncode == 0 else (f for f in root.rglob("*") if ".git" not in f.parts)
    files = [f for f in listed if f.suffix in CODE_EXT | {".html"} and f.is_file() and f.stat().st_size < 500_000
             and not ({"node_modules", "dist", "build", ".build", "vendor"} & set(f.relative_to(root).parts))]
    checks = lambda f: {"test", "tests", "bench"} & set(f.relative_to(root).parts)
    page = "\n".join(f.read_text(errors="ignore") for f in files if not checks(f))
    used = {name: quiet for name, (loud, quiet) in SOUNDS.items() if re.search(loud, page)}
    out = []
    own = root / "bench" / "checks"
    for line in own.read_text().splitlines() if own.is_file() else []:
        if re.match(r"\s*(npm (run )?test|pytest|python3? -m (unittest|pytest)|node --test|make test)\b", line):
            out.append(finding("L5", "warn", "bench/checks", f"{line.strip()} runs on every fium check --all, whatever changed",
                               f"when <the globs it tests>: {line.strip()}"))
    for f in filter(checks, files):
        text, rel = f.read_text(errors="ignore"), str(f.relative_to(root))
        if PLAYS.get(f.suffix, PLAYS[""]).search(text):
            out.append(finding("L5", "error", rel, "plays a sound the user hears", "write it to a file, or leave the sound out of the test"))
        loud = [name for name, quiet in used.items() if not re.search(quiet, text)] if SILENT_LAUNCH.search(text) else []
        if loud:
            out.append(finding("L5", "error", rel, f"its browser plays the pages' {', '.join(loud)} through the speakers, even headless",
                               "add an init script to every context it opens that silences them (SpeechSynthesis.prototype.speak, "
                               "AudioNode.prototype.connect through a zero gain, HTMLMediaElement.prototype.play muted)"))
    return out


def check(root):
    root = Path(root).resolve()
    return check_files(root) + check_template_text(root) + check_goals(root) + check_readme(root) + check_agent_docs(root) + check_tested_fixes(root) + check_quiet(root) + check_errors(root)

