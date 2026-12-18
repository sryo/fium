import json, unittest
import os, tempfile
from replycheck import found, quoted, turn_text, verdict
import replycheck


def landed_unheard(*a):
    # What the verdict a landing went in on said, or None.
    v = replycheck.landed_unheard(*a)
    return v and quoted(v)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IDS = {"P1", "L3", "W4", "W7", "K5", "G2"}


def entry(role, *blocks):
    return json.dumps({"type": role, "message": {"role": role, "content": list(blocks)}})


def text(s):
    return {"type": "text", "text": s}


class ReplyCheck(unittest.TestCase):
    # W4: a reply never carries a rule's id, a goal's number or a cap's level.
    def test_a_rule_id_is_found(self):
        self.assertEqual(found("52144cf: rules L3 and W7, fium away", IDS), ["L3", "W7"])

    def test_a_goal_number_and_a_cap_level_are_found(self):
        self.assertEqual(found("Goal 2 moved; quality=hard held and time is ask+10%", IDS), ["Goal 2", "quality=hard", "ask+10%"])

    def test_plain_words_pass(self):
        self.assertEqual(found("The windows-run-as-visible goal held; the time cap lets it move 10%. Asked hard questions, all free.", IDS), [])

    def test_ids_inside_other_words_and_plan_results_pass(self):
        self.assertEqual(found("R1 and R2 are green; see WL3X and the K50 chip", IDS), [])

    def test_fenced_code_is_skipped_inline_code_is_not(self):
        self.assertEqual(found("ran:\n```\n✔ K5: up wakes the display\n```\nand `W4` says so", IDS), ["W4"])

    def test_turn_text_is_what_the_assistant_wrote_since_the_user_last_spoke(self):
        lines = [
            entry("assistant", text("old L3")),
            entry("user", text("go on")),
            entry("assistant", text("first"), {"type": "tool_use", "name": "Bash", "input": {}}),
            entry("user", {"type": "tool_result", "content": "W7 in a tool result"}),
            "not json",
            entry("assistant", text("last")),
        ]
        self.assertEqual(turn_text(lines), "first\nlast")

    def test_a_hit_blocks_once_and_says_how_to_fix_it(self):
        v = verdict({"last_assistant_message": "rule W4 applies", "cwd": ROOT}, IDS)
        self.assertEqual(v["decision"], "block")
        self.assertIn("W4", v["reason"])
        self.assertIn("by what it says", v["reason"])
        self.assertIsNone(verdict({"last_assistant_message": "rule W4 applies", "stop_hook_active": True}, IDS))
        self.assertIsNone(verdict({"last_assistant_message": "the rule about telling things in your words applies"}, IDS))

    def test_a_reply_that_leaves_a_bug_unfixed_is_sent_back_once(self):
        for said in ("The install race: found on the way, not fixed.", "I didn't fix the crash on empty input.", "One known bug remains.",
                     "Queda un bug sin arreglar en el parser.", "El error de la fecha no lo arreglé."):
            v = verdict({"last_assistant_message": said, "cwd": ROOT}, IDS)
            self.assertEqual(v and v["decision"], "block", said)
            self.assertIn('fium done --bug "<what>" "<test>"', v["reason"])
            self.assertIsNone(verdict({"last_assistant_message": said, "cwd": ROOT, "stop_hook_active": True}, IDS))
        for said in ("Columns are not fixed width.", "Fixed the crash on empty input.", "No bugs found.", "Arreglé el error de la fecha."):
            self.assertIsNone(verdict({"last_assistant_message": said, "cwd": ROOT}, IDS), said)
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(os.path.join(t, ".git"))
            self.assertIsNone(verdict({"last_assistant_message": "One known bug remains.", "cwd": t}, IDS, lambda: []), "only where fium is in use")

    def test_a_bug_left_unfixed_is_sent_back_only_from_a_turn_that_worked(self):
        for said in ("It has not yet been fixed.", "I was unable to fix the encoding bug.", "I left it for a follow-up.", "No pude arreglar el timeout.",
                     "El bug de la fecha queda pendiente."):
            self.assertIsNotNone(verdict({"last_assistant_message": said, "cwd": ROOT}, IDS), said)
        for said in ("All known bugs are fixed.", "No known issues remain."):
            self.assertIsNone(verdict({"last_assistant_message": said, "cwd": ROOT}, IDS), said)
        v = verdict({"last_assistant_message": "Rule W4 applies. The race is not fixed.", "cwd": ROOT}, IDS)
        self.assertIn("W4", v["reason"]); self.assertIn("not fixed", v["reason"])
        with tempfile.TemporaryDirectory() as t:
            t = os.path.realpath(t)
            os.makedirs(os.path.join(t, ".git"))
            with open(os.path.join(t, "AGENTS.md"), "w") as out:
                out.write("# shop\nA change is done when `fium done` says so.\n")
            f = os.path.join(t, "s.jsonl")
            def turn(*did):
                with open(f, "w") as out:
                    out.write("\n".join([entry("user", text("is it fixed?")), *did]) + "\n")
                return {"last_assistant_message": "No, it isn't fixed yet.", "cwd": t, "transcript_path": f}
            self.assertIsNone(verdict(turn(), IDS, lambda: []), "answering a question leaves nothing")
            edited = entry("assistant", {"type": "tool_use", "id": "e", "name": "Edit", "input": {"file_path": os.path.join(t, "a.py")}})
            self.assertIsNotNone(verdict(turn(edited, res("e", "ok")), IDS, lambda: []))
            recorded = turn(use("b", 'fium done --bug "crash" "false"'), res("b", "held until fixed"))
            v = verdict({**recorded, "last_assistant_message": "I recorded a crash for another day."}, IDS, lambda: ["crash"])
            self.assertEqual(v and v.get("decision"), "block", "a turn that recorded a bug owes its fix")

    def test_ids_are_checked_only_where_fium_is_in_use(self):
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(os.path.join(t, ".git"))
            hook = {"last_assistant_message": "The C1 level and the F1 test pass.", "cwd": t}
            self.assertIsNone(verdict(hook, IDS | {"C1", "F1"}, lambda: []), "another project's C1 and F1 are its own")
            f = os.path.join(t, "s.jsonl")
            with open(f, "w") as out:
                out.write("\n".join([entry("user", text("check it")), use("c", "fium check ."), res("c", "0 errors")]) + "\n")
            self.assertIn("C1", verdict({**hook, "transcript_path": f}, IDS | {"C1", "F1"}, lambda: [])["reason"], "the turn ran fium")
            os.unlink(f)
            with open(os.path.join(t, "AGENTS.md"), "w") as out:
                out.write("# shop\nA change is done when `fium done` says so.\n")
            self.assertIn("C1", verdict(hook, IDS | {"C1", "F1"}, lambda: [])["reason"], "the project follows fium")


def use(i, cmd):
    return entry("assistant", {"type": "tool_use", "id": i, "name": "Bash", "input": {"command": cmd}})


def res(i, out):
    return entry("user", {"type": "tool_result", "tool_use_id": i, "content": out})


def at(minute):
    return "2026-12-15T10:%02d:00.000Z" % minute


def timed(line, minute, cwd=None):
    row = json.loads(line)
    row["timestamp"] = at(minute)
    if cwd:
        row["cwd"] = cwd
    return json.dumps(row)


def saved_at(minute, code=3, said=("loc got worse past its margin. Simplify it, or the user lets it pass.",)):
    return {"code": code, "said": list(said), "at": "2026-12-15T10:%02d:30+00:00" % minute, "unmet": [], "base": "b"}


class SavedVerdict(unittest.TestCase):
    # A landing is judged on the verdict fium done saved for its checkout, never on what the agent piped out of it.
    @staticmethod
    def turn(self=None, out="46:loc_propias", cmd="git push", cwd="/r"):
        return [timed(entry("user", text("ship it")), 0), timed(use("d", "fium done | grep -n loc"), 1, cwd), timed(res("d", out), 1),
                timed(use("p", cmd), 2, cwd), timed(res("p", ""), 2)]

    def test_a_landing_on_a_not_done_verdict_quotes_the_saved_lines(self):
        said = landed_unheard(self.turn(), lambda repo: saved_at(1))
        self.assertEqual(said, "loc got worse past its margin. Simplify it, or the user lets it pass.")

    def test_a_verdict_from_before_the_user_spoke_or_after_the_landing_or_that_passes_lets_it_land(self):
        self.assertIsNone(landed_unheard(self.turn(), lambda repo: {**saved_at(0), "at": "2026-12-15T09:59:00+00:00"}), "the user spoke after it")
        self.assertIsNone(landed_unheard(self.turn(), lambda repo: saved_at(3)), "saved after the landing")
        self.assertIsNone(landed_unheard(self.turn(), lambda repo: saved_at(1, code=0)))
        self.assertIsNone(landed_unheard(self.turn(), lambda repo: saved_at(1, code=None)), "fium done --start saves no verdict")
        self.assertIsNone(landed_unheard(self.turn(), lambda repo: None))

    def test_a_rerun_after_the_landing_still_shows_the_verdict_it_landed_on(self):
        # fium done keeps a checkout's earlier verdicts under past, newest first.
        rerun = {**saved_at(3), "past": [saved_at(1)]}
        self.assertIn("got worse", landed_unheard(self.turn(), lambda repo: rerun))
        self.assertIsNone(landed_unheard(self.turn(), lambda repo: {**saved_at(3), "past": [saved_at(1, code=0)]}), "it could merge then")

    def test_the_repo_is_where_the_landing_runs(self):
        with tempfile.TemporaryDirectory() as t:
            t = os.path.realpath(t)
            for d in ("a/.git", "b/.git", "a/sub"):
                os.makedirs(os.path.join(t, d))
            for cmd, want in (("git push", "a"), ("cd ../b && git push", "b"), ("git -C %s/b push" % t, "b"),
                              ("cd sub; git push", "a"), ("cd /nowhere && cd %s/b && git merge -q x" % t, "b")):
                asked = []
                landed_unheard(self.turn(cmd=cmd, cwd=os.path.join(t, "a")), lambda repo: asked.append(str(repo)))
                self.assertEqual(asked, [os.path.join(t, want)], cmd)

    def test_a_fium_done_still_running_in_the_background_holds_the_check_until_it_reports(self):
        start = timed(entry("assistant", {"type": "tool_use", "id": "bg", "name": "Bash", "input": {"command": "fium done", "run_in_background": True}}), 1)
        turn = [timed(entry("user", text("ship it")), 0), start, timed(res("bg", "Command running in background with ID: b1."), 1),
                timed(use("p", "git push"), 2), timed(res("p", ""), 2)]
        saved = lambda repo: saved_at(1)
        self.assertIsNone(landed_unheard(turn, saved), "its verdict isn't in yet")
        told = {"type": "attachment", "timestamp": at(3), "attachment": {"type": "queued_command", "prompt":
                "<task-notification>\n<task-id>b1</task-id>\n<tool-use-id>bg</tool-use-id>\n<status>completed</status>\n</task-notification>"}}
        self.assertIn("got worse", landed_unheard(turn + [json.dumps(told)], saved))

    def test_the_user_speaking_while_a_tool_runs_lets_an_earlier_landing_stand(self):
        queued = {"type": "attachment", "timestamp": at(4), "attachment": {"type": "queued_command", "prompt": "fine, leave it pushed"}}
        tail = [timed(use("t", "npm test"), 3), json.dumps(queued), timed(res("t", "ok"), 5)]
        self.assertIsNone(landed_unheard(SavedVerdict.turn() + tail, lambda repo: saved_at(1)), "the user spoke after the landing")
        self.assertIsNone(landed_unheard(SavedVerdict.turn(out=NOT_DONE) + tail), "replayed from the output too")

    def test_a_fium_done_the_harness_moved_to_the_background_holds_the_check_too(self):
        turn = [timed(entry("user", text("ship it")), 0), timed(use("bg", "fium done"), 1),
                timed(res("bg", "Command did not complete within its 120s timeout and was moved to the background (ID: b2)."), 3),
                timed(use("p", "git push"), 4), timed(res("p", ""), 4)]
        self.assertIsNone(landed_unheard(turn, lambda repo: saved_at(1)))
        told = {"type": "attachment", "timestamp": at(5), "attachment": {"type": "queued_command", "prompt":
                "<task-notification>\n<task-id>b2</task-id>\n<tool-use-id>bg</tool-use-id>\n<status>completed</status>\n</task-notification>"}}
        self.assertIn("got worse", landed_unheard(turn + [json.dumps(told)], lambda repo: saved_at(1)))

    def test_an_open_contract_waits_for_a_fium_done_running_in_the_background(self):
        f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        f.write("\n".join([entry("user", text("go")), entry("assistant", {"type": "tool_use", "id": "e", "name": "Edit", "input": {}}), res("e", "ok"),
                           use("bg", "fium done"), res("bg", "Command was moved to the background (ID: b3) after running for 180s.")]) + "\n")
        f.close()
        self.addCleanup(os.unlink, f.name)
        self.assertIsNone(verdict({"transcript_path": f.name, "cwd": ROOT, "last_assistant_message": "Waiting on fium done."}, IDS, lambda: ["e2e passes"]))

    def test_the_same_saved_verdict_is_sent_back_once(self):
        with tempfile.TemporaryDirectory() as t:
            f = os.path.join(t, "s.jsonl")
            hook = {"transcript_path": f, "last_assistant_message": "Pushed.", "cwd": "/r"}
            saved = lambda repo: saved_at(1)
            with open(f, "w") as out:
                out.write("\n".join(SavedVerdict.turn()) + "\n")
            reason = verdict(hook, IDS, lambda: [], saved)["reason"]
            feedback = {"type": "user", "isMeta": True, "timestamp": at(3), "message": {"role": "user", "content": "Stop hook feedback:\n" + reason}}
            with open(f, "a") as out:
                out.write(json.dumps(feedback) + "\n" + timed(entry("assistant", text("It isn't done: loc grew.")), 4) + "\n")
            self.assertIsNone(verdict(hook, IDS, lambda: [], saved), "already sent back")
            self.assertIn("got worse", verdict(hook, IDS, lambda: [], lambda repo: {**saved_at(1), "at": "2026-12-15T10:01:45+00:00"})["reason"], "another verdict is news")


EDIT = entry("assistant", {"type": "tool_use", "id": "e", "name": "Edit", "input": {"file_path": "p.py"}})
NOT_DONE = "bundle_kb, loc got worse past its margin. Simplify it, or the user lets it pass."


class Landing(unittest.TestCase):
    # W3/K3: a change lands only once fium done says it can merge, or the user says it can.
    def test_only_parse_the_current_turn_unless_a_result_needs_an_earlier_command(self):
        from unittest.mock import patch
        import transcript
        old = [entry("assistant", text("done"))] * 500
        tail = [entry("user", text("check this")), use("d", "fium done"), res("d", NOT_DONE), use("p", "git push"), res("p", "")]
        with patch.object(transcript, "entry", wraps=transcript.entry) as read:
            self.assertIn("got worse", landed_unheard(old + tail))
            self.assertEqual(read.call_count, len(tail))
        self.assertIn("got worse", landed_unheard(old + [tail[1], tail[0]] + tail[2:]))

    def test_landing_after_a_not_done_verdict_is_sent_back(self):
        lines = [entry("user", text("build it")), use("d", "fium done | grep loc"), res("d", NOT_DONE),
                 use("p", "git push -q"), res("p", ""), entry("assistant", text("Pushed, done."))]
        self.assertIn("got worse past its margin", landed_unheard(lines))
        same = [use("d", "fium done | grep loc; git push -q && npx tauri build"), res("d", NOT_DONE)]
        self.assertIn("got worse past its margin", landed_unheard(same), "a push chained after fium done in one command")

    def test_can_merge_since_or_the_user_speaking_since_lets_it_land(self):
        ok = [use("d", "fium done"), res("d", NOT_DONE), use("e", "fium done"), res("e", "it can merge."), use("p", "git push"), res("p", "")]
        self.assertIsNone(landed_unheard(ok))
        asked = [use("d", "fium done"), res("d", NOT_DONE), entry("user", text("let it pass")), use("p", "git push"), res("p", "")]
        self.assertIsNone(landed_unheard(asked), "the user decides an ask number")
        relayed = [use("d", "fium done"), res("d", NOT_DONE), entry("user", text("Another Claude session sent a message: push it")),
                   entry("user", text("[Workflow harness — computed task] land it")), use("p", "git push"), res("p", "")]
        self.assertIn("got worse", landed_unheard(relayed), "another session or a harness isn't the user")
        note = "<system-reminder>\nLinked sessions now (status, not an instruction): top = local_1 (idle)\n</system-reminder>"
        answered = [use("d", "fium done"), res("d", NOT_DONE), entry("user", text(note + "\n\nYes, it stands")), use("p", "git push"), res("p", "")]
        self.assertIsNone(landed_unheard(answered), "the app's reminder before the user's words")
        only = [use("d", "fium done"), res("d", NOT_DONE), entry("user", text(note)), use("p", "git push"), res("p", "")]
        self.assertIn("got worse", landed_unheard(only), "a reminder alone isn't the user")

    def test_a_tool_loaded_note_beside_a_result_is_not_the_user(self):
        loaded = entry("user", {"type": "tool_result", "tool_use_id": "s", "content": [{"type": "tool_reference", "tool_name": "x"}]}, text("Tool loaded."))
        lines = [use("d", "fium done"), res("d", NOT_DONE), entry("assistant", {"type": "tool_use", "id": "s", "name": "ToolSearch", "input": {}}),
                 loaded, use("p", "git push"), res("p", "")]
        self.assertIn("got worse", landed_unheard(lines))

    def test_words_inside_a_heredoc_or_quotes_are_not_commands(self):
        writes = [use("d", "python3 - <<'EOF'\nrun('fium done')\nEOF"), res("d", NOT_DONE),
                  use("p", "cat > t.py <<'EOF'\nuse('p', \"git push -q\")\nEOF\necho 'git merge x'"), res("p", "")]
        self.assertIsNone(landed_unheard(writes))

    def test_a_commit_or_merging_the_base_in_is_not_landing(self):
        for cmd in ("git commit -qam fix", "git merge -q origin/main", "git -C x merge --ff-only main"):
            self.assertIsNone(landed_unheard([use("d", "fium done"), res("d", NOT_DONE), use("c", cmd), res("c", "")]), cmd)
        for cmd in ("git merge -q feature", "gh pr merge 12 --squash", "git -C ~/x push"):
            self.assertIsNotNone(landed_unheard([use("d", "fium done"), res("d", NOT_DONE), use("c", cmd), res("c", "")]), cmd)

    def test_landings_inside_a_shell_with_git_config_or_through_an_mcp_merge(self):
        ran = lambda *last: landed_unheard([use("d", "fium done"), res("d", NOT_DONE), *last])
        for cmd in ('sh -c "cd x && git push"', "bash -c 'git push origin fix'", 'zsh -c "git merge feature"',
                    "git -c core.sshCommand=ssh push", "git -c 'user.name=x' -C ~/x merge -q fix"):
            self.assertIsNotNone(ran(use("c", cmd), res("c", "")), cmd)
        for cmd in ('sh -c "git commit -qam x"', "bash -c 'git merge origin/main'"):
            self.assertIsNone(ran(use("c", cmd), res("c", "")), cmd)
        mcp = lambda name, inp: [entry("assistant", {"type": "tool_use", "id": "m", "name": name, "input": inp}),
                                 res("m", "ok")]
        self.assertIsNotNone(ran(*mcp("mcp__ccd_pr__set_auto_merge", {"enabled": True})))
        self.assertIsNotNone(ran(*mcp("mcp__github__merge", {"pull_number": 3})))
        self.assertIsNone(ran(*mcp("mcp__ccd_pr__set_auto_merge", {"enabled": False})), "turning auto-merge off lands nothing")
        self.assertIsNone(ran(*mcp("mcp__ccd_pr__get_status", {})))

    def test_a_turn_that_stops_with_the_contract_unmet_is_sent_back_question_or_not(self):
        left = lambda: ["empty input parses"]
        hook = self.contract_turn(EDIT, res("e", "ok"))
        for said in ("All set.", "Which parser should handle it?"):
            v = verdict({**hook, "last_assistant_message": said}, IDS, left)
            self.assertEqual(v["decision"], "block", said)
            self.assertIn("empty input parses", v["reason"])
            self.assertIn("Keep going", v["reason"])
            self.assertIn('fium done --needs "<result>" "<what>"', v["reason"], "how a question only the user can answer ends the turn")
        self.assertIsNone(verdict({**hook, "last_assistant_message": "All set."}, IDS, lambda: []))

    def test_stopping_again_is_sent_back_until_nothing_more_gets_done(self):
        left = lambda: ["empty input parses"]
        edit = [EDIT, res("e", "ok")]
        stop = lambda *calls: verdict({**self.contract_turn(*calls), "last_assistant_message": "Done.", "stop_hook_active": True}, IDS, left)
        back = entry("user", text("Stop hook feedback:\n" + verdict({**self.contract_turn(*edit), "last_assistant_message": "Done."}, IDS, left)["reason"]))
        self.assertEqual(stop(*edit, back)["decision"], "block", "a second stop isn't a way out")
        self.assertEqual(stop(*edit, back, back, *edit)["decision"], "block", "it's still working on it")
        let = stop(*edit, back, back)
        self.assertNotIn("decision", let, "sent back twice with nothing done between: it can't go on")
        self.assertIn("empty input parses", let["systemMessage"], "the user is told what isn't done")
        self.assertNotIn("decision", stop(*([back] + edit) * 5), "never forever")

    def test_a_turn_waiting_on_background_work_isnt_sent_back(self):
        left = lambda: ["empty input parses"]
        agent = [entry("assistant", {"type": "tool_use", "id": "a", "name": "Agent", "input": {}}), res("a", "Async agent launched successfully. (This tool")]
        for calls in (agent, [use("a", "npm test"), res("a", "Command running in background with ID: b1. Output")],
                      [use("a", "npm test"), res("a", "Command did not complete within its 120s timeout and was moved to the background")],
                      [entry("assistant", {"type": "tool_use", "id": "a", "name": "Workflow", "input": {}}), res("a", "Workflow launched in background. Task ID: w1")]):
            hook = self.contract_turn(EDIT, res("e", "ok"), *calls)
            self.assertIsNone(verdict({**hook, "last_assistant_message": "Waiting on it."}, IDS, left), calls)
        over = entry("user", text("<task-notification>\n<tool-use-id>a</tool-use-id>\n</task-notification>"))
        self.assertIsNotNone(verdict({**self.contract_turn(EDIT, res("e", "ok"), *agent, over), "last_assistant_message": "All set."}, IDS, left), "it reported")

    def test_background_work_from_before_the_user_spoke_counts_and_a_server_doesnt(self):
        left = lambda: ["empty input parses"]
        bg = lambda cmd: [entry("assistant", {"type": "tool_use", "id": "a", "name": "Bash", "input": {"command": cmd, "run_in_background": True}}),
                          res("a", "Command running in background with ID: b1. Output")]
        turn = lambda cmd: {**self.contract_turn(*bg(cmd), entry("user", text("also tidy it")), EDIT, res("e", "ok")), "last_assistant_message": "Waiting."}
        self.assertIsNone(verdict(turn("fium done"), IDS, left))
        self.assertIsNotNone(verdict(turn("npm run dev"), IDS, left), "a server never finishes")

    def test_work_in_another_repo_isnt_this_changes(self):
        left = lambda: ["empty input parses"]
        away = entry("assistant", {"type": "tool_use", "id": "e", "name": "Edit", "input": {"file_path": "/elsewhere/x.py"}})
        for call in (away, use("e", "cd /elsewhere && git commit -qam x"), use("e", "git -C /elsewhere commit -qam x")):
            self.assertIsNone(verdict({**self.contract_turn(call, res("e", "ok")), "last_assistant_message": "Done there."}, IDS, left), call)

    def test_what_fium_done_saved_is_held_only_for_the_session_and_tree_it_judged(self):
        import subprocess
        from pathlib import Path
        from unittest.mock import patch
        import compare
        from done import save_verdict, tree_key
        with tempfile.TemporaryDirectory() as t, patch.object(compare, "RUNS", Path(t, "runs")), \
                patch.dict(os.environ, {"FIUM_HOME": t, "CLAUDE_CODE_SESSION_ID": "s1"}):
            repo = Path(os.path.realpath(t), "shop")
            git = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.email=a@b", "-c", "user.name=a", *a], capture_output=True, text=True, check=True).stdout.strip()
            subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
            git("commit", "-q", "--allow-empty", "-m", "x")
            sha = git("rev-parse", "HEAD")
            save_verdict(repo, 1, [], unmet=["pays"], base=sha, key=tree_key(repo), broke=["e2e"])
            self.assertEqual(replycheck.open_items(str(repo), "s1"), ["pays", "e2e (broke or crossed a limit)"])
            self.assertEqual(replycheck.open_items(str(repo), "s2"), [], "another session's work isn't this one's")
            (repo / "new.py").write_text("x = 1\n")
            self.assertEqual(replycheck.open_items(str(repo), "s1"), ["pays"], "what broke is known only for the tree that was judged")

    def contract_turn(self, *calls):
        f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        f.write("\n".join([entry("user", text("how does the parser work?")), *calls, entry("assistant", text("done"))]) + "\n")
        f.close()
        self.addCleanup(os.unlink, f.name)
        return {"transcript_path": f.name, "cwd": ROOT}

    def test_an_unmet_contract_holds_only_a_turn_that_edited_or_landed(self):
        left = lambda: ["empty input parses"]
        qa = self.contract_turn(use("r", "cat parser.py"), res("r", "def parse(): ..."))
        self.assertIsNone(verdict({**qa, "last_assistant_message": "It reads one line at a time."}, IDS, left),
                          "answering a question isn't stopping work short")
        edited = self.contract_turn(entry("assistant", {"type": "tool_use", "id": "e", "name": "Edit", "input": {"file_path": "p.py"}}), res("e", "ok"))
        self.assertIn("empty input parses", verdict({**edited, "last_assistant_message": "All set."}, IDS, left)["reason"])
        pushed = self.contract_turn(use("p", "git push"), res("p", ""))
        self.assertIn("empty input parses", verdict({**pushed, "last_assistant_message": "All set."}, IDS, left)["reason"])

    def test_a_turn_that_commits_or_edits_through_the_shell_worked_on_the_change(self):
        left = lambda: ["empty input parses"]
        for cmd in ("git add -A && git commit -qm fix", "sed -i '' 's/a/b/' p.py", "cat > p.py <<'EOF'\nx = 1\nEOF",
                    "python3 - <<'EOF'\nPath('p.py').write_text(s)\nEOF"):
            hook = self.contract_turn(use("c", cmd), res("c", ""))
            self.assertIsNotNone(verdict({**hook, "last_assistant_message": "All set."}, IDS, left), cmd)
        for cmd in ("git status && git log -3", "cat p.py > /dev/null", "grep -n parse p.py | head"):
            hook = self.contract_turn(use("c", cmd), res("c", ""))
            self.assertIsNone(verdict({**hook, "last_assistant_message": "It parses lines."}, IDS, left), cmd)

    def test_hook_reads_the_tail_without_loading_the_whole_transcript(self):
        from pathlib import Path
        from unittest.mock import patch
        with tempfile.NamedTemporaryFile("w") as f:
            hook = {"transcript_path": f.name, "last_assistant_message": "ok", "cwd": ROOT}
            saved = lambda repo: saved_at(1)
            self.assertIsNone(verdict(hook, IDS, lambda: [], saved))
            f.write(timed(entry("user", text("go")), 0) + "\r\n" + timed(use("d", "fium done"), 1) + "\n")
            f.write(timed(res("d", "46:loc"), 1) + "\n" + timed(use("p", "git push"), 2) + "\n" + timed(res("p", ""), 2) + "\n")
            f.flush()
            with patch.object(Path, "read_text", side_effect=AssertionError("read entire file")):
                self.assertIn("got worse", verdict(hook, IDS, lambda: [], saved)["reason"])
                del hook["last_assistant_message"]
                f.write(timed(entry("user", text("next")), 3) + "\n" + entry("assistant", text("rule W4")))
                f.flush()
                self.assertIn("W4", verdict(hook, IDS, lambda: [], saved)["reason"])

    def test_the_hook_blocks_once_with_what_fium_done_saved(self):
        f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        f.write("\n".join(SavedVerdict.turn(None) + [entry("assistant", text("All set."))]))
        f.close()
        v = verdict({"transcript_path": f.name, "last_assistant_message": "All set.", "cwd": "/r"}, IDS, lambda: [], lambda repo: saved_at(1))
        os.unlink(f.name)
        self.assertEqual(v["decision"], "block")
        self.assertIn("isn't done", v["reason"])
        self.assertIn("got worse past its margin", v["reason"])
        self.assertNotIn("46:loc_propias", v["reason"], "the agent's filtered output is never quoted")

if __name__ == "__main__":
    unittest.main()


class Cli(unittest.TestCase):
    def test_fium_replycheck_sends_a_reply_with_a_rule_id_back(self):
        import subprocess, sys
        from pathlib import Path
        fium = Path(__file__).resolve().parent.parent / "fium"
        with tempfile.TemporaryDirectory() as t:
            run = lambda hook: subprocess.run([sys.executable, str(fium), "replycheck"], input=json.dumps(hook), capture_output=True,
                                              text=True, cwd=t, env={**os.environ, "FIUM_HOME": t})
            Path(t, "AGENTS.md").write_text("A change is done when `fium done` says so.\n")
            r = run({"last_assistant_message": "rule W4 applies", "cwd": t})
            self.assertEqual(r.returncode, 0)
            self.assertEqual(json.loads(r.stdout)["decision"], "block")
            self.assertEqual(run({"last_assistant_message": "All set.", "cwd": t}).stdout, "")

    def test_fium_replycheck_reads_the_verdict_fium_done_saved_for_the_checkout(self):
        import datetime, subprocess, sys
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as t:
            t = os.path.realpath(t)
            repo, wt = os.path.join(t, "shop"), os.path.join(t, "shop-wt")
            env = {**os.environ, "FIUM_HOME": os.path.join(t, "home")}
            git = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True, env=env, check=True)
            git("init", "-q", "-b", "main", repo)
            git("-C", repo, "commit", "-q", "--allow-empty", "-m", "x")
            git("-C", repo, "worktree", "add", "-q", "-b", "fix", wt)
            now = datetime.datetime.now(datetime.timezone.utc)
            stamp = lambda line, mins: json.dumps({**json.loads(line), "timestamp": (now + datetime.timedelta(minutes=mins)).isoformat()})
            for checkout in (repo, wt):
                with self.subTest(checkout=checkout):
                    subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r); from pathlib import Path; import done; "
                                    "done.save_verdict(Path(%r), 3, ['Not done: e2e broke or crossed a limit. Fix it.'])" % (str(root), checkout)],
                                   env=env, check=True, cwd=checkout)
                    lines = [stamp(entry("user", text("ship it")), -5), stamp(use("p", "git push"), 1), stamp(res("p", ""), 1)]
                    f = Path(t, "s.jsonl")
                    f.write_text("\n".join(lines) + "\n")
                    r = subprocess.run([sys.executable, str(root / "fium"), "replycheck"], input=json.dumps(
                        {"transcript_path": str(f), "cwd": checkout, "last_assistant_message": "Pushed."}), capture_output=True, text=True, env=env, cwd=checkout)
                    self.assertIn("e2e broke", json.loads(r.stdout or "{}").get("reason", ""), r.stderr)

    def test_the_hook_loads_neither_learn_nor_fium_done_and_runs_git_only_for_an_open_contract(self):
        import subprocess, sys
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as t:
            Path(t, ".git").mkdir()
            probe = ("import io, json, runpy, subprocess, sys\n"
                     "ran, real = [], subprocess.run\n"
                     "subprocess.run = lambda *a, **k: ran.append(a[0]) or real(*a, **k)\n"
                     "sys.argv = ['fium', 'replycheck']\n"
                     "sys.stdin = io.StringIO(json.dumps({'last_assistant_message': 'All set.', 'cwd': %r}))\n"
                     "try:\n    runpy.run_path(%r, run_name='__main__')\nexcept SystemExit:\n    pass\n"
                     "print(json.dumps({'modules': sorted(m for m in ('learn', 'done', 'check', 'compare', 'repos', 'tries') if m in sys.modules), "
                     "'git': len(ran)}))") % (t, str(root / "fium"))
            r = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env={**os.environ, "FIUM_HOME": t})
            self.assertEqual(json.loads(r.stdout.splitlines()[-1]), {"modules": [], "git": 0}, r.stderr)
