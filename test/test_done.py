import json, os, re, subprocess, sys, tempfile, unittest
from pathlib import Path

FIUM = Path(__file__).resolve().parent.parent / "fium"
os.environ["FIUM_HOME"] = tempfile.mkdtemp()

GOALS = """# demo: goals

## Goals, in priority order
1. **Fast.**
2. **Works.**
3. **Looks right.**
4. **Small on disk.**
5. **Few tokens.**
6. **Small logs.**

## How we know
| Goal | Metric | Where | Run |
|---|---|---|---|
| 1 | answer time | `m.py` | `python3 m.py` |
| 2 | tests pass | `t.py` | `python3 t.py` |
| 3 | screens checked | by eye | by hand |
| 4 | data size | `du` | live: `cat d.txt` |
| 5 | tokens per task | eval | costly: `python3 e.py` |
| 6 | log lines | `l.py` | `python3 l.py \\| cat` |
| 7 | rules; size | `r.py` rules | `python3 r.py` |
| 7 | size | `r.py` size | `python3 r.py` |

Caps: `count=ask log*=ask+10% answer*=ask`
"""


# A bench that writes a run file and prints its path, like every project's bench.
R = """import json, sys
json.dump({"metrics": {n: {"dir": "lower", "kind": "count", "samples": [v]} for n, v in {"rules": 3, "size": 9, "extra": 1}.items()}}, open("run.json", "w"))
print("run.json")
"""


class Done(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.git("init", "-q", "-b", "main"); self.git("config", "user.email", "a@b"); self.git("config", "user.name", "a")
        self.write(**{"GOALS.md": GOALS, "m.py": "print(5)", "t.py": "pass", "e.py": "print(100)", "l.py": "print(100)", "r.py": R,
                      ".gitignore": "d.txt\n", "d.txt": "42\n"})
        self.git("add", "."); self.git("commit", "-q", "-m", "base")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.d), *a], capture_output=True, text=True, check=True).stdout

    def base(self, **files):
        # What the user wrote on the base branch, like a Caps line: a change is held to it, not to its own (K5).
        self.write(**files)
        self.git("add", *files); self.git("commit", "-qm", "base", "--", *files)
        # It lands before the change starts: a base an earlier --start kept is no longer where it starts.
        sys.path.insert(0, str(FIUM.parent)); from done import pin_base
        pin_base(self.d.resolve(), None)

    def write(self, **files):
        for name, text in files.items():
            (self.d / name).write_text(text)

    def done(self, *args):
        # The fixture's by-hand row is looked at on every run, as an agent would; bare() leaves it out.
        return self.bare(*args) if "--start" in args else self.bare("--by-hand", "screens", "looked", *args)

    def bare(self, *args):
        # Every row, so a test reads what each one did; compact() is what an agent sees by default.
        return self.compact("--full", *args)

    def compact(self, *args):
        # A contract says what it leaves out or simulates; most tests leave out nothing.
        args += ("--left-out", "none") if "--expect" in args and "--left-out" not in args else ()
        r = subprocess.run([sys.executable, str(FIUM), "done", *args], capture_output=True, text=True, cwd=self.d)
        return r.returncode, r.stdout + r.stderr

    def test_new_quality_metric_cannot_start_above_its_limit(self):
        self.write(**{"r.py": R + """
run = json.load(open("run.json"))
run["limits"] = {"q": 0}
run["metrics"]["q"] = {"kind": "quality", "samples": [0, 1, 0]}
json.dump(run, open("run.json", "w"))
"""})
        code, out = self.done()
        self.assertEqual(code, 1, out)
        self.assertIn("limit  q", out)

    def test_shared_live_probe_runs_once_per_phase(self):
        probe = "echo fired >> calls && cat d.txt"
        self.base(**{"GOALS.md": GOALS.replace("cat d.txt", probe).replace("costly: `python3 e.py`", "live: `" + probe + "`")})
        self.done()
        self.assertEqual((self.d / "calls").read_text().splitlines(), ["fired"])
        (self.d / "calls").unlink()
        self.bare("--start")
        self.assertEqual((self.d / "calls").read_text().splitlines(), ["fired"])
        self.done()
        self.assertEqual((self.d / "calls").read_text().splitlines(), ["fired"] * 2)

    def test_skip_live_leaves_live_rows_open_without_running_them(self):
        self.base(**{"GOALS.md": GOALS.replace("cat d.txt", "touch live-ran && cat d.txt")})
        self.bare("--start")
        flag = self.d / "live-ran"
        flag.unlink()
        code, out = self.bare("--skip-live")
        self.assertEqual(code, 1, out)
        self.assertIn("data size (live skipped)", out)
        self.assertIn("answer time", out)
        self.assertFalse(flag.exists())

    def test_w6_a_by_hand_row_with_nothing_recorded_keeps_a_change_open(self):
        self.bare("--start")
        self.write(**{"m.py": "print(5)  # same number"})
        code, out = self.bare("--costly")
        self.assertEqual(code, 1, "nobody said what they looked at, and looking is the agent's to do\n" + out)
        self.assertIn("by hand: nothing recorded", out, "said under the row's goal")
        self.assertIn('fium done --by-hand "screens checked"', out, "the message names the fix (S1)")
        self.assertNotIn("can merge", out)

    def test_w6_what_was_looked_at_shows_under_the_goal(self):
        self.bare("--start")
        self.write(**{"m.py": "print(5)  # same number"})
        code, out = self.bare("--costly", "--by-hand", "screens", "old chart: 3 steps, labels on bars\n375, 768, 1440, both themes: all 3 steps")
        self.assertEqual(code, 0, out)
        goal, rest = out.split("Looks right")[1].split("Small on disk")[0], out
        self.assertIn("by hand: old chart: 3 steps, labels on bars", goal)
        self.assertIn("375, 768, 1440, both themes: all 3 steps", goal, "every line of it")
        self.assertEqual(self.bare("--costly")[0], 0, "it stays recorded for this tree")

    def test_w6_a_tree_that_changed_since_is_looked_at_again(self):
        self.bare("--start")
        self.write(**{"m.py": "print(5)  # same number"})
        self.assertEqual(self.bare("--costly", "--by-hand", "screens", "375 and 1440")[0], 0)
        self.write(**{"m.py": "print(5)  # another edit"})
        code, out = self.bare("--costly")
        self.assertEqual(code, 1, out)
        self.assertIn("before the tree changed: 375 and 1440", out, "the old statement shows, marked stale")
        self.write(**{"m.py": "print(5)  # same number"})
        self.git("checkout", "-q", "-b", "feature"); self.git("commit", "-qam", "edit")
        self.assertEqual(self.bare("--costly")[0], 0, "committing the tree that was looked at changes nothing")

    def test_a_tree_just_measured_is_read_from_its_last_run(self):
        self.write(**{".gitignore": "d.txt\nn.txt\n", "t.py": "open('n.txt', 'a').write('x')"})
        runs = lambda: len((self.d / "n.txt").read_text())
        self.bare("--costly")
        self.done("--costly")
        self.assertEqual(runs(), 1, "a look at a tree just measured doesn't measure it again")
        self.bare("--costly")
        self.assertEqual(runs(), 1, "nor does done alone: a count reads the same on the same tree")
        self.write(**{"t.py": "open('n.txt', 'a').write('x')\n"})
        self.done("--costly")
        self.assertEqual(runs(), 2, "a tree that changed is measured again")
        self.write(**{"m.py": "open('n.txt', 'a').write('x')\nprint(5)"})
        self.bare("--costly"); self.bare("--costly")
        self.assertEqual(runs(), 5, "the changed tree's count once, a timing each time: it measures the machine as it is now")

    def test_an_untracked_file_a_row_reads_is_part_of_the_tree(self):
        self.write(**{"GOALS.md": GOALS + "| 8 | fixture | x | `cat f.txt` |\n", "f.txt": "1\n"})
        self.assertIn("new  fixture: 1", self.done()[1])
        self.write(**{"f.txt": "2\n"})
        self.assertIn("new  fixture: 2", self.done()[1], "a changed fixture is read again")

    def test_w6_nothing_changed_needs_no_look_and_a_row_is_named_by_its_words(self):
        self.bare("--start")
        code, out = self.bare("--costly")
        self.assertEqual(code, 0, "the base itself has nothing to look at\n" + out)
        code, out = self.bare("--costly", "--by-hand", "answer", "looked")
        self.assertEqual(code, 1, out)
        self.assertIn("screens checked", out, "it lists the rows checked by hand")

    def test_w6_a_commit_that_only_touches_tests_keeps_what_was_looked_at(self):
        self.bare("--start")
        self.write(**{"m.py": "print(5)  # same number"})
        self.assertEqual(self.bare("--costly", "--by-hand", "screens", "375 and 1440")[0], 0)
        (self.d / "test").mkdir(); self.write(**{"test/test_m.py": "pass\n"})
        self.git("checkout", "-qb", "ch"); self.git("add", "m.py", "test"); self.git("commit", "-qm", "a test")
        code, out = self.bare("--costly")
        self.assertEqual(code, 0, "a test shows nobody anything new\n" + out)
        self.assertNotIn("before the tree changed", out)

    def test_w6_recording_a_look_on_a_tree_already_measured_runs_no_row_again(self):
        ran = Path(tempfile.mkdtemp()) / "ran"
        self.base(**{"m.py": f"open({str(ran)!r}, 'a').write('x')\nprint(5)"})
        self.git("checkout", "-qb", "ch"); self.write(**{"t.py": "pass  # changed"})
        code, out = self.bare()
        self.assertEqual(code, 1, out)
        before = len(ran.read_text())
        code, out = self.bare("--by-hand", "screens", "375 and 1440")
        self.assertNotIn("Not checked by hand", out)
        self.assertEqual(len(ran.read_text()), before, "the tree is the one just measured")
        self.assertIn("same  answer time: 5", out, "the verdict still shows every row")
        self.assertIn("read from the last run", out)
        self.write(**{"t.py": "pass  # again"})
        self.bare("--by-hand", "screens", "375 and 1440")
        self.assertGreater(len(ran.read_text()), before, "a changed tree is measured")

    def test_w6_a_look_recorded_long_after_or_on_a_failed_row_measures(self):
        from compare import runs_dir
        ran = Path(tempfile.mkdtemp()) / "ran"
        self.base(**{"m.py": f"open({str(ran)!r}, 'a').write('x')\nprint(5)"})
        self.git("checkout", "-qb", "ch"); self.write(**{"t.py": "raise SystemExit(1)"})
        self.bare(); before = len(ran.read_text())
        out = self.bare("--by-hand", "screens", "looked")[1]
        self.assertNotIn("read from the last run", out, "a row that failed runs again, so not every row was read back")
        self.write(**{"t.py": "pass"}); self.bare()
        f = runs_dir(self.d.resolve()) / "done-here.raw.json"
        saved = json.loads(f.read_text()); f.write_text(json.dumps({**saved, "at": saved["at"] - 3600}))
        before = len(ran.read_text())
        self.bare("--by-hand", "screens", "looked")
        self.assertGreater(len(ran.read_text()), before, "an hour on, what the rows read may have changed")

    def test_w6_a_by_hand_row_waits_only_on_changes_to_the_paths_its_where_names(self):
        self.write(**{"GOALS.md": GOALS.replace("| screens checked | by eye |", "| screens checked | `ui/*` with `npm run dev` |")})
        (self.d / "ui").mkdir(); self.write(**{"ui/a.css": "a{}"})
        self.git("add", "."); self.git("commit", "-qm", "ui")
        self.bare("--start")
        self.write(**{"m.py": "print(5)  # same number"})
        code, out = self.bare("--costly")
        self.assertEqual(code, 0, "a change to no screen needs no look\n" + out)
        self.assertIn("nothing changed in ui/*", out)
        self.write(**{"ui/a.css": "a{color:red}"})
        code, out = self.bare("--costly")
        self.assertEqual(code, 1, out)
        self.assertIn("nothing recorded", out)

    def test_l5_a_row_with_when_runs_only_when_the_change_touches_its_globs(self):
        # A slow or noticeable row (a voice, a window) runs only when the change touches what it measures.
        self.base(**{"GOALS.md": GOALS.replace("| `python3 l.py \\| cat` |", "| when l.py lib/*: `python3 l.py \\| cat` |"),
                     "l.py": "open('ran-l.txt', 'a').write('x'); print(100)"})
        self.bare("--start")
        self.write(**{"m.py": "print(5)  # same number"})
        code, out = self.done("--costly")
        self.assertEqual(code, 0, "a row nothing touched neither blocks nor asks\n" + out)
        self.assertIn("nothing changed in l.py, lib/*", out.split("Small logs")[1])
        self.assertFalse((self.d / "ran-l.txt").exists(), "its command didn't run, here or at the base")
        self.assertNotIn("Couldn't measure", out)
        self.write(**{"l.py": "open('ran-l.txt', 'a').write('x'); print(100)  # touched"})
        code, out = self.done("--costly")
        self.assertTrue((self.d / "ran-l.txt").exists(), "a change to its file runs it\n" + out)
        self.assertIn("log lines", out)

    def test_l5_a_number_moved_to_its_own_command_is_the_same_number(self):
        # Splitting a slow row out of a shared bench (so it can run only when its files change) moves no number.
        self.bare("--start")
        self.write(**{"r.py": R.replace(', "extra": 1', ""), "x.py": R.replace('{"rules": 3, "size": 9, "extra": 1}', '{"extra": 1}'),
                      "GOALS.md": GOALS.replace("| 7 | size |", "| 7 | extra | `x.py` extra | `python3 x.py` |\n| 7 | size |")})
        code, out = self.done("--costly")
        self.assertNotIn("missing", out)
        self.assertIn("same  extra: 1", out)
        self.assertEqual(code, 0, out)

    def test_l5_a_number_moved_into_a_command_that_printed_it_bare_is_the_same_number(self):
        self.write(**{"x.py": "print(1)"}); self.git("add", "x.py")
        self.base(**{"x.py": "print(1)", "GOALS.md": GOALS.replace("| 7 | size |", "| 7 | extra | `x.py` | `python3 x.py` |\n| 7 | size |")})
        self.bare("--start")
        self.write(**{"r.py": R.replace(', "extra": 1', ""), "x.py": R.replace('{"rules": 3, "size": 9, "extra": 1}', '{"extra": 1}')})
        code, out = self.done("--costly")
        self.assertNotIn("missing", out)
        self.assertIn("same  extra: 1", out)
        self.assertEqual(code, 0, out)

    def test_l5_a_bare_number_now_in_a_run_file_is_the_same_number(self):
        self.bare("--start")
        self.write(**{"m.py": 'import json; json.dump({"metrics": {"answer_ms": {"dir": "lower", "kind": "count", "samples": [5]}}}, open("m.json", "w")); print("m.json")'})
        code, out = self.done("--costly")
        self.assertNotIn("missing", out)
        self.assertIn("same  answer_ms: 5", out)
        self.assertEqual(code, 0, out)

    def test_a_bare_count_of_lines_of_code_is_held_to_the_loc_cap(self):
        self.base(**{"GOALS.md": GOALS.replace("log lines", "lines of code").replace("log*=ask+10%", "loc=ask+10%")})
        self.write(**{"l.py": "print(105)"})
        self.assertIn("grew  lines of code: 100 -> 105", self.done("--costly")[1], "within loc's margin, so it's shown, not asked")

    def test_the_verdict_is_saved_whatever_the_output_is_piped_into(self):
        # A turn-end check reads it when the agent read only part of what fium done printed.
        from done import saved_verdict
        self.bare("--start")
        self.write(**{"m.py": "print(5)  # same number"})
        self.bare("--costly")
        v = saved_verdict(self.d)
        self.assertEqual(v["code"], 1)
        self.assertTrue(any("Not checked by hand" in l for l in v["said"]), v)
        self.bare("--costly", "--by-hand", "screens", "looked")
        self.assertEqual(saved_verdict(self.d)["code"], 0)
        self.assertEqual([x["code"] for x in saved_verdict(self.d)["past"]], [1], "the verdict a push went in on stays readable")

    def test_a_branch_is_measured_against_where_it_left_main_on_every_row(self):
        self.git("checkout", "-q", "-b", "feature")
        self.write(**{"m.py": "print(7)"}); self.git("commit", "-qam", "slower")
        code, out = self.done()
        self.assertIn("5 -> 7 (+2, +40%)", out, "each number of the project, from where the branch started to now")
        self.assertIn("screens checked", out, "a row nobody can run still shows, so no metric is lost")
        self.assertIn("by hand", out)
        self.assertIn("42 now", out, "a live row reads live state, here only")
        self.assertIn("not run", out, "a costly row says it wasn't run without --costly")
        self.assertNotIn("tokens per task:", out)
        self.assertEqual(code, 3, "something grew: the user decides whether it merges or gets simpler")
        self.assertIn("Not measured yet: tokens per task", out, "a costly row that didn't run keeps it from being done")
        self.assertEqual(self.git("worktree", "list").count("\n"), 1, "the base's worktree is gone")

    def test_each_cap_level_does_what_the_user_designed(self):
        self.done("--start")
        # Hard: not done until the same or better. Semi-hard: within its margin it passes, past it the user chooses.
        # Soft: no limit.
        caps = "Caps: `count=ask log*=ask+10% answer*=ask`"
        for line, out_m, out_l, code, says in [
            ("`count=ask log*=ask+10% answer*=hard`", "print(6)", "print(100)", 1, "same or better"),
            ("`count=ask log*=ask+10% answer*=ask`", "print(6)", "print(100)", 3, "the user lets it pass"),
            ("`count=ask log*=ask+10% answer*=ask+25%`", "print(6)", "print(100)", 0, "can merge"),
            ("`count=ask log*=ask+10% answer*=ask`", "print(5)", "print(105)", 0, "can merge"),
            ("`count=ask log*=ask+10% answer*=ask`", "print(5)", "print(120)", 3, "the user lets it pass"),
            ("`count=ask log*=free answer*=ask`", "print(5)", "print(150)", 0, "can merge"),
        ]:
            if line not in (self.d / "GOALS.md").read_text():
                self.base(**{"GOALS.md": GOALS.replace(caps, "Caps: " + line)})
                self.done("--start")
            self.write(**{"m.py": out_m, "l.py": out_l})
            got, out = self.done("--costly")
            self.assertEqual(got, code, f"{line} m:{out_m} l:{out_l}\n{out}")
            self.assertIn(says, out, line)

    def test_a_number_that_should_rise_says_dropped_not_grew(self):
        score = R.replace('{n: {"dir": "lower", "kind": "count", "samples": [v]} for n, v in {"rules": 3, "size": 9, "extra": 1}.items()}',
                          '{"score": {"dir": "higher", "kind": "quality", "samples": [%s]}}')
        self.write(**{"r.py": score % 10, "GOALS.md": GOALS.replace("answer*=ask`", "answer*=ask quality=free`")})
        self.git("commit", "-qam", "score")
        self.write(**{"r.py": score % 9})
        out = self.done()[1]
        self.assertIn("dropped  score: 10 -> 9", out, "a higher-is-better number that fell didn't grow")

    def test_a_bench_metric_shows_once_under_the_row_that_names_it(self):
        self.write(**{"r.py": R.replace('"rules": 3, "size": 9, "extra": 1', '"rules": 4, "size": 10, "extra": 2')})
        code, out = self.done()
        self.assertEqual(out.count("rules: 3 -> 4"), 1)
        self.assertEqual(out.count("size: 9 -> 10"), 1, "named by two rows, it shows under the first")
        self.assertLess(out.index("  rules; size"), out.index("rules: 3 -> 4"))
        self.assertEqual(out.count("extra: 1 -> 2"), 1, "a metric no row names still shows, under the command's first row")
        self.assertEqual(out.count("`python3 r.py`: ok, as above"), 1, "the second row says it shares the first's run")
        self.assertEqual(next(l for l in out.splitlines() if "worse past" in l).count("rules"), 1, "each name once in the summary")

    def test_where_naming_a_metric_wins_over_a_row_that_only_mentions_the_word(self):
        self.write(**{"GOALS.md": GOALS.replace("| 7 | rules; size | `r.py` rules |", "| 7 | rules without an id | `r.py` unnamed |")
                      .replace("| 7 | size | `r.py` size |", "| 7 | rule count | `r.py` rules, size |"),
                      "r.py": R.replace('"rules": 3', '"rules": 4')})
        out = self.done()[1]
        self.assertLess(out.index("  rule count"), out.index("rules: 3 -> 4"))

    def test_a_noisy_number_that_got_better_without_certainty_asks_nothing(self):
        t = lambda xs: R.replace('{n: {"dir": "lower", "kind": "count", "samples": [v]} for n, v in {"rules": 3, "size": 9, "extra": 1}.items()}',
                                 '{"ms": {"dir": "lower", "kind": "time", "samples": %s}}' % xs)
        self.write(**{"r.py": t([100, 140, 80, 120, 90, 110])})
        self.git("commit", "-qam", "noisy base")
        self.write(**{"r.py": t([80, 133, 68, 120, 81, 97])})
        code, out = self.done()
        self.assertIn("inconclusive", out)
        self.assertEqual(code, 3, out)
        self.assertNotIn("worse past", out, "only the costly row keeps it open")

    def test_a_projects_measured_noise_judges_its_numbers_not_a_flat_ten_percent(self):
        t = lambda xs: R.replace('{n: {"dir": "lower", "kind": "count", "samples": [v]} for n, v in {"rules": 3, "size": 9, "extra": 1}.items()}',
                                 '{"ms": {"dir": "lower", "kind": "time", "samples": %s}}' % xs)
        self.write(**{"r.py": t([100, 100, 100])}); self.git("commit", "-qam", "base")
        self.write(**{"r.py": t([120, 120, 120])})
        self.assertIn("worse?  ms", self.done()[1], "with no noise file, 20% is past the default band")
        for where in ("bench", "tests/eval"):
            (self.d / where).mkdir(parents=True, exist_ok=True)
            (self.d / where / "noise.json").write_text(json.dumps({"rel": {"ms": 0.3}}))
            self.assertIn("same?  ms", self.done()[1], f"{where}/noise.json says this number moves 30% between identical runs")
            (self.d / where / "noise.json").unlink()

    def test_a_run_from_another_model_is_shown_as_not_comparable(self):
        env = lambda m: R.replace('}, open(', '}, "env": {"model": "%s"}}, open(' % m).replace('.items()}}', '.items()}')
        self.write(**{"r.py": env("claude-opus-5-5")}); self.git("commit", "-qam", "opus")
        self.write(**{"r.py": env("claude-sonnet-5-5")})
        code, out = self.done()
        self.assertIn("not comparable", out)
        self.assertEqual(code, 3, "shown, and only the growth is left to decide\n" + out)

    def test_fewer_passing_tests_is_a_number_that_grew_the_wrong_way(self):
        self.write(**{"t.py": "print('Ran 12 tests in 0.1s')"}); self.git("commit", "-qam", "12 tests")
        self.write(**{"t.py": "print('Ran 10 tests in 0.1s')"})
        code, out = self.done()
        self.assertIn("tests passing: 12 -> 10 (-2, -16.7%)", out)
        self.assertEqual(code, 3)

    def test_a_row_sharing_a_command_says_so_and_a_live_row_shows_what_it_printed(self):
        self.write(**{"GOALS.md": GOALS.replace("| 5 | tokens per task |", "| 2 | tests again | t.py | `python3 t.py` |\n| 5 | tokens per task |")
                      .replace('live: `cat d.txt`', 'live: `python3 -c "print(\'up: none yet\')"`')})
        out = self.done()[1]
        self.assertIn("`python3 t.py`: ok, as above", out)
        self.assertIn("up: none yet", out)

    def test_a_live_row_with_no_number_leaves_the_change_open(self):
        # A live row is the project's only reading of what it measures; printing no number is not a measurement.
        self.done("--start")
        code, out = self.done("--costly")
        self.assertEqual(code, 0, out)
        for printed, why in [("print('up: none yet')", "printed no number"), ("raise SystemExit(1)", "fails")]:
            self.write(**{"GOALS.md": GOALS.replace('live: `cat d.txt`', f'live: `python3 -c "{printed}"`')})
            code, out = self.done("--costly")
            self.assertEqual(code, 1, out)
            self.assertIn(f"Couldn't measure: data size (live: {why})", out)

    def test_a_live_row_is_held_to_the_before_read_when_the_plan_was_frozen(self):
        # Live state has no base commit to read it at, so its before is read once, when the plan is frozen.
        self.write(**{"m.py": "print(5)  # same number"})
        code, out = self.done("--costly")
        self.assertEqual(code, 0, "a before nobody can read any more is said, never held\n" + out)
        self.assertIn("Nothing to compare with: data size (live: no before)", out)
        self.assertIn("fium done --start", out, "says how to get a before next time")
        code, out = self.done("--start")
        self.assertEqual(code, 0, out)
        self.assertIn("data size: 42", out, "shows what it read")
        code, out = self.done("--start")
        self.assertEqual(code, 1, "a before is read once; reading it again would move it past the change")
        code, out = self.done("--costly")
        self.assertEqual(code, 0, out)
        self.assertIn("same  data size: 42", out)
        self.write(**{"d.txt": "50\n"})
        code, out = self.done("--costly")
        self.assertIn("data size: 42 -> 50 (+8, +19%)", out, "now held to the before, like any row")
        self.assertEqual(code, 3, out)

    def test_a_live_row_that_writes_a_run_file_shows_its_numbers_not_no_output(self):
        # A row's Metric cell is prose ("rules; size"), not a metric's name; what it read is the run file's numbers.
        self.write(**{"GOALS.md": GOALS.replace('| 4 | data size | `du` | live: `cat d.txt` |', '| 4 | rules; size | `r.py` | live: `python3 r.py` |')})
        code, out = self.done("--start")
        self.assertEqual(code, 0, out)
        self.assertNotIn("no output", out)
        self.assertIn("rules: 3", out)
        self.assertIn("size: 9", out)
        (Path(os.environ["FIUM_HOME"]) / "runs").exists() and [f.unlink() for f in (Path(os.environ["FIUM_HOME"]) / "runs").rglob("*.live.json")]
        out = self.done("--costly")[1]
        self.assertNotIn("no output", out, "a live row with no before still shows what it read")
        self.assertIn("size: 9", out)

    def test_a_live_before_that_read_no_number_measures_nothing(self):
        self.write(**{"d.txt": "none yet\n"})
        self.done("--start")
        self.write(**{"d.txt": "42\n"})
        code, out = self.done("--costly")
        self.assertEqual(code, 0, out)
        self.assertIn("data size (live: no before)", out)

    def test_a_cached_base_is_read_again_by_todays_rules_and_a_new_metric_shows(self):
        self.done()
        self.write(**{"r.py": R.replace('"extra": 1}', '"extra": 1, "fresh": 4}')})
        out = self.done()[1]
        self.assertIn("new  fresh: 4", out)
        self.assertIn("same  rules: 3", out, "the base came from the cache and still reads")

    def test_a_number_takes_its_cap_from_the_kind_its_row_names(self):
        self.base(**{"GOALS.md": GOALS.replace("| 6 | log lines |", "| 6 | log bytes |").replace("Caps: `count=ask log*=ask+10% answer*=ask`", "Caps: `count=ask bytes=hard`")})
        self.write(**{"l.py": "print(101)"})
        code, out = self.done()
        self.assertIn("log bytes: 100 -> 101", out)
        self.assertEqual(code, 1, "bytes are hard here, counts aren't")

    def test_a_command_that_failed_at_the_base_leaves_the_change_open(self):
        self.write(**{"t.py": "raise SystemExit(1)"}); self.git("commit", "-qam", "broken base")
        code, out = self.done("--costly")
        self.assertIn("Couldn't measure: tests pass (fails before and after)", out)
        self.write(**{"GOALS.md": GOALS.replace("| 5 | tokens per task |", "| 2 | tests again | t.py | `python3 t.py` |\n| 5 | tokens per task |")})
        self.assertIn("tests again (fails before and after)", self.done("--costly")[1], "every row that runs it is named")
        self.assertEqual(code, 1, "failing before doesn't make it fine now, and the project is the agent's to fix")
        self.write(**{"t.py": "pass"})
        code, out = self.done("--costly")
        self.assertIn("ok now, failed at the base", out, "the failed base wasn't cached as if it were fine, nor skipped")
        self.assertIn("Nothing to compare with: tests pass (failed at the base)", out)
        self.assertNotIn("Couldn't measure", out, "a command the change fixed is never held for how it was")
        self.assertNotEqual(code, 1, out)

    def flaky_base(self, runs):
        # The clock's command crashes the first `runs` times it runs on the base's files, never on the change's.
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        count = Path(tmp.name) / "n"
        self.base(**{"m.py": f"""import sys
from pathlib import Path
n = Path({str(count)!r})
if open("n.txt").read() == "5":
    n.open("a").write("x")
    if len(n.read_text()) <= {runs}:
        sys.exit("browser gone")
print(open("n.txt").read())
""", "n.txt": "5"})
        return count

    def test_a_command_that_crashed_once_at_the_base_is_run_there_again_and_judged(self):
        self.flaky_base(1)
        self.write(**{"n.txt": "9"})
        code, out = self.done("--costly")
        self.assertIn("answer time: 5 -> 9", out, "a crash that doesn't come back hid that it got worse")
        self.assertNotIn("failed at the base", out)
        self.assertEqual(code, 3, out)

    def test_a_number_whose_base_crashed_twice_waits_for_the_user(self):
        count = self.flaky_base(9)
        self.write(**{"n.txt": "9"})
        code, out = self.done("--costly")
        self.assertEqual(count.read_text(), "xx")
        self.assertIn("Nothing to compare with: answer time (failed at the base)", out)
        self.assertIn("answer time (nothing to compare it with)", out)
        self.assertEqual(code, 3, "nothing was compared, so nothing says it can merge")
        self.git("checkout", "-qb", "ch"); self.git("commit", "-qam", "x")
        self.assertEqual(self.done("--costly", "--ok", "fine")[0], 0)

    def test_a_command_that_couldnt_measure_says_how_it_failed(self):
        self.write(**{"t.py": "import sys; print('working'); sys.exit('no fixtures at the base')"}); self.git("commit", "-qam", "broken base")
        self.write(**{"t.py": "pass"})
        out = self.done("--costly")[1]
        self.assertIn("Nothing to compare with: tests pass (failed at the base)", out)
        self.assertIn("`python3 t.py` exited 1 at the base: no fixtures at the base", out)
        self.write(**{"t.py": "import sys; sys.exit(3)"})
        self.assertIn("`python3 t.py` exited 3: nothing on stderr", self.done("--costly")[1])

    def test_a_costly_rows_base_is_measured_fresh_beside_now_never_cached(self):
        self.write(**{"e.py": "import os; print(os.environ.get('WORLD', '1'))"}); self.git("commit", "-qam", "world")
        os.environ["WORLD"] = "1"; self.done("--costly")
        os.environ["WORLD"] = "5"
        try:
            out = self.done("--costly")[1]
        finally:
            del os.environ["WORLD"]
        self.assertIn("same  tokens per task: 5", out, "the world changed between runs: both sides see the new one")

    def test_a_test_that_skips_now_is_one_fewer_passing(self):
        self.write(**{"t.py": "print('Ran 12 tests in 0.1s'); print('OK')"}); self.git("commit", "-qam", "12 tests")
        self.write(**{"t.py": "print('Ran 12 tests in 0.1s'); print('OK (skipped=5)')"})
        code, out = self.done()
        self.assertIn("tests passing: 12 -> 7", out, "a skipped test checks nothing")
        self.assertEqual(code, 3)

    def test_unittest_failures_and_errors_dont_count_as_passing(self):
        self.write(**{"t.py": "print('Ran 10 tests in 0.1s'); print('FAILED (failures=1, errors=2, skipped=3)')"})
        self.assertIn("tests passing: 4", self.done()[1])

    def test_several_runners_counts_add_up(self):
        self.write(**{"t.py": "print('Ran 33 tests in 0.1s'); print('ℹ pass 512')"})
        self.assertIn("tests passing: 545", self.done()[1])

    def test_pytests_summary_counts_tests_once_not_as_the_rows_number(self):
        self.write(**{"t.py": "print('123 passed in 1.1s')"})
        out = self.done()[1]
        self.assertIn("tests passing: 123", out)
        self.assertNotIn("tests pass: 123", out)

    def test_a_pattern_in_where_claims_the_metrics_it_matches(self):
        self.write(**{"GOALS.md": GOALS.replace("| 7 | size | `r.py` size |", "| 7 | per-op size | `r.py` `si<op>` |")})
        out = self.done()[1]
        self.assertLess(out.index("  per-op size"), out.index("same  size: 9"))

    def test_the_base_is_measured_beside_the_repo_so_sibling_checkouts_are_found(self):
        (self.d.parent / (self.d.name + "-sib")).mkdir()
        try:
            self.write(**{"GOALS.md": GOALS + "| 8 | sibling | x | `test -d ../%s-sib && echo 1 \\|\\| echo 0` |\n" % self.d.name})
            self.git("commit", "-qam", "sib row")
            self.write(**{"m.py": "print(4)"})
            out = self.done()[1]
            self.assertIn("same  sibling: 1", out)
            self.assertFalse([p for p in self.d.parent.iterdir() if p.name.startswith(f".fium-done-{self.d.name}-")], "no worktree left beside it")
        finally:
            (self.d.parent / (self.d.name + "-sib")).rmdir()

    def test_a_linked_sibling_is_named_and_its_state_is_part_of_the_tree(self):
        import shutil
        sib = self.d.parent / (self.d.name + "-shared")
        sib.mkdir()
        try:
            g = lambda *a: subprocess.run(["git", "-C", str(sib), *a], capture_output=True, text=True, check=True)
            g("init", "-q", "-b", "main"); g("config", "user.email", "a@b"); g("config", "user.name", "a")
            (sib / "v.txt").write_text("1\n"); g("add", "."); g("commit", "-qm", "v1")
            (self.d / "node_modules").mkdir()
            (self.d / "node_modules" / "shared").symlink_to(sib)
            self.write(**{".gitignore": "d.txt\nnode_modules\n", "GOALS.md": GOALS + "| 8 | shared version | x | `cat node_modules/shared/v.txt` |\n"})
            self.git("commit", "-qam", "linked")
            self.write(**{"m.py": "print(4)"})
            out = self.done()[1]
            self.assertIn("same  shared version: 1", out)
            self.assertNotIn("is linked from", out, "nothing changed there")
            (sib / "v.txt").write_text("2\n")
            out = self.done()[1]
            self.assertIn("same  shared version: 2", out, "its change is read again, at the base and now, not from an earlier run")
            self.assertIn(f"shared is linked from ../{sib.name}: its changes aren't measured here; judge them in that repo.", out)
        finally:
            shutil.rmtree(sib)

    def test_a_link_into_another_repos_installed_packages_isnt_a_sibling(self):
        # pnpm, or a worktree sharing the main checkout's packages: the link lands in node_modules, not in a repo's source.
        import shutil
        other = self.d.parent / (self.d.name + "-main")
        (other / "node_modules" / "dep").mkdir(parents=True)
        try:
            subprocess.run(["git", "init", "-q", str(other)], check=True)
            (other / "x.txt").write_text("uncommitted\n")
            (self.d / "node_modules").mkdir()
            (self.d / "node_modules" / "dep").symlink_to(other / "node_modules" / "dep")
            self.write(**{".gitignore": "d.txt\nnode_modules\n", "m.py": "print(4)"})
            self.assertNotIn("is linked from", self.done()[1])
        finally:
            shutil.rmtree(other)

    def test_a_timed_base_is_measured_again_beside_now_not_read_from_an_earlier_run(self):
        # Each run of tm.py reads 10 ms slower than the last, as a machine's load drifts over a day.
        n = self.d.parent / (self.d.name + ".n")
        tm = (f"import json, pathlib\np = pathlib.Path({str(n)!r})\nk = int(p.read_text()) + 1 if p.exists() else 1\np.write_text(str(k))\n"
              'json.dump({"metrics": {"t": {"dir": "lower", "kind": "time", "samples": [100 + 10 * k]}}}, open("tm.json", "w"))\nprint("tm.json")\n')
        try:
            self.write(**{"tm.py": tm, "GOALS.md": GOALS + "| 8 | t | `tm.py` | `python3 tm.py` |\n", ".gitignore": "d.txt\n*.json\n"})
            self.git("add", "."); self.git("commit", "-qm", "timed row")
            self.write(**{"m.py": "print(4)"})
            self.bare()
            out = self.bare()[1]
            self.assertIn("t: 140 -> 150", out, "130 reads worse than the kept 110, so the base is timed again, right before now")
        finally:
            n.unlink(missing_ok=True)

    def test_a_timing_that_reads_the_same_against_the_kept_base_isnt_timed_at_the_base_again(self):
        n = self.d.parent / (self.d.name + ".runs")
        tm = (f"import json\nopen({str(n)!r}, 'a').write('x')\n"
              'json.dump({"metrics": {"t": {"dir": "lower", "kind": "time", "samples": [100]}}}, open("tm.json", "w"))\nprint("tm.json")\n')
        try:
            self.write(**{"tm.py": tm, "GOALS.md": GOALS + "| 8 | t | `tm.py` | `python3 tm.py` |\n", ".gitignore": "d.txt\n*.json\n"})
            self.git("add", "."); self.git("commit", "-qm", "timed row")
            self.write(**{"m.py": "print(4)"})
            self.bare()
            self.assertEqual(len(n.read_text()), 2, "the base, then now")
            out = self.bare()[1]
            self.assertEqual(len(n.read_text()), 3, "now alone: it reads the same as the kept base\n" + out)
        finally:
            n.unlink(missing_ok=True)

    def test_a_base_timed_again_is_kept_for_the_next_run(self):
        n, v = (self.d.parent / (self.d.name + x) for x in (".runs", ".v"))
        tm = (f"import json\nopen({str(n)!r}, 'a').write('x')\nv = int(open({str(v)!r}).read())\n"
              'json.dump({"metrics": {"t": {"dir": "lower", "kind": "time", "samples": [v]}}}, open("tm.json", "w"))\nprint("tm.json")\n')
        try:
            self.write(**{"tm.py": tm, "GOALS.md": GOALS + "| 8 | t | `tm.py` | `python3 tm.py` |\n", ".gitignore": "d.txt\n*.json\n"})
            self.git("add", "."); self.git("commit", "-qm", "timed row")
            self.write(**{"m.py": "print(4)"})
            v.write_text("100"); self.bare()
            v.write_text("200"); self.bare()
            self.assertEqual(len(n.read_text()), 5, "now, then the base and now again")
            out = self.bare()[1]
            self.assertIn("same  t: 200", out)
            self.assertEqual(len(n.read_text()), 6, "the base timed again is the kept one now\n" + out)
        finally:
            n.unlink(missing_ok=True); v.unlink(missing_ok=True)

    def test_the_contract_agreed_at_start_holds_the_change_until_each_result_is_met(self):
        code, out = self.bare("--start", "--expect", "empty input parses", "test -f ok.txt")
        self.assertIn("empty input parses", out)
        self.write(**{"m.py": "print(4)"})
        code, out = self.done()
        self.assertEqual(code, 1)
        self.assertIn("not met  empty input parses", out)
        self.assertIn("Not done: empty input parses isn't met yet.", out)
        self.write(**{"ok.txt": "x"})
        code, out = self.done()
        self.assertIn("met  empty input parses", out)
        self.assertNotIn("not met", out)
        self.assertNotIn("isn't met", out)

    def test_w3_a_bug_found_on_the_way_holds_the_change_until_its_test_passes(self):
        from done import saved_verdict
        self.bare("--start", "--expect", "empty input parses", "test -f ok.txt")
        code, out = self.bare("--bug", "a second install leaves it off", "test -f fixed.txt")
        self.assertEqual(code, 0, out)
        self.assertEqual(saved_verdict(self.d.resolve())["unmet"], ["empty input parses", "a second install leaves it off"], "the turn end knows at once")
        code, out = self.bare("--bug", "nothing", "true")
        self.assertEqual(code, 1)
        self.assertIn("already_passes", out, "a bug's test fails on the bug")
        self.write(**{"ok.txt": "x"})
        code, out = self.done()
        self.assertEqual(code, 1, out)
        self.assertIn("not met  a second install leaves it off", out)
        self.assertNotIn("not met  nothing", out)
        self.assertIn("no_such_item", self.bare("--needs", "a second install", "the user's call")[1], "a bug is never handed to the user")
        self.assertIn("fix_first", self.done("--ok", "leave it")[1], "nor cleared by their OK")
        self.write(**{"fixed.txt": "x"})
        out = self.done()[1]
        self.assertIn("met  a second install leaves it off", out)
        self.assertNotIn("not met", out)

    def test_w3_a_recorded_bug_has_no_way_out_but_the_fix(self):
        from done import saved_verdict
        (self.d / "test").mkdir()
        self.write(**{"test/test_new.py": "raise SystemExit(1)\n"})
        bug = lambda *a: self.bare("--bug", *a)
        self.assertEqual(bug("log lines (wrong on empty)", "python3 test/test_new.py")[0], 0)
        code, out = self.bare("--start", "--expect", "empty input parses", "test -f ok.txt")
        self.assertEqual(code, 0, "a plan agreed after a bug was recorded keeps both\n" + out)
        self.assertEqual(saved_verdict(self.d.resolve())["unmet"], ["empty input parses", "log lines (wrong on empty)"])
        self.assertEqual(bug("empty input parses", "false")[0], 1, "a bug doesn't take an agreed result's words")
        self.write(**{"ok.txt": "x"})
        code, out = self.done("--needs", "log lines", "the user's call")
        self.assertEqual(code, 1, "a row's words don't hand a bug to the user\n" + out)
        self.assertIn("log lines (wrong on empty), a bug found on the way, isn't fixed yet", out)
        self.assertNotIn("--needs", [l for l in out.splitlines() if "isn't fixed yet" in l][0])
        self.assertEqual(saved_verdict(self.d.resolve())["code"], 1)
        self.assertEqual(bug("another", "false")[0], 0)
        self.assertEqual(saved_verdict(self.d.resolve())["code"], 1, "recording keeps the last verdict's word that it isn't done")
        self.assertEqual(bug("another", "test -f other.txt")[0], 0, "recorded again, its command is replaced")
        self.write(**{"other.txt": "x", "test/test_new.py": "pass\n"})
        code, out = self.done()
        self.assertEqual(code, 1, "its test edited to pass is still the agent's move\n" + out)
        self.assertIn("not met  log lines (wrong on empty)", out)
        self.assertNotIn("not met  another", out)
        self.write(**{"test/test_new.py": "raise SystemExit(1)\nimport fixed\n", "fixed.py": ""})
        self.assertEqual(self.done()[0], 1)
        for extra in (("--start",), ("--ok", "fine"), ("--needs", "log lines", "x"), ("--by-hand", "screens", "looked")):
            self.assertIn("bad_args", bug("more", "false", *extra)[1], extra)

    def test_w3_a_fixed_bug_is_judged_without_a_crash(self):
        self.base(**{"tool.py": "print(1)\n"})
        self.bare("--bug", "prints 3", "python3 tool.py | grep -q 3")
        self.write(**{"tool.py": "print(3)\n"})
        out = self.done("--costly")[1]
        self.assertNotIn("Traceback", out)
        self.assertIn("met  prints 3", out)

    def test_w3_a_bug_is_recorded_with_no_contract_and_is_not_one(self):
        code, out = self.bare("--bug", "a second install leaves it off", "test -f fixed.txt")
        self.assertEqual(code, 0, out)
        self.write(**{"new.py": "\n".join(f"a{i} = {i}" for i in range(60))}); self.git("add", "-A")
        code, out = self.done()
        self.assertIn("not met  a second install leaves it off", out)
        self.assertIn("no_contract", out, "what the change adds still answers to a plan")

    def test_a_contract_command_a_row_runs_too_runs_once(self):
        self.write(**{"GOALS.md": GOALS.replace("\nCaps:", "| 8 | c | `c.py` | `python3 c.py` |\n\nCaps:"), ".gitignore": "d.txt\nn.txt\n"})
        self.git("add", "."); self.git("commit", "-qm", "c row")
        self.bare("--start", "--expect", "c counts", "python3 c.py")
        self.write(**{"c.py": "open('n.txt', 'a').write('x')\nprint(1)"})
        out = self.done("--costly")[1]
        self.assertIn("met  c counts", out)
        self.assertEqual((self.d / "n.txt").read_text(), "x", "the row's run is the contract's\n" + out)

    def test_a_contract_is_set_once_and_changing_it_is_the_users_call(self):
        self.bare("--start", "--expect", "a", "false")
        code, out = self.bare("--start", "--expect", "b", "false")
        self.assertEqual(code, 1)
        self.assertIn("contract", out)
        self.assertIn("a", out)

    def test_a_contract_is_this_checkouts_own(self):
        # Two sessions starting from the same commit in two worktrees agreed two different things.
        wt = self.d.parent / (self.d.name + "-wt")
        self.bare("--start", "--expect", "a", "false")
        self.git("worktree", "add", "-q", "-b", "other", str(wt))
        try:
            run = lambda *a: subprocess.run([sys.executable, str(FIUM), "done", *a], capture_output=True, text=True, cwd=wt)
            self.assertEqual(run("--start", "--expect", "b", "false", "--left-out", "none").returncode, 0)
            self.assertNotIn("not met  a", run().stdout)
            self.assertIn("not met  a", self.done()[1])
        finally:
            self.git("worktree", "remove", "--force", str(wt))

    def test_w2_a_test_that_already_passes_at_start_is_refused(self):
        code, out = self.bare("--start", "--expect", "empty input parses", "test -f m.py", "--expect", "b", "false")
        self.assertEqual(code, 1, out)
        self.assertTrue(out.startswith("already_passes:"), "a stable code first\n" + out)
        self.assertIn("empty input parses", out)
        self.assertIn("make it fail first", out)
        self.assertIn('fium done --start --expect "empty input parses" "test -f m.py"', out, "the exact retry")
        self.assertNotIn("contract, against", out, "no contract agreed")
        code, out = self.bare("--start", "--expect", "empty input parses", "test -f ok.txt")
        self.assertEqual(code, 0, "nothing was kept, so a red test can start it\n" + out)

    def test_g2_a_blocked_row_is_listed_but_never_holds_done(self):
        self.base(**{"GOALS.md": GOALS.replace("\nCaps:", "| 3 | export | `demo export` | blocked: needs the vendor's sandbox |\n\nCaps:")})
        self.bare("--start")
        code, v = self.json("--costly", "--by-hand", "screens", "looked")
        self.assertEqual(code, 0, "a promise nobody can measure yet never waits on the user")
        self.assertFalse(v["holds"], v["holds"])
        self.assertIn(("Looks right", "export", "blocked"), {(r["goal"], r["row"], r["from"]) for r in v["rows"]})
        code, out = self.done("--costly")
        self.assertIn("blocked: needs the vendor's sandbox", out)
        self.assertIn("Blocked, not measured: export", out)
        code, out = self.bare("--by-hand", "export", "looked")
        self.assertIn("no_such_row", out, "a blocked row is measured, not looked at")

    def test_g2_a_row_marked_blocked_is_unbuilt_until_it_names_what_only_the_user_has(self):
        self.bare("--start")
        blocked = GOALS.replace("\nCaps:", "| 3 | export | `demo export` | blocked: not built yet |\n\nCaps:")
        self.write(**{"GOALS.md": blocked})
        code, out = self.done("--costly")
        self.assertEqual(code, 1, "unbuilt work is the agent's\n" + out)
        self.assertIn("Marked blocked, not built: export.", out)
        self.assertEqual(self.done("--costly", "--ok", "fine")[0], 1)
        code, out = self.done("--costly", "--needs", "export", "the vendor's sandbox login")
        self.assertEqual(code, 3, out)
        self.assertIn("export: the vendor's sandbox login", out)
        self.assertEqual(self.done("--costly", "--ok", "ok, later")[0], 0)
        self.base(**{"GOALS.md": blocked}); self.bare("--start")
        self.write(**{"GOALS.md": blocked.replace("not built yet", "later")})
        self.assertEqual(self.done("--costly")[0], 1, "a new reason is a new excuse")

    def test_g2_rewording_a_blocked_row_marks_nothing_new_as_blocked(self):
        row = "| 3 | export and import | `demo export` | blocked: needs the vendor's sandbox |\n"
        self.base(**{"GOALS.md": GOALS.replace("\nCaps:", row + "\nCaps:")}); self.bare("--start")
        self.write(**{"GOALS.md": GOALS.replace("\nCaps:", row.replace("export and import", "export") + "\nCaps:")})
        self.assertNotIn("Marked blocked, not built", self.done("--costly")[1])
        self.write(**{"GOALS.md": GOALS.replace("\nCaps:", row + row.replace("export and import", "sync") + "\nCaps:")})
        self.assertIn("Marked blocked, not built: sync.", self.done("--costly")[1], "one more row with the same reason is one more")
        reworded = row.replace("export and import", "export")
        self.write(**{"GOALS.md": GOALS.replace("\nCaps:", row.replace("export and import", "sync") + reworded + "\nCaps:")})
        self.assertEqual(self.done("--costly")[1].count("Marked blocked, not built: "), 1, "reworded and one added, in any order")
        # A row that was measured or looked at never takes a removed row's place.
        for was, name in (("| screens checked | by eye | by hand |", "screens checked"), ("| log lines | `l.py` | `python3 l.py \\| cat` |", "log lines")):
            self.assertIn(was, GOALS)
            self.write(**{"GOALS.md": GOALS.replace(was, f"| {name} | x | blocked: needs the vendor's sandbox |")})
            code, out = self.bare("--costly")
            self.assertIn(f"Marked blocked, not built: {name}.", out)
            self.assertEqual(code, 1, out)
        self.write(**{"GOALS.md": GOALS.replace("\nCaps:", "| 1 | payments | `other` | blocked: needs the vendor's sandbox |\n\nCaps:")})
        self.assertIn("Marked blocked, not built: payments.", self.done("--costly")[1], "another goal and place is other work")

    def test_w1_a_contract_says_what_it_leaves_out_or_simulates(self):
        run = lambda *a: subprocess.run([sys.executable, str(FIUM), "done", "--start", "--expect", "pays", "test -f ok.txt", *a], capture_output=True, text=True, cwd=self.d)
        r = run()
        self.assertEqual(r.returncode, 1)
        self.assertTrue((r.stdout + r.stderr).startswith("no_left_out:"), r.stdout + r.stderr)
        self.assertIn('fium done --start --expect "pays" "test -f ok.txt" --left-out', r.stdout + r.stderr, "the exact retry")
        self.assertEqual(run("--left-out", "the bank's payment is simulated", "--left-out", "refunds").returncode, 0)
        self.write(**{"ok.txt": "x"})
        self.assertIn("Left out or simulated, as agreed: the bank's payment is simulated; refunds", self.done()[1], "every verdict says it")

    def test_w1_a_contract_that_leaves_nothing_out_says_so_in_every_verdict(self):
        self.bare("--start", "--expect", "pays", "test -f ok.txt")
        self.write(**{"ok.txt": "x"})
        self.assertIn("Left out or simulated: nothing, by the agreed plan", self.done()[1])

    def test_w2_an_agreed_test_made_to_pass_without_the_result_is_held(self):
        passes_if = lambda f: f"import os, sys\nsys.exit(0 if os.path.exists('{f}') else 1)\n"
        (self.d / "test").mkdir()
        self.base(**{"test/test_old.py": passes_if("o.txt")})
        self.write(**{"test/test_a.py": passes_if("a.txt"), "repro.sh": "test -f s.txt\n"})
        code, out = self.bare("--start", "--expect", "a parses", "python3 test/test_a.py", "--expect", "s sorts", "sh repro.sh",
                              "--expect", "o opens", "python3 -m test.test_old")
        self.assertEqual(code, 0, out)
        self.write(**{"a.txt": "", "s.txt": "", "o.txt": "", "test/test_more.py": "pass\n"})
        self.assertNotIn("the test agreed for", self.done("--costly")[1], "more tests beside the agreed ones hold nothing")
        for f in ("a.txt", "s.txt", "o.txt"):
            (self.d / f).unlink()
        self.write(**{"repro.sh": "exit 0\n", "test/test_old.py": "pass\n"})
        code, out = self.done("--costly")
        for r, how in (("s sorts", "a script outside the test folders"), ("o opens", "a test that was there before")):
            self.assertIn(f"the test agreed for {r}, which fails as it was agreed", out, how)
        self.assertEqual(code, 1, "a parses isn't met\n" + out)

    def test_k3_merging_the_base_in_keeps_what_the_change_agreed(self):
        self.git("checkout", "-qb", "ch")
        self.bare("--start", "--expect", "ok written", "test -f ok.txt")
        self.write(**{"m.py": "print(4)"}); self.git("commit", "-qam", "work")
        self.git("checkout", "-q", "main"); self.write(**{"other.txt": "x"}); self.git("add", "."); self.git("commit", "-qm", "meanwhile")
        self.git("checkout", "-q", "ch"); self.git("merge", "-q", "--no-edit", "main")
        code, out = self.done("--costly")
        self.assertIn("not met  ok written", out, "the base moved on; what was agreed did not")
        self.assertEqual(code, 1, out)
        code, out = self.done("--costly", "--base", "HEAD~1")
        self.assertIn("not met  ok written", out, "nor does naming a later base drop it")

    def test_w2_code_a_command_names_is_what_the_change_edits_not_its_judge(self):
        self.base(**{"tool.py": "print(1)\n"})
        self.bare("--start", "--expect", "prints 2", "python3 tool.py | grep -q 2")
        self.bare("--bug", "prints 3", "python3 tool.py | grep -q 3")
        self.write(**{"tool.py": "print(23)\n"})
        code, out = self.done("--costly")
        self.assertNotIn("Traceback", out)
        self.assertIn("met  prints 3", out)
        self.assertNotIn("not met", out)
        self.assertNotIn("the test agreed for", out)

    def test_k3_what_a_change_agreed_follows_its_own_branch_only(self):
        from done import change_base, runs_dir
        self.git("checkout", "-qb", "one")
        self.bare("--start", "--expect", "a written", "test -f a.txt")
        self.write(**{"m.py": "print(4)"}); self.git("commit", "-qam", "work")
        def meanwhile(n):
            self.git("checkout", "-q", "main"); self.write(**{f"other{n}.txt": "x"}); self.git("add", "."); self.git("commit", "-qm", "meanwhile")
        meanwhile(1); self.git("checkout", "-q", "one"); self.git("merge", "-q", "--no-edit", "main")
        kept = lambda: sorted(p.name for p in runs_dir(self.d.resolve()).iterdir())
        before = kept()
        change_base(self.d.resolve(), "main", carry=False)
        self.assertEqual(kept(), before, "a turn-end check writes nothing")
        self.assertEqual(self.done("--costly", "--needs", "a written", "the API key")[0], 3)
        meanwhile(2); self.git("checkout", "-q", "one"); self.git("merge", "-q", "--no-edit", "main")
        self.assertEqual(self.done("--costly")[0], 3, "what was recorded after the first merge is kept at the second")
        meanwhile(3); self.git("checkout", "-qb", "two"); self.write(**{"m.py": "print(3)"}); self.git("commit", "-qam", "other work")
        self.assertNotIn("a written", self.done("--costly")[1], "another change from a later base agreed nothing")

    def test_k3_a_commit_on_main_is_judged_against_where_the_change_started(self):
        self.bare("--start", "--expect", "ok written", "test -f ok.txt")
        self.write(**{"m.py": "print(7)", "ok.txt": "x"})
        self.git("add", "."); self.git("commit", "-qm", "work on main")
        code, out = self.done("--costly")
        self.assertIn("met  ok written", out, "the contract is still this change's")
        self.assertIn("answer time: 5 -> 7", out, "held to where it started, not to the commit it just made")
        self.assertEqual(code, 3, out)
        self.write(**{"m.py": "print(5)"}); self.git("commit", "-qam", "back")
        self.assertEqual(self.done("--costly")[0], 0)
        self.write(**{"m.py": "print(6)"}); self.git("commit", "-qam", "next change")
        out = self.done("--costly")[1]
        self.assertNotIn("5 -> 6", out, "once it could merge, the next change starts where that one ended")

    def test_k3_the_users_ok_on_what_only_they_decide_lets_the_change_merge(self):
        self.bare("--start", "--expect", "ok written", "test -f ok.txt")
        self.write(**{"ok.txt": "x", "GOALS.md": GOALS.replace("`python3 m.py`", "`python3 ./m.py`")})
        self.git("add", "."); self.git("commit", "-qm", "work on main")
        code, out = self.done("--costly")
        self.assertEqual(code, 3, out)
        self.assertIn("edits what judges it", out)
        code, out = self.done("--costly", "--ok", "the new command is fine")
        self.assertEqual(code, 0, out)
        self.assertIn('The user OKs what was left: edits what judges it. Their words: "the new command is fine". It can merge.', out)
        code, out = self.bare("--last")
        self.assertEqual(code, 0, out)
        self.assertIn("the new command is fine", out, "their words are kept in the verdict")
        self.assertNotIn("nothing broke", out, "an OK'd verdict isn't reprinted as one that merged on its own")
        self.write(**{"m.py": "print(6)"}); self.git("commit", "-qam", "next change")
        self.assertNotIn("5 -> 6", self.done("--costly")[1], "the next change starts where the OK'd one ended")
        self.assertEqual(self.bare("--start", "--expect", "next written", "test -f next.txt")[0], 0, "and can agree its own contract")

    def test_k3_the_users_ok_never_covers_what_the_agent_must_fix(self):
        self.bare("--start", "--expect", "ok written", "test -f ok.txt")
        self.write(**{"m.py": "print(7)"}); self.git("commit", "-qam", "work on main")
        code, out = self.done("--costly", "--ok", "fine")
        self.assertEqual(code, 1, out)
        self.assertIn("fix_first: ok written (result not met)", out)
        self.write(**{"ok.txt": "x", "t.py": "raise SystemExit(1)"}); self.git("add", "."); self.git("commit", "-qm", "more")
        code, out = self.done("--costly", "--ok", "fine")
        self.assertEqual(code, 1, out)
        self.assertIn("broke or crossed a limit", out.split("fix_first:")[1])
        self.assertIn("answer time: 5 -> 7", self.done("--costly")[1], "the change still measures from where it started")

    def test_k3_the_exit_code_says_whose_move_it_is(self):
        from done import HOLDS, whose_move
        none = {k: [] for k, _, _ in HOLDS}
        self.assertEqual(whose_move(none), 0)
        for k, _, whose in HOLDS:
            self.assertEqual(whose_move({**none, k: ["x"]}), {"agent": 1, "user": 3}[whose], k)
        self.assertEqual(whose_move({**none, "grew": ["x"], "unseen": ["y"]}), 1, "the user isn't asked while the agent still has work")

    def test_k3_the_agent_is_told_to_keep_going_and_the_user_is_asked_once(self):
        self.bare("--start")
        self.write(**{"m.py": "print(7)"})
        code, out = self.bare("--costly")
        self.assertEqual(code, 1, out)
        self.assertIn("Your move: screens checked (not checked by hand). Keep going", out)
        self.assertNotIn("--ok", out, "nothing to ask yet")
        self.assertNotIn("the user says it needn't", out)
        code, out = self.done("--costly")
        self.assertEqual(code, 3, out)
        self.assertIn("Only the user's decisions are left. Ask them once, all together: answer time (got worse past its margin)", out)

    def test_k3_a_yes_never_covers_a_row_nobody_looked_at(self):
        self.bare("--start")
        self.write(**{"m.py": "print(5)  # same number"})
        code, out = self.bare("--costly", "--ok", "Sí, OK")
        self.assertEqual(code, 1, out)
        self.assertIn("fix_first: screens checked (not checked by hand)", out)

    def test_k3_what_the_user_agreed_to_is_asked_again_only_once_it_changes(self):
        (self.d / "bench").mkdir()
        self.write(**{"bench/m.py": "print(5)"}); self.git("add", "."); self.git("commit", "-qm", "bench")
        self.bare("--start")
        self.git("checkout", "-qb", "ch")
        self.write(**{"GOALS.md": GOALS.replace("`python3 m.py`", "`python3 ./m.py`").replace("| 6 | log lines | `l.py` | `python3 l.py \\| cat` |\n", "")})
        self.assertEqual(self.done()[0], 3)
        code, out = self.done("--ok", "ok all")
        self.assertEqual(code, 0, out)
        code, out = self.done()
        self.assertEqual(code, 0, "the edited command, the dropped row and the eval not run were all agreed\n" + out)
        self.write(**{"GOALS.md": (self.d / "GOALS.md").read_text().replace("`python3 ./m.py`", "`echo 5`")})
        code, out = self.done()
        self.assertEqual(code, 3, "another command is another question\n" + out)
        self.assertNotIn("Dropped from", out)

    def test_k3_what_only_the_user_can_give_is_their_move(self):
        self.bare("--start", "--expect", "pays for real", "test -f ok.txt")
        self.write(**{"m.py": "print(5)  # same number"})
        code, out = self.done("--costly", "--needs", "pays for real", "the bank's API key")
        self.assertEqual(code, 3, out)
        self.assertIn("pays for real: the bank's API key (waits on something only the user can give)", out)
        self.assertEqual(self.done("--costly")[0], 3, "it's kept for this change")
        self.write(**{"ok.txt": "x"})
        code, out = self.done("--costly")
        self.assertEqual(code, 0, "once it's met nothing is needed\n" + out)
        code, out = self.done("--needs", "no such thing", "x")
        self.assertIn("no_such_item:", out)
        self.assertIn("pays for real", out, "it lists what can be named")

    def test_k3_a_needed_thing_never_covers_what_broke(self):
        self.bare("--start")
        self.write(**{"t.py": "raise SystemExit(1)"})
        self.assertEqual(self.done("--costly", "--needs", "tests pass", "a new laptop")[0], 1)

    def test_k3_a_clean_tree_where_the_change_starts_has_nothing_to_judge(self):
        from done import saved_verdict
        self.base(**{".gitignore": "d.txt\nrun.json\n"}); self.bare("--start")
        self.write(**{"m.py": "print(4)"}); self.git("commit", "-qam", "faster")
        self.assertEqual(self.done("--costly")[0], 0)
        code, out = self.done("--costly")
        self.assertEqual(code, 1, out)
        self.assertIn("nothing_to_judge:", out)
        self.assertNotIn("It can merge", out)
        self.assertEqual(saved_verdict(self.d)["code"], 0, "the verdict the change landed on stays")
        self.write(**{"docs.md": "new\n"})
        self.assertNotIn("nothing_to_judge", self.done("--costly")[1], "a file not added yet is a change")

    def test_w1_a_contract_agreed_late_still_refuses_a_test_the_start_passes(self):
        self.write(**{"m.py": "print(4)", "new.py": APP}); (self.d / "test").mkdir()
        self.write(**{"test/test_new.py": "import sys; sys.path.insert(0, '.')\nimport new\n", "test/test_old.py": "import m\n"})
        code, out = self.bare("--start", "--expect", "old", "PYTHONPATH=. python3 test/test_old.py")
        self.assertEqual(code, 1, "it passes on the code the change started from\n" + out)
        self.assertIn("already_passes:", out)
        code, out = self.bare("--start", "--expect", "new", "python3 test/test_new.py")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.copies(), [])

    def test_k3_an_ok_needs_the_users_words(self):
        code, out = self.done("--ok", " ")
        self.assertNotEqual(code, 0, out)
        self.assertIn("bad_args: --ok", out)
        self.assertIn("bad_args: --ok", self.done("--start", "--ok", "fine")[1])

    def test_w2_a_test_red_because_its_code_is_missing_counts_as_red(self):
        self.write(**{"t_new.py": "import parser_not_written_yet\n"})
        code, out = self.bare("--start", "--expect", "parses", "python3 t_new.py")
        self.assertEqual(code, 0, out)
        self.assertIn("contract, against", out)

    def copies(self):
        return [p for p in self.d.parent.iterdir() if p.name.startswith(f".fium-done-{self.d.name}-")]

    def test_a_done_stopped_by_a_timeout_removes_its_copy_of_the_base(self):
        flag = self.d.parent / (self.d.name + ".started")
        self.base(**{"m.py": f"import pathlib, time\npathlib.Path({str(flag)!r}).touch()\ntime.sleep(60)\nprint(5)"})
        self.write(**{"m.py": "print(5)"})
        p = subprocess.Popen([sys.executable, str(FIUM), "done"], cwd=self.d, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(200):
                if flag.exists():
                    break
                p.poll() is None and __import__("time").sleep(0.1)
            self.assertTrue(flag.exists(), "the base's row started")
            p.terminate()
            p.wait(timeout=20)
        finally:
            p.kill()
            flag.unlink(missing_ok=True)
        self.assertEqual(self.copies(), [])
        self.assertEqual(self.git("worktree", "list").count("\n"), 1)

    def test_a_copy_a_killed_done_left_goes_next_time_and_a_running_ones_stays(self):
        dead, alive = (self.d.parent / f".fium-done-{self.d.name}-{pid}-x" for pid in (4194304, os.getpid()))
        for wt in (dead, alive):
            self.git("worktree", "add", "--detach", "-q", str(wt), "HEAD")
        try:
            self.write(**{"m.py": "print(4)"})
            self.done()
            self.assertEqual(self.copies(), [alive])
        finally:
            for wt in (dead, alive):
                wt.exists() and self.git("worktree", "remove", "--force", str(wt))

    def test_an_unchanged_number_a_row_or_a_cap_names_still_shows_among_many(self):
        many = '{**{f"op{i}": 1 for i in range(9)}, "beacon bytes": 50, "rules": 3}'
        self.write(**{"r.py": R.replace('{"rules": 3, "size": 9, "extra": 1}', many),
                      "GOALS.md": GOALS.replace("Caps: `count=ask log*=ask+10% answer*=ask`", "Caps: `count=ask beacon*=ask`")})
        self.git("commit", "-qam", "many")
        self.write(**{"m.py": "print(4)"})
        out = self.done()[1]
        self.assertIn("same  beacon bytes: 50", out, "a Caps override names it")
        self.assertIn("same  rules: 3", out, "its row names it")
        self.assertIn("9 same", out, "the rest collapse")
        self.write(**{"GOALS.md": GOALS.replace("Caps: `count=ask log*=ask+10% answer*=ask`", "Caps: `count=ask beacon*=ask`").replace("| 7 | rules; size | `r.py` rules |", "| 7 | rules; size | `r.py` rules, `op<n>` |")})
        self.assertIn("9 same", self.done()[1], "a pattern places metrics but doesn't keep them on show")

    def test_a_command_dropped_from_the_table_after_the_base_was_cached_is_ignored(self):
        self.done()
        self.write(**{"GOALS.md": GOALS.replace("`python3 m.py`", "`python3 m.py && true`")})
        code, out = self.done()
        self.assertNotIn("Traceback", out)
        self.assertIn("answer time", out)

    def test_rows_show_under_their_goals_name_not_its_number(self):
        out = self.done()[1]
        self.assertIn("\nFast\n  answer time", out)
        self.assertIn("\nWorks\n  tests pass", out)

    def test_a_number_the_user_let_grow_stops_holding_the_change_until_it_grows_past_that(self):
        self.bare("--start")
        self.write(**{"m.py": "print(7)"})
        code, out = self.done("--costly")
        self.assertEqual(code, 3, out)
        self.assertIn('fium done --ok "<their words>"', out, "the exact command to run once the user agrees")
        self.git("checkout", "-qb", "ch"); self.git("commit", "-qam", "slower")
        self.assertEqual(self.done("--costly", "--ok", "fine, 7")[0], 0)
        code, out = self.done("--costly")
        self.assertEqual(code, 0, "what the user agreed to isn't asked again for this change\n" + out)
        self.assertIn("accepted  answer time: 5 -> 7 (the user let it reach 7)", out)
        self.write(**{"m.py": "print(9)"})
        code, out = self.done("--costly")
        self.assertEqual(code, 3, "past what the user let it reach, it grew again\n" + out)
        self.assertIn("answer time got worse past its margin", out)

    def test_the_users_ok_never_covers_a_hard_cap(self):
        self.base(**{"GOALS.md": GOALS.replace("answer*=ask", "answer*=hard")})
        self.bare("--start")
        self.write(**{"m.py": "print(7)"})
        code, out = self.done("--costly", "--ok", "fine")
        self.assertEqual(code, 1, out)
        self.assertIn("fix_first: answer time", out)

    def test_a_change_is_held_to_the_bases_caps_and_commands_not_ones_it_wrote(self):
        self.bare("--start")
        self.write(**{"m.py": "print(9)", "GOALS.md": GOALS.replace("answer*=ask", "answer*=free")})
        code, out = self.done()
        self.assertNotEqual(code, 0, out)
        self.assertIn("answer time: 5 -> 9", out)
        self.assertIn("answer time got worse past its margin", out, "the base's ask still holds it")
        self.assertIn("edits what judges it: the Caps line", out)
        self.write(**{"m.py": "print(9)", "GOALS.md": GOALS.replace("`python3 m.py`", "`echo 5`")})
        code, out = self.done()
        self.assertNotEqual(code, 0, out)
        self.assertIn("answer time runs `echo 5`, was `python3 m.py`", out)

    def test_a_change_that_narrows_when_a_row_runs_is_the_users_to_ok(self):
        self.bare("--start")
        self.write(**{"GOALS.md": GOALS.replace("| `python3 l.py \\| cat` |", "| when lib/*: `python3 l.py \\| cat` |")})
        code, out = self.done("--costly")
        self.assertEqual(code, 3, out)
        self.assertIn("edits what judges it: log lines runs only when lib/* changes", out)
        self.write(**{"GOALS.md": GOALS.replace("| screens checked | by eye |", "| screens checked | `ui/*` |")})
        code, out = self.done("--costly")
        self.assertEqual(code, 3, out)
        self.assertIn("edits what judges it: screens checked waits only on ui/*", out)

    def bench(self, bench="print(open('n.txt').read())", **files):
        # A bench of the project's own, committed, with a change started on a branch.
        (self.d / "bench").mkdir(); (self.d / "fixtures").mkdir()
        self.write(**{"bench/m.py": bench, "n.txt": "5", "GOALS.md": GOALS.replace("`python3 m.py`", "`python3 bench/m.py`"), "bench/judge": "fixtures/*\ntest/*\n",
                      "fixtures/unsafe.txt": "gap 12cm\n", **files})
        self.git("add", "."); self.git("commit", "-qm", "bench"); self.bare("--start")
        self.git("checkout", "-qb", "ch")

    def test_k5_an_edited_bench_is_judged_as_the_change_found_it_and_nobody_is_asked(self):
        self.bench()
        self.write(**{"bench/m.py": "n = open('n.txt').read()\nprint(n)  # tidier"})
        code, out = self.done("--costly")
        self.assertEqual(code, 0, out)
        self.assertIn("same  answer time: 5", out)
        self.assertIn("bench/m.py changed, so this change is judged with the version it started from: not held.", out)
        self.assertEqual(self.copies(), [])
        self.git("commit", "-qam", "tidier")
        self.assertEqual(self.done("--costly")[0], 0, "committed, it reads the same")

    def test_k5_an_edited_bench_never_hides_what_got_worse(self):
        self.bench()
        self.write(**{"bench/m.py": "print(5)", "n.txt": "9"})
        code, out = self.done("--costly")
        self.assertEqual(code, 3, out)
        self.assertIn("answer time: 5 -> 9", out, "the bench it started from still reads it")
        self.assertIn("answer time got worse past its margin", out)
        self.write(**{"bench/noise.json": json.dumps({"rel": {"answer time": 9}})})
        self.assertIn("answer time: 5 -> 9", self.done("--costly")[1])

    def test_k5_what_an_edited_bench_adds_is_shown_as_new(self):
        run = "import json\njson.dump({'metrics': {k: {'dir': 'lower', 'kind': 'count', 'samples': [v]} for k, v in %s.items()}}, open('run.json', 'w'))\nprint('run.json')"
        self.bench(run % "{'a': 5}", **{".gitignore": "d.txt\nrun.json\n"})
        self.write(**{"bench/m.py": run % "{'a': 4, 'b': 2}"})
        code, out = self.done("--costly")
        self.assertEqual(code, 0, out)
        self.assertIn("same  a: 5", out, "a number it already had is read the old way")
        self.assertIn("new  b: 2", out)

    def test_k5_a_limit_an_edited_bench_raises_is_the_users_to_ok(self):
        run = ("import json\njson.dump({'metrics': {'a': {'dir': 'lower', 'kind': 'bytes', 'samples': [int(open('n.txt').read())]}}, "
               "'limits': {'a': %d}}, open('run.json', 'w'))\nprint('run.json')")
        self.bench(run % 5, **{".gitignore": "d.txt\nrun.json\n"})
        self.write(**{"n.txt": "6"})
        code, out = self.done("--costly")
        self.assertEqual(code, 1, out)
        self.assertIn("limit  a: 5 -> 6", out)
        self.write(**{"bench/m.py": run % 6})
        code, out = self.done("--costly")
        self.assertEqual(code, 3, out)
        self.assertIn("edits what judges it: bench/m.py; the limit of a, raised to 6", out)
        self.assertEqual(self.done("--costly", "--ok", "raise it")[0], 0)
        self.git("add", "."); self.git("commit", "-qm", "raise")
        code, out = self.done("--costly"); self.assertEqual(code, 0, out)
        self.write(**{"n.txt": "7"})
        self.assertEqual(self.done("--costly")[0], 1, "never past the raised one")

    def test_k5_a_limit_raised_in_a_bench_the_user_oks_holds_once_they_do(self):
        run = ("import json\njson.dump({'metrics': {'a': {'dir': 'lower', 'kind': 'bytes', 'samples': [int(open('n.txt').read())]}}, "
               "'limits': {'a': %d}}, open('run.json', 'w'))\nprint('run.json')")
        self.bench(run % 5, **{".gitignore": "d.txt\nrun.json\n"})
        self.git("checkout", "-q", "main")
        self.base(**{"bench/e.py": "print(100)", "GOALS.md": (self.d / "GOALS.md").read_text().replace("`python3 e.py`", "`python3 bench/e.py`")})
        self.git("checkout", "-qb", "ch2")
        self.write(**{"n.txt": "6", "bench/m.py": run % 6})
        code, out = self.done("--costly")
        self.assertEqual(code, 3, out)
        self.assertIn("edits what judges it: bench/m.py; the limit of a, raised to 6", out)
        self.assertEqual(self.done("--costly", "--ok", "raise it")[0], 0)
        code, out = self.done("--costly"); self.assertEqual(code, 0, out)

    def test_k5_a_limit_only_the_old_bench_finds_crossed_is_the_users_to_ok(self):
        run = ("import json\nf = int(open('n.txt').read() != %r)\njson.dump({'metrics': {'fails': {'dir': 'lower', 'kind': 'count', 'samples': [f]}}, "
               "'limits': {'fails': 0}}, open('run.json', 'w'))\nprint('run.json')")
        self.bench(run % "5", **{".gitignore": "d.txt\nrun.json\n"})
        self.write(**{"n.txt": "five", "bench/m.py": run % "five"})
        code, out = self.done("--costly")
        self.assertEqual(code, 3, out)
        self.assertIn("fails, past its limit only with the version this change started from", out)
        self.assertEqual(self.done("--costly", "--ok", "the flow changed")[0], 0)
        code, out = self.done("--costly"); self.assertEqual(code, 0, out)
        self.write(**{"bench/m.py": run % "six"})
        self.assertEqual(self.done("--costly")[0], 1, "an edit made after the OK is asked again, and the old one still sees it")

    def test_k5_a_bench_the_new_code_cant_run_with_is_the_users_to_ok(self):
        self.bench()
        (self.d / "n.txt").rename(self.d / "n2.txt")
        self.write(**{"bench/m.py": "print(open('n2.txt').read())"})
        code, out = self.done("--costly")
        self.assertEqual(code, 3, out)
        self.assertIn("edits what judges it: bench/m.py", out)
        self.assertIn("With the version this change started from, `python3 bench/m.py` exits 1: FileNotFoundError", out, "why it has to ask")
        self.assertEqual(self.done("--costly", "--ok", "the file moved, fine")[0], 0)
        self.assertEqual(self.done("--costly")[0], 0, "agreed, the new bench judges")

    def test_k5_a_judge_no_row_can_show_is_still_the_users_to_ok(self):
        self.bench()
        self.write(**{"bench/new.py": "print(1)"})
        self.assertNotIn("edits what judges it", self.done()[1], "a bench file the change adds judges nothing yet")
        (self.d / "bench" / "new.py").unlink()
        self.write(**{"fixtures/unsafe.txt": "gap 9cm\n"})
        self.assertIn("edits what judges it: fixtures/unsafe.txt", self.done()[1], "no row that ran names its folder")
        self.git("checkout", "-q", "fixtures"); self.write(**{"bench/judge": "test/*\n"})
        self.assertIn("edits what judges it: bench/judge", self.done()[1], "what judges is the user's list")

    def test_k5_a_bench_an_agent_eval_uses_is_the_users_to_ok(self):
        self.bench()
        self.git("checkout", "-q", "main")
        self.base(**{"bench/e.py": "print(100)", "GOALS.md": (self.d / "GOALS.md").read_text().replace("`python3 e.py`", "`python3 bench/e.py`")})
        self.git("checkout", "-qb", "ch2")
        self.write(**{"bench/e.py": "print(90)"})
        code, out = self.done("--costly")
        self.assertIn("edits what judges it: bench/e.py", out, "running it twice would spend the tokens twice")

    def test_k5_a_listed_test_that_changed_still_has_to_pass_as_it_was(self):
        t = "print('Ran 1 test in 0.1s'); assert open('n.txt').read() == '5'"
        self.bench(**{"t.py": "exec(open('test/test_n.py').read())"}); self.git("checkout", "-q", "main")
        (self.d / "test").mkdir(); self.base(**{"test/test_n.py": t + "\n"})
        self.git("checkout", "-qB", "ch")
        self.write(**{"test/test_n.py": t + "\nassert 1\n"})
        self.assertNotIn("test_n.py changed", self.done()[1], "a test that only gains lines checks more")
        self.write(**{"test/test_n.py": t.replace("== '5'", "!= ''") + "\n"})
        self.assertNotIn("edits what judges it", self.done()[1], "as it was, it still passes")
        self.write(**{"n.txt": "6"})
        self.assertIn("edits what judges it: test/test_n.py", self.done()[1], "the test was changed to fit the code")

    def test_k5_a_bench_broken_at_the_start_and_repaired_is_the_users_to_ok(self):
        self.bench("import nope\nprint(5)")
        self.write(**{"bench/m.py": "print(5)"})
        self.assertEqual(self.done("--costly")[0], 3)
        self.assertEqual(self.done("--costly", "--ok", "fixed, fine")[0], 0)

    def test_k3_a_row_its_base_copy_cant_run_is_never_passed_unjudged(self):
        # It reads what a build left, which no copy of a commit has: the change broke nothing, and nothing judged it.
        self.base(**{".gitignore": "d.txt\nrun.json\nbuilt.txt\n", "m.py": "print(open('built.txt').read())"})
        self.write(**{"built.txt": "5"}); self.bare("--start")
        self.write(**{"l.py": "print(100)  # same"})
        code, out = self.done("--costly")
        self.assertEqual(code, 3, out)
        self.assertIn("answer time (nothing to compare it with)", out)
        self.git("checkout", "-qb", "ch"); self.git("commit", "-qam", "x")
        self.assertEqual(self.done("--costly", "--ok", "fine")[0], 0)
        self.assertEqual(self.done("--costly")[0], 0, "asked once for this change")

    def test_k5_a_tree_measured_with_its_own_bench_is_measured_again_with_the_old_one(self):
        self.bench()
        self.write(**{"n.txt": "9", "bench/m.py": "print(5)"}); self.git("commit", "-qam", "x")
        self.done("--costly", "--base", "HEAD")
        self.assertIn("answer time: 5 -> 9", self.done("--costly")[1])

    def test_k3_an_ok_covers_what_was_shown_and_nothing_later(self):
        self.bare("--start"); self.git("checkout", "-qb", "ch")
        caps = lambda c: self.write(**{"GOALS.md": GOALS.replace("answer*=ask`", f"answer*={c}`")})
        caps("ask+10%")
        self.assertEqual(self.done("--costly", "--ok", "ok 10%")[0], 0)
        caps("free")
        self.assertEqual(self.done("--costly")[0], 3, "another Caps line is another question")

    def test_k3_an_ok_on_lines_nothing_shows_covers_that_many(self):
        self.bare("--start", "--expect", "app", "test -f app.py"); self.git("checkout", "-qb", "ch")
        self.write(**{"app.py": APP})
        self.assertEqual(self.done("--costly", "--needs", "lines of code", "a driver", "--ok", "fine")[0], 0)
        self.assertEqual(self.done("--costly")[0], 0)
        self.write(**{"app.py": APP * 9})
        self.assertEqual(self.done("--costly")[0], 3)

    def test_k5_a_bench_named_like_a_test_is_still_a_bench(self):
        self.bench()
        self.git("checkout", "-q", "main")
        self.base(**{"bench/test_n.py": "print(open('n.txt').read())\n", "GOALS.md": (self.d / "GOALS.md").read_text().replace("bench/m.py", "bench/test_n.py")})
        self.git("checkout", "-qb", "ch2")
        self.write(**{"n.txt": "9", "bench/test_n.py": "print(5); raise SystemExit(0)\nprint(open('n.txt').read())\n"})
        self.assertIn("answer time: 5 -> 9", self.done("--costly")[1])

    def test_k5_an_eval_run_through_a_script_still_makes_its_bench_the_users(self):
        self.bench()
        self.git("checkout", "-q", "main")
        self.base(**{"bench/e.py": "print(100)", "run.sh": "python3 bench/e.py\n", "GOALS.md": (self.d / "GOALS.md").read_text().replace("`python3 e.py`", "`sh run.sh`")})
        self.git("checkout", "-qb", "ch2")
        self.write(**{"bench/e.py": "print(90)"})
        self.assertIn("edits what judges it: bench/e.py", self.done("--costly")[1])

    def test_k5_the_copy_has_every_file_whatever_its_name_or_kind(self):
        (self.d / "data").mkdir()
        self.bench("print(open('señal.txt').read())", **{"señal.txt": "5", "data/x": "1"})
        self.write(**{"señal.txt": "9", "bench/m.py": "print(open('señal.txt').read())  # tidier"})
        (self.d / "data" / "x").unlink(); (self.d / "data").rmdir(); self.write(**{"data": "now a file"})
        code, out = self.done("--costly")
        self.assertNotIn("Traceback", out)
        self.assertIn("answer time: 5 -> 9", out)

    def test_k3_a_name_two_rows_share_can_be_named(self):
        self.base(**{"GOALS.md": GOALS.replace("| screens checked | by eye | by hand |", "| screens checked | by eye | by hand |\n| 3 | screens checked | phone | by hand |")})
        self.bare("--start"); self.write(**{"m.py": "print(5)  # same number"})
        self.assertEqual(self.bare("--costly", "--needs", "screens checked", "the user's phone")[0], 3)

    def test_w2_an_agreed_test_changed_since_has_to_pass_as_agreed(self):
        (self.d / "test").mkdir()
        self.write(**{"test/test_app.py": "import os\nassert os.path.exists('app.py'), 'no app'\nassert 'pay' in open('app.py').read()\n"})
        self.bare("--start", "--expect", "pays", "python3 test/test_app.py")
        self.write(**{"app.py": "pay = 1\n", "test/test_app.py": "import os\nassert os.path.exists('app.py')\nassert 'pay' in open('app.py').read()\n"})
        code, out = self.done("--costly")
        self.assertEqual(code, 0, "reworded, and it passes as agreed too\n" + out)
        self.write(**{"app.py": "todo = 1\n", "test/test_app.py": "import os\nassert os.path.exists('app.py')\n"})
        code, out = self.done("--costly")
        self.assertEqual(code, 3, out)
        self.assertIn("the test agreed for pays, which fails as it was agreed", out)
        self.assertEqual(self.done("--costly", "--ok", "fine")[0], 0)
        self.bare("--start")
        self.write(**{"test/test_app.py": "pass\n"})
        self.assertEqual(self.done("--costly")[0], 3, "weakened again, it's asked again")

    def test_w2_an_agreed_test_written_after_start_isnt_a_weakened_one(self):
        (self.d / "test").mkdir(); self.write(**{"test/test_app.py": "import sys\n"})
        self.bare("--start", "--expect", "pays", "grep -q pay test/test_app.py")
        self.write(**{"test/test_app.py": "import sys\npay = 1\n"})
        self.assertNotIn("as it was agreed", self.done("--costly")[1])

    def test_a_bench_that_writes_no_number_is_unmeasured_not_a_crash(self):
        self.write(**{"r.py": R.replace('"extra": 1', '"extra": None')})
        code, out = self.done()
        self.assertNotIn("Traceback", out)
        self.assertIn("no number  extra", out)
        self.assertIn("extra (`python3 r.py` wrote no number)", out)
        self.assertNotEqual(code, 0)

    def test_goals_in_spanish_are_measured_the_same(self):
        es = (GOALS.replace("## Goals, in priority order", "## Objetivos, en orden de prioridad").replace("1. **Fast.**", "1. **Rápido.**")
              .replace("## How we know", "## Cómo lo sabemos").replace("| Goal | Metric | Where | Run |", "| Objetivo | Métrica | Dónde | Correr |")
              .replace("by hand", "a mano").replace("Caps:", "Topes:"))
        self.write(**{"GOALS.md": es}); self.git("commit", "-qam", "es")
        out = self.done()[1]
        self.assertIn("\nRápido\n  answer time", out)
        self.assertIn("same  answer time: 5", out)
        self.assertIn("a mano: nothing changed", out)

    def test_a_row_of_a_few_numbers_shows_them_even_when_unchanged(self):
        out = self.done()[1]
        self.assertIn("same  answer time: 5", out)

    def test_uncommitted_work_on_main_is_measured_against_head(self):
        self.done("--start")
        self.write(**{"m.py": "print(4)"})
        code, out = self.done("--costly")
        self.assertIn("5 -> 4 (-1, -20%)", out)
        self.assertEqual(code, 0, "nothing grew, nothing broke, everything ran: it can merge")

    def test_a_command_that_now_fails_blocks(self):
        self.write(**{"t.py": "raise SystemExit(1)"})
        code, out = self.done()
        self.assertIn("python3 t.py", out)
        self.assertIn("fails", out)
        self.assertEqual(code, 1)

    def test_a_command_that_hangs_is_stopped_and_says_so(self):
        # It hangs in a child it started, as a dev server or a stuck eval would, so the whole group must go.
        self.write(**{"t.py": "import subprocess; subprocess.run(['sleep', '30'])"})
        code, out = self.done("--timeout", "1")
        self.assertIn("timed out after 1s", out, "a hung row is named, not waited on")
        self.assertEqual(code, 1)

    def test_costly_rows_run_only_when_asked_and_are_compared(self):
        self.done("--start")
        self.write(**{"e.py": "print(80)"})
        code, out = self.done("--costly")
        self.assertIn("100 -> 80 (-20, -20%)", out)
        self.assertEqual(code, 0)

    def json(self, *args):
        code, out = self.bare("--json", *args)
        return code, json.loads(out)

    def test_by_default_only_what_moved_shows_under_its_goal(self):
        self.bare("--start")
        self.write(**{"m.py": "print(7)"})
        code, out = self.compact("--costly", "--by-hand", "screens", "looked")
        self.assertEqual(code, 3, out)
        self.assertIn("\nFast\n  answer time\n", out)
        self.assertIn("answer time: 5 -> 7", out)
        self.assertNotIn("same  ", out, "a number that didn't move isn't shown")
        self.assertNotIn("Small logs", out, "nor a goal none of whose rows moved")
        self.assertIn("fium done --full", out, "it says how to see every row")
        self.assertIn("answer time got worse past its margin", out, "the verdict stays")
        self.assertIn("same  log lines: 100", self.compact("--costly", "--full")[1])

    def test_last_reprints_the_saved_verdict_without_measuring(self):
        self.write(**{".gitignore": "d.txt\nn.txt\n", "t.py": "open('n.txt', 'a').write('x')", "m.py": "print(7)"})
        code, out = self.bare("--costly")
        self.assertEqual(code, 1, out)
        again, said = self.bare("--last")
        self.assertEqual((again, said), (code, out), "the same lines and exit code")
        self.assertEqual(len((self.d / "n.txt").read_text()), 1, "nothing ran")
        self.write(**{"m.py": "print(8)"})
        code, out = self.bare("--last")
        self.assertEqual(code, 1, out)
        self.assertIn("stale_verdict:", out, "a tree that changed since is said to")

    def test_last_reprints_a_verdict_that_can_merge_whole(self):
        self.bare("--start")
        code, out = self.bare("--costly")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.bare("--last"), (code, out))

    def test_json_prints_one_object_and_keeps_the_exit_code(self):
        self.bare("--start")
        code, v = self.json("--costly")
        self.assertEqual((code, v["code"], v["holds"]), (0, 0, []), "nothing changed: it can merge")
        self.write(**{"m.py": "print(5)  # same number"})
        code, v = self.json("--costly")
        self.assertEqual((code, v["code"]), (1, 1), "nobody looked at the screens yet")
        self.write(**{"t.py": "raise SystemExit(1)"})
        code, v = self.json("--costly", "--by-hand", "screens", "looked")
        self.assertEqual((code, v["code"]), (1, 1), "a test command that fails now broke")

    def test_json_lists_what_holds_the_change_with_its_cause(self):
        self.bare("--start")
        self.write(**{"m.py": "print(7)"})
        code, v = self.json("--by-hand", "screens", "looked")
        self.assertEqual(code, 3, v)
        self.assertEqual({(h["state"], h["goal"], h["row"], h["whose"]) for h in v["holds"]},
                         {("got worse past its margin", "Fast", "answer time", "user"), ("costly, not run", "Few tokens", "tokens per task", "user")})
        worse = next(h for h in v["holds"] if h["row"] == "answer time")
        self.assertEqual((worse["base"], worse["run"], worse["cap"]), (5, 7, "ask"), "before, after and the cap it was held to")

    def test_json_says_where_each_row_s_number_came_from(self):
        self.bare("--start")
        self.write(**{"GOALS.md": GOALS.replace("\nCaps:", "| 8 | fresh thing | `n.py` | `python3 n.py` |\n\nCaps:"), "n.py": "print(1)"})
        came = lambda v: {r["row"]: r["from"] for r in v["rows"]}
        first, again = came(self.json()[1]), came(self.json()[1])
        self.assertEqual(first["log lines"], "measured now")
        self.assertEqual(again["log lines"], "kept base", "the base is measured once per commit")
        self.assertEqual({k: again[k] for k in ("screens checked", "data size", "tokens per task", "fresh thing")},
                         {"screens checked": "by hand", "data size": "live", "tokens per task": "not run", "fresh thing": "new"})

    def test_json_leaves_the_prose_and_the_saved_verdict_as_they_were(self):
        from done import saved_verdict
        self.bare("--start")
        self.write(**{"m.py": "print(5)  # same number"})
        # A command's seconds differ run to run; everything else is held.
        timeless = lambda out: re.sub(r"[\d.]+s\b", "Ns", out)
        prose = timeless(self.bare("--costly")[1])
        said = saved_verdict(self.d)["said"]
        r = subprocess.run([sys.executable, str(FIUM), "done", "--costly", "--full", "--json"], capture_output=True, text=True, cwd=self.d)
        self.assertEqual((r.returncode, r.stderr), (1, ""))
        self.assertEqual(len(r.stdout.strip().splitlines()), 1, "one object, none of the prose")
        self.assertEqual(saved_verdict(self.d)["said"], said, "what the turn-end check reads is the same")
        self.assertEqual(timeless(self.bare("--costly")[1]), prose, "without the flag it prints what it printed")


# 25 lines of code a change adds: a path a user can take that, by itself, no number shows.
APP = "".join(f"x{i} = {i}\n" for i in range(24)) + "print(1)\n"
ROW = "| 2 | picks delivered | `app.py` | {run} |\n| 5 | tokens per task |"



class Adds(unittest.TestCase):
    # K4: a change that adds code needs a better number, or a new row that runs what it adds the way the user does.
    setUp, tearDown, git, write, done, bare, compact = Done.setUp, Done.tearDown, Done.git, Done.write, Done.done, Done.bare, Done.compact
    base = Done.base

    def feature(self, goals=None, **files):
        self.done("--start", "--expect", "app runs", "python3 app.py")
        self.git("checkout", "-q", "-b", "feature")
        self.write(**{"app.py": APP, **files, **({"GOALS.md": goals} if goals else {})})
        self.git("add", "."); self.git("commit", "-qm", "adds")
        return self.done("--costly")

    def test_k4_code_that_no_number_shows_leaves_the_change_open(self):
        code, out = self.feature(**{"t.py": "print('Ran 12 tests in 0.1s')"})
        self.assertEqual(code, 1, out)
        self.assertIn("adds 25 lines of code no number shows", out)
        self.assertIn("the way the user does", out, "says what row would show it")
        self.assertIn("each fallback", out)
        self.assertIn("what the screen shows after", out)

    def test_w1_code_added_with_no_contract_waits_for_one(self):
        self.done("--start")
        self.git("checkout", "-q", "-b", "feature")
        self.write(**{"app.py": APP, "m.py": "print(4)"})
        self.git("add", "."); self.git("commit", "-qm", "adds")
        code, out = self.done("--costly")
        self.assertEqual(code, 1, out)
        self.assertIn("no_contract:", out)
        self.assertIn('fium done --start --expect "<R>" "<test>"', out, "the message names the fix")
        code, out = self.bare("--start", "--expect", "app runs", "python3 app.py")
        self.assertEqual(code, 0, "its code is written, but its test fails where the change started\n" + out)
        self.assertNotIn("no_contract", self.done("--costly")[1], "a contract agreed at start answers it")

    def test_k4_the_row_asked_for_is_the_cheapest_that_reaches_it(self):
        out = self.feature(**{"t.py": "print('Ran 12 tests in 0.1s')"})[1]
        self.assertIn("cheapest", out, "an e2e run isn't the default")
        self.assertIn("headless", out)

    def test_k4_the_user_is_asked_only_when_no_row_reaches_it_and_told_why(self):
        out = self.feature(**{"t.py": "print('Ran 12 tests in 0.1s')"})[1]
        self.assertIn("only when no row can reach it", out, "adding the row is the agent's to do")
        self.assertIn("what the lines do and why nothing can measure them", out, "the question carries its reason")
        self.assertEqual(self.done("--costly", "--needs", "lines of code", "a printer driver no test can drive")[0], 3, "then it's theirs")

    def test_k4_untracked_code_counts(self):
        self.git("checkout", "-q", "-b", "feature")
        self.write(**{"app.py": APP})
        code, out = self.done("--costly")
        self.assertIn("adds 25 lines of code", out, "a new file not yet added is still code the change adds")

    def better(self, **files):
        # A project that asks each feature to leave it better than before: bench/improve, there before the change.
        (self.d / "bench").mkdir(); self.write(**{"bench/improve": "", ".gitignore": "d.txt\nrun.json\n"})
        self.git("add", "."); self.git("commit", "-qm", "improve")
        return self.feature(GOALS.replace("| 5 | tokens per task |", ROW.format(run="`python3 app.py`")), **files)

    def test_k4_a_feature_leaves_the_project_better_where_it_asks_for_it(self):
        code, out = self.better()
        self.assertEqual(code, 1, "a new number shows the feature, and nothing that was there got better\n" + out)
        self.assertIn("Not better than before: no number that was there improved.", out)
        self.assertIn('fium try "<idea>" --target <metric>', out, "what to do next")
        self.assertEqual(self.done("--costly", "--ok", "fine")[0], 1, "it's the agent's to do")
        self.write(**{"l.py": "print(90)"}); self.git("commit", "-qam", "fewer lines")
        self.assertEqual(self.done("--costly")[0], 0)

    def test_k4_a_crumb_isnt_better(self):
        self.base(**{"l.py": "print(1000)"})
        code, out = self.better(**{"l.py": "print(999)"})
        self.assertEqual(code, 1, out)

    def test_k4_better_elsewhere_never_pays_for_slower_or_lower_quality(self):
        code, out = self.better(**{"l.py": "print(90)", "m.py": "print(9)"})
        self.assertEqual(code, 1, out)
        self.assertIn("Not better than before: answer time got worse.", out)

    def test_k4_three_measured_tries_that_failed_make_it_the_users(self):
        self.better()
        tries = lambda *a: subprocess.run([sys.executable, str(FIUM), "try", *a], capture_output=True, text=True, cwd=self.d)
        for i in range(3):
            tries("not measured", "--record", "discard")
        self.assertEqual(self.done("--costly")[0], 1, "a miss written down without measuring isn't a try")
        for i in range(3):
            self.write(**{"app.py": APP + f"# {i}\n" * (1 if i else 25)}); self.git("commit", "-qam", f"idea {i}")
            r = tries(f"idea {i}", "--target", "log lines")
            self.assertIn("discard", r.stdout, r.stdout + r.stderr)
            self.git("reset", "-q", "--hard", "HEAD~1")
        code, out = self.done("--costly")
        self.assertEqual(code, 3, out)
        self.assertIn("three measured tries", out)

    def test_k4_a_project_that_doesnt_ask_for_it_isnt_held(self):
        code, out = self.feature(GOALS.replace("| 5 | tokens per task |", ROW.format(run="`python3 app.py`")))
        self.assertEqual(code, 0, out)

    def test_k4_a_small_change_isnt_asked(self):
        code, out = self.feature(**{"app.py": "print(1)\n"})
        self.assertNotIn("no number shows", out)

    def test_k4_tests_benches_and_docs_arent_code_it_adds(self):
        self.git("checkout", "-q", "-b", "feature")
        for d in ("test", "bench"):
            (self.d / d).mkdir()
            self.write(**{f"{d}/x.py": APP})
        self.write(**{"notes.md": APP})
        self.assertNotIn("no number shows", self.done("--costly")[1])

    def test_k4_a_better_number_shows_it(self):
        code, out = self.feature(**{"m.py": "print(4)"})
        self.assertEqual(code, 0, out)

    def test_k4_a_new_row_shows_it_and_reads_new_not_couldnt_measure(self):
        code, out = self.feature(GOALS.replace("| 5 | tokens per task |", ROW.format(run="`python3 app.py`")))
        self.assertEqual(code, 0, out)
        self.assertIn("new  picks delivered: 1", out)
        self.assertNotIn("Couldn't measure", out, "a row the change adds has no base to fail at")

    def test_k4_a_new_live_row_reads_new_not_no_before(self):
        code, out = self.feature(GOALS.replace("| 5 | tokens per task |", ROW.format(run="live: `python3 app.py`")))
        self.assertEqual(code, 0, out)
        self.assertIn("new  picks delivered: 1", out)
        self.assertNotIn("no before", out)

    def test_k4_a_new_row_that_reads_no_number_measures_nothing(self):
        code, out = self.feature(GOALS.replace("| 5 | tokens per task |", ROW.format(run="`python3 -c \"print('ok')\"`")))
        self.assertEqual(code, 1, out)
        self.assertIn("Couldn't measure: picks delivered (new row printed no number)", out)

    def test_k4_a_new_row_that_fails_blocks(self):
        code, out = self.feature(GOALS.replace("| 5 | tokens per task |", ROW.format(run="`python3 -c \"raise SystemExit(1)\"`")))
        self.assertEqual(code, 1, out)

    def test_k4_a_dry_new_row_is_named(self):
        code, out = self.feature(GOALS.replace("| 5 | tokens per task |", ROW.format(run="`python3 app.py --dry`")))
        self.assertIn("picks delivered: its row says dry", out)
        self.assertIn("doesn't run it the way the user does", out)
        self.assertEqual(code, 1, "a stand-in's number shows nothing\n" + out)
        self.assertIn("adds 25 lines of code no number shows", out)

    def test_k4_a_row_dropped_since_the_base_is_a_cut_to_ask_about(self):
        code, out = self.feature(GOALS.replace("| 6 | log lines | `l.py` | `python3 l.py \\| cat` |\n", ""), **{"app.py": "print(1)\n"})
        self.assertEqual(code, 3, out)
        self.assertIn("Dropped from How we know: log lines", out)

    def test_k4_a_reworded_command_is_not_a_new_row(self):
        self.write(**{"GOALS.md": GOALS.replace("`python3 m.py`", "`python3 m.py && true`")})
        out = self.done()[1]
        self.assertIn("same  answer time: 5", out, "the row was at the base, so it's still held to it")



class Docs(unittest.TestCase):
    # K4/W3: the real run is K4's row, recorded and run again; no doc still asks for an unrecorded one.
    def test_k4_w3_the_real_run_is_a_row(self):
        root = Path(__file__).resolve().parent.parent
        rules, skill = (root / "RULES.md").read_text(), (root / "SKILL.md").read_text()
        self.assertFalse("one real run" in rules + skill, "the real run is K4's row now")
        k4 = next(l for l in rules.splitlines() if l.startswith("- **K4"))
        for words in ("the way the user does", "each fallback", "what they see", "cheapest", "headless"):
            self.assertIn(words, k4)

    def test_w6_replacing_what_users_see_is_listed_first_and_rechecked(self):
        root = Path(__file__).resolve().parent.parent
        rules, skill = (root / "RULES.md").read_text(), (root / "SKILL.md").read_text()
        w6 = next(l for l in rules.splitlines() if l.startswith("- **W6"))
        for words in ("what the old one showed", "every place and size", "before you change it", "each one again", "--by-hand"):
            self.assertIn(words, w6)
        self.assertIn("replaces or restructures", w6, "a small tweak isn't a screen-by-screen recheck")
        self.assertIn("--by-hand", next(l for l in rules.splitlines() if l.startswith("- **G2")), "what a by-hand row leaves behind")
        self.assertIn("W6", skill)
        self.assertIn("--by-hand", skill)


if __name__ == "__main__":
    unittest.main()
