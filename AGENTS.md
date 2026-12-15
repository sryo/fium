# fium

## Layout
- `RULES.md`: the rules
- `GOALS.md`: what fium is for
- `README.md`: install, use
- `AGENTS.md`: build, test
- `SKILL.md`: the skill
- `across.md`: the skill's /fium across
- `loop.md`: the skill's unattended loop
- `discover.md`: the skill's discover
- `fium`: CLI entry
- `install.sh`: the README's one-line install
- `check.py`: check
- `compare.py`: compare, noise, affects
- `done.py`: done
- `tries.py`: try
- `repos.py`: survey, status, grep, new
- `away.py`: away
- `replycheck.py`: replycheck
- `learn.py`: learn
- `transcript.py`: reading a session's transcript, for replycheck, learn and bench/hook.py
- `templates/`: what new copies
- `bench/`: fium's bench
- `test/`: a file per module
- `LICENSE`: also new's
- `.gitignore`: what git never tracks
- `docs/`: logo, made by docs/logo/fium.py

## Test
```bash
python3 -m unittest discover -s test
./fium check .
```

## Bench
fium is measured like any other project (RULES.md K3):
```bash
./fium done
```

A rule `fium check` can verify gets a ✓ in RULES.md and a test in test/test_check.py. Write the test first.
