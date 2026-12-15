"""Reading a Claude Code session transcript: who spoke, what ran and what landed. Shared by replycheck (the turn-end hook),
learn and bench/hook.py, and kept small: the hook imports it at every turn end."""
import datetime, json, mmap, re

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
    except (ValueError, AttributeError):
        return None
    c = m.get("content")
    blocks = [{"type": "text", "text": c}] if isinstance(c, str) else c if isinstance(c, list) else []
    return row, m, blocks, [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]


def by_user(row, m, texts):
    # The person spoke: not a tool result, a reminder or a hook's words.
    return bool(m.get("role") == "user" and said_by_user(" ".join(texts)) and not row.get("isMeta"))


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
