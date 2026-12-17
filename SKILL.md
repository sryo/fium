---
name: fium
description: How the user wants every project started, built, measured and finished. Use when they want to start a new project ("I want to make something that does X"), keep going until it's done, bring an existing project in line, add benchmarks to one, write or fix a README/GOALS.md/AGENTS.md, decide whether a change is done from what it did to the project's own metrics (tokens, calls, time, bytes, LOC…), or run one goal across several repos (/fium across).
---

The rules are in `~/Documents/fium/RULES.md`. Read them first. Cite rule ids (P1, R1, K3…) in files and commits, never to the user (W4). The aim (P) is simple, natural ways of doing things that are cheap on resources and reasonably fast, and that never intrude on the user.

## Start a new project
1. Ask only what you can't infer: who it's for, the job it does, and what it has to beat. Name it in plain lowercase.
2. `cd ~/Documents && fium new <name>` makes the repo from the templates.
3. Write GOALS.md first:
   - purpose
   - never traded
   - goals in priority order
   - how we know: a table with a metric, where it's measured and what `fium done` runs for each goal
   - `Caps:`, which only the user sets (K5)
   - non-goals

   templates/GOALS.md suggests headings; write them in the project's language.

   Then the README: why you'd want it and how you use it (R).
4. Before the first feature, set up `bench/` so it writes a run in the run format (K1); `fium done` measures it at the base and now.
5. Build every promise README and GOALS make, each measured (W3).
6. A UI repo can add DESIGN.md (templates/DESIGN.md); figma-cdp reads it as the source.
7. Run `fium check .` until it's clean. Commit in the repo's style, with no attribution lines (C1).

## Bring an existing project in
1. Run `fium check <repo>` and fix the errors one commit at a time. These are moves and docs only, with no behaviour changes:
   - CLAUDE.md → symlink
   - write GOALS.md from what AGENTS.md and the code already say
   - trim the README to why and how
2. If it has a bench, make it write the run format (K1). If it has none, add the cheapest one that measures its top goal. Give GOALS.md's How we know a Run cell per row and a row per command the CLI or README offers, or Run `blocked: <why>` (G2), and say in AGENTS.md that a change is done when `fium done` says so (K3). `bench/` may hold `checks` (F4), `inert` (K2), `judge` (loop.md), `improve` (K4), `affects.json` (L2), `noise.json` (K1) and `learn.json`.
3. Leave renames that would break suites (tests/ → test/) for the user to decide.

## Build a change (W)
1. Read GOALS.md and the code it touches, then reply once with the plan and the questions (W1).
2. On yes, write each R's test, then freeze the contract and the live rows' before, in one command with one `--expect` per R (it refuses a test that already passes, and a second `--start`): `fium done --start --expect "<R>" "<test cmd>"`, plus `--left-out "<what>"` for each thing the user asked for that stays out or simulated, or `--left-out none`. Anything simulated that isn't there is unfinished. For a change users see, make the W6 list. Code to green.
3. Judge it (below). Report each R, which paths ran for real and the numbers in the user's words (W4). Once it's done, land it (W5).

## Judge a change
1. The plan predicts the numbers the change moves (W1).
2. Run `fium done` in the repo you changed, once per tree, and read all its output; never pipe it through grep or tail. It shows only what moved; `--full` shows every row, and `--last` reprints the last verdict without measuring. It measures every How we know row where the change left the base branch and now. Record each by-hand row it lists, one `--by-hand` per row; this reads that tree's last run: `fium done --by-hand "<row words>" "<what you saw>"`. Agent evals run only with `fium done --costly`, after stating their tokens and reps (L1) and predicting each verdict, for the tasks `fium affects <base>..HEAD` names (L2).
3. Exit 0: done, land it (K3). Exit 1: your move, so keep going without asking: make each row run clean, add the one missing, look at what's by hand. Only for a credential, a device or a fact the user alone has: `fium done --needs "<result or row>" "<what>"`. Exit 3: only their decisions are left. Simplify a number past its cap first; if it can't be without lowering quality, ask about everything left in one question, with the numbers and why you can't settle it, then `fium done --ok "<their words>"`. Never cross a limit. Tell it under each goal's name, as `fium done` prints it (W4).
4. A sibling linked in (`file:../x`) is the same at the base and now, so a repo that uses it can't judge a change to it; that change is judged in the sibling's own repo, by its row that runs its users.
5. `fium compare <base-run> <run>` judges two runs directly. A stale verdict means the run measured another commit or a dirty tree (K2).

## Loop
To improve a project's numbers unattended (try, measure, keep or revert, repeat), read `loop.md` beside this file and follow it.

## Discover
To see whether a project's users can do what its goals promise, read `discover.md` beside this file and follow it.

## Learn from past sessions (S)
After a working day or a live run, mine what agents actually did. `fium learn mine`, then `digest`, reads the project's transcripts, plus what `learn.json` adds (`fium learn --help`). `keep` keeps each fix as a lesson `replay` checks; `check` gates a fix. Fix the top clusters test-first, so each fix lands as a check (W2), placed where the failure happens (S1).

## Across repos
For one goal across several repos (`/fium across <goal>`), read `across.md` beside this file and follow it. Even in one repo, `fium grep <name>` finds a name's users in every repo before you rename or remove it, and `fium status` shows each repo's branches.

To improve fium itself, propose rule or template changes from `fium survey` to the user.
