#!/usr/bin/env python3
"""fium learn: mine past sessions for failures, rank them, and keep each landed fix as a lesson replay checks.

  fium learn [--repo DIR] mine|digest [--stale]|keep|replay|check
Config: <repo>/bench/learn.json. State and signals: $FIUM_HOME (~/.fium)/learn/<repo>/.
  projects   ~/.claude/projects dirs to mine, by name substring (default: the repo's name)
  tools      regex over tool names: mine only matching calls and the corrections that follow them,
             for a tool other projects call (e.g. "^mcp__perch__"); each error still names the next call
  journals   jsonl logs a helper writes ({ts, rid, tool, ok, error, hint}), mined beside the transcripts
  hints      Python helpers whose HINTS list of (error regex, fix) answers each error; hint lessons are checked against every one
  hint_consts  JS files whose `const X_HINT = "..."` messages count as hints too
  known      json/jsonl files or folders of {signature, status} rows; a closed case isn't flagged again
  lessons    where keep writes and replay reads lessons (default: bench/lessons.jsonl)
  gates      commands check runs before a fix lands, then replay
  live_gate  the command check --candidate judges the run with (default: fium compare), against
  baseline   the run it is judged against (default: bench/baseline.json)
"""
import argparse, ast, collections, datetime, difflib, json, os, random, re, subprocess, sys

FIUM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fium")
PROJECTS = os.path.expanduser("~/.claude/projects")
SLOW_S, HEAVY_CHARS, SIMILAR = 60, 20000, 0.8
# Waiting on these is the point of calling them, not a stall.
WAITS = re.compile(r"^(Agent|Task|Monitor|ScheduleWakeup|AskUserQuestion|mcp__ccd_session__.*)$")
CORRECTION = re.compile(r"^\s*(no\b|nope|don'?t|do not|stop\b|wrong|why (did|are|is|would)|never\b|i said|not (that|what)|"
                        r"instead\b|undo\b|revert\b|wait\b|that's not|thats not)", re.I)
# Corrections that don't open the message: a rejected design, a misread, a "not a X".
CORRECTION_ANY = re.compile(r"^\s*(no{2,}|ew+)\b|\b(ugly|not good|(is|are|looks?) (bad|wrong)|shapes are bad|not an? \w+$|"
                            r"its not an?|it'?s not an?|you should(n'?t| not) have|misread|i insist|i (don'?t|dont) like|"
                            r"i (don'?t|dont) trust|you'?re ruining|i expected)\b", re.I)
# fium done's word that a change isn't done yet, and the calls that land one anyway.
NOT_DONE = re.compile(r"^(Not done|Not measured yet|Couldn't measure|Not checked by hand|Dropped from How we know)|got worse past its margin|"
                      r"no number shows|It isn't done", re.M)
# A push, a merge of something other than the base, or gh's merge: a commit alone is how a fix gets measured again (K2).
LANDS = re.compile(r"\bgit\s+(?:-C\s+\S+\s+)?(push|merge)\b(?!\s+(?:-\S+\s+)*(?:origin/)?(?:main|master)\b)|\bgh\s+pr\s+(merge)\b")
# Text in the user's place that isn't the user: another session, a harness relay, a hook's feedback, the app.
NOT_THE_USER = re.compile(r"\A\s*(<|\[Workflow harness|\[Request interrupted|Stop hook feedback|Another Claude session|Background \(from the session|"
                          r"This session is being continued)")


def said_by_user(text):
    """What the person said in a user entry, past the reminders the app puts before it; empty when it isn't theirs."""
    said = re.sub(r"\A(\s*<system-reminder>.*?</system-reminder>)+", "", text, flags=re.S).strip()
    return "" if NOT_THE_USER.match(said) else said
WEIGHT = {"unheeded": 5.0, "error": 1.0, "slow": 1 / 30, "heavy": 1 / 4000, "retry": 1.0, "correction": 5.0}
TARGET = {
    "unheeded": "a turn-end check: a reply or a landing while fium done's last verdict for the tree is not done goes back",
    "error": "error hint or helper fix: a HINTS row in every helper (or an error that names its fix), then a hint lesson",
    "slow": "helper fix (batch, background, a shorter wait) or an env note in the docs",
    "heavy": "trim the output at the helper, or point the doc at the exact section",
    "retry": "doc rule at the point of use, or a validating helper that refuses the bad call",
    "correction": "memory (feedback, with why) or an AGENTS.md rule",
}
READS = {"Read", "Grep", "Glob", "NotebookRead"}
FAILED = re.compile(r"\s*(Exit code [1-9]|✗ |Error: )")
ERROR_LINE = re.compile(r"✗ |Evaluation error|^\s*(Error|TypeError|ReferenceError): ")
# A lesson's text saying X doesn't work, with nothing that says what to do instead.
NEGATIVE = re.compile(r"\b(doesn'?t|does not|don'?t|do not|won'?t|will not|can'?t|cannot|can not|never)\s+(work|run|load|support)|"
                      r"\bis (broken|unsupported|not supported)\b|\bnot (supported|possible)\b|\bno way to\b", re.I)
WAY_THROUGH = re.compile(r"\b(use|instead|try|run|call|ask|pass|set|switch|retry|prefer|fall back|show|load|await|find|collect)\b|→", re.I)


def setup(repo):
    global REPO, CFG, LESSONS, HOME
    REPO = os.path.abspath(repo or subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip() or ".")
    try:
        with open(os.path.join(REPO, "bench", "learn.json")) as f:
            CFG = json.load(f)
    except OSError:
        CFG = {}
    CFG.setdefault("projects", [os.path.basename(REPO)])
    LESSONS = os.environ.get("FIUM_LEARN_LESSONS") or at(CFG.get("lessons", "bench/lessons.jsonl"))
    HOME = os.path.join(os.environ.get("FIUM_HOME") or os.path.expanduser("~/.fium"), "learn", os.path.basename(REPO))


def at(p):
    return os.path.join(REPO, os.path.expanduser(p))


def die(msg, code=1):
    print(msg, file=sys.stderr)
    sys.exit(code)


def parse_ts(s):
    if not s:
        return None
    s = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", s.replace("Z", "+00:00"))
    try:
        t = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(text_of(c.get("text") if c.get("type") == "text" else c.get("content", "")) for c in content if isinstance(c, dict))
    return ""


def error_line(text):
    """The line that says what failed: a Python traceback's last line, else the first one."""
    lines = [l for l in (text or "").splitlines() if l.strip() and not re.match(r"^Exit code \d+", l)]
    if any(l.startswith("Traceback (most recent call last)") for l in lines):
        return lines[-1]
    return lines[0] if lines else (text or "").strip()


def json_result(body):
    """A result that is one JSON object, else {}: tools like perch answer {"ok": false, "error": ...} without failing the call."""
    if not body.lstrip().startswith("{") or len(body) > HEAVY_CHARS:
        return {}
    try:
        return json.loads(body)
    except ValueError:
        return {}


def signature(text):
    """What makes two failures the same: the first line, lowercased, with ids, hex tokens, quoted text and numbers blanked."""
    line = re.sub(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}\b", "<hex>", text or "").strip().split("\n", 1)[0].lower()
    line = re.sub(r"^(✗ )?evaluation error: ", "", line)
    line = re.sub(r"\bi?\d+:\d+(;\d+:\d+)*\b", "<id>", line)
    line = re.sub(r"\"[^\"]*\"|'[^']*'|`[^`]*`", "<s>", line)
    return re.sub(r"\d+(\.\d+)?", "#", line)[:160]


def shape(name, inp):
    """What kind of call this was: the script a Bash command runs, the file a Read reads, else the tool."""
    if name == "Bash":
        cmd = inp.get("command", "")
        m = re.search(r"[\w.-]+\.(?:py|mjs|cjs|js|sh)\b", cmd)
        if m:
            return m.group(0)
        for part in re.split(r"&&|\|\||;|\||\n", cmd):
            words = part.split()
            if words and not re.match(r"^(cd|export|echo|set|true)$|^\w+=", words[0]):
                return words[0]
        return "Bash"
    if name == "Read":
        return "Read " + os.path.basename(inp.get("file_path", ""))
    return re.sub(r"^mcp__[^_]+(?:_[^_]+)*?__", "", name)


def excerpt(s, n=200):
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def sources():
    dirs = sorted(os.listdir(PROJECTS)) if os.path.isdir(PROJECTS) else []
    return [os.path.join(PROJECTS, d) for d in dirs if any(n in d for n in CFG["projects"])] + [at(j) for j in CFG.get("journals", [])]


def transcripts(srcs, since):
    for src in srcs:
        for root, _, files in os.walk(src):
            for f in sorted(files):
                p = os.path.join(root, f)
                if f.endswith(".jsonl") and (since is None or os.path.getmtime(p) >= since.timestamp()):
                    yield p


def mine_file(path, since):
    proj, out, tools = next((n for n in CFG["projects"] if n in path), "other"), [], CFG.get("tools")
    uses, last_use, chain, waiting, unheard = {}, None, None, [], None
    sig = lambda kind, ts, sess, **kw: out.append({"kind": kind, "project": proj, "source": "transcript", "file": path,
                                                   "session": sess, "ts": ts, **kw})
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if not re.search(r'"(tool_use|tool_result|user|ok|queued_command)"', line):
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if "rid" in row and row.get("ok") is False:
                journal_error(out, row, since)
                continue
            msg, ts = row.get("message") or {}, row.get("timestamp")
            sess = row.get("sessionId") or row.get("session_id") or os.path.basename(path)[:-6]
            t = parse_ts(ts)
            content = msg.get("content")
            att = row.get("attachment") or {}
            if row.get("type") == "attachment" and att.get("type") == "queued_command" and isinstance(att.get("prompt"), str):
                # A message the user sent while the agent worked, absorbed mid-turn.
                row, content = dict(row, type="user"), att["prompt"]
            if row.get("type") == "user" and (isinstance(content, str) or (isinstance(content, list) and not any(
                    isinstance(c, dict) and c.get("type") == "tool_result" for c in content))):
                # The app may put reminders before the person's words; a compaction summary is not a person.
                said = re.sub(r"\A(\s*<system-reminder>.*?</system-reminder>)+", "", text_of(content), flags=re.S).strip()
                if said_by_user(said) and not row.get("isMeta"):
                    unheard = None
                if since and t and t < since or not said or row.get("isMeta") or NOT_THE_USER.match(said) and not said.startswith("[Request interrupted"):
                    continue
                if tools and not (last_use and re.search(tools, last_use["name"])):
                    continue
                if said.startswith("[Request interrupted"):
                    sig("correction", ts, sess, sig="interrupted", text=excerpt(said), after=last_use and last_use["name"])
                elif CORRECTION.match(said) or CORRECTION_ANY.search(said):
                    sig("correction", ts, sess, sig="correction: " + " ".join(said.lower().split()[:6]), text=excerpt(said),
                        after=last_use and last_use["name"])
                continue
            for c in content if isinstance(content, list) else []:
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "tool_use":
                    u = {"name": c.get("name", ""), "input": c.get("input") or {}, "ts": t}
                    u["shape"] = shape(u["name"], u["input"])
                    u["flat"] = json.dumps(u["input"], sort_keys=True)[:4000]
                    for s in waiting:
                        s["next"] = u["shape"]
                    waiting, last_use = [], u
                    if not tools or re.search(tools, u["name"]):
                        uses[c.get("id")] = u
                elif c.get("type") == "tool_result":
                    u = uses.pop(c.get("tool_use_id"), None)
                    if not u or since and t and t < since:
                        continue
                    body = text_of(c.get("content"))
                    cmd = u["input"].get("command", "") if u["name"] == "Bash" else ""
                    if runs_done(cmd):
                        said = [l.strip() for l in body.splitlines() if NOT_DONE.search(l)]
                        if "it can merge" in body:
                            unheard = None
                        elif said:
                            unheard = {"text": excerpt(" / ".join(said[:3])), "filtered": bool(re.search(r"\|\s*(grep|head|tail)\b", cmd)),
                                       "call": excerpt(cmd)}
                    if unheard and landing(cmd):
                        sig("unheeded", ts, sess, sig=f"unheeded: {landing(cmd)} after fium done said not done", **unheard)
                        unheard = None
                    j = json_result(body)
                    failed = bool(c.get("is_error")) or bool(FAILED.match(body)) or j.get("ok") is False
                    if failed:
                        said = next((v for k, v in j.items() if k.endswith("error") and isinstance(v, str)), None)
                        line1 = error_line(said) if said else f"{u['shape']}: ok false" if j.get("ok") is False else error_line(body)
                        sig("error", ts, sess, sig=signature(line1), text=excerpt(line1), shape=u["shape"], call=excerpt(u["flat"]))
                        waiting.append(out[-1])
                    if u["ts"] and t and not WAITS.match(u["name"]) and not u["input"].get("run_in_background"):
                        secs = (t - u["ts"]).total_seconds()
                        if secs >= SLOW_S:
                            sig("slow", ts, sess, sig=f"slow: {u['shape']}", value=round(secs, 1), shape=u["shape"], call=excerpt(u["flat"]))
                    if len(body) >= HEAVY_CHARS:
                        sig("heavy", ts, sess, sig=f"heavy: {u['shape']}", value=len(body), shape=u["shape"], call=excerpt(u["flat"]))
                    # A retry chain: calls to one tool, near-identical input, starting from a failure.
                    if chain and chain["name"] == u["name"] and difflib.SequenceMatcher(None, chain["flat"], u["flat"]).ratio() >= SIMILAR:
                        chain["n"] += 1
                        chain["flat"] = u["flat"]
                    else:
                        flush_chain(chain, sig)
                        chain = {"name": u["name"], "shape": u["shape"], "flat": u["flat"], "n": 1, "ts": ts, "sess": sess,
                                 "call": excerpt(u["flat"])} if failed else None
    flush_chain(chain, sig)
    return out


def shell(cmd):
    # What a command runs: heredoc bodies and quoted strings are text it writes or passes, not commands.
    out, i = [], 0
    while (m := re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n").search(cmd, i)):
        end = cmd.find("\n" + m[2], m.end() - 1)
        out.append(cmd[i:m.start()])
        i = len(cmd) if end < 0 else end + len(m[2]) + 1
    cmd = "".join(out) + cmd[i:]
    return re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", "''", cmd)


def runs_done(cmd):
    if "fium done" not in cmd:
        return False
    c = shell(cmd)
    return bool(re.search(r"\bfium done\b", c)) and "--start" not in c


def landing(cmd):
    if not re.search(r"\b(git|gh)\b", cmd):
        return None
    c = shell(cmd)
    m = LANDS.search(c[c.rfind("fium done"):] if "fium done" in c else c)
    return m and ("gh pr merge" if m[2] else "git " + m[1])


def flush_chain(chain, sig):
    if chain and chain["n"] >= 2:
        sig("retry", chain["ts"], chain["sess"], sig=f"retry: {chain['shape']}", value=chain["n"], shape=chain["shape"], call=chain["call"])


def journal_error(out, e, since):
    t = parse_ts(e.get("ts"))
    if not (since and t and t < since):
        line1 = error_line(e.get("error"))
        out.append({"kind": "error", "project": CFG["projects"][0], "source": "journal", "session": e.get("rid", ""), "ts": e.get("ts"),
                    "sig": signature(line1), "text": excerpt(line1), "shape": e.get("tool", ""), "hinted": bool(e.get("hint"))})


def state():
    try:
        with open(os.path.join(HOME, "state.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def today_signals():
    return os.path.join(HOME, datetime.date.today().isoformat(), "signals.jsonl")


def cmd_mine(a):
    if a.all:
        since = None
    elif a.since:
        since = parse_ts(a.since if "T" in a.since else a.since + "T00:00:00+00:00")
    else:
        last = state().get("last_run")
        since = parse_ts(last) if last else datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=14)
    signals, seen = [], set()
    for s in (s for p in transcripts(a.source or sources(), since) for s in mine_file(p, since)):
        # a forked session repeats its parent's turns in another file: keep the first copy
        key = (s["kind"], s["ts"], s.get("sig"), s.get("text"), s.get("call"))
        if s["ts"] and key in seen:
            continue
        seen.add(key)
        signals.append(s)
    signals.sort(key=lambda s: s.get("ts") or "")
    out = a.out or today_signals()
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w") as f:
        f.writelines(json.dumps(s, ensure_ascii=False) + "\n" for s in signals)
    counts = collections.Counter(s["kind"] for s in signals)
    print(f"{len(signals)} signals since {since.isoformat() if since else 'the start'} → {out}: "
          + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))


def lessons():
    if not os.path.isfile(LESSONS):
        return []
    with open(LESSONS) as f:
        return [json.loads(l) for l in f if l.strip()]


def hints_node(name):
    with open(at(name)) as f:
        tree = ast.parse(f.read())
    return next((n.value for n in tree.body if isinstance(n, ast.Assign) and any(getattr(t, "id", None) == "HINTS" for t in n.targets)), None)


def helper_tables():
    """Each hints file's HINTS table, read without running it."""
    return {h: ast.literal_eval(n) if (n := hints_node(h)) else [] for h in CFG.get("hints", [])}


def hint_for(table, error):
    message = (error or "").split("\n", 1)[0]
    return next((fix for pattern, fix in table if re.search(pattern, message)), None)


def known_ledger():
    """Signatures of closed cases: rows of the known files whose status isn't open."""
    rows = []
    for k in CFG.get("known", []):
        p = at(k)
        files = [os.path.join(r, f) for r, _, fs in os.walk(p) for f in sorted(fs)] if os.path.isdir(p) else [p]
        for f in (f for f in files if f.endswith((".json", ".jsonl")) and os.path.isfile(f)):
            with open(f) as fh:
                rows += [json.load(fh)] if f.endswith(".json") else [json.loads(l) for l in fh if l.strip()]
    return {r.get("signature") for r in rows if isinstance(r, dict) and r.get("status") != "open"}


def cluster(signals, known):
    by = {}
    for s in signals:
        c = by.setdefault((s["kind"], s["sig"]), {"kind": s["kind"], "sig": s["sig"], "project": s["project"], "count": 0,
                                                   "value": 0, "sessions": set(), "evidence": [], "last": "", "hinted": False, "next": {}})
        c["count"] += 1
        c["value"] += s.get("value", 1)
        c["sessions"].add(s["session"])
        c["last"] = max(c["last"], s.get("ts") or "")
        c["hinted"] = c["hinted"] or s.get("hinted", False)
        if s.get("next"):
            c["next"][s["next"]] = c["next"].get(s["next"], 0) + 1
        if len(c["evidence"]) < 5:
            c["evidence"].append({k: s[k] for k in ("session", "ts", "text", "call", "value", "source") if k in s})
    table = next(iter(helper_tables().values()), [])
    out = []
    for c in by.values():
        c["sessions"] = len(c["sessions"])
        lesson = known["lessons"].get(c["sig"])
        if lesson:
            added = parse_ts(lesson.get("added"))
            recurred = added and parse_ts(c["last"]) and parse_ts(c["last"]) > added
            c["status"], c["lesson"] = ("relapse" if recurred else "consolidated"), lesson["id"]
        elif c["sig"] in known["ledger"]:
            c["status"] = "ledger"
        elif c["kind"] == "error" and (c["hinted"] or hint_for(table, c["evidence"][0].get("text") or "")):
            c["status"] = "hinted"
        else:
            c["status"] = "new"
        c["impact"] = round(c["value"] * WEIGHT[c["kind"]] if c["kind"] in ("slow", "heavy") else c["count"] * WEIGHT[c["kind"]], 2)
        c["target"] = (f"relapse of lesson {c['lesson']}: the consolidated fix isn't working; move it to the point of use" if c["status"] == "relapse"
                       else "agent-ignored-doc: move the rule to the point of use (hint fires but the call repeats)" if c["status"] == "hinted"
                       else TARGET[c["kind"]])
        del c["hinted"]
        out.append(c)
    order = {"relapse": 0, "new": 1, "hinted": 1, "ledger": 2, "consolidated": 3}
    out.sort(key=lambda c: (order[c["status"]], -c["impact"], c["sig"]))
    return out


def cmd_digest(a):
    if a.stale:
        return cmd_stale(a)
    path = a.signals or today_signals()
    with open(path) as f:
        signals = [json.loads(l) for l in f if l.strip()]
    known = {"lessons": {l["signature"]: l for l in lessons() if l.get("signature")}, "ledger": known_ledger()}
    every = cluster(signals, known)
    live = [c for c in every if c["status"] in ("relapse", "new", "hinted")]
    picks = [dict(c, pick="top") for c in live[:a.top]]
    rest = [c for c in live[a.top:] if c["status"] == "new"]
    picks += [dict(c, pick="explore") for c in random.Random(a.seed).sample(rest, min(a.explore, len(rest)))]
    if a.json:
        with open(a.json, "w") as f:
            json.dump({"signals": path, "clusters": picks, "all": every}, f, indent=2, ensure_ascii=False)
    print(f"# Sleep digest: {len(signals)} signals, {len(every)} clusters, {len(picks)} picked\n")
    print("| # | pick | status | kind | project | count | sessions | impact | signature | target |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for i, c in enumerate(picks, 1):
        print(f"| {i} | {c['pick']} | {c['status']} | {c['kind']} | {c['project']} | {c['count']} | {c['sessions']} | {c['impact']} | "
              f"`{c['sig'][:80]}` | {c['target']} |")
    for i, c in enumerate(picks, 1):
        print(f"\n## {i}. {c['sig'][:120]}")
        if c["next"]:
            print("- next: " + ", ".join(f"{k} {v}" for k, v in sorted(c["next"].items(), key=lambda kv: -kv[1])[:5]))
        for e in c["evidence"][:3]:
            print(f"- {e.get('session', '')} {e.get('ts', '')}: {e.get('text') or e.get('call', '')}")
    if a.mark:
        os.makedirs(HOME, exist_ok=True)
        st = dict(state(), last_run=datetime.datetime.now(datetime.timezone.utc).isoformat())
        with open(os.path.join(HOME, "state.json"), "w") as f:
            json.dump(st, f, indent=2)


def hint_rows():
    """Every hint the helpers give, with its place: (file, line, label, matcher), where the matcher is 'pattern'
    for a HINTS row (matched against error lines) or the message of a `const X_HINT` (found in a whole result)."""
    rows = []
    for h in CFG.get("hints", []):
        node = hints_node(h)
        rows += [(h, e.lineno, ast.literal_eval(e.elts[0]), "pattern") for e in (node.elts if node else [])]
    for h in CFG.get("hint_consts", []):
        with open(at(h)) as f:
            for i, line in enumerate(f, 1):
                m = re.match(r"const (\w+_HINT)\s*=\s*[\"'`](.{20,}?)[(:,.]", line)
                if m:
                    rows.append((h, i, m.group(1), m.group(2)))
    return rows


def failed_results(srcs):
    """The error text of every call: a failed tool result whole (is_error, or an exit code, ✗ or Error: up front),
    the error lines of any other result (a batch that exited 0 still reports a failed item), and journal errors
    with the hint they got. File reads and searches are skipped: a helper's source or a doc quotes its errors."""
    for p in transcripts(srcs, None):
        names = {}
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"rid"' in line and '"ok": false' in line:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    yield (e.get("error") or "") + "\n" + (e.get("hint") or "")
                elif '"tool_use"' in line or '"tool_result"' in line:
                    try:
                        content = (json.loads(line).get("message") or {}).get("content")
                    except ValueError:
                        continue
                    for c in content if isinstance(content, list) else []:
                        if not isinstance(c, dict):
                            continue
                        if c.get("type") == "tool_use":
                            names[c.get("id")] = c.get("name", "")
                        elif c.get("type") == "tool_result" and names.get(c.get("tool_use_id")) not in READS:
                            body = text_of(c.get("content"))
                            if c.get("is_error") or FAILED.match(body):
                                yield body
                            elif errors := [l for l in body.split("\n") if ERROR_LINE.search(l)]:
                                yield "\n".join(errors)


def cmd_stale(a):
    srcs = a.source or sources()
    hints, rows = hint_rows(), lessons()
    fired = {(f, n): 0 for f, n, _, _ in hints}
    seen = {l["signature"]: 0 for l in rows if l.get("signature")}
    # A helper answers with its first matching row, so that row is the one that fired.
    ordered = [[(f, n, pat) for f, n, pat, kind in hints if f == h and kind == "pattern"] for h in CFG.get("hints", [])]
    calls = 0
    for text in failed_results(srcs):
        calls += 1
        hit = set()
        for line in (l for l in text.split("\n") if 0 < len(l) < 2000):
            for table in ordered:
                first = next(((f, n) for f, n, pat in table if re.search(pat, line)), None)
                if first:
                    hit.add(first)
            if signature(line) in seen:
                seen[signature(line)] += 1
        hit |= {(f, n) for f, n, _, msg in hints if msg != "pattern" and msg in text}
        for k in hit:
            fired[k] += 1
    rel = os.path.relpath(LESSONS, REPO) if os.path.abspath(LESSONS).startswith(REPO + os.sep) else LESSONS
    never, counts, unmeasured = [], [], []
    for f, n, label, _ in hints:
        (counts if fired[(f, n)] else never).append((f"{f}:{n}", "hint", label, fired[(f, n)]))
    for i, l in enumerate(rows, 1):
        if not l.get("signature"):
            unmeasured.append((f"{rel}:{i}", l["kind"], l["id"], l.get("file", "")))
        else:
            (counts if seen[l["signature"]] else never).append((f"{rel}:{i}", "lesson", l["id"], seen[l["signature"]]))
    print(f"# Stale: {sum(k == 'hint' for _, k, _, _ in never)} of {len(hints)} hints and {sum(k == 'lesson' for _, k, _, _ in never)} of "
          f"{sum(1 for l in rows if l.get('signature'))} measurable lessons never fired, over {calls} failed calls in {len(srcs)} sources\n")
    print("Candidates only: a rule that never fired may still prevent its error. Prune one with a lean live check of the task it serves.\n")
    print("## Never fired\n")
    for place, kind, label, _ in never:
        print(f"- {place} {kind} `{label}`")
    print("\n## Fired\n")
    for place, kind, label, n in sorted(counts, key=lambda c: -c[3]):
        print(f"- {place} {kind} `{label}`: {n}")
    print("\n## Unmeasured (doc lessons with no signature)\n")
    for place, kind, lid, file in unmeasured:
        print(f"- {place} {kind} {lid} ({file})")


def cmd_keep(a):
    if a.kind not in ("hint", "doc"):
        die(f"bad_kind: unknown kind {a.kind}; pass --kind hint or --kind doc", 2)
    if any(r["id"] == a.id for r in lessons()):
        die(f"lesson_exists: lesson {a.id} already exists; pick another --id", 2)
    if a.kind == "hint" and not a.error or a.kind == "doc" and not a.file:
        die("missing_arg: a hint lesson needs --error, a doc lesson --file; pass it and keep again", 2)
    row = {"id": a.id, "kind": a.kind, "expect": a.expect, "added": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    row.update({k: v for k, v in (("error", a.error), ("file", a.file), ("signature", a.signature), ("evidence", a.evidence)) if v})
    # A lesson records a fix that already landed, so it must hold now; and what it guards must not
    # be a bare "X doesn't work", which hardens into a refusal long after X is fixed.
    tables = helper_tables()
    failure = forgotten(row, tables)
    if failure:
        die(f"no_fix: no fix in place: {failure}; land the fix (test first), then keep it", 2)
    for text in guarded(row, tables):
        if NEGATIVE.search(text) and not WAY_THROUGH.search(text):
            die(f"no_way_through: negative claim with no way through: {text.strip()!r}; say what to do instead", 2)
    os.makedirs(os.path.dirname(os.path.abspath(LESSONS)), exist_ok=True)
    with open(LESSONS, "a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"kept {a.id}")


def doc_body(l):
    try:
        with open(at(l["file"])) as f:
            return f.read()
    except OSError:
        return ""


def forgotten(l, tables):
    """Why lesson l no longer holds, or None."""
    if l["kind"] == "hint":
        if not tables:
            return "no hints files in bench/learn.json"
        for h, table in tables.items():
            got = hint_for(table, l["error"])
            if not got or l["expect"] not in got:
                return f"{h} answers {l['error']!r} with {got!r}, not one containing {l['expect']!r}"
    elif l["kind"] == "doc" and not re.search(l["expect"], doc_body(l)):
        return f"{l['file']} no longer matches /{l['expect']}/"
    return None


def guarded(l, tables):
    """The text a lesson keeps in place: the hints every helper gives, or the doc line its pattern matches."""
    if l["kind"] == "hint":
        return [hint_for(t, l["error"]) or "" for t in tables.values()]
    body = doc_body(l)
    # Its one caller checks the pattern matches first.
    m = re.search(l["expect"], body)
    return [body[body.rfind("\n", 0, m.start()) + 1:(body + "\n").find("\n", m.end())]]


def cmd_replay(a):
    tables, rows = helper_tables(), lessons()
    failures = [f"{l['id']}: {f}" for l in rows for f in [forgotten(l, tables)] if f]
    for f in failures:
        print(f"forgotten: {f}")
    if failures:
        sys.exit(1)
    print(f"{len(rows)} lessons hold")


def cmd_check(a):
    gates = CFG.get("gates", []) + [[sys.executable, os.path.abspath(__file__), "--repo", REPO, "replay"]]
    if a.candidate:
        gates.append(CFG.get("live_gate", [sys.executable, FIUM, "compare"]) + [a.baseline or CFG.get("baseline", "bench/baseline.json"), a.candidate])
    for g in gates:
        print("$ " + " ".join(g), flush=True)
        if not a.dry_run and subprocess.run(g, cwd=REPO).returncode:
            die(f"gate_failed: gate failed: {' '.join(g)}; run it, fix what it reports, then fium learn check again")
    if not a.dry_run:
        print("every gate passed")


def parser():
    ap = argparse.ArgumentParser(prog="fium learn", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", help="the project (default: the current directory's git toplevel)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("mine", help="read transcripts and journals into today's signals: errors, retries, stalls, heavy reads, corrections")
    p.add_argument("--since", help="a date or ISO time to mine from (default: the last digest --mark, else 14 days)")
    p.add_argument("--all", action="store_true", help="mine everything, however old")
    p.add_argument("--source", action="append", help="a folder of .jsonl to mine instead of the configured ones; repeatable")
    p.add_argument("--out", help="where to write the signals (default: today's under the state folder)")
    p = sub.add_parser("digest", help="cluster the signals and rank what to fix first")
    p.add_argument("signals", nargs="?", help="a signals file (default: today's)")
    p.add_argument("--top", type=int, default=12, help="clusters to pick by impact (default 12)")
    p.add_argument("--explore", type=int, default=3, help="new clusters to pick at random beyond the top (default 3)")
    p.add_argument("--seed", type=int, default=0, help="seed for the explore picks")
    p.add_argument("--json", help="also write the picks and every cluster to this file")
    p.add_argument("--mark", action="store_true", help="record now as the last run, where the next mine starts")
    p.add_argument("--stale", action="store_true", help="list the hints and lessons that never fired, instead of clusters")
    p.add_argument("--source", action="append", help="with --stale: transcript folders to search; repeatable")
    p = sub.add_parser("keep", help="keep a fix that already landed as a lesson replay checks")
    p.add_argument("--id", required=True, help="the lesson's unique name")
    p.add_argument("--kind", required=True, help="hint: every helper must answer --error with a fix; doc: --file must match --expect")
    p.add_argument("--expect", required=True, help="hint: text the fix contains; doc: a regex the file matches")
    p.add_argument("--error", help="hint: the error line the helpers must answer")
    p.add_argument("--file", help="doc: the file that keeps the rule")
    p.add_argument("--signature", help="the digest signature this fixes, so a return shows as a relapse")
    p.add_argument("--evidence", help="where the failure was seen: a session, a time")
    sub.add_parser("replay", help="check every lesson still holds; exit 1 on one a change forgot")
    p = sub.add_parser("check", help="run the gates and replay; exit 1 on the first that fails")
    p.add_argument("--candidate", help="a run to judge against the baseline with live_gate too")
    p.add_argument("--baseline", help="the run to judge it against (default: baseline in learn.json)")
    p.add_argument("--dry-run", action="store_true", help="print the gates without running them")
    return ap


def main():
    ap = parser()
    a = ap.parse_args()
    setup(a.repo)
    {"mine": cmd_mine, "digest": cmd_digest, "keep": cmd_keep, "replay": cmd_replay, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
