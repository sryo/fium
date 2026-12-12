import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

FIUM = Path(__file__).resolve().parent.parent / "fium"
os.environ["FIUM_HOME"] = tempfile.mkdtemp()


def run(*args, cwd=None):
    r = subprocess.run([sys.executable, str(FIUM), *args], capture_output=True, text=True, cwd=cwd)
    return r.returncode, r.stdout


def metric(samples, dir="lower", kind="time"):
    return {"dir": dir, "kind": kind, "samples": samples}


class Compare(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, metrics, **extra):
        p = self.d / name
        p.write_text(json.dumps({"metrics": metrics, **extra}))
        return str(p)

    def compare(self, base, run_, *more):
        code, out = run("compare", "--json", base, run_, *more, cwd=self.d)
        return code, {m["metric"]: m for m in json.loads(out)}

    def test_compare_is_a_top_level_command(self):
        self.assertEqual(run("price", "compare", "a", "b")[0], 2)

    def test_same_within_noise(self):
        b = self.write("b.json", {"t": metric([100, 101, 99, 100, 102, 98, 100, 101])})
        r = self.write("r.json", {"t": metric([101, 100, 100, 99, 101, 99, 100, 102])})
        code, v = self.compare(b, r)
        self.assertEqual(v["t"]["verdict"], "same")
        self.assertEqual(code, 0)

    def test_clear_time_regression_is_worse(self):
        b = self.write("b.json", {"t": metric([100, 101, 99, 100, 102, 98, 100, 101])})
        r = self.write("r.json", {"t": metric([130, 131, 129, 130, 132, 128, 130, 131])})
        code, v = self.compare(b, r)
        self.assertEqual(v["t"]["verdict"], "worse")
        self.assertEqual(code, 1)

    def test_clear_improvement(self):
        b = self.write("b.json", {"t": metric([100] * 6)})
        r = self.write("r.json", {"t": metric([70] * 6)})
        _, v = self.compare(b, r)
        self.assertEqual(v["t"]["verdict"], "better")

    def test_text_shows_each_change_as_a_difference_and_a_percent(self):
        b = self.write("b.json", {"t": metric([100] * 6), "n": metric([4] * 6, kind="count"), "z": metric([0] * 6, kind="count")})
        r = self.write("r.json", {"t": metric([70] * 6), "n": metric([5] * 6, kind="count"), "z": metric([2] * 6, kind="count")})
        out = run("compare", b, r, cwd=self.d)[1]
        self.assertIn("t: 100 -> 70 (-30, -30%)", out, "a reader judges a change by its size and its share of the base")
        self.assertIn("n: 4 -> 5 (+1, +25%)", out)
        self.assertIn("z: 0 -> 2 (+2)", out, "no percent of a zero base")

    def test_noisy_borderline_is_inconclusive_and_blocks(self):
        b = self.write("b.json", {"t": metric([100, 140, 80, 120, 90, 110])})
        r = self.write("r.json", {"t": metric([115, 150, 95, 135, 100, 125])})
        code, v = self.compare(b, r)
        self.assertEqual(v["t"]["verdict"], "inconclusive")
        self.assertEqual(code, 3)

    def test_noisy_flag_makes_a_count_statistical(self):
        m = lambda xs: {"dir": "lower", "kind": "count", "noisy": True, "samples": xs}
        b = self.write("b.json", {"turns": m([58, 60, 55])})
        r = self.write("r.json", {"turns": m([59, 57, 61])})
        _, v = self.compare(b, r)
        self.assertNotEqual(v["turns"]["verdict"], "worse")

    def test_few_reps_judge_the_median_and_say_so(self):
        b = self.write("b.json", {"t": metric([100, 140, 80])})
        worse = self.write("w.json", {"t": metric([130, 150, 120])})
        same = self.write("s.json", {"t": metric([102, 139, 85])})
        code, v = self.compare(b, worse)
        self.assertEqual((v["t"]["verdict"], v["t"].get("low_n")), ("worse", True))
        self.assertEqual(code, 1)
        code, v = self.compare(b, same)
        self.assertEqual((v["t"]["verdict"], v["t"].get("low_n")), ("same", True))
        self.assertEqual(code, 0)

    def test_counts_any_increase_is_worse(self):
        b = self.write("b.json", {"calls": metric([4], kind="count")})
        r = self.write("r.json", {"calls": metric([5], kind="count")})
        _, v = self.compare(b, r)
        self.assertEqual(v["calls"]["verdict"], "worse")

    def test_quality_higher_is_better(self):
        b = self.write("b.json", {"q": metric([0.9], dir="higher", kind="quality")})
        r = self.write("r.json", {"q": metric([0.95], dir="higher", kind="quality")})
        _, v = self.compare(b, r)
        self.assertEqual(v["q"]["verdict"], "better")

    def test_noise_file_widens_rel(self):
        b = self.write("b.json", {"t": metric([100] * 6)})
        r = self.write("r.json", {"t": metric([115] * 6)})
        n = self.write("noise.json", {}, rel={"t": 0.2})
        _, v = self.compare(b, r, "--noise", n)
        self.assertEqual(v["t"]["verdict"], "same")

    def test_the_projects_noise_file_is_used_without_naming_it(self):
        b = self.write("b.json", {"t": metric([100] * 6)})
        r = self.write("r.json", {"t": metric([115] * 6)})
        (self.d / "bench").mkdir(); self.write("bench/noise.json", {}, rel={"t": 0.2})
        self.assertEqual(self.compare(b, r)[1]["t"]["verdict"], "same", "bench/noise.json is the project's measured noise")

    def test_runs_from_another_model_are_not_comparable_and_another_cli_is_flagged(self):
        b = self.write("b.json", {"t": metric([100] * 6)}, env={"model": "claude-opus-5-5", "claude_code_version": "2.1.300"})
        r = self.write("r.json", {"t": metric([100] * 6)}, env={"model": "claude-sonnet-5-5", "claude_code_version": "2.1.300"})
        code, v = self.compare(b, r)
        self.assertEqual((code, v["(env)"]["verdict"]), (1, "not comparable"), "another model's numbers say nothing about this change")
        r = self.write("r.json", {"t": metric([100] * 6)}, env={"model": "claude-opus-5-5", "claude_code_version": "2.1.309"})
        code, v = self.compare(b, r)
        self.assertEqual((code, v["(env)"]["verdict"]), (0, "changed"), "the CLI updates itself often; shown, not blocking")
        r = self.write("r.json", {"t": metric([100] * 6)})
        self.assertEqual(self.compare(b, r)[1]["(env)"]["verdict"], "unstamped")
        self.assertNotIn("(env)", self.compare(r, r)[1], "a bench no agent runs has no env to judge")

    def test_quality_limits_hold_for_every_sample_even_if_candidate_relaxes_them(self):
        for direction, limit, bad in [('lower', 0, 1), ('higher', 1, 0)]:
            b = self.write("b.json", {"q": metric([limit]*3, direction, "quality")}, limits={"q": limit})
            for cap in (limit, bad):
                r = self.write("r.json", {"q": metric([limit, bad, limit], direction, "quality")}, limits={"q": cap})
                code, v = self.compare(b, r)
                self.assertEqual((code, v["q"]["verdict"], v["q"]["run"]), (1, "limit", bad))

    def test_new_limit_applies_even_before_its_first_baseline(self):
        b = self.write("b.json", {})
        r = self.write("r.json", {"q": metric([0, 1, 0], kind="quality")}, limits={"q": 0})
        code, v = self.compare(b, r)
        self.assertEqual(code, 1)
        self.assertEqual(v["q"]["verdict"], "limit")

    def test_limit_is_never_crossed(self):
        b = self.write("b.json", {"bytes": metric([900], kind="bytes")}, limits={"bytes": 1000})
        r = self.write("r.json", {"bytes": metric([1100], kind="bytes")})
        code, v = self.compare(b, r)
        self.assertEqual(v["bytes"]["verdict"], "limit")
        self.assertEqual(code, 1)

    def test_goals_caps_set_how_firm_each_metric_is(self):
        subprocess.run(["git", "init", "-q", str(self.d)], check=True)
        (self.d / "GOALS.md").write_text("## How we know\nCaps: `all=ask quality=hard bytes=ask+10% time=free t.js*=ask big=hard`\n")
        m = lambda v, k="bytes": metric([v], kind=k)
        b = self.write("b.json", {"dash": m(1000), "t.js": m(500), "big": m(10), "q": m(1, "quality"), "ms": m(5, "time")})
        r = self.write("r.json", {"dash": m(1080), "t.js": m(501), "big": m(11), "q": m(1, "quality"), "ms": m(9, "time")})
        code, v = self.compare(b, r)
        got = {k: (v[k]["verdict"], v[k]["cap"]) for k in ["dash", "t.js", "big", "ms"]}
        self.assertEqual(got, {"dash": ("grew", "ask"), "t.js": ("worse", "ask"), "big": ("worse", "hard"), "ms": ("grew", "free")})
        self.assertEqual(code, 1)
        _, v = self.compare(b, self.write("r2.json", {"dash": m(1200), "t.js": m(500), "big": m(10), "q": m(1, "quality"), "ms": m(5, "time")}))
        self.assertEqual(v["dash"]["verdict"], "worse")

    def test_a_cap_margin_can_be_an_amount(self):
        subprocess.run(["git", "init", "-q", str(self.d)], check=True)
        (self.d / "GOALS.md").write_text("Caps: `bytes=ask+200`\n")
        b = self.write("b.json", {"read": metric([16446], kind="bytes")})
        self.assertEqual(self.compare(b, self.write("r.json", {"read": metric([16582], kind="bytes")}))[1]["read"]["verdict"], "grew")
        self.assertEqual(self.compare(b, self.write("r2.json", {"read": metric([16700], kind="bytes")}))[1]["read"]["verdict"], "worse")

    def test_the_last_caps_entry_that_matches_a_number_wins(self):
        sys.path.insert(0, str(FIUM.parent)); from compare import cap_for, parse_caps
        self.assertEqual(cap_for("x", "bytes", parse_caps("Caps: `all=hard bytes=ask`")), ("ask", 0, 0))
        self.assertEqual(cap_for("x", "bytes", parse_caps("Caps: `bytes=ask all=hard`")), ("hard", 0, 0))
        self.assertEqual(cap_for("x", "bytes", parse_caps("")), ("ask", 0, 0), "no line: ask on any growth")

    def test_old_digit_caps_read_as_the_words_they_meant(self):
        sys.path.insert(0, str(FIUM.parent)); from compare import parse_caps
        old = parse_caps("Caps: `q3 k2 n2 b1 t1:25 t.js*=2 m*=1 z*=0`")
        new = parse_caps("Caps: `quality=hard tokens=ask count=ask loc=ask bytes=ask+10% time=ask+25% t.js*=ask m*=ask+10% z*=free`")
        self.assertEqual(old, new)

    def test_a_caps_word_fium_doesnt_know_says_which_it_takes(self):
        sys.path.insert(0, str(FIUM.parent)); from compare import parse_caps
        with self.assertRaises(SystemExit) as e:
            parse_caps("Caps: `bytes=strict`")
        self.assertIn("hard, ask or free", str(e.exception))
        with self.assertRaises(SystemExit) as e:
            parse_caps("Caps: `bytes=hard+10%`")
        self.assertIn("only ask takes a margin", str(e.exception))

    def test_missing_metric_fails(self):
        b = self.write("b.json", {"a": metric([1], kind="count"), "b": metric([1], kind="count")})
        r = self.write("r.json", {"a": metric([1], kind="count")})
        code, v = self.compare(b, r)
        self.assertEqual(v["b"]["verdict"], "missing")
        self.assertEqual(code, 1)

    def test_a_metric_with_no_samples_is_missing_not_a_crash(self):
        for base, run in (([1, 2], []), ([], [1, 2])):
            b = self.write("b.json", {"t": metric(base)})
            r = self.write("r.json", {"t": metric(run)})
            code, v = self.compare(b, r)
            self.assertEqual((code, v["t"]["verdict"]), (1, "missing"), (base, run))

    def test_a_sample_that_isnt_a_number_is_named_not_a_crash(self):
        for base, run in (([90], [None]), ([None], [90]), ([90], ["90"]), ([90], [True])):
            b = self.write("b.json", {"t": metric(base, kind="bytes")})
            r = self.write("r.json", {"t": metric(run, kind="bytes")})
            code, v = self.compare(b, r)
            self.assertEqual((code, v["t"]["verdict"]), (1, "no number"), (base, run))

    def test_paired_range_is_the_bootstrap_of_rep_by_rep_ratios(self):
        # The same numbers through Lede's compare.mjs give [1.0500, 1.1650]: one judge, whichever runs it.
        b = self.write("b.json", {"t": metric([10, 10.2, 9.9, 10.1, 10, 9.8, 10.3, 10])})
        r = self.write("r.json", {"t": metric([10.9, 11.4, 10.2, 11.8, 10.5, 11.1, 12, 10.7])})
        code, v = self.compare(b, r)
        self.assertEqual(v["t"]["range"], [1.05, 1.165])
        self.assertEqual(v["t"]["verdict"], "inconclusive")

    def test_noise_is_the_aa_range_rounded_up_to_a_percent_and_at_least_min(self):
        # The A/A's range is [1.05, 1.165] (the test above): 16.5% rounds up to 17%; a calm metric gets the floor.
        b = self.write("b.json", {"t": metric([10, 10.2, 9.9, 10.1, 10, 9.8, 10.3, 10]), "calm": metric([5] * 6),
                                  "n": metric([3], kind="count")}, limits={"t": 1})
        r = self.write("r.json", {"t": metric([10.9, 11.4, 10.2, 11.8, 10.5, 11.1, 12, 10.7]), "calm": metric([5] * 6),
                                  "n": metric([3], kind="count")})
        code, out = run("noise", b, r)
        self.assertEqual((code, json.loads(out)), (0, {"rel": {"t": 0.17, "calm": 0.1}, "abs": {}}))
        _, out = run("noise", b, r, "--min", "0.2", "--abs", "*=0.05", "--abs", "calm=0.5")
        self.assertEqual(json.loads(out), {"rel": {"t": 0.2, "calm": 0.2}, "abs": {"t": 0.05, "calm": 0.5}})
        n = self.d / "noise.json"
        n.write_text(out)
        self.assertEqual(self.compare(b, r, "--noise", str(n))[1]["t"]["verdict"], "limit")

    def test_noise_skips_a_metric_too_few_reps_to_range(self):
        b = self.write("b.json", {"t": metric([10])})
        r = self.write("r.json", {"t": metric([10, 12, 9, 15, 11])})
        self.assertEqual(json.loads(run("noise", b, r)[1]), {"rel": {}, "abs": {}})

    def test_a_time_that_stays_at_zero_is_same(self):
        b = self.write("b.json", {"t": metric([0, 0, 0, 0])})
        r = self.write("r.json", {"t": metric([0, 0, 0, 0])})
        code, out = run("compare", "--json", b, r, cwd=self.d)
        self.assertEqual(json.loads(out)[0]["verdict"], "same")
        self.assertEqual(code, 0)

    def test_a_time_that_falls_to_zero_is_better(self):
        b = self.write("b.json", {"t": metric([3, 2, 3, 2])})
        r = self.write("r.json", {"t": metric([0, 0, 0, 0])})
        self.assertEqual(self.compare(b, r)[1]["t"]["verdict"], "better")

    def test_a_gap_under_the_noise_files_abs_is_same(self):
        b = self.write("b.json", {"t": metric([0.020, 0.021, 0.021, 0.020, 0.020, 0.021])})
        r = self.write("r.json", {"t": metric([0.022, 0.023, 0.022, 0.023, 0.022, 0.023])})
        n = self.d / "noise.json"
        n.write_text(json.dumps({"rel": {"t": 0.1}, "abs": {"t": 0.05}}))
        self.assertNotEqual(self.compare(b, r)[1]["t"]["verdict"], "same")
        self.assertEqual(self.compare(b, r, "--noise", str(n))[1]["t"]["verdict"], "same")

    def test_a_limit_kind_is_judged_only_against_its_limit(self):
        b = self.write("b.json", {"h": metric([60000], dir="higher", kind="limit")}, limits={"h": 50000})
        self.assertEqual(self.compare(b, self.write("r.json", {"h": metric([55000], dir="higher", kind="limit")}))[1]["h"]["verdict"], "same")
        self.assertEqual(self.compare(b, self.write("r2.json", {"h": metric([40000], dir="higher", kind="limit")}))[1]["h"]["verdict"], "limit")


class Stale(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        g = lambda *a: subprocess.run(["git", "-C", self.tmp.name, *a], capture_output=True, text=True, check=True).stdout.strip()
        g("init", "-q"); g("config", "user.email", "a@b"); g("config", "user.name", "a")
        g("commit", "-q", "--allow-empty", "-m", "old"); self.old = g("rev-parse", "HEAD")
        (self.d / "app.py").write_text("x"); g("add", "app.py"); g("commit", "-q", "-m", "new"); self.head = g("rev-parse", "HEAD")
        (self.d / "b.json").write_text(json.dumps({"metrics": {"calls": metric([4], kind="count")}}))

    def tearDown(self):
        self.tmp.cleanup()

    def compare(self, **stamp):
        (self.d / "r.json").write_text(json.dumps({"metrics": {"calls": metric([4], kind="count")}, **stamp}))
        code, out = run("compare", "--json", "b.json", "r.json", cwd=self.d)
        return code, {m["metric"]: m for m in json.loads(out)}

    def test_a_run_of_head_is_judged(self):
        code, v = self.compare(commit=self.head[:12], dirty=False)
        self.assertNotIn("(commit)", v)
        self.assertEqual(code, 0)

    def test_a_run_of_an_older_commit_is_stale_and_blocks(self):
        code, v = self.compare(commit=self.old)
        self.assertEqual(v["(commit)"]["verdict"], "stale")
        self.assertEqual(code, 1)

    def test_a_run_of_a_dirty_tree_is_stale(self):
        code, v = self.compare(commit=self.head, dirty=True)
        self.assertEqual(v["(commit)"]["verdict"], "stale")
        self.assertEqual(code, 1)

    def test_a_noise_commit_after_its_run_keeps_it_fresh(self):
        g = lambda *a: subprocess.run(["git", "-C", self.tmp.name, *a], capture_output=True, check=True)
        (self.d / "bench").mkdir()
        (self.d / "bench" / "noise.json").write_text("{}")
        g("add", "bench"); g("commit", "-q", "-m", "noise")
        code, v = self.compare(commit=self.head)
        self.assertEqual((v["(commit)"]["verdict"], code), ("carried", 0))
        (self.d / "code.py").write_text("x")
        g("add", "code.py"); g("commit", "-q", "-m", "code")
        self.assertEqual(self.compare(commit=self.head)[1]["(commit)"]["verdict"], "stale")

    def test_docs_carry_a_run_but_skill_docs_do_not(self):
        g = lambda *a: subprocess.run(["git", "-C", self.tmp.name, *a], capture_output=True, check=True)
        (self.d / "README.md").write_text("x"); (self.d / "tests").mkdir(); (self.d / "tests" / "a.py").write_text("x")
        g("add", "README.md", "tests"); g("commit", "-q", "-m", "docs")
        self.assertEqual(self.compare(commit=self.head)[1]["(commit)"]["verdict"], "carried")
        self.assertEqual(self.compare(commit=self.head, dirty=True)[1]["(commit)"]["verdict"], "stale")
        (self.d / "SKILL.md").write_text("x"); g("add", "SKILL.md"); g("commit", "-q", "-m", "skill")
        self.assertEqual(self.compare(commit=self.head)[1]["(commit)"]["verdict"], "stale")

    def test_a_bench_inert_file_extends_the_defaults(self):
        g = lambda *a: subprocess.run(["git", "-C", self.tmp.name, *a], capture_output=True, check=True)
        (self.d / "bench").mkdir(); (self.d / "bench" / "inert").write_text("# docs\nnotes/*\n")
        (self.d / "notes").mkdir(); (self.d / "notes" / "n.md").write_text("x")
        g("add", "bench", "notes"); g("commit", "-q", "-m", "n")
        self.assertEqual(self.compare(commit=self.head)[1]["(commit)"]["verdict"], "carried")
        (self.d / "README.md").write_text("x"); g("add", "README.md"); g("commit", "-q", "-m", "r")
        self.assertEqual(self.compare(commit=self.head)[1]["(commit)"]["verdict"], "carried")
        (self.d / "bench" / "inert").write_text("!defaults\nnotes/*\n"); g("add", "bench"); g("commit", "-q", "-m", "s")
        self.assertEqual(self.compare(commit=self.head)[1]["(commit)"]["verdict"], "stale")

    def test_a_judged_run_is_found_by_its_commit_from_any_cwd(self):
        (self.d / "b.json").write_text(json.dumps({"commit": self.old, "dirty": False, "metrics": {"calls": metric([4], kind="count")}}))
        self.compare(commit=self.head, dirty=False)
        with tempfile.TemporaryDirectory() as elsewhere:
            for rev in (self.old[:10], "HEAD~1"):
                code, out = run("compare", "--json", rev, str(self.d / "r.json"), "--repo", self.tmp.name, cwd=elsewhere)
                self.assertEqual((code, json.loads(out)[0]["verdict"]), (0, "same"), rev)
            code, _ = run("compare", "--json", "deadbeef", str(self.d / "r.json"), cwd=elsewhere)
            self.assertNotEqual(code, 0)
        # Kept under the repo's own folder, named after its main checkout, so a worktree's runs land there too.
        self.assertTrue(list(Path(os.environ["FIUM_HOME"], "runs", Path(self.tmp.name).name).glob(self.head + ".json")))

    def test_a_run_with_a_null_or_missing_commit_is_judged_and_not_kept(self):
        for stamp in ({"commit": None}, {}):
            code, v = self.compare(**stamp)
            self.assertEqual((code, v["(commit)"]["verdict"]), (0, "unstamped"), stamp)
        self.assertEqual(list(Path(os.environ["FIUM_HOME"]).glob("runs/None*")), [])

    def test_an_unstamped_run_is_flagged_but_does_not_block(self):
        code, v = self.compare()
        self.assertEqual(v["(commit)"]["verdict"], "unstamped")
        self.assertEqual(code, 0)


class Affects(unittest.TestCase):
    def test_affects_unions_tasks_and_fails_safe(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            g = lambda *a: subprocess.run(["git", "-C", t, *a], capture_output=True, check=True)
            g("init", "-q"); g("config", "user.email", "a@b"); g("config", "user.name", "a")
            g("commit", "-q", "--allow-empty", "-m", "base"); g("tag", "base")
            (d / "bench").mkdir()
            (d / "bench" / "affects.json").write_text(json.dumps({"rules": [
                {"files": ["lib/*.js"], "tasks": ["a", "b"]}, {"files": ["cap.py"], "tasks": ["c"]},
                {"files": ["bench/*"], "tasks": "none"}, {"files": ["SKILL.md"], "tasks": "*"}]}))
            (d / "lib").mkdir(); (d / "lib" / "x.js").write_text("x"); (d / "cap.py").write_text("x"); (d / "README.md").write_text("x")
            g("add", "-A"); g("commit", "-q", "-m", "c")
            sc = lambda: json.loads(run("affects", "--json", "base..HEAD", "--repo", t)[1])
            self.assertEqual(sc()["tasks"], ["a", "b", "c"])
            (d / "other.py").write_text("x"); g("add", "-A"); g("commit", "-q", "-m", "d")
            self.assertEqual(sc()["tasks"], "*")
            self.assertEqual(sc()["why"]["other.py"], "*")

    def test_old_names_are_unknown_commands(self):
        for old in ("scope", "sleep"):
            r = subprocess.run([sys.executable, str(FIUM), old, "--help"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 2, old)
            self.assertIn("invalid choice", r.stderr, old)


if __name__ == "__main__":
    unittest.main()
