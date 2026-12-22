import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

FIUM = Path(__file__).resolve().parent.parent / "fium"


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name) / "demo"
        self.d.mkdir()
        self.env = {**os.environ, "FIUM_HOME": str(Path(self.tmp.name) / "home")}
        self.git("init", "-q", "-b", "main"); self.git("config", "user.email", "a@b"); self.git("config", "user.name", "a")
        self.commit("base", **{"SKILL.md": "a\n", "tool.py": "x = 1\n", "tests/eval/run.py": "judge\n"})

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.d), *a], capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, msg, **files):
        for name, text in files.items():
            (self.d / name).parent.mkdir(parents=True, exist_ok=True)
            (self.d / name).write_text(text)
        self.git("add", "-A"); self.git("commit", "-q", "-m", msg)

    def fium(self, *args, **env):
        r = subprocess.run([sys.executable, str(FIUM), "try", *args], capture_output=True, text=True, cwd=self.d, env={**self.env, **env})
        return r.returncode, r.stdout + r.stderr


class Try(Repo):
    def test_a_keep_is_never_recorded_without_measuring(self):
        self.commit("shorter skill", **{"SKILL.md": "b\n"})
        code, out = self.fium("shorter skill", "--record", "keep")
        self.assertEqual(code, 1, out)
        self.assertTrue(out.startswith("keep_unmeasured:"), out)
        self.assertIn('fium try "shorter skill"', out, "the measured try to run instead")
        self.assertFalse((Path(self.tmp.name) / "home" / "runs" / "demo" / "tries.jsonl").exists(), "nothing logged")

    def test_five_misses_ask_for_a_look_at_what_blocks_and_five_more_after_it_stop(self):
        for i in range(4):
            self.fium(f"idea {i}", "--record", "discard", "--reason", "worse")
        self.assertNotIn("in a row", self.fium()[1])
        self.fium("idea 4", "--record", "crash", "--reason", "tests fail")
        out = self.fium()[1]
        self.assertIn("5 in a row with no keep: find what blocks it", out, "a stall gets one look at its cause before the loop gives up")
        self.assertIn('--record review', out, "it says how to log what was found")
        self.assertNotIn("stop", out)
        self.fium("the check reruns the whole build; caching it would show smaller wins", "--record", "review")
        self.assertNotIn("in a row", self.fium()[1], "the review starts a fresh count")
        for i in range(5):
            self.fium(f"after {i}", "--record", "discard", "--reason", "worse")
        self.assertIn("5 in a row with no keep since the review: stop.", self.fium()[1])
        self.fium("found more", "--record", "review")
        self.assertIn("since the review: stop", self.fium()[1], "a second review with no keep between them doesn't buy more attempts")

    def test_ideas_dropped_before_that_touched_the_same_files_are_shown_before_trying_again(self):
        self.commit("trim the skill", **{"SKILL.md": "c\n"})
        self.fium("trim the skill", "--record", "discard", "--reason", "turns 2 -> 4: the agent asked for the cut rule")
        self.git("reset", "-q", "--hard", "HEAD~1")
        (self.d / "SKILL.md").write_text("d\n")
        out = self.fium()[1]
        self.assertIn("Dropped before, touching what you changed", out)
        self.assertIn("turns 2 -> 4: the agent asked for the cut rule", out, "read why it went before trying it again")

    def test_first_attempt_checks_the_judge_against_the_branch_point(self):
        self.git("checkout", "-q", "-b", "fresh")
        self.commit("weaken", **{"tests/eval/run.py": "pass\n"})
        self.assertIn("judge_changed:", self.fium("first")[1])

    def test_an_attempt_may_add_to_the_judge_but_never_change_it(self):
        (self.d / "tests/eval/scorers").mkdir(parents=True)
        (self.d / "tests/eval/scorers/new.py").write_text("more checked\n")
        self.git("add", "-A")
        self.assertNotIn("judge", self.fium()[1], "a new scorer checks more; adding one is fine")
        (self.d / "tests/eval/run.py").write_text("lenient judge\n")
        code, out = self.fium()
        self.assertEqual(code, 1, "an attempt that changes how it's judged can't be judged")
        self.assertIn("changes the judge: tests/eval/run.py", out)
        (self.d / "bench").mkdir()
        (self.d / "bench/judge").write_text("!defaults\nnothing/*\n")
        self.assertNotIn("changes the judge", self.fium()[1], "bench/judge replaces the defaults when it says !defaults")


GOALS = """# demo: goals

## Goals, in priority order
1. **Small.**

## How we know
| Goal | Metric | Where | Run |
|---|---|---|---|
| 1 | loc, calls, ms | `r.py` | `python3 r.py` |
"""

# A bench that counts tool.py's lines and reads the calls and times an eval would have measured from files.
BENCH = """import json
m = lambda kind, s: {"dir": "lower", "kind": kind, "samples": s}
json.dump({"metrics": {"loc": m("loc", [len(open("tool.py").read().splitlines())]),
                       "calls": m("count", [int(open("calls.txt").read())]),
                       "ms": m("time", json.loads(open("ms.txt").read()))}}, open("run.json", "w"))
print("run.json")
"""


class Keep(Repo):
    def setUp(self):
        Repo.setUp(self)
        self.commit("bench", **{"GOALS.md": GOALS, "r.py": BENCH, "tool.py": "a\nb\nc\n", "calls.txt": "10", "ms.txt": "[100, 100, 100]",
                                "README.md": "why\nhow\nmore\n", ".gitignore": "run.json\n"})
        self.git("checkout", "-q", "-b", "loop")

    def attempt(self, idea, *more, **files):
        self.commit(idea, **files)
        code, out = self.fium(idea, *more)
        return code, out.strip().splitlines()[-1], out

    def test_every_attempt_is_listed_with_what_was_tried_and_why_it_was_kept_or_dropped(self):
        self.attempt("drop a line", **{"tool.py": "a\nb\n"})
        self.commit("cache the lookup", **{"tool.py": "x = 2\n"})
        self.fium("cache the lookup", "--record", "discard", "--reason", "tokens 40k -> 52k")
        code, out = self.fium()
        self.assertEqual(code, 0, out)
        for said in ("keep", "drop a line", "loc: 3 -> 2", "discard", "cache the lookup", "tokens 40k -> 52k", "1 of 2 kept"):
            self.assertIn(said, out, "the log says what was tried and why it stayed or went")
        self.assertEqual([json.loads(r)["files"] for r in self.log()], [["tool.py"], ["tool.py"]], "each attempt remembers what it touched")

    def test_an_attempt_after_a_keep_is_parked_while_the_change_owes_a_result(self):
        self.assertEqual(self.attempt("drop a line", **{"tool.py": "a\nb\n"})[1], "keep")
        r = subprocess.run([sys.executable, str(FIUM), "done", "--bug", "empty input crashes", "test -f fixed.txt"], capture_output=True, text=True, cwd=self.d, env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        code, last, out = self.attempt("drop another", **{"tool.py": "a\n"})
        self.assertEqual((code, last), (1, "park"), out)
        self.commit("fix it", **{"fixed.txt": "x"})
        self.assertEqual(self.attempt("drop the last", **{"tool.py": ""})[1], "keep")

    def test_a_parked_attempt_names_what_is_owed_and_a_result_the_user_let_wait_parks_nothing(self):
        done = lambda *a: subprocess.run([sys.executable, str(FIUM), "done", *a], capture_output=True, text=True, cwd=self.d, env=self.env)
        done("--start", "--expect", "key works", "test -f key.txt", "--left-out", "none")
        done("--needs", "key works", "the API key", "--ok", "it can wait")
        self.assertEqual(self.attempt("drop a line", **{"tool.py": "a\nb\n"})[1], "keep")
        self.assertEqual(self.attempt("drop another", **{"tool.py": "a\n"})[1], "keep", "the user agreed it can wait")
        done("--bug", "empty input crashes", "test -f fixed.txt")
        code, last, out = self.attempt("drop the last", **{"tool.py": ""})
        self.assertEqual(last, "park", out)
        self.assertIn("empty input crashes", out, "it says what the change still owes")

    def test_a_cut_that_leaves_every_other_number_the_same_is_kept(self):
        code, last, out = self.attempt("drop a line", **{"tool.py": "a\nb\n"})
        self.assertEqual((code, last), (0, "keep"), out)
        self.assertIn("loc: 3 -> 2", out, "the reason is the numbers that moved")
        self.assertEqual(json.loads(self.log()[-1])["status"], "keep", "the attempt is logged")

    def test_addition_needs_its_target_even_when_calls_fall(self):
        code, last, out = self.attempt("speed", "--target", "ms", **{"SKILL.md": "more guidance", "calls.txt": "8"})
        self.assertEqual((code, last), (1, "discard"), out)

    def test_new_judge_list_cannot_exempt_the_changed_scorer(self):
        code, last, out = self.attempt("exempt", **{"bench/judge": "!defaults\n", "tests/eval/run.py": "changed", "tool.py": "a\n"})
        self.assertIn("changes the judge", out)

    def test_single_failure_blocks_a_faster_candidate(self):
        self.commit("limit", **{"r.py": BENCH.replace('{"metrics": {', '{"limits":{"q":0},"metrics":{"q":m("quality",json.load(open("q"))),'), "q":"[0,0,0]"})
        self.git("branch", "-f", "main", "HEAD")
        code, last, out = self.attempt("speed", "--target", "calls", **{"q":"[0,1,0]", "calls.txt":"7"})
        self.assertEqual((code, last), (1, "discard"), out)

    def test_an_addition_that_improves_nothing_is_dropped(self):
        code, last, out = self.attempt("add a line", **{"tool.py": "a\nb\nc\nd\n", "calls.txt": "10"})
        self.assertEqual((code, last), (1, "discard"), out)
        code, last, out = self.attempt("rename", **{"SKILL.md": "renamed\n"})
        self.assertEqual(last, "discard", "an addition must make its target better, not just leave things the same")

    def test_an_addition_is_kept_when_its_target_gets_better_and_nothing_else_worse(self):
        code, last, out = self.attempt("batch calls", "--target", "calls", **{"tool.py": "a\nb\nc\n# batch\n", "calls.txt": "7"})
        self.assertEqual(last, "discard", "it added a line, and lines are worse")
        code, last, out = self.attempt("batch calls in place", "--target", "calls", **{"tool.py": "a\nb\nc\n", "calls.txt": "7"})
        self.assertEqual((code, last), (0, "keep"), out)

    def test_cutting_what_nothing_measures_is_parked_not_kept(self):
        code, last, out = self.attempt("trim the readme", **{"README.md": "why\nhow\n"})
        self.assertEqual(last, "park", "nothing measured read it, so nothing says the cut is safe")
        code, last, out = self.attempt("shorter words", **{"README.md": "y\n"})
        self.assertEqual(last, "park", "a shorter line is a cut too: bytes, not lines")

    def test_a_command_that_now_fails_is_a_crash(self):
        code, last, out = self.attempt("break it", **{"calls.txt": "ten"})
        self.assertEqual((code, last), (1, "crash"), out)

    def test_a_noisy_number_too_close_to_call_that_got_worse_is_retested(self):
        self.commit("noisy", **{"ms.txt": "[100, 140, 80, 120, 90, 110]"}); self.git("branch", "-f", "main", "HEAD")
        code, last, out = self.attempt("cut and maybe slower", **{"tool.py": "a\nb\n", "ms.txt": "[108, 160, 60, 135, 95, 118]"})
        self.assertEqual(last, "retest", out + "\nan inconclusive number that moved the wrong way needs more reps before a keep")

    def test_small_rises_that_pass_one_at_a_time_cant_add_up(self):
        code, last, out = self.attempt("cut a", "--target", "calls", **{"calls.txt": "9", "ms.txt": "[108, 108, 108]"})
        self.assertEqual(last, "keep", "8% is within the band")
        code, last, out = self.attempt("cut b", "--target", "calls", **{"calls.txt": "8", "ms.txt": "[116, 116, 116]"})
        self.assertEqual(last, "discard", "16% since the branch left main is past the band")
        self.assertIn("since main", out)

    def test_an_attempt_that_changes_the_judge_is_refused_and_not_logged(self):
        n = len(self.log())
        code, last, out = self.attempt("lenient", **{"tests/eval/run.py": "lenient\n", "tool.py": "a\n"})
        self.assertEqual(code, 1)
        self.assertIn("changes the judge", out)
        self.assertEqual(len(self.log()), n)

    def log(self):
        f = Path(self.tmp.name) / "home" / "runs" / "demo" / "tries.jsonl"
        return f.read_text().splitlines() if f.exists() else []

    def test_each_loop_is_judged_against_its_own_keeps_not_another_worktrees(self):
        self.attempt("drop a line", **{"tool.py": "a\nb\n"})
        other = Path(self.tmp.name) / "demo-loop-2"
        self.git("worktree", "add", "-q", str(other), "-b", "loop2", "main")
        run = lambda *a: subprocess.run([sys.executable, str(FIUM), "try", *a], capture_output=True, text=True, cwd=other, env=self.env)
        # Both loops log at once: neither may lose or tear the other's lines.
        both = [subprocess.Popen([sys.executable, str(FIUM), "try", f"{w} {i}", "--record", "discard"], cwd=c, env=self.env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for i in range(5) for w, c in (("a", self.d), ("b", other))]
        [p.wait() for p in both]
        self.assertEqual(len([json.loads(l) for l in self.log()]), 11, "every line from both loops is whole")
        (other / "tool.py").write_text("a\nb\n")
        subprocess.run(["git", "-C", str(other), "commit", "-qam", "drop a line"], check=True)
        out = run("drop a line").stdout
        self.assertEqual(out.strip().splitlines()[-1], "keep", out + "\nthe other loop's keep isn't this one's base: loc is 3 -> 2 since main")
        listed = run().stdout
        self.assertNotIn("a 0", listed, "this loop's list is its own attempts")
        self.assertIn("5 in a row with no keep", self.fium()[1], "each loop counts its own misses; the other's keep doesn't reset them")


# A live row reads the machine, here a file outside the repo; tokens is costly.
class Later(Repo):
    setUp, attempt = Keep.setUp, Keep.attempt

    def rows(self, *rows):
        self.git("checkout", "-q", "main")
        self.commit("rows", **{"GOALS.md": GOALS.replace("1. **Small.**", "1. **Small.**\n2. **Right.**") + "".join(f"| {r} |\n" for r in rows)})
        self.git("checkout", "-q", "loop"); self.git("reset", "-q", "--hard", "main")

    def test_a_row_checked_by_hand_waits_for_done_on_every_attempt(self):
        self.rows("1 | it looks right | the screen | by hand: look at it")
        self.assertEqual(self.attempt("drop a line", **{"tool.py": "a\nb\n"})[1], "keep")
        code, last, out = self.attempt("drop another", **{"tool.py": "a\n"})
        self.assertEqual(last, "keep", out)
        self.assertIn("Not checked by hand: it looks right", out, "it still says what fium done will ask for")
        r = subprocess.run([sys.executable, str(FIUM), "done"], capture_output=True, text=True, cwd=self.d, env=self.env)
        self.assertEqual(r.returncode, 1, "the whole change is still held for the look\n" + r.stdout)

    def test_a_costly_row_waits_for_done_only_when_its_goal_was_measured(self):
        self.rows("1 | tokens | eval | costly: `echo 5`")
        self.assertEqual(self.attempt("drop a line", **{"tool.py": "a\nb\n"})[1], "keep", "goal 1 has its lines, calls and ms")
        self.rows("2 | mistakes | eval | costly: `echo 5`")
        code, last, out = self.attempt("drop two", **{"tool.py": "a\n"})
        self.assertEqual(last, "park", "nothing else says goal 2 still holds\n" + out)
        self.assertIn("mistakes", out.strip().splitlines()[-2], "the reason names what it needs")

    def test_a_live_row_that_cant_run_now_waits_for_done_only_when_its_goal_was_measured(self):
        self.rows("1 | windows left | live | live: `echo the user is here >&2; exit 2`")
        code, last, out = self.attempt("drop a line", **{"tool.py": "a\nb\n"})
        self.assertEqual(last, "keep", out)
        self.assertIn("Couldn't measure: windows left", out, "it still says what fium done will ask for")
        self.rows("2 | windows left | live | live: `exit 2`")
        self.assertEqual(self.attempt("drop two", **{"tool.py": "a\n"})[1], "park", "nothing else says goal 2 still holds")

    def test_a_command_two_goals_share_measures_both(self):
        self.rows("1 | it works | t.py | `python3 -c 'print(1)'`", "2 | it works for others | t.py | `python3 -c 'print(1)'`", "2 | windows left | live | live: `exit 2`")
        code, last, out = self.attempt("drop a line", **{"tool.py": "a\nb\n"})
        self.assertEqual(last, "keep", "its number shows under goal 1, and it ran for goal 2 too\n" + out)

    def test_a_live_row_read_before_that_breaks_now_is_a_crash(self):
        self.rows("1 | windows left | live | live: `cat tool.py >/dev/null && test ! -f broken && echo 0`")
        subprocess.run([sys.executable, str(FIUM), "done", "--start"], capture_output=True, cwd=self.d, env=self.env)
        self.assertEqual(self.attempt("drop a line", **{"tool.py": "a\nb\n", "broken": "x"})[1], "crash")

    def test_a_keeps_live_reading_is_the_next_attempts_before(self):
        mem = Path(self.tmp.name) / "mem"
        self.rows(f"2 | memory | live | live: `cat {mem}`")
        mem.write_text("100\n")
        subprocess.run([sys.executable, str(FIUM), "done", "--start"], capture_output=True, cwd=self.d, env=self.env)
        mem.write_text("50\n")
        self.assertEqual(self.attempt("drop a line", **{"tool.py": "a\nb\n"})[1], "keep")
        mem.write_text("90\n")
        code, last, out = self.attempt("drop another", **{"tool.py": "a\n"})
        self.assertEqual(last, "discard", "90 is under the first 100 but worse than the last keep's 50\n" + out)
        self.assertIn("50 -> 90", out)


# An agent eval: what it spends now varies run to run (TOKENS; the base's run spends 100), and each run is counted.
EVAL = """import os
open(os.environ["COUNT"], "a").write("x")
print(os.environ["TOKENS"] if os.path.realpath(os.getcwd()) == os.environ["HERE"] else "100")
"""


class Confirm(Repo):
    def setUp(self):
        super().setUp()
        self.count = Path(self.tmp.name) / "count"
        self.commit("bench", **{"GOALS.md": GOALS + "| 1 | tokens per task | eval | costly: `python3 e.py` |\n", "r.py": BENCH,
                                "e.py": EVAL, ".gitignore": "run.json\n", "tool.py": "a\nb\nc\n", "calls.txt": "10", "ms.txt": "[100, 100, 100]"})
        self.git("checkout", "-q", "-b", "loop")

    def live(self, *args, tokens="100"):
        code, out = self.fium(*args, "--costly", COUNT=str(self.count), TOKENS=tokens, HERE=os.path.realpath(self.d))
        return code, out.strip().splitlines()[-1], out

    def test_confirmation_measures_only_the_committed_candidate(self):
        self.commit("cut", **{"tool.py": "a\nb\n"})
        self.assertEqual(self.live("cut")[1], "confirm")
        before = self.count.read_text()
        (self.d / "tool.py").write_text("a\n")
        self.assertIn("not_committed:", self.live("--confirm")[2])
        self.assertEqual(self.count.read_text(), before)

    def test_a_live_keep_holds_only_if_fresh_reps_agree(self):
        self.commit("cut", **{"tool.py": "a\nb\n"})
        code, last, out = self.live("cut")
        self.assertEqual((code, last), (0, "confirm"), "a keep that rested on an agent eval is measured again before it counts")
        code, last, out = self.live("--confirm", tokens="150")
        self.assertEqual((code, last), (1, "discard"), out)
        self.assertIn("didn't hold on fresh reps", out, "the logged numbers come from the fresh reps, not the lucky run")

    def test_a_confirmed_keeps_runs_are_the_next_attempts_base(self):
        self.commit("cut", **{"tool.py": "a\nb\n"}); self.live("cut")
        self.assertEqual(self.live("--confirm")[1], "keep")
        self.commit("cut more", **{"tool.py": "a\n"})
        before = len(self.count.read_text())
        self.assertEqual(self.live("cut more")[1], "confirm")
        self.assertEqual(len(self.count.read_text()) - before, 1, "the eval ran here only: its base is the confirmed keep's runs")


if __name__ == "__main__":
    unittest.main()
