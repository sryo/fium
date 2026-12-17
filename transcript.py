"""Reading a Claude Code session transcript: who spoke, what ran and what landed. Shared by replycheck (the turn-end hook),
learn and bench/hook.py, and kept small: the hook imports it at every turn end."""
import datetime, json, mmap, os, re
from pathlib import Path

# fium done's word that a change isn't done yet, and the calls that land one anyway.
NOT_DONE = re.compile(r"^(Not done|Not measured yet|Couldn't measure|Not checked by hand|Dropped from How we know)|got worse past its margin|"
                      r"no number shows|It isn't done|^Your move: |^Only the user's decisions are left", re.M)
# A push, a merge of something other than the base, or gh's merge: a commit alone is how a fix gets measured again (K2).
# A tool that merges a pull request lands one too, unless it turns auto-merge off.
MERGES = re.compile(r"(?:set_auto_merge|merge|merge_pull_request)$")
LANDS = re.compile(r"\bgit\s+(?:-[cC]\s+\S+\s+)*(push|merge)\b(?!\s+(?:-\S+\s+)*(?:origin/)?(?:main|master)\b)|\bgh\s+pr\s+(merge)\b")
# Text in the user's place that isn't the user: another session, a harness relay, a hook's feedback, the app.
NOT_THE_USER = re.compile(r"\A\s*(<|\[Workflow harness|\[Request interrupted|Stop hook feedback|Another Claude session|Background \(from the session|"
                          r"This session is being continued)")


def past_reminders(text):
    # A user entry's text past the reminders the app puts before the person's words.
    return re.sub(r"\A(\s*<system-reminder>.*?</system-reminder>)+", "", text, flags=re.S).strip()


def said_by_user(text):
    """What the person said in a user entry, past the reminders the app puts before it; empty when it isn't theirs."""
    said = past_reminders(text)
    return "" if NOT_THE_USER.match(said) else said


def parse_ts(s):
    if not s:
        return None
    s = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", s.replace("Z", "+00:00"))
    try:
        t = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)


def shell(cmd):
    # What a command runs: heredoc bodies and quoted strings are text it writes or passes, not commands.
    out, i = [], 0
    while (m := re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n").search(cmd, i)):
        end = cmd.find("\n" + m[2], m.end() - 1)
        out.append(cmd[i:m.start()])
        i = len(cmd) if end < 0 else end + len(m[2]) + 1
    cmd = "".join(out) + cmd[i:]
    # What a shell is handed to run with -c is a command too.
    cmd = re.sub(r"\b(?:ba|z|da)?sh\s+(?:-\w+\s+)*?-[a-z]*c\s+(?:\"((?:\\.|[^\"\\])*)\"|'([^']*)')",
                 lambda m: (m[2] if m[1] is None else re.sub(r'\\(.)', r'\1', m[1])) + " ;", cmd)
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


def entry(line):
    # A transcript line as (row, message, content blocks, their texts), or None when it isn't one.
    try:
        row = json.loads(line)
        m = row.get("message") or {}
        att = row.get("attachment") or {}
    except (ValueError, AttributeError):
        return None
    if not m and att.get("type") == "queued_command" and isinstance(att.get("prompt"), str):
        # What arrived while the agent worked: a task's notification, or the user's words.
        m = {"role": "user", "content": att["prompt"]}
    c = m.get("content")
    blocks = [{"type": "text", "text": c}] if isinstance(c, str) else c if isinstance(c, list) else []
    return row, m, blocks, [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]


def by_user(row, m, texts):
    # The person spoke: not a tool result or the note beside one, a reminder or a hook's words.
    c = m.get("content")
    result = isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c)
    return bool(m.get("role") == "user" and not result and said_by_user(" ".join(texts)) and not row.get("isMeta"))


def backwards(path):
    with path.open("rb") as f:
        if not f.seek(0, 2):
            return
        with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
            end = len(data)
            while end > 0:
                start = data.rfind(b"\n", 0, end) + 1
                yield data[start:end]
                end = start - 1


def recent_entries(lines):
    # Only a tool result can depend on a command from before the last user message.
    tail, pending = [], set()
    source = backwards(lines) if hasattr(lines, "open") else reversed(lines)
    for item in filter(None, map(entry, source)):
        row, m, blocks, texts = item
        tail.append(item)
        for b in reversed(blocks):
            if isinstance(b, dict):
                if b.get("type") == "tool_result":
                    pending.add(b.get("tool_use_id"))
                elif b.get("type") == "tool_use":
                    pending.discard(b.get("id"))
        if not pending and by_user(row, m, texts):
            break
    return reversed(tail)


def top(folder):
    # The checkout a folder is in: the nearest one up that holds .git, else the folder itself.
    p = Path(folder).expanduser().resolve()
    return next((q for q in (p, *p.parents) if (q / ".git").exists()), p)


def where(cmd, cwd):
    # The folder a landing runs in: the session's, moved by each cd before it and by its git -C.
    d = cwd
    for part in re.split(r"&&|\|\||[;|\n]", shell(cmd)):
        if m := re.match(r"\s*cd\s+([^\s']+)", part):
            d = os.path.join(d, os.path.expanduser(m[1]))
        if LANDS.search(part):
            m = re.search(r"\bgit\s+(?:-c\s+\S+\s+)*-C\s+([^\s']+)", part)
            return os.path.join(d, os.path.expanduser(m[1])) if m else d
    return d


def unheard(entries, saved=None, cwd="."):
    """Each landing made while fium done's verdict on its checkout said it isn't done and the user hadn't spoken since it
    was saved: (row, what landed, the verdict). saved(checkout) is the verdict fium done saved for it; without one, the
    verdicts are read from fium done's output in the transcript, as sessions from before verdicts were saved ran."""
    uses, shown, spoke = {}, None, None
    for row, m, blocks, texts in entries:
        ts = parse_ts(row.get("timestamp"))
        if by_user(row, m, texts):
            shown, spoke = None, ts or True
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use":
                inp = b.get("input") or {}
                cmd = inp.get("command", "") if b.get("name") == "Bash" else ""
                what = landing(cmd) if cmd else MERGES.search(b.get("name", "")) and inp.get("enabled") is not False and b["name"]
                if cmd or what:
                    uses[b.get("id")] = (cmd, row.get("cwd") or cwd, what)
            elif b.get("type") == "tool_result" and b.get("tool_use_id") in uses:
                (cmd, here, what), out = uses.pop(b["tool_use_id"]), b.get("content")
                out = out if isinstance(out, str) else " ".join(x.get("text", "") for x in out or [] if isinstance(x, dict))
                if saved is None and runs_done(cmd):
                    said = [l.strip() for l in out.splitlines() if NOT_DONE.search(l)]
                    shown = None if "it can merge" in out else {"code": 1, "said": said, "at": row.get("timestamp"), "call": cmd} if said else shown
                if not what:
                    continue
                when = ts or datetime.datetime.now(datetime.timezone.utc)
                v = shown if saved is None else landed_on(saved(top(where(cmd, here) if cmd else here)), when)
                # A saved verdict counts only when the user hasn't spoken since it was saved.
                at = parse_ts((v or {}).get("at"))
                if v and v.get("code") and (saved is None or spoke is not True and (not spoke or at > spoke)):
                    yield row, what, v


def landed_on(v, when):
    # The verdict a checkout had when a landing went in: the saved one, else the newest it keeps in past saved before then.
    return next((x for x in [v, *(v.get("past") or [])] if parse_ts(x.get("at")) and parse_ts(x["at"]) <= when), None) if v else None


# What a tool answers when the work goes on without it: its task notification says when it ends.
GOES_ON = re.compile(r"(?:Command|MCP tool) .*?(?:running in|moved to the) background|Async agent launched|Workflow launched in background", re.S)


SERVES = re.compile(r"\b(dev|serve|server|preview|watch|http\.server|tail -f)\b|\b(npm|pnpm|yarn|bun)\s+start\b")


def background(entries, counts):
    # Whether a call counts(its command) wants went on in the background and its task notification hasn't come yet.
    started, calls = set(), {}
    for _, _, blocks, texts in entries:
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use":
                calls[b.get("id")] = (b.get("input") or {}).get("command", "")
                if b.get("name") == "Bash" and (b.get("input") or {}).get("run_in_background") and counts(calls[b["id"]]):
                    started.add(b["id"])
            elif b.get("type") == "tool_result" and counts(calls.get(b.get("tool_use_id"), "")):
                out = b.get("content")
                out = out if isinstance(out, str) else " ".join(x.get("text", "") for x in out or [] if isinstance(x, dict))
                if GOES_ON.match(out[:200]):
                    started.add(b["tool_use_id"])
        for t in texts:
            started -= set(re.findall(r"<tool-use-id>([^<]+)</tool-use-id>", t))
    return bool(started)


def waiting(entries):
    return background(entries, runs_done)


def running(path, tail=20_000_000):
    # Any command, agent or workflow still going, started before the user last spoke too; a server never ends, so it isn't
    # waited on. Only the lines that can say so are parsed, from the session's last stretch.
    if not path.is_file():
        return False
    with path.open("rb") as f:
        f.seek(max(0, path.stat().st_size - tail))
        lines = [l for l in f.read().splitlines() if b"background" in l or b"launched" in l or b"<tool-use-id>" in l]
    return background(filter(None, map(entry, lines)), lambda cmd: not SERVES.search(cmd))
