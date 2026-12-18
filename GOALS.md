# fium: goals

## What fium is for
Start something and finish it. Before work starts you agree what done means, as checks or numbers. An agent then keeps going until each is met, the budget runs out, or it needs an answer only you can give, never because it feels done. Every project has the same files, goals format and numbers, so any agent picks up where another stopped, shows what it did to the numbers, and turns each failure into a check that stays. All of it serves one aim (RULES.md P): natural, simple, cheap on resources, reasonably fast, never intruding on the user.

Its users:
- Someone with several repos who comes from asking agents in plain words and checking the result by eye; job: "start this and see it finished"; starts with a sentence to their agent, never the rules; gives up when they have to decode a reply or get asked what the agent could settle. (guessed)
- An agent that comes from its own habits in a repo it hasn't seen; job: land the change it was asked for; starts with the rules, the skill and the project's goals; gives up when a rule or a message doesn't say what to do next. (guessed)
- A stranger who comes from a README and their own repos; job: install it and bring one repo in line; starts with the README; gives up when the install or the first check fails without saying why. (guessed)

## Never traded
- A rule never changes a project's behaviour. Migrations are file and doc moves only.
- Checks report; they never rewrite a repo.
- The user never decodes. Whatever an agent tells them names things in plain words: goals by name, rules by what they say, each number with what it measures.
- Done is what the user asked, checked for real. Until then the agent keeps working, without asking.

## Goals, in priority order
1. **Every rule is citable.** Each has an id and one line saying why.
2. **Checkable rules are checked.** If a script can verify it, `fium check` does.
3. **Few rules.** A rule earns its place by preventing a real, repeated mess.
4. **Cheap to read and run.** Agents read the rules every session, and the checker runs on every repo.

## How we know
| Goal | Metric | Where | Run |
|---|---|---|---|
| 1 | rules without an id (limit 0) | `bench/run.py` unnamed_rules | `bench/run.py` |
| 2 | ✓ rules without a test (limit 0) | `bench/run.py` untested_checks | `bench/run.py` |
| 2 | replies the turn-end hook sends back wrongly, or lets through, on sessions labelled by hand (limit 0); its time on the longest | `bench/hook.py` wrong_blocks, missed_blocks, hook_ms | when replycheck.py transcript.py learn.py bench/hook.py fium: `bench/hook.py` |
| 2 | verdicts recorded in real sessions that stop for the user, and those that do while the agent still has work (limit 0) | `bench/asks.py` asks, asks_early | when done.py bench/asks.py: `bench/asks.py` |
| 2 | one quality violation, a missed target or an edited judge never passes, valid cuts and improvements pass, scoped checks skip siblings | CLI fixtures | `python3 -m unittest test.test_try test.test_compare.Compare.test_quality_limits_hold_for_every_sample_even_if_candidate_relaxes_them test.test_check.Check.test_own_checks_one_repo_without_its_siblings` |
| 2 | each command the CLI and README offer: `fium affects`, `fium away`, `fium compare`, `fium done`, `fium grep`, `fium learn`, `fium new`, `fium noise`, `fium replycheck`, `fium status`, `fium survey`, `fium try` | `test/` | blocked: covered by the test suite run while working |
| 2 | `fium learn mine` reads the dead ends every agent noted in a repo's lore log, and which a lesson already covers | `test/test_learn.py` | when learn.py: `python3 -m unittest test.test_learn.Learn.test_mine_reads_dead_ends_from_the_lore_log` |
| 3 | rule count | `bench/run.py` rules | `bench/run.py` |
| 3 | repos with errors | `./fium check --all --rules ~/Documents` | `./fium check --all --rules ~/Documents --json \| python3 -c "import json,sys; print(sum(any(f['level'] == 'error' for f in fs) for fs in json.load(sys.stdin).values()))"` |
| 4 | bytes an agent reads; checker LOC; check, check --all and compare time | `bench/run.py` read_bytes, loc, check_ms, check_all_ms, compare_ms | `bench/run.py` |

Caps: `loc=ask+10% bytes=ask+10%`

## Non-goals
- Enforcing style inside code. Linters do that per language.
- Auto-fixing repos.
