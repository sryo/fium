import os, re, subprocess, sys, tempfile, unittest, json
from pathlib import Path

FIUM = Path(__file__).resolve().parent.parent / "fium"
# fium compare keeps runs under FIUM_HOME; the suite never writes to the real ~/.fium.
os.environ["FIUM_HOME"] = tempfile.mkdtemp()

GOALS = """# demo: goals

## What demo is for
Things.

## Never traded
- Nothing breaks.

## Goals, in priority order
1. **Fast.**

## How we know
| Goal | Metric | Where | Run |
|---|---|---|---|
| 1 | p50 per call | `bench/baseline.json` | `make bench` |

## Non-goals
- Everything else.
"""

README = """# demo

demo does one thing well.

## Install
```bash
make install
```

## Use
Run it.
"""


AGENTS = "# demo\n\n## Test\n```bash\nmake test\n```\nA change is done when `fium done` says so.\n"

def make(root, **over):
    files = {"AGENTS.md": AGENTS, "README.md": README, "GOALS.md": GOALS, "LICENSE": "x\n", ".gitignore": ".DS_Store\n"}
    files.update(over)
    for name, body in files.items():
        if body is None:
            continue
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    if "CLAUDE.md" not in over:
        os.symlink("AGENTS.md", root / "CLAUDE.md")
    (root / "test").mkdir(exist_ok=True)


def check(root, env=None):
    # --rules: a fixture's bench/checks run only in the tests about them.
    r = subprocess.run([sys.executable, str(FIUM), "check", "--rules", "--json", str(root)], capture_output=True, text=True,
                       env={**os.environ, **(env or {})})
    return r.returncode, json.loads(r.stdout)


def rules(findings, level=None):
    return {f["rule"] for f in findings if level is None or f["level"] == level}


class Check(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "demo"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_good_repo_passes(self):
        make(self.root)
        code, f = check(self.root)
        self.assertEqual(code, 0, f)
        self.assertEqual(f, [])

    def test_missing_files(self):
        make(self.root, **{"GOALS.md": None, "LICENSE": None, "README.md": None, ".gitignore": None})
        code, f = check(self.root)
        self.assertEqual(code, 1)
        self.assertEqual({x["file"] for x in f if x["rule"] == "F1"}, {"GOALS.md", "LICENSE", "README.md", ".gitignore"})

    def test_a_fix_names_only_files_that_exist(self):
        # The hint for a missing LICENSE sent a newcomer to templates/LICENSE, which fium never had.
        make(self.root, **{"AGENTS.md": None, "GOALS.md": None, "LICENSE": None, "README.md": None, ".gitignore": None})
        _, f = check(self.root)
        for x in f:
            for path in re.findall(r"templates/[\w.]+", x["fix"]):
                self.assertTrue((FIUM.parent / path).exists(), f"{x['file']}: {x['fix']}")
        fix = next(x["fix"] for x in f if x["file"] == "LICENSE")
        self.assertIn("your own", fix, "fium's licence is a default, never put on someone's repo unasked")
        self.assertIn("beside templates/", fix)

    def test_a_claude_md_that_isnt_there_is_called_missing(self):
        make(self.root)
        (self.root / "CLAUDE.md").unlink()
        _, f = check(self.root)
        hit = next(x for x in f if x["rule"] == "F2")
        self.assertEqual(hit["msg"], "missing")
        self.assertEqual(hit["fix"], "ln -s AGENTS.md CLAUDE.md", "nothing to move out of a file that isn't there")

    def test_gitignore_keeps_finder_files_out(self):
        make(self.root, **{".gitignore": "node_modules\n"})
        code, f = check(self.root)
        self.assertEqual(code, 1)
        hit = [x for x in f if x["rule"] == "F1"][0]
        self.assertEqual(hit["file"], ".gitignore")
        self.assertIn(".DS_Store", hit["fix"])

    def test_claude_must_be_symlink(self):
        make(self.root, **{"CLAUDE.md": "See [AGENTS.md](./AGENTS.md).\n"})
        code, f = check(self.root)
        self.assertEqual(code, 1)
        hit = [x for x in f if x["rule"] == "F2"][0]
        self.assertIn("ln -sf AGENTS.md CLAUDE.md", hit["fix"])

    def test_agent_md_singular(self):
        make(self.root, **{"AGENTS.md": None, "AGENT.md": "# x\n", "CLAUDE.md": "x"})
        _, f = check(self.root)
        hit = [x for x in f if x["rule"] == "F1"][0]
        self.assertIn("git mv AGENT.md AGENTS.md", hit["fix"])

    def test_docs_in_any_language_with_any_headings_pass(self):
        goals = """# demo: objetivos

## Para qué sirve demo
Cosas.

## Lo que nunca se cede
- Nada se rompe.

## Objetivos, en orden de prioridad
1. **Rápido.**
2. **Chico.**

## Cómo lo sabemos
| Objetivo | Métrica | Dónde | Correr |
|---|---|---|---|
| 1 | p50 por llamada | `bench/baseline.json` | `make bench` |
| 2 | pantallas | a ojo | a mano |

## Lo que no es
- Todo lo demás.
"""
        readme = "# demo\n\ndemo hace una cosa bien.\n\n## Instalar\nx\n\n## Usar\ny\n"
        agents = "# demo\n\n## Pruebas\n```bash\nmake test\n```\nUn cambio está listo cuando `fium done` lo dice.\n"
        make(self.root, **{"GOALS.md": goals, "README.md": readme, "AGENTS.md": agents})
        code, f = check(self.root)
        self.assertEqual((code, f), (0, []), "the template's headings are suggestions, not rules")
        for head in ("| Objetivo | Métrica | Dónde | Comando |", "| Ziel | Messgröße | Wo | Ausführen |"):
            (self.root / "GOALS.md").write_text(goals.replace("| Objetivo | Métrica | Dónde | Correr |", head))
            self.assertEqual(check(self.root)[1], [], head)
        (self.root / "GOALS.md").write_text(goals.replace("| 2 | pantallas | a ojo | a mano |\n", ""))
        self.assertTrue(any(x["rule"] == "G2" and "goal 2" in x["msg"] for x in check(self.root)[1]))

    def test_goals_without_a_metrics_table(self):
        make(self.root, **{"GOALS.md": "# demo: goals\n\n## Goals\n1. x\n"})
        code, f = check(self.root)
        self.assertEqual(code, 1)
        self.assertIn("G2", rules(f, "error"))

    def test_goals_with_no_numbered_goals_or_no_rows_fail(self):
        # A GOALS.md that promises nothing, or measures nothing, let a project pass with everything unbuilt.
        for goals, code in ((GOALS.replace("1. **Fast.**", "Fast."), "no_goals:"),
                            (GOALS.replace("| 1 | p50 per call | `bench/baseline.json` | `make bench` |\n", ""), "no_rows:"),
                            ("# demo: goals\n\nThings.\n", "no_goals:")):
            make(self.root, **{"GOALS.md": goals})
            code_, f = check(self.root)
            self.assertEqual(code_, 1, goals)
            hit = [x for x in f if x["rule"] == "G2" and x["level"] == "error" and x["msg"].startswith(code)]
            self.assertTrue(hit, (code, f))
            self.assertTrue(hit[0]["fix"], hit)
            (self.root / "CLAUDE.md").unlink()

    def test_metric_row_needs_where(self):
        make(self.root, **{"GOALS.md": GOALS.replace("| `bench/baseline.json` |", "|  |")})
        _, f = check(self.root)
        self.assertIn("G2", rules(f, "error"))

    def test_metric_row_says_how_done_runs_it(self):
        make(self.root)
        for goals, why in ((GOALS.replace(" Run |", "").replace("|---|---|---|---|", "|---|---|---|").replace(" `make bench` |", ""), "no Run column"),
                           (GOALS.replace("`make bench`", ""), "an empty Run cell")):
            (self.root / "GOALS.md").write_text(goals)
            _, f = check(self.root)
            self.assertTrue(any(x["rule"] == "G2" and x["level"] == "warn" and "Run" in x["msg"] for x in f),
                            f"fium done can't measure a row with {why}")
        for run in ("live: `du -sk data`", "by hand"):
            (self.root / "GOALS.md").write_text(GOALS.replace("`make bench`", run))
            self.assertNotIn("G2", rules(check(self.root)[1]), run)

    def test_a_run_cell_with_a_misspelt_kind_fails(self):
        # done reads a Run cell it doesn't know as by hand, so `lvie:` silently stopped measuring its row.
        make(self.root)
        for run, bad in (("lvie: `du -sk data`", True), ("live: du -sk data", True), ("Live: `x`", True),
                         ("live: `du -sk data`", False), ("costly: `x`", False), ("when src/*.py: `make bench`", False),
                         ("by hand: `x` and look", False), ("blocked: needs a port", False), ("manual: look at it", False)):
            (self.root / "GOALS.md").write_text(GOALS.replace("`make bench`", run))
            hits = [x for x in check(self.root)[1] if x["msg"].startswith("unknown_run_kind:")]
            self.assertEqual(bool(hits), bad, run)
            if bad:
                self.assertEqual(hits[0]["level"], "error")

    def test_following_the_fix_for_a_goal_without_a_row_leaves_no_finding(self):
        make(self.root, **{"GOALS.md": GOALS.replace("1. **Fast.**", "1. **Fast.**\n2. **Small.**")})
        fix = next(x["fix"] for x in check(self.root)[1] if "goal 2" in x["msg"])
        row = fix.removeprefix("add: ")
        (self.root / "GOALS.md").write_text(GOALS.replace("1. **Fast.**", "1. **Fast.**\n2. **Small.**")
                                            .replace("`make bench` |\n", "`make bench` |\n" + row + "\n"))
        self.assertEqual([x for x in check(self.root)[1] if x["rule"] == "G2"], [], row)

    def test_agents_says_to_judge_a_change_with_fium_done(self):
        make(self.root)
        plain = AGENTS.replace("A change is done when `fium done` says so.\n", "")
        (self.root / "AGENTS.md").write_text(plain)
        f = check(self.root)[1]
        self.assertTrue(any(x["rule"] == "K3" and "fium done" in x["msg"] for x in f),
                        "a project with goals tells its agents how to know a change is done")
        (self.root / "AGENTS.md").write_text(plain + "\n## Bench\nRun `fium compare base.json run.json --since main` with `bench.mjs --house x`.\n")
        f = check(self.root)[1]
        self.assertTrue(any(x["rule"] == "K3" and "--since" in x["msg"] for x in f), "the old way is named so it can go")
        (self.root / "AGENTS.md").write_text(plain + "\n## Bench\nA change is done when `fium done` says so.\n")
        self.assertNotIn("K3", rules(check(self.root)[1]))

    def test_readme_opener_names_what_it_does(self):
        make(self.root, **{"README.md": "# Demo\n\n`demo` is a thing.\n\n## Install\nx\n"})
        _, f = check(self.root)
        self.assertIn("R1", rules(f), "the opener starts with the plain name")
        (self.root / "README.md").write_text(README.replace("# demo", "# Demo"))
        self.assertNotIn("R1", rules(check(self.root)[1]), "a title in any case is just a title")

    def test_readme_needs_no_fixed_sections(self):
        make(self.root, **{"README.md": "# demo\n\ndemo does X.\n"})
        self.assertEqual(check(self.root), (0, []))

    def test_a_fix_that_touches_no_test_warns(self):
        make(self.root)
        g = lambda *a: subprocess.run(["git", "-C", str(self.root), *a], capture_output=True, check=True)
        g("init", "-q"); g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "start", "--allow-empty")
        def commit(msg, **files):
            for name, body in files.items():
                (self.root / name).parent.mkdir(parents=True, exist_ok=True)
                (self.root / name).write_text(body)
            g("add", "-A"); g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg)
        commit("Fix the parser on empty input", **{"parse.py": "x = 1\n"})
        commit("fix: tested", **{"parse.py": "x = 2\n", "test/test_parse.py": "pass\n"})
        commit("Fix a typo in the README", **{"README.md": README + "x\n"})
        commit("Add a prefix option", **{"parse.py": "x = 3\n"})
        _, f = check(self.root)
        hits = [x for x in f if x["rule"] == "W2"]
        self.assertEqual([h["level"] for h in hits], ["warn"], hits)
        self.assertIn("Fix the parser on empty input", hits[0]["msg"])
        self.assertIn("test that fails on the bug", hits[0]["fix"])

    def test_all_scans_git_repos(self):
        make(self.root)
        subprocess.run(["git", "init", "-q", str(self.root)])
        (Path(self.tmp.name) / "notarepo").mkdir()
        r = subprocess.run([sys.executable, str(FIUM), "check", "--json", "--all", self.tmp.name], capture_output=True, text=True)
        out = json.loads(r.stdout)
        self.assertEqual(list(out), ["demo"])

    def test_all_skips_hidden_folders_like_a_copy_fium_done_left(self):
        make(self.root)
        subprocess.run(["git", "init", "-q", str(self.root)])
        left = Path(self.tmp.name) / ".fium-done-demo-1-x"
        left.mkdir()
        make(left)
        subprocess.run(["git", "init", "-q", str(left)])
        run = lambda *cmd: json.loads(subprocess.run([sys.executable, str(FIUM), *cmd, "--json", self.tmp.name], capture_output=True, text=True).stdout)
        self.assertEqual(list(run("check", "--all")), ["demo"])
        self.assertEqual(run("survey")["repos"], 1)
        self.assertEqual(list(run("status")), ["demo"])

    def test_all_finds_repos_inside_a_folder_that_groups_them(self):
        # ~/Documents/achalapp/ holds an organization's repos; a repo's own insides are never searched.
        make(self.root)
        subprocess.run(["git", "init", "-q", str(self.root)])
        org = Path(self.tmp.name) / "org"
        for name in ("second", "third"):
            (org / name).mkdir(parents=True)
            make(org / name)
            subprocess.run(["git", "init", "-q", str(org / name)])
        inside = self.root / "nested"
        inside.mkdir()
        make(inside)
        subprocess.run(["git", "init", "-q", str(inside)])
        run = lambda *cmd: json.loads(subprocess.run([sys.executable, str(FIUM), *cmd, "--json", self.tmp.name], capture_output=True, text=True).stdout)
        self.assertEqual(sorted(run("check", "--all")), ["demo", "second", "third"])
        self.assertEqual(run("survey")["repos"], 3)
        self.assertEqual(sorted(run("status")), ["demo", "second", "third"])

    def test_all_runs_the_repos_checks_at_once(self):
        # Each repo's check waits for the other's flag: one at a time, the first gives up; at once, both pass.
        wait = "sh -c 'touch ../{me}.flag; for i in $(seq 100); do [ -f ../{other}.flag ] && exit 0; sleep 0.1; done; exit 1'\n"
        for me, other in (("demo", "second"), ("second", "demo")):
            root = Path(self.tmp.name) / me
            root.mkdir(exist_ok=True)
            make(root, **{"bench/checks": wait.format(me=me, other=other)})
            subprocess.run(["git", "init", "-q", str(root)])
        r = subprocess.run([sys.executable, str(FIUM), "check", "--json", "--all", self.tmp.name], capture_output=True, text=True)
        out = json.loads(r.stdout)
        self.assertEqual(list(out), ["demo", "second"], "in name order, whichever finishes first")
        self.assertFalse([x for fs in out.values() for x in fs if x["rule"] == "F4"], out)

    def test_own_checks_one_repo_without_its_siblings(self):
        make(self.root, **{"bench/checks": "touch ran\n"})
        other = self.root.parent / "other"
        make(other, **{"bench/checks": "touch ran\n"})
        r = subprocess.run([sys.executable, str(FIUM), "check", str(self.root)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.root / "ran").exists())
        self.assertFalse((other / "ran").exists())

    def test_all_runs_each_projects_own_checks(self):
        make(self.root, **{"bench/checks": "# doc budgets\ntrue\nsh -c 'echo over budget >&2; exit 1'\n"})
        subprocess.run(["git", "init", "-q", str(self.root)])
        r = subprocess.run([sys.executable, str(FIUM), "check", "--json", "--all", self.tmp.name], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        hits = [x for x in json.loads(r.stdout)["demo"] if x["rule"] == "F4"]
        self.assertEqual(len(hits), 1)
        self.assertIn("over budget", hits[0]["msg"])
        (self.root / "bench" / "checks").write_text("true\n")
        r = subprocess.run([sys.executable, str(FIUM), "check", "--json", "--all", self.tmp.name], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_all_with_rules_runs_no_projects_own_checks(self):
        make(self.root, **{"bench/checks": "touch ran\n"})
        subprocess.run(["git", "init", "-q", str(self.root)])
        r = subprocess.run([sys.executable, str(FIUM), "check", "--json", "--all", "--rules", self.tmp.name], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(list(json.loads(r.stdout)), ["demo"])
        self.assertFalse((self.root / "ran").exists())

    def test_rules_runs_no_bench_checks_in_one_repo_either(self):
        make(self.root, **{"bench/checks": "touch ran\nfalse\n"})
        r = subprocess.run([sys.executable, str(FIUM), "check", "--rules", str(self.root)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertFalse((self.root / "ran").exists())
        r = subprocess.run([sys.executable, str(FIUM), "check", str(self.root)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, "plain check runs the repo's own checks")
        self.assertTrue((self.root / "ran").exists())
        self.assertEqual(subprocess.run([sys.executable, str(FIUM), "check", "--own", str(self.root)], capture_output=True).returncode, 2,
                         "--own is gone: plain check already runs them")

    def test_a_check_with_globs_runs_only_when_the_change_touches_them(self):
        make(self.root, **{"bench/checks": "when src/*.py: sh -c 'echo transcripts lack the field >&2; exit 1'\n"})
        g = lambda *a: subprocess.run(["git", "-C", str(self.root), *a], capture_output=True, check=True)
        g("init", "-q", "-b", "main"); g("add", "-A"); g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "start")
        all_ = lambda: subprocess.run([sys.executable, str(FIUM), "check", "--json", "--all", self.tmp.name], capture_output=True, text=True)
        self.assertEqual(all_().returncode, 0, "nothing under src/ changed")
        (self.root / "src").mkdir()
        (self.root / "src" / "store.py").write_text("x = 1\n")
        r = all_()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("transcripts lack the field", r.stdout)

    def test_l5_a_browser_the_tests_drive_is_silenced_when_the_pages_make_sound(self):
        # WebKit without a window still talks and plays through the Mac's speakers; Playwright can't mute it.
        launch = "export const abrir = () => webkit.launch({ headless: true })\n"
        make(self.root, **{"public/pantalla.ts": "speechSynthesis.speak(u)\nconst a = new AudioContext()\n", "bench/util.ts": launch})
        _, f = check(self.root)
        l5 = [x for x in f if x["rule"] == "L5"]
        self.assertTrue(l5 and l5[0]["file"] == "bench/util.ts", f)
        self.assertIn("speechSynthesis", l5[0]["msg"])
        self.assertIn("AudioContext", l5[0]["msg"])
        mudo = "SpeechSynthesis.prototype.speak = () => {}\nAudioNode.prototype.connect = silent\n"
        (self.root / "bench/util.ts").write_text(launch + mudo)
        self.assertNotIn("L5", rules(check(self.root)[1]), "its pages start muted")
        (self.root / "public/pantalla.ts").write_text("document.title = 'x'\n")
        (self.root / "bench/util.ts").write_text(launch)
        self.assertNotIn("L5", rules(check(self.root)[1]), "pages that make no sound need nothing")

    def test_l5_a_projects_whole_suite_in_its_checks_runs_only_when_its_code_changes(self):
        # fium check --all runs every project's checks, so an ungated suite runs on any session's check.
        make(self.root, **{"bench/checks": "npm test\n"})
        self.assertIn("L5", rules(check(self.root)[1], "warn"))
        (self.root / "bench/checks").write_text("when src/* test/*: npm test\n")
        self.assertNotIn("L5", rules(check(self.root)[1]))

    def test_l5_a_test_never_plays_a_sound_on_the_mac(self):
        make(self.root, **{"test/t.sh": "afplay done.wav\n"})
        self.assertIn("L5", rules(check(self.root)[1], "error"))

    def test_every_goal_needs_a_row(self):
        make(self.root, **{"GOALS.md": GOALS.replace("1. **Fast.**", "1. **Fast.**\n2. **Small.**")})
        _, f = check(self.root)
        self.assertTrue(any(x["rule"] == "G2" and "goal 2" in x["msg"] for x in f))

    def test_a_logo_block_may_open_the_readme(self):
        logo = '<p align="center">\n  <picture>\n    <source srcset="d.svg">\n    <img src="l.svg" alt="demo">\n  </picture>\n</p>\n\n'
        make(self.root)
        for readme in (logo + README, logo + README.split("\n", 2)[2], "![demo](logo.png)\n\n" + README):
            (self.root / "README.md").write_text(readme)
            _, f = check(self.root)
            self.assertNotIn("R1", rules(f), readme)
        (self.root / "README.md").write_text(logo + "Some tagline.\n\n## Install\nx\n\n## Use\ny\n")
        self.assertNotIn("R1", rules(check(self.root)[1]))
        (self.root / "README.md").write_text(logo.replace('alt="demo"', 'alt="Logo"') + "Some tagline.\n\n## Install\nx\n\n## Use\ny\n")
        self.assertIn("R1", rules(check(self.root)[1]))

    def test_build_and_internals_sections_warn(self):
        make(self.root, **{"README.md": README + "\n## Development\nnpm run build\n\n## Architecture\nx\n"})
        code, f = check(self.root)
        self.assertEqual(code, 0)
        self.assertIn("R3", rules(f, "warn"))

    def test_findings_are_an_error_or_a_warn(self):
        levels = set(re.findall(r'finding\("[A-Z]\d+", "(\w+)"', (FIUM.parent / "check.py").read_text()))
        self.assertEqual(levels, {"error", "warn"})

    def test_s2_an_error_without_a_code_or_a_next_step_warns(self):
        tool = ('import sys\n'
                'if a:\n    sys.exit("something broke")\n'
                'if b:\n    sys.exit(f"no_config: no {name}.toml found; write it from demo.example.toml")\n'
                'if c:\n    raise SystemExit("bad_arg: missing")\n'
                'if d:\n    sys.exit(f"stale_run: rerun it: `demo bench`"\n             f" or pass --force")\n'
                'sys.exit(1)\n')
        make(self.root, **{"tool.py": tool, "web/app.js": 'console.error("bad input");\nconsole.error("bad_input: pass --in <file>");\n'
                           'throw new Error("caught inside, never seen by an agent");\n', "test/test_tool.py": 'sys.exit("whatever")\n'})
        code, f = check(self.root)
        self.assertEqual(code, 0, "precision is low, so it warns")
        hits = [x for x in f if x["rule"] == "S2"]
        self.assertEqual(len(hits), 1, "one finding per repo, so a big repo doesn't drown the rest")
        self.assertEqual(hits[0]["level"], "warn")
        self.assertIn("3 errors in 2 files", hits[0]["msg"], "tests and throws are left out")
        self.assertIn("tool.py:3", hits[0]["msg"], "the first one, by line")
        self.assertIn("something broke", hits[0]["msg"])
        self.assertIn("code", hits[0]["fix"])

    def test_g2_every_command_the_cli_or_readme_promises_is_measured_or_says_why_not(self):
        cli = ("#!/usr/bin/env python3\nimport argparse\nap = argparse.ArgumentParser(prog='demo')\nsub = ap.add_subparsers()\n"
               "sub.add_parser('run')\nsub.add_parser( \"stop\", help='stop it')\nsub.add_parser('serve')\nsub.add_parser('halt')\nap.parse_args()\n")
        readme = README.replace("## Use\nRun it.", "## Use\n```bash\ndemo run\n```\nThen `demo stop`, or `demo tidy` to clean up.")
        goals = GOALS.replace("`make bench` |", "`./demo run --bench` |\n| 1 | `demo serve` answers | manual | blocked: needs a port CI lacks |")
        make(self.root, **{"demo": cli, "README.md": readme, "GOALS.md": goals, "test/test_demo.py": 'run(["demo", "stop"])\n'})
        os.chmod(self.root / "demo", 0o755)
        code, f = check(self.root)
        hits = [x for x in f if x["rule"] == "G2"]
        self.assertEqual(len(hits), 1, hits)
        self.assertEqual(hits[0]["level"], "error", "a promise nothing measures fails the check")
        self.assertIn("demo stop", hits[0]["msg"], "a test no row runs measures nothing")
        self.assertIn("demo tidy", hits[0]["msg"], "the README's usage promises it too")
        self.assertIn("demo halt", hits[0]["msg"], "the CLI alone promises it")
        for ok in ("demo run", "demo serve"):
            self.assertNotIn(ok, hits[0]["msg"])
        self.assertIn("blocked:", hits[0]["fix"])
        (self.root / "GOALS.md").write_text(goals.replace("| 1 | p50", "| 1 | `demo stop` time, `demo tidy` | `x` | `make other` |\n| 1 | p50"))
        hit = next(x for x in check(self.root)[1] if x["rule"] == "G2")
        self.assertIn("demo stop", hit["msg"], "named in a Metric cell, run by nothing")
        goals = goals.replace("| 1 | `demo serve`", "| 1 | `demo halt` | manual | blocked: not built yet |\n| 1 | `demo serve`")
        (self.root / "GOALS.md").write_text(goals.replace("| 1 | `demo serve`", "| 1 | tests passing | `test/` | `python3 -m unittest discover -s test` |\n"
                                                                    "| 1 | `demo tidy` | manual | blocked: not built yet |\n| 1 | `demo serve`"))
        self.assertEqual([x for x in check(self.root)[1] if x["rule"] == "G2"], [], "a test a row runs counts")
        for test, invoked in (('self.assertIn("stop", out)\nx = {"stop": 1}\n', False), ('self.assertIn("stop", demo_out)\n', False),
                              ('call(demolish, "stop")\n', False), ('x = opts.get("stop")\n', False), ('sh("demo stop --now")\n', True),
                              ('out = run("stop", "--now")\n', True),
                              ('subprocess.run([sys.executable, str(DEMO), "stop"])\n', True)):
            (self.root / "test/test_demo.py").write_text(test)
            hits = [x for x in check(self.root)[1] if x["rule"] == "G2"]
            self.assertEqual(not hits, invoked, test)

    def test_g2_a_test_file_a_row_runs_by_its_path_counts(self):
        cli = "#!/bin/sh\n# usage: demo stop\ncase $1 in stop) ;; esac\n"
        readme = README.replace("## Use\nRun it.", "## Use\n```bash\n./demo stop\n```")
        goals = GOALS.replace("`make bench` |", "`make bench` |\n| 1 | demo against a stand-in | `test/` | `test/demo-other` |")
        make(self.root, **{"demo": cli, "README.md": readme, "GOALS.md": goals, "test/demo-stop": "#!/bin/sh\n# ./demo stop stops it\nok stop\n", "test/demo-other": "#!/bin/sh\ntrue\n"})
        self.assertIn("demo stop", next(x for x in check(self.root)[1] if x["rule"] == "G2")["msg"], "a test no row runs measures nothing")
        (self.root / "GOALS.md").write_text(goals.replace("`test/demo-other`", "`test/demo-other && test/demo-stop`"))
        self.assertEqual([x for x in check(self.root)[1] if x["rule"] == "G2"], [])

    def test_g2_fiums_own_commands_are_each_measured(self):
        _, f = check(ROOT)
        self.assertEqual([x for x in f if x["rule"] == "G2"], [])

    def test_s2_fiums_own_errors_say_what_to_do_next(self):
        _, f = check(ROOT)
        self.assertEqual([x for x in f if x["rule"] == "S2"], [])

    def test_check_all_leaves_the_repo_as_it_was(self):
        cli = "#!/usr/bin/env python3\nimport argparse, helper\nargparse.ArgumentParser().add_subparsers().add_parser('go')\n"
        make(self.root, **{"bench/checks": "true\n", "demo": cli, "helper.py": "x = 1\n"})
        os.chmod(self.root / "demo", 0o755)
        g = lambda *a: subprocess.run(["git", "-C", str(self.root), *a], capture_output=True, text=True, check=True).stdout
        g("init", "-q", "-b", "main"); g("add", "-A"); g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "start")
        before = g("rev-parse", "HEAD"), g("status", "--porcelain", "--ignored")
        env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
        subprocess.run([sys.executable, str(FIUM), "check", "--all", self.tmp.name], capture_output=True, env=env)
        self.assertEqual((g("rev-parse", "HEAD"), g("status", "--porcelain", "--ignored")), before)

    def test_check_reads_a_clis_subcommands_without_running_it(self):
        # check --all ran every repo's CLI with --help; a script that ignores --help does whatever it does.
        cli = "#!/bin/sh\n# argparse: sub.add_parser('go')\ntouch ran\n"
        make(self.root, **{"demo": cli, "GOALS.md": GOALS.replace("`make bench` |", "`make bench` |\n| 1 | `demo go` | manual | blocked: x |")})
        os.chmod(self.root / "demo", 0o755)
        code, f = check(self.root)
        self.assertFalse((self.root / "ran").exists())
        self.assertEqual((code, f), (0, []))
        (self.root / "GOALS.md").write_text(GOALS)
        self.assertIn("demo go", next(x["msg"] for x in check(self.root)[1] if x["rule"] == "G2"))

    def test_check_imports_only_what_it_runs(self):
        # Every command imported every module, so check paid for done, compare and learn.
        code = (f"import runpy, sys; sys.argv = ['fium', 'check', {str(self.root)!r}]\n"
                f"try: runpy.run_path({str(FIUM)!r}, run_name='__main__')\nexcept SystemExit: pass\n"
                "print(sorted({'done', 'compare', 'tries', 'learn', 'replycheck', 'repos', 'away'} & set(sys.modules)))")
        make(self.root)
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip().splitlines()[-1], "[]", r.stdout + r.stderr)

    def test_agents_md_needs_no_test_heading(self):
        make(self.root, **{"AGENTS.md": "# demo\n\n## Build\nmake\nA change is done when `fium done` says so.\n"})
        self.assertEqual(check(self.root), (0, []))

    def test_new_project_passes_check(self):
        r = subprocess.run([sys.executable, str(FIUM), "new", "zebra"], capture_output=True, text=True, cwd=self.tmp.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        root = Path(self.tmp.name) / "zebra"
        self.assertTrue((root / ".git").exists())
        self.assertEqual(os.readlink(root / "CLAUDE.md"), "AGENTS.md")
        self.assertTrue((root / "bench" / "baseline.json").exists())
        self.assertEqual((root / "LICENSE").read_text(), (FIUM.parent / "LICENSE").read_text())
        self.assertNotIn("NAME", (root / "README.md").read_text())
        self.assertFalse((root / "DESIGN.md").exists())
        self.assertIn(".DS_Store", (root / ".gitignore").read_text())
        code, f = check(root)
        self.assertEqual(rules(f, "error"), set())
        self.assertEqual(code, 0)
        again = subprocess.run([sys.executable, str(FIUM), "new", "zebra"], capture_output=True, text=True, cwd=self.tmp.name)
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("exists", again.stderr)

    def test_template_text_left_in_fails_once_the_project_has_a_commit(self):
        # A project kept the template's "DO THING" and "what is measured" lines and still passed with nothing built.
        r = subprocess.run([sys.executable, str(FIUM), "new", "zebra"], capture_output=True, text=True, cwd=self.tmp.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        root = Path(self.tmp.name) / "zebra"
        code, f = check(root)
        hits = [x for x in f if x["msg"].startswith("unfilled_template:")]
        self.assertEqual((code, {x["level"] for x in hits}), (0, {"warn"}), "a fresh fium new may still pass")
        self.assertEqual({x["file"] for x in hits}, {"GOALS.md", "README.md"})
        self.assertTrue(any("DO THING" in x["msg"] for x in hits), hits)
        self.assertTrue(any("what is measured" in x["msg"] for x in hits), hits)
        g = lambda *a: subprocess.run(["git", "-C", str(root), *a], capture_output=True, check=True)
        g("add", "-A"); g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "start")
        code, f = check(root)
        self.assertEqual(code, 1)
        self.assertEqual({x["level"] for x in f if x["msg"].startswith("unfilled_template:")}, {"error"})
        (root / "README.md").write_text("# zebra\n\nzebra stripes things.\n\n## Use\n```bash\nzebra go\n```\n")
        self.assertNotIn("README.md", {x["file"] for x in check(root)[1] if x["msg"].startswith("unfilled_template:")},
                         "headings it keeps are the project's own")

    def test_new_project_leaves_the_caps_to_the_owner(self):
        r = subprocess.run([sys.executable, str(FIUM), "new", "zebra"], capture_output=True, text=True, cwd=self.tmp.name)
        self.assertRegex(r.stdout, r"Caps:.*ask", "the template's Caps line is a default only the user may change (K5)")

    def test_new_project_tells_the_agent_the_codebase_is_its_own_to_shape(self):
        subprocess.run([sys.executable, str(FIUM), "new", "zebra"], capture_output=True, text=True, cwd=self.tmp.name)
        agents = (Path(self.tmp.name) / "zebra" / "AGENTS.md").read_text()
        self.assertIn("This codebase is yours to shape", agents, "without it an agent bolts onto the structure like a guest")
        self.assertIn("named as the next change", agents, "what's outside the change stays out of it (W3)")


ROOT = FIUM.parent


class Docs(unittest.TestCase):
    def test_every_cited_rule_id_exists(self):
        ids = set(re.findall(r"\*\*([A-Z]\d+)\b", (ROOT / "RULES.md").read_text()))
        for doc in ("SKILL.md", "across.md", "loop.md", "discover.md", "AGENTS.md", "README.md", "templates/GOALS.md", "templates/AGENTS.md"):
            cited = set(re.findall(r"\b([A-Z]\d+)\b", (ROOT / doc).read_text()))
            self.assertEqual(cited - ids, set(), doc)
        # Tests hold made-up ids as data (R1 a plan's result, K50 a chip); a citation is in parentheses or opens a comment.
        for test in (ROOT / "test").glob("*.py"):
            cited = set(re.findall(r"\(([A-Z]\d+)\)|#\s*([A-Z]\d+)\b", test.read_text()))
            self.assertEqual({c for pair in cited for c in pair if c} - ids, set(), test.name)

    def test_a_project_asked_for_is_done_only_when_every_readme_promise_is_built(self):
        # A promise the plan left out went unbuilt while fium done passed; done covers the README, not only the plan.
        rules = (ROOT / "RULES.md").read_text()
        w1, w3 = (re.search(rf"^- \*\*{w}\*\* .*$", rules, re.M)[0] for w in ("W1", "W3"))
        self.assertIn("an R for each README or GOALS promise asked for", w1)
        self.assertIn("every promise in README and GOALS", w3)
        new = (ROOT / "SKILL.md").read_text().split("## Start a new project")[1].split("## ")[0]
        self.assertIn("Build every promise README and GOALS make", new)

    def test_the_agent_answers_for_the_project_and_lands_what_the_user_called_done(self):
        # Projects made before the template said so had no such line; an agent asked "merge all" merged its own two
        # commits, then asked about the push and about a stale branch nobody else was going to settle.
        rules = (ROOT / "RULES.md").read_text()
        w5 = re.search(r"^- \*\*W5\*\* .*$", rules, re.M)[0]
        self.assertIn("The project is yours while you work in it", w5)
        self.assertIn("landing it is yours too", w5, "the user's done (K3) is the go-ahead for the commit, merge and push")
        self.assertIn("`fium done` exits 0", w5, "a clean verdict needs no second yes")
        self.assertIn("a loop or across run never pushes", w5)
        self.assertNotIn("Push only", (ROOT / "SKILL.md").read_text(), "who lands a change is said once, in W5")
        for doc in ("loop.md", "across.md"):
            self.assertRegex((ROOT / doc).read_text(), r"never push[^\n]*\(W5\)", doc)
        self.assertIn("every branch", w5)
        self.assertIn("merge it or discard it", w5, "a stale branch is settled, not reported")
        self.assertIn("without asking", w5)
        self.assertIn("Only the user decides", w5, "what stays theirs is listed, so owning isn't deciding done or deleting their data")
        self.assertIn("(W5)", (ROOT / "SKILL.md").read_text())

    def test_across_keeps_the_manager_out_of_its_sessions_work(self):
        sessions = (ROOT / "across.md").read_text().split("## 3. One session per repo")[1].split("\n## ")[0]
        self.assertIn("cheaper model than yours", sessions)
        self.assertIn("gets a follow-up", sessions)
        self.assertIn("Never do its work yourself", sessions)

    def test_one_rule_says_a_test_is_never_noticed(self):
        # Two rules said it, so an agent read two rules for one thing.
        rules = (ROOT / "RULES.md").read_text()
        self.assertNotRegex(rules, r"\*\*L3\b")
        l5 = re.search(r"^- \*\*L5 ✓\*\* .*$", rules, re.M)[0]
        for part in ("never noticed", "loft", "fium away", "silenced"):
            self.assertIn(part, l5)

    def test_when_globs_are_defined_in_one_rule(self):
        rules = (ROOT / "RULES.md").read_text()
        self.assertEqual(len(re.findall(r"touches a file a glob matches", rules)), 1)
        f4 = re.search(r"^- \*\*F4 ✓\*\* .*$", rules, re.M)[0]
        self.assertIn("touches a file a glob matches", f4)
        for rid in ("G2", "L5"):
            self.assertIn("F4", re.search(rf"^- \*\*{rid} ✓\*\* .*$", rules, re.M)[0], rid)

    def test_commit_before_measuring_is_only_compares_rule(self):
        # fium done measures a dirty tree, so a rule saying always commit first contradicted it.
        k2 = re.search(r"^- \*\*K2\*\* .*$", (ROOT / "RULES.md").read_text(), re.M)[0]
        self.assertTrue(k2.startswith("- **K2** `fium compare`"), k2)
        self.assertIn("fium done", k2)

    def test_done_is_defined_once_in_k3(self):
        # The Cost intro, K3, W3 and the skill each said what done is, a little differently.
        rules = (ROOT / "RULES.md").read_text()
        rule = lambda rid: re.search(rf"^- \*\*{rid}( ✓)?\*\* .*$", rules, re.M)[0]
        self.assertIn("`fium done` exiting 0", rule("K3"))
        self.assertNotRegex(rules.split("## Cost (K)")[1].split("- **K1**")[0], r"(?i)\bdone\b", "the Cost intro defines nothing")
        self.assertNotRegex(rule("W3"), r"\bDone is\b")
        self.assertIn("(K3)", rule("W3"))
        judge = (ROOT / "SKILL.md").read_text().split("## Judge a change")[1].split("\n## ")[0]
        self.assertNotIn("keeps it open too", judge, "what holds a change is listed in K3")

    def test_skill_gives_the_exact_fium_done_commands(self):
        # Agents read fium done --help about twice a change to find these forms.
        skill = (ROOT / "SKILL.md").read_text()
        for form in ('`fium done --start --expect "<R>" "<test cmd>"`', '`fium done --by-hand "<row words>" "<what you saw>"`',
                     "`fium done --costly`"):
            self.assertIn(form, skill)
        self.assertIn("one `--expect` per R", skill)
        self.assertIn("one `--by-hand` per row", skill)
        self.assertIn("once per tree", skill)
        self.assertIn("never pipe it through grep or tail", skill)

    def test_check_reports_exactly_the_ticked_rules(self):
        # A finding cites a rule that still exists, and a rule marked as checked has a check behind it.
        rules_md = (ROOT / "RULES.md").read_text()
        ticked = set(re.findall(r"^- \*\*([A-Z]\d+) ✓\*\*", rules_md, re.M))
        emitted = set(re.findall(r'finding\("([A-Z]\d+)"', (ROOT / "check.py").read_text()))
        emitted |= set(re.findall(r'\("([A-Z]\d+)", "[\w.]+"\)', (ROOT / "check.py").read_text()))
        self.assertEqual(emitted, ticked)

    def test_layout_names_every_top_level_entry_and_nothing_else(self):
        # Each file says what it's for in one place, and a moved or new one can't go unlisted.
        layout = re.search(r"^## Layout\n(.*?)(?=^## |\Z)", (ROOT / "AGENTS.md").read_text(), re.M | re.S)
        self.assertTrue(layout, "AGENTS.md has no ## Layout")
        listed = set(re.findall(r"^- `([^`/]+)/?`", layout.group(1), re.M))
        tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True).stdout.split()
        top = {f.split("/")[0] for f in tracked if (ROOT / f).exists()} - {"CLAUDE.md"}
        self.assertEqual(top - listed, set(), "tracked but not in ## Layout")
        self.assertEqual(listed - top, set(), "in ## Layout but not tracked")

    def test_help_describes_every_subcommand(self):
        out = subprocess.run([sys.executable, str(FIUM), "--help"], capture_output=True, text=True).stdout
        cmds = re.search(r"\{(.+?)\}", out).group(1).split(",")
        for c in cmds:
            self.assertRegex(out, rf"(?m)^\s+{c}\s+\S", c)

    def test_fiums_readme_says_why_before_how_and_its_steps_go_around_a_loop(self):
        readme, goals = (ROOT / "README.md").read_text(), (ROOT / "GOALS.md").read_text()
        self.assertLess(readme.index("| Without fium | With fium |"), readme.index("## Install"))
        use = readme[readme.index("## Use"):]
        self.assertEqual(re.findall(r"^- \*\*(\w+)\.\*\*", use, re.M), ["Start", "Finish", "Learn", "Improve", "Discover"])
        self.assertIn("Start something and finish it", goals)
        self.assertIn("never because it feels done", goals)
        self.assertNotIn("sryo project", goals, "fium is for your projects, as the README says")

    def test_the_loop_runs_until_a_stop_with_no_budget_unless_the_user_sets_one(self):
        loop = (ROOT / "loop.md").read_text()
        self.assertNotIn("3M tokens", loop)
        self.assertNotIn("2 hours", loop)
        self.assertIn("only if the user wants one", loop)

    def test_skill_docs_call_fium_the_way_install_puts_it(self):
        install = re.search(r"^## Install\n(.*?)(?=^## )", (ROOT / "README.md").read_text(), re.M | re.S).group(1)
        self.assertIn("https://raw.githubusercontent.com/sryo/fium/main/install.sh | bash", install, "Install is install.sh's one-liner")
        self.assertIn('link "$FIUM_DIR/fium" "$bin_dir/fium"', (ROOT / "install.sh").read_text(),
                      "install.sh puts fium on PATH, so bare `fium` runs anywhere")
        for doc in ("README.md", "SKILL.md", "loop.md", "across.md", "discover.md"):
            calls = re.sub(r"(?m)^ln -sfn .*\n", "", (ROOT / doc).read_text())
            self.assertNotIn("fium/fium", calls, f"{doc} calls fium by path; one spelling, the one Install sets up")

    def test_readme_names_learning_and_the_skill_names_what_the_user_sets(self):
        use = re.search(r"^## Use\n(.*)", (ROOT / "README.md").read_text(), re.M | re.S).group(1)
        self.assertIn("learn", use, "learning from past sessions is a flow you'd ask for")
        self.assertIn("Caps:", (ROOT / "SKILL.md").read_text(), "only the user writes how firm each number is (K5), so the agent must ask")

    def test_skill_names_every_bench_file_and_learn_subcommand(self):
        skill = (ROOT / "SKILL.md").read_text()
        files = set(re.findall(r"`bench/([\w.-]+)`", (ROOT / "RULES.md").read_text())) | {"learn.json"}
        for f in files:
            self.assertRegex(skill, rf"`[^`]*\b{re.escape(f)}`", f"bench/{f} is set up per project, so the skill lists it")
        sys.path.insert(0, str(ROOT)); import learn
        subs = next(x for x in learn.parser()._actions if x.choices).choices
        for s in subs:
            self.assertRegex(skill, rf"`[^`]*\b{s}`", f"fium learn {s}")

    def test_discover_briefs_each_user_with_only_what_they_have_and_keeps_what_reproduces(self):
        # A persona study told every user what to probe, so three agreeing was one brief; one logged a dead
        # feature as working, minutes and scores were invented, and a rerun rewrote the story with no row to compare.
        doc = (ROOT / "discover.md").read_text()
        self.assertIn("only what that user starts with", doc)
        self.assertIn("never a list of things to probe", doc)
        self.assertIn("gives up", doc, "a user who quits is a result, with the step")
        self.assertIn("No minutes, scores or feelings", doc)
        self.assertIn("Re-run every finding yourself", doc)
        self.assertIn("~/.fium/discover/<repo>/findings.jsonl", doc, "verbatim output carries home paths, so rows stay out of git")
        self.assertIn("fixed or still there", doc)
        self.assertIn("Never inside a run", doc)
        self.assertRegex((ROOT / "SKILL.md").read_text(), r"(?m)^## Discover\n.*`discover\.md`")

    def test_goals_name_their_users_by_where_they_come_from(self):
        parts = ("comes from", "job", "starts with", "gives up when")
        template = (ROOT / "templates/GOALS.md").read_text()
        for part in parts:
            self.assertIn(part, template)
        users = re.findall(r"(?m)^- .*comes from.*$", (ROOT / "GOALS.md").read_text())
        self.assertEqual(len(users), 3, "fium's own users")
        for u in users:
            for part in parts:
                self.assertIn(part, u)
            self.assertIn("(guessed)", u, "a user nobody has seen yet is a guess")


if __name__ == "__main__":
    unittest.main()
