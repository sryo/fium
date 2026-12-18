# NAME

How NAME is built and how to work on it. Goals and how they are measured are in GOALS.md; fium rules in ~/Documents/fium/RULES.md.

This codebase is yours to shape: within a change, rework the structure rather than bolt onto it. Duplicates outside the change are named as the next change, not fixed in passing. A bug found on the way is fixed before the change is done: `fium done --bug "<what>" "<its failing test>"`.

## Test
```bash
command
```
A change is done when `fium done` says so: it measures every How we know row in GOALS.md where the change started and now.
