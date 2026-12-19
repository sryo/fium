"""replycheck: a turn-end hook that sends back a reply carrying a rule's id, a goal's number or a cap's level (W4), or one
that landed a change while fium done's last word on it was that it isn't done (W3, K3)."""
import json, os, re, sys
from pathlib import Path

from transcript import MERGES, NOT_DONE, by_user, landing, recent_entries, running, shell, top, unheard, waiting

CAPS = r"\b(?:all|quality|tokens|count|loc|bytes|time)=(?:hard|ask|free)\b(?:\+\d+%?)?|\bask\+\d+%?"
GOAL = r"\bgoals?\s*#?\d+\b"
# Words that leave a bug where it was found, in English and Spanish.
UNFIXED = (r"(?i)(?:\bnot|\bnever|n[’']t|\bwithout|\bunable to)(?: yet| been| fully)* fix(?:ed|ing)?\b(?![- ](?:width|size|height|length|point|price|cost|rate))"
           r"|\bunfixed\b|(?<!\bno )(?<!\ball )\bknown (?:bug|issue)s?\b|\bleft (?:it |this |that )?for (?:later|a follow-up)\b"
           r"|\bsin (?:arreglar|corregir|resolver)\b|\bno (?:l[oa]s? |se |está |fue |quedó |pude |se pudo |he |llegué a )?(?:arregl|correg)\w+|\bqueda pendiente\b")
EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def rule_ids():
    # R ids are left out: a plan names its results R1…Rn (W1).
    return {i for i in re.findall(r"\*\*([A-Z]\d+)\b", (Path(__file__).parent / "RULES.md").read_text()) if i[0] != "R"}


def found(text, ids):
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    pat = "|".join([r"(?<![A-Za-z0-9])(?:%s)(?![A-Za-z0-9])" % "|".join(sorted(ids)), "(?i:%s)" % GOAL, CAPS])
    return [m.group(0) for m in re.finditer(pat, text)]


def turn_text(lines):
    # What the assistant wrote since the user last spoke; a tool result is a user entry too, but not theirs.
    out = []
    for row, m, _, texts in lines if isinstance(lines, list) and lines and isinstance(lines[0], tuple) else recent_entries(lines):
        if by_user(row, m, texts):
            out = []
        elif m.get("role") == "assistant":
            out += texts
    return "\n".join(out)


def uses_fium(cwd, entries):
    # Where a fium id means something: the project's AGENTS.md or GOALS.md mentions fium, or this turn ran it.
    here = top(cwd)
    for name in ("AGENTS.md", "GOALS.md"):
        try:
            with open(here / name, errors="ignore") as f:
                if "fium" in f.read().lower():
                    return True
        except OSError:
            pass
    return any(isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Bash"
               and re.search(r"\bfium\b", (b.get("input") or {}).get("command", "")) for _, _, blocks, _ in entries for b in blocks)


def worked(entries, here):
    # The turn edited files in this checkout, through a tool or the shell, or landed something; answering a question does neither.
    def did(b):
        inp, name = b.get("input") or {}, b.get("name", "")
        if name in EDITS:
            return inside(inp.get("file_path") or inp.get("notebook_path") or ".", here)
        if name != "Bash":
            return MERGES.search(name)
        cmd = inp.get("command", "")
        went = [a or c for a, c in re.findall(r"\bcd\s+([^\s;&|']+)|\bgit\s+-C\s+([^\s;&|']+)", shell(cmd))]
        return (writes(cmd) or "done --bug" in cmd) and (not went or any(inside(d, here) for d in went))
    return any(isinstance(b, dict) and b.get("type") == "tool_use" and did(b) for _, _, blocks, _ in entries for b in blocks)


def inside(path, here):
    p = (here / os.path.expanduser(path)).resolve()
    return p == here or here in p.parents


def writes(cmd):
    # A shell command that changes the project's files: git adding or committing, sed -i, a redirect into a relative path, Python
    # writing one, or a landing. A log sent to /tmp or a scratch folder by its absolute path is not an edit.
    c = shell(cmd)
    return bool(landing(cmd) or re.search(r"\bgit\s+(?:-[cC]\s+\S+\s+)*(?:add|commit|apply|am|cherry-pick|revert|mv|rm)\b|\bsed\s+(?:-\S+\s+)*-i\b|"
                                          r"[^>&\d]>>?\s*[\w.~-]", c) or re.search(r"\.write_text\(|\bopen\([^)]*['\"][wax]b?['\"]", cmd))


def runs_dir(checkout):
    # Where fium done keeps a checkout's runs, read without git: named after the main checkout, so a worktree's land with its repo's.
    runs, dot = Path(os.environ.get("FIUM_HOME") or "~/.fium").expanduser() / "runs", checkout / ".git"
    if dot.is_file():
        d = Path(dot.read_text().split("gitdir:", 1)[-1].strip())
        d = d if d.is_absolute() else checkout / d
        common = d / (d / "commondir").read_text().strip() if (d / "commondir").is_file() else d
        return runs / common.resolve().parent.name
    return runs / checkout.name


def saved_for(checkout):
    # The verdict fium done saved for a checkout (done.saved_verdict, without loading fium done).
    try:
        return json.loads((runs_dir(checkout) / "verdicts.json").read_text()).get(str(checkout))
    except (OSError, ValueError, IndexError):
        return None


def landed_unheard(lines, saved=None, cwd="."):
    # The verdict the last landing of this turn went in on while fium done said it isn't done (see transcript.unheard), unless
    # a fium done in the background hasn't reported yet, or the hook already sent this verdict back.
    entries = lines if lines and isinstance(lines[0], tuple) else list(recent_entries(lines))
    if waiting(entries):
        return None
    told = " ".join(t for _, _, _, texts in entries for t in texts if t.startswith("Stop hook feedback"))
    # A tool can still be running when the user speaks, so their words can come after a landing in the same stretch.
    at = {id(e[0]): i for i, e in enumerate(entries)}
    spoke = max((i for i, (row, m, _, texts) in enumerate(entries) if by_user(row, m, texts)), default=-1)
    hit = None
    for row, _, v in unheard(entries, saved, cwd):
        if at[id(row)] > spoke and not (v.get("at") and v["at"] in told):
            hit = v
    return hit


def quoted(v):
    # The saved verdict's own lines that say what holds the change, else its last ones.
    return " ".join([l for l in v.get("said") or [] if NOT_DONE.search(l)][:3] or (v.get("said") or [])[-3:])


def open_items(cwd, session=None):
    # What this session's change still owes by fium done's last verdict on this checkout: the results it agreed to reach and
    # hasn't, while it's the same change, and what broke, while it's the same tree.
    v = saved_for(top(cwd or "."))
    if not v or not (v.get("unmet") or v.get("broke")) or session and v.get("session") and v["session"] != session:
        return []
    from check import base_branch
    from done import change_base, tree_key
    here = top(cwd or ".")
    unmet = v["unmet"] if v.get("unmet") and change_base(here, base_branch(here), carry=False) == v.get("base") else []
    return unmet + ([f"{b} (broke or crossed a limit)" for b in v["broke"]] if v.get("broke") and v.get("tree") == tree_key(here) else [])


OPEN = "This change isn't finished"


def stuck(entries, here):
    # Sent back twice for it with nothing done in between, or five times in all: the agent can't go on by itself.
    sent = [i for i, (_, _, _, texts) in enumerate(entries) if any(t.startswith("Stop hook feedback") and OPEN in t for t in texts)]
    return len(sent) >= 5 or len(sent) >= 2 and not worked(entries[sent[-2] + 1:], here)


def verdict(hook, ids, left=None, saved=None):
    # stop_hook_active: this turn end follows a reply the hook already sent back. Once is enough for how it's worded or
    # what landed; work left undone is sent back until the agent is stuck.
    again = hook.get("stop_hook_active")
    path, cwd = Path(hook.get("transcript_path", "")), hook.get("cwd") or "."
    try:
        entries = list(recent_entries(path)) if path.is_file() else []
    except OSError:
        entries = []
    # A fium done still running in the background has the last word on both a landing and the contract.
    pending = waiting(entries)
    landed = landed_unheard(entries, saved or saved_for, cwd) if entries and not pending and not again else None
    if landed:
        return {"decision": "block", "reason": "This change went in while fium done's last word on it (saved %s) was that it isn't done: %s "
                "Tell the user plainly that it isn't done and what is left, then fix it and run fium done again, or ask them whether "
                "it can go in as it is." % (landed.get("at"), quoted(landed))}
    text = hook.get("last_assistant_message")
    if text is None:
        if not entries:
            return None
        text = turn_text(entries)
    # A turn that worked on the change ends once nothing is owed or it waits on work still running. A question isn't a way
    # out: what only the user can give is recorded, and then it isn't owed.
    here = top(cwd)
    owed = worked(entries, here) and (left or (lambda: open_items(cwd, hook.get("session_id"))))()
    owed = owed and not running(path) and owed
    if owed and stuck(entries, here):
        return {"systemMessage": "fium: this turn ended with work left: %s." % "; ".join(owed)}
    if owed:
        return {"decision": "block", "reason": OPEN + ": %s. Keep going until fium done shows it settled. If one waits on a credential, a "
                "device or a fact only the user has, record it, then ask: fium done --needs \"<result>\" \"<what>\"." % "; ".join(owed)}
    if again:
        return None
    hits = list(dict.fromkeys(found(text, ids)))
    # Answering a question leaves nothing: only a turn that worked can leave a bug behind.
    gap = (not entries or worked(entries, here)) and re.search(UNFIXED, re.sub(r"```.*?```", "", text, flags=re.S))
    if not (hits or gap) or not uses_fium(cwd, entries):
        return None
    ids_too = " It also has %s: say those in the user's words." % ", ".join(hits) if hits else ""
    if gap:
        return {"decision": "block", "reason": "Your reply leaves something unfixed (\"%s\"). A bug you know of in this repo is yours, not a next "
                "change: write the test that fails on it, record it (fium done --bug \"<what>\" \"<test>\") and fix it before the turn ends. "
                "If it isn't a bug in this repo, say so in one line and stop.%s" % (gap.group(0), ids_too)}
    return {"decision": "block", "reason": "Your reply to the user has %s. Say it again in their words: a rule by what it says, a goal by its name, "
            "a cap by what it allows. Correct it in one short message, not a repeat of the whole reply. If one of these isn't a fium id, say so and stop."
            % ", ".join(hits)}


def replycheck_main():
    try:
        v = verdict(json.load(sys.stdin), rule_ids())
    except Exception:
        # A turn-end hook in every session: a fault here never stops one.
        return 0
    if v:
        print(json.dumps(v))
    return 0
