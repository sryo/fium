# Loop

Improve one project's numbers unattended: try an idea, measure it, keep or revert it, log why, and go again until a stop. `fium try` judges and logs each attempt; you make the changes and the resets. Cite rule ids as in SKILL.md.

## 1. One approval up front
Reply once (W1) with:
- the project and the files the loop may edit
- the number an addition must make better (`--target`)
- what it tries first
- a budget in tokens, wall time or attempts only if the user wants one; by default the loop runs until a stop below.

The user's yes covers every run in the loop, so each run needn't state its cost again (L1).

## 2. Set up
- Work in a worktree beside the repo, on its own branch from the base: `git worktree add ../<repo>-loop-<date> -b loop/<date>`. Never loop in the user's checkout, tabs or foreground. A live eval that drives a browser runs in a perch room, one loop per eval file.
- If the user is away, cover the Mac before the first try (L4): `veil up --owner <the loop's pid>`, then check `veil status` says a veil is up.
- `bench/judge` must name everything that judges: scorers, the eval runner, fixtures, and any config that acts in the world (sends, submits, buys). Add what's missing on the base branch first, never inside the loop.
- Run the bench twice at HEAD. `fium compare` must say only same. If it doesn't, fix the harness or measure noise (`fium noise`) before any attempt.
- Read the live rows' before once: `fium done --start`. Each keep's readings are then the next attempt's before.
- A keep comes only from a measured `fium try "<idea>"`; `--record keep` is refused.

## 3. Each attempt
1. `fium try`: read the past attempts, and why the ones that touched the same files were dropped.
2. Make one change, predict its verdict (W1), commit.
3. `fium try "<idea>"`, with `--target <metric>` when it adds. Rows checked by hand wait for `fium done`, and so does a costly row, or a live one that can't run now, whose goal another row measured. Add `--costly` when `park` names one, only for the tasks `fium affects` names (L2).
4. `confirm`: `fium try --confirm --costly`.
5. `retest`: run it once more with more reps. Anything but `keep`: `git reset --hard` to the last keep.

## 4. What to try
- Cuts anywhere: a section of an always-loaded doc, a hint or lesson `fium learn digest --stale` says never fires, dead code, a dependency, a config key. A cut nothing measures is parked; measure it or leave it.
- Additions only with a target number.
- A near miss from the log, never an idea the log dropped for the same files without a new reason.

## 5. Stop
- 5 attempts in a row with no keep after the review `fium try` asks for at the first 5, the user's budget spent, if they set one, or a crash two fixes didn't cure.
- Never inside the loop: write lessons, change `bench/judge`, refresh a baseline or merge. A loop never pushes (W5).

## 6. Report
`fium try`'s list and the branch name. The keeps wait on `loop/<date>` for `fium done` against the base and the user's word (K3). Say it in plain words (W4).

A keep the user turns down is logged from its commit, with their reason if they gave one, so no loop tries it again blind: `fium try "<idea>" --record discard --reason "<why>"`.
