# fium rules

How every project here is laid out, measured and improved. Each rule has an id for reviews and commits to cite. `fium check` checks the rules marked ✓.

**P1 The aim.** Simple, cheap on resources, reasonably fast, never in the user's way. It settles any conflict between rules.

## Files (F)
- **F1 ✓** Every project has `AGENTS.md` (never `AGENT.md`) with how it's built and tested, `README.md` (R), `GOALS.md` (G), `LICENSE`, sryo's by default, and a `.gitignore` that lists `.DS_Store`. Once it has a commit, no line is still the template's.
- **F2 ✓** `CLAUDE.md` is a symlink to `AGENTS.md`.
- **F3** AGENTS.md says how to run the tests, in a code block under a heading that names testing (`## Test`, `## Pruebas`).
- **F4 ✓** A project's own checks go in `bench/checks`, one command per line; `fium check` fails the project when one fails, unless `--rules`. `when <glob> …: <command>`, as a line there or in a Run cell (G2), runs the command only when the change since the base branch touches a file a glob matches.

## Goals (G)
- **G1** GOALS.md says what the project is for, what is never traded, its goals numbered in priority order, how each is measured, and its non-goals, under any headings in any language.
- **G2 ✓** GOALS.md numbers its goals, and every goal has a row in the metrics table, the first Markdown table after the numbered goals: Goal | Metric | Where | Run, in any language. Where measures it, or "manual". Run is what `fium done` runs (K3): `` `cmd` ``, `` costly: `cmd` `` (only with `--costly`), `` live: `cmd` ``, any of them after `` when <glob> …: `` (F4), or by hand (a mano), passing only on `fium done --by-hand` (W6). A command's last line is a run file (K1) or a number. A misspelt kind (`` lvie: `cmd` ``) is an error, not by hand. Every subcommand the CLI declares or the README's usage offers runs in a row, or in a test a row runs; one nothing can measure yet gets a row with Run `blocked: <why>`, which `fium done` lists without holding it; marking a row blocked, or changing its reason, is the user's to OK, like a Caps edit.

## README (R)
A README is for someone deciding whether they want this, and then using it. It says why it's useful and how to use it, in plain words. Use rooms, avis and perch as models.
- **R1 ✓** The opener is one or two sentences on what it lets you do and why you'd want it. Use second person, short sentences, no hype or jargon.
- **R2** Then the shortest way to get it and the few things a person actually types, under headings in the README's language. Add works-with and known-gaps sections only when they have something to say.
- **R3 ✓** No build steps, dev setup or internals; those belong in AGENTS.md. Describe limits by what the user sees, not by how it works inside.

## Live runs (L)
- **L1** Before a live run, state its cost in tokens, turns and wall time, never dollars.
- **L2** A live run covers only the tasks `fium affects <base>..HEAD` names, at 2 reps; a third only when they disagree, 3 to refresh a baseline. Read the transcripts you have first and batch fixes into one run.
- **L4** Work that keeps running while the user is away (a loop, a long bench, a live run) starts under `veil up --owner <its pid>`, so the Mac is covered and locks on the first touch or when the work ends. Before starting, `veil status` must say a veil is up; if the `veil` command is missing, say so instead of leaving the Mac unlocked.
- **L5 ✓** A test, bench or check is never noticed by the user: it makes no sound, opens no window they see and takes no focus. One that opens a window or drives a browser runs headless, on a loft (perch `new_tab {loft:"WxH"}`) or in a room, never in their tabs, windows or front app; looking at a screen (W6) counts. One that has to take the front (a device, another app) runs `fium away` first and goes on only when it exits 0; otherwise it stops and its row reads as not measured. A browser it drives starts with its pages' speech, Web Audio and media silenced; WebKit and Firefox play through the Mac's speakers even headless, and Playwright mutes only Chromium. A sound it checks is counted or written to a file, never played. A row that's slow or that a person could notice runs only when the change touches what it measures (`when`, F4).

## Cost (K)
What a change costs, in the project's own numbers.
- **K1** A bench writes `{"metrics": {name: {"dir": "lower"|"higher", "kind", "samples": [...]}}, "limits": {name: line}}`, stamped with `"commit"` (HEAD) and `"dirty"`, and an agent's run with `"env": {"model", "claude_code_version"}`. Time and tokens are noisy; set `"noisy": true` on anything else that varies between identical runs. `fium noise` sets the band from an A/A run.
- **K2** `fium compare` judges committed runs: it blocks a run from a dirty tree or another commit, unless everything changed since matches `bench/inert` or its defaults (human docs, tests, noise and baseline files). Never list agent-facing docs (SKILL.md, `references/`) there: they change what a run measures. `fium done` measures the tree as it is.
- **K3 ✓** The user decides when a change is done, in the conversation, never in commits or files; `fium done` exiting 0 is their yes, and what it holds they decide (`--ok "<their words>"`). It measures every How we know row at the base and now and holds the change on what broke, crossed a limit or its cap (K5), an R not green (W1), a row it couldn't measure or that was dropped, code no number shows (K4), or a by-hand row with nothing recorded (W6). On the plan's yes, `fium done --start` reads the live rows' before. A project with goals says in AGENTS.md that a change is done when `fium done` says so.
- **K4** A change that only cuts needs nothing worse. One that adds code needs a better number, or a new How we know row running it the way the user does, to what they see, each fallback included. Use the cheapest run that would catch the error: their command or call, headless. Cheap is the default, never a reason to miss an error: a window, browser, device or end-to-end flow when nothing cheaper reaches it (`live:`), that one flow alone, never the whole suite. More passing tests isn't that number. A cut nothing measures isn't kept. Refresh the baseline only in its own commit.
- **K5** Only the user writes the `Caps:` line under GOALS.md's How we know: `kind=level` entries (kind is `quality`, `tokens`, `count`, `loc`, `bytes`, `time`, `all` or a metric glob; the last match wins), like `all=ask quality=hard bytes=ask+10%`. `hard`: not done until the number is the same or better, or the user agrees it can't be without lowering quality. `ask`, the default: a move within its margin (`ask+10%`, `ask+200`; none unless written) passes, past it the user decides, and once they agree, `fium done --accept <metric> <value>` lets it reach that value for this change. `free`: shown only. A set external limit (Cloudflare's free tier) is a baseline `limit` (K1). A change is held to the base's caps, never to ones it wrote; `fium done` asks the user about any edit to the Caps line, a row's command, its `when` globs or a by-hand row's Where paths, or a bench file (`bench/judge`).

## Work (W)
How a change goes from an idea to done.
- **W1** Read the repo, then reply once: the plan (`R1…Rn`, each a result and the test that shows it, an R for each README or GOALS promise asked for, what's out, the numbers it moves, and each added path's fallbacks and what the screen shows after) and at most three questions, each with a default. Numbers, not adjectives. The user's yes takes the defaults and freezes the plan (K3); each R and its test become the change's contract (`fium done --start --expect`). A change that adds code with no contract is held.
- **W2 ✓** Test first: each R's test names it and fails before the code (`fium done --start` refuses one that already passes); a fix starts with one that fails on the bug, or, for a doc or message, a check that it stays. Never edit an expectation to fit the code. A flaky test is never rerun until it passes, slept on or skipped: find why it flakes, or delete it and say why.
- **W3** One goal, about 100 lines besides tests; "for now" is another change. The contract is every R green and its row (K4) run for real, checked against what the user first asked; for a project or its README, every promise in README and GOALS, built and measured or cut on the user's OK. Until it's done (K3), keep working without asking; stop only for an answer only the user can give. A problem the change caused is never deferred.
- **W4** Tell the user things in their words: a goal by its name, a rule by what it says, each number with what it measures and its before → after. Never a goal's number, a rule's id or a cap's level. Say which paths ran for real.
- **W5** The project is yours while you work in it, not only your change. Once `fium done` exits 0, or the user OKs what it held (K3), landing it is yours too, without asking: commit, merge, push, clear its branches and worktrees; a loop or across run never pushes. "Merge" means every branch: merge it or discard it if stale, keeping what passes, and say which. Only the user decides done, the caps (K5), and anything that deletes their data or rewrites history.
- **W6** For a change that replaces or restructures something users see, before you change it list what the old one showed and every place and size it shows (each screen, width, theme and state). After, look at each one again and record what it shows now: `fium done --by-hand "<row>" "<the list>"`. Without that list for the current tree, a by-hand row stays open; one whose Where names paths (`src/ui/*`) waits only on a change to them.
- **W7** Anything several agents or processes can call at once gets a test with several callers at once. A race shows only then.

## Learning (S)
- **S1** Put the fix where the agent is when it fails. An error message that names the fix beats a line in a doc. An error or empty state a user sees says what happened and what to do next. When a failure comes back after its fix, move the fix closer to that point.
- **S2 ✓** Every error a tool returns to an agent starts with a stable code (`no_goals:`) and gives the next step, an exact command or path, so the agent goes on without the user.

## Commits (C)
- **C1** Commit messages say what landed, in the style of the repo's recent `git log`.
