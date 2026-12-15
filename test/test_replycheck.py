import json, unittest
import os, tempfile
from replycheck import found, landed_unheard, turn_text, verdict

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
        v = verdict({"last_assistant_message": "rule W4 applies"}, IDS)
        self.assertEqual(v["decision"], "block")
        self.assertIn("W4", v["reason"])
        self.assertIn("by what it says", v["reason"])
        self.assertIsNone(verdict({"last_assistant_message": "rule W4 applies", "stop_hook_active": True}, IDS))
        self.assertIsNone(verdict({"last_assistant_message": "the rule about telling things in your words applies"}, IDS))


def use(i, cmd):
    return entry("assistant", {"type": "tool_use", "id": i, "name": "Bash", "input": {"command": cmd}})


def res(i, out):
    return entry("user", {"type": "tool_result", "tool_use_id": i, "content": out})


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

    def test_a_run_whose_output_went_elsewhere_is_read_from_its_saved_verdict(self):
        hid = [use("d", "fium done > /tmp/done.log 2>&1 &"), res("d", ""), use("p", "git push"), res("p", "")]
        self.assertIn("Not done: npm run e2e broke", landed_unheard(hid, lambda: {"code": 1, "said": ["Not done: npm run e2e broke."]}))
        self.assertIsNone(landed_unheard(hid, lambda: {"code": 0, "said": []}))
        self.assertIsNone(landed_unheard(hid, lambda: None))
        said_yes = hid[:2] + [entry("user", text("yes, push it"))] + hid[2:]
        self.assertIsNone(landed_unheard(said_yes, lambda: {"code": 3, "said": ["loc got worse past its margin."]}),
                          "the user speaking after a hidden verdict lets it land")

    def test_words_inside_a_heredoc_or_quotes_are_not_commands(self):
        writes = [use("d", "python3 - <<'EOF'\nrun('fium done')\nEOF"), res("d", "OK"),
                  use("p", "cat > t.py <<'EOF'\nuse('p', \"git push -q\")\nEOF\necho 'git merge x'"), res("p", "")]
        self.assertIsNone(landed_unheard(writes, lambda: {"code": 3, "said": ["got worse past its margin"]}))

    def test_a_verdict_saved_after_the_landing_is_not_what_it_landed_on(self):
        hid = [use("d", "fium done > /tmp/l 2>&1"), res("d", ""), use("p", "git push"), res("p", "")]
        later = {"code": 3, "said": ["got worse past its margin"], "at": "2999-01-01T00:00:00+00:00"}
        self.assertIsNone(landed_unheard(hid, lambda: later))

    def test_a_commit_or_merging_the_base_in_is_not_landing(self):
        for cmd in ("git commit -qam fix", "git merge -q origin/main", "git -C x merge --ff-only main"):
            self.assertIsNone(landed_unheard([use("d", "fium done"), res("d", NOT_DONE), use("c", cmd), res("c", "")]), cmd)
        for cmd in ("git merge -q feature", "gh pr merge 12 --squash", "git -C ~/x push"):
            self.assertIsNotNone(landed_unheard([use("d", "fium done"), res("d", NOT_DONE), use("c", cmd), res("c", "")]), cmd)

    def test_a_turn_that_stops_with_the_contract_unmet_is_sent_back_unless_it_asks(self):
        left = lambda: ["empty input parses"]
        v = verdict({"last_assistant_message": "All set."}, IDS, left)
        self.assertEqual(v["decision"], "block")
        self.assertIn("empty input parses", v["reason"])
        self.assertIn("Keep going", v["reason"])
        self.assertIsNone(verdict({"last_assistant_message": "Which parser should handle it?"}, IDS, left),
                          "a question only the user can answer is a stop the contract allows")
        self.assertIsNone(verdict({"last_assistant_message": "All set.", "stop_hook_active": True}, IDS, left))
        self.assertIsNone(verdict({"last_assistant_message": "All set."}, IDS, lambda: []))

    def test_hook_reads_the_tail_without_loading_the_whole_transcript(self):
        from pathlib import Path
        from unittest.mock import patch
        with tempfile.NamedTemporaryFile("w") as f:
            hook = {"transcript_path": f.name, "last_assistant_message": "ok"}
            self.assertIsNone(verdict(hook, IDS, lambda: []))
            f.write(entry("user", text("go")) + "\r\n" + use("d", "fium done") + "\n")
            f.write(res("d", NOT_DONE) + "\n" + use("p", "git push") + "\n" + res("p", "") + "\n")
            f.flush()
            with patch.object(Path, "read_text", side_effect=AssertionError("read entire file")):
                self.assertIn("got worse", verdict(hook, IDS)["reason"])
                del hook["last_assistant_message"]
                f.write(entry("user", text("next")) + "\n" + entry("assistant", text("rule W4")))
                f.flush()
                self.assertIn("W4", verdict(hook, IDS, lambda: [])["reason"])

    def test_the_hook_blocks_once_with_what_fium_done_said(self):
        f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        f.write("\n".join([entry("user", text("go")), use("d", "fium done"), res("d", NOT_DONE), use("c", "git push"),
                           res("c", ""), entry("assistant", text("All set."))]))
        f.close()
        v = verdict({"transcript_path": f.name, "last_assistant_message": "All set."}, IDS)
        os.unlink(f.name)
        self.assertEqual(v["decision"], "block")
        self.assertIn("isn't done", v["reason"])
        self.assertIn("got worse past its margin", v["reason"])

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
            r = run({"last_assistant_message": "rule W4 applies", "cwd": t})
            self.assertEqual(r.returncode, 0)
            self.assertEqual(json.loads(r.stdout)["decision"], "block")
            self.assertEqual(run({"last_assistant_message": "All set.", "cwd": t}).stdout, "")
