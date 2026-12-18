#!/usr/bin/env python3
"""How often fium done stops for the user, over verdicts recorded in real sessions: those that end on their decision. Records are [[what held it, as done.HOLDS names it], ...], outside the repo
like the hook's labels. Usage: bench/asks.py [--records FILE] [out.json]"""
import argparse, json, os, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from done import HOLDS, whose_move  # noqa: E402


def main():
    home = Path(os.environ.get("FIUM_HOME") or "~/.fium").expanduser()
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?")
    ap.add_argument("--records", default=str(home / "verdict-records.json"))
    a = ap.parse_args()
    if not Path(a.records).is_file():
        sys.exit(f"no_records: bench/asks.py has no verdicts at {a.records}; write [[hold, ...], ...] there or pass --records <file>")
    records = json.loads(Path(a.records).read_text())
    asked = [r for r in records if whose_move({k: ["x"] * (k in r) for k, _, _ in HOLDS}) == 3]
    git = lambda *x: subprocess.run(["git", "-C", str(ROOT), *x], capture_output=True, text=True).stdout.strip()
    commit, dirty = git("rev-parse", "HEAD"), bool(git("status", "--porcelain"))
    count = lambda n: {"dir": "lower", "kind": "count", "samples": [n]}
    out = Path(a.out) if a.out else home / "runs" / "fium" / f"{commit[:12]}{'-dirty' if dirty else ''}.asks.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"commit": commit, "dirty": dirty, "metrics": {"asks": count(len(asked))}}, indent=1) + "\n")
    print(out)


if __name__ == "__main__":
    main()
