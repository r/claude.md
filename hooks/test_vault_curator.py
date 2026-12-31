#!/usr/bin/env python3
"""Tests for vault_curator.py — the Stop hook that hands vault capture to a
detached background agent.

The spawn itself can't be exercised in CI (it would invoke a real model), so the
seam is build_curator_argv(): the argv is a pure function of its inputs, and the
security-critical properties (no permission bypass, tools scoped to exactly the
digest + vault-write, recursion guard in the child env) are asserted against it.
Everything upstream of the spawn — the guards, the digest, the fallback — is
driven through main() with a stubbed transcript and a fake $HOME so no real
vault, checkpoint dir, or `claude` binary is touched.

Stdlib only, like the hook.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vault_curator as vc  # noqa: E402


def _msg(role, content):
    return {"message": {"role": role, "content": content}}


def _bash(cmd):
    return {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}


def _rows_working(n=10, infra=False):
    """A transcript with n mutating calls; infra-flavored if asked."""
    rows = [_msg("user", "please do the thing")]
    cmd = "ssh web-01 docker compose up -d" if infra else "uv run pytest tests/"
    for _ in range(n):
        rows.append(_msg("assistant", [{"type": "text", "text": "working"}, _bash(cmd)]))
    return rows


def _write_transcript(rows):
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    return path


class ArgvContract(unittest.TestCase):
    """The security surface of the background agent lives entirely in the argv."""

    def setUp(self):
        self.digest = Path("/tmp/x/sess.digest.md")
        self.argv = vc.build_curator_argv(self.digest, "software", "/repo", "/usr/bin/claude")
        self.joined = " ".join(self.argv)

    def test_no_permission_bypass(self):
        for bad in ("--dangerously-skip-permissions", "--allow-dangerously-skip-permissions",
                    "bypassPermissions", "--permission-mode"):
            self.assertNotIn(bad, self.joined,
                             "curator must never run with a permission bypass")

    def test_tools_scoped_to_exactly_read_digest(self):
        i = self.argv.index("--allowedTools")
        self.assertEqual(self.argv[i + 1:], ["Read({})".format(self.digest)],
                         "one tool, one file, and it is the last thing on the command line")
        # no shell at all: a note body is data, and the runner writes it
        self.assertNotIn("Bash", self.joined)
        self.assertNotIn("Edit", self.joined)
        self.assertNotIn("Write(", self.joined)

    def test_the_prompt_asks_for_json_and_names_no_command(self):
        prompt = self.argv[self.argv.index("-p") + 1]
        self.assertIn("one JSON", prompt)
        self.assertIn("reply with []", prompt)
        self.assertNotIn(str(vc.VAULT_WRITE), prompt, "the model is never told to run the writer")

    def test_cheap_model_and_hard_timeout(self):
        self.assertEqual(self.argv[0], "timeout")
        self.assertEqual(self.argv[1], str(vc.SPAWN_TIMEOUT_SECS))
        i = self.argv.index("--model")
        self.assertEqual(self.argv[i + 1], vc.MODEL)
        self.assertIn("haiku", vc.MODEL)


class StructuredOutput(unittest.TestCase):
    """The curator must ask for stream-json. Plain text mode is what let a run
    with denied tool calls read as a success."""

    def setUp(self):
        self.argv = vc.build_curator_argv(Path("/tmp/x/s.digest.md"), "software", "/repo", "/usr/bin/claude")

    def test_asks_for_stream_json_with_verbose(self):
        i = self.argv.index("--output-format")
        self.assertEqual(self.argv[i + 1], "stream-json")
        self.assertIn("--verbose", self.argv, "stream-json under -p requires --verbose")

    def test_runner_wraps_the_curator_without_changing_it(self):
        runner = vc.build_runner_argv(self.argv, python_bin="/usr/bin/python3")
        self.assertEqual(runner[0], "/usr/bin/python3")
        self.assertEqual(runner[1], os.path.abspath(vc.__file__))
        self.assertEqual(runner[2], vc.RUN_FLAG)
        self.assertEqual(runner[3], "--")
        self.assertEqual(runner[4:], self.argv, "the inner argv must pass through verbatim")

    def test_runner_preserves_the_security_contract(self):
        joined = " ".join(vc.build_runner_argv(self.argv))
        self.assertNotIn("--dangerously-skip-permissions", joined)
        self.assertNotIn("bypassPermissions", joined)
        self.assertIn("--allowedTools", joined)


class RenderEvent(unittest.TestCase):
    """A denial has to be legible in the log at a glance."""

    def test_tool_call_and_success_are_rendered(self):
        call = {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": "/h/.claude/bin/vault-write --type note"}}]}}
        self.assertIn("CALL Bash: /h/.claude/bin/vault-write --type note", vc.render_event(call)[0])
        ok = {"type": "user", "message": {"content": [
            {"type": "tool_result", "content": "queued note-abc.md"}]}}
        self.assertEqual(vc.render_event(ok), ["  ok: queued note-abc.md"])

    def test_failed_tool_result_is_marked(self):
        row = {"type": "user", "message": {"content": [
            {"type": "tool_result", "is_error": True, "content": "permission denied"}]}}
        self.assertEqual(vc.render_event(row), ["  FAILED: permission denied"])

    def test_assistant_prose_survives(self):
        row = {"type": "assistant", "message": {"content": [{"type": "text", "text": "Wrote three notes."}]}}
        self.assertEqual(vc.render_event(row), ["Wrote three notes."])

    def test_permission_denials_are_read_off_the_result_event(self):
        """Verbatim shape from a real `claude -p --output-format stream-json`
        denial (host-b, 2026-07-31). Note subtype "success" and is_error False:
        the RUN succeeded, only the work did not. Anything keyed off is_error
        alone would call this a clean run."""
        row = {
            "type": "result", "subtype": "success", "is_error": False,
            "result": "I need permission to run that command.",
            "permission_denials": [{
                "tool_name": "Bash",
                "tool_use_id": "toolu_01V6RmiH4EquaeRMGcUSXKT3",
                "tool_input": {"command": "/home/me/.claude/bin/vault-write --type note --title probe",
                               "description": "Run vault-write command"},
            }],
        }
        self.assertEqual(len(vc._result_denials(row)), 1)
        rendered = vc.render_event(row)
        self.assertEqual(rendered, ["  DENIED: Bash /home/me/.claude/bin/vault-write --type note --title probe"])

    def test_result_without_denials_is_quiet(self):
        row = {"type": "result", "subtype": "success", "is_error": False, "result": "ok"}
        self.assertEqual(vc._result_denials(row), [])
        self.assertEqual(vc.render_event(row), [])

    def test_malformed_denials_do_not_raise(self):
        for bad in ("nope", ["str", 3], None, [{}]):
            row = {"type": "result", "permission_denials": bad}
            self.assertIsInstance(vc._result_denials(row), list)
            self.assertIsInstance(vc.render_event(row), list)

    def test_thinking_blocks_are_not_logged(self):
        """Real runs emit `thinking` blocks; they are noise and a place secrets
        could surface, so the log leaves them out."""
        row = {"type": "assistant", "message": {"content": [
            {"type": "thinking", "thinking": "internal chain of thought"}]}}
        self.assertEqual(vc.render_event(row), [])

    def test_garbage_rows_do_not_raise(self):
        for row in ({}, {"type": "assistant"}, {"type": "user", "message": {"content": "nope"}},
                    {"type": "assistant", "message": {"content": [None, 7]}}):
            self.assertIsInstance(vc.render_event(row), list)

    def test_failed_tool_results_are_counted(self):
        read = {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Read", "input": {"file_path": "/tmp/d.md"}}]}}
        self.assertEqual(vc._failed_results(read), 0)
        failed = {"type": "user", "message": {"content": [
            {"type": "tool_result", "is_error": True, "content": "denied"}, {"type": "tool_result", "content": "fine"}]}}
        self.assertEqual(vc._failed_results(failed), 1)
        self.assertEqual(vc._failed_results({"type": "user", "message": {"content": "nope"}}), 0)


NOTE = {"type": "pattern", "domain": "software", "title": "A lock file beats a pid check",
        "project": "tally", "key": "", "confidence": "high", "body": "Use `flock`.\nIt survives a crash."}


class ParseNotes(unittest.TestCase):
    """What the model returns is input. Every field is checked before a write."""

    def test_an_array_of_notes(self):
        notes, refused = vc.parse_notes(json.dumps([NOTE]))
        self.assertEqual(notes, [NOTE])
        self.assertEqual(refused, [])

    def test_empty_array_is_an_honest_nothing(self):
        self.assertEqual(vc.parse_notes("[]"), ([], []))

    def test_prose_is_not_an_array(self):
        self.assertEqual(vc.parse_notes("Nothing durable here."), (None, []))
        self.assertEqual(vc.parse_notes(""), (None, []))

    def test_a_code_fence_and_a_sentence_around_the_array_are_tolerated(self):
        notes, _ = vc.parse_notes("Here you go:\n```json\n" + json.dumps([NOTE]) + "\n```\n")
        self.assertEqual(notes, [NOTE])

    def test_broken_json_is_reported_not_guessed(self):
        notes, refused = vc.parse_notes('[{"type": "note", "title": "cut off')
        self.assertIsNone(notes)
        notes, refused = vc.parse_notes('[{"type": "note",, }]')
        self.assertIsNone(notes)
        self.assertIn("not valid JSON", refused[0])

    def test_each_bad_field_refuses_that_note_only(self):
        bad = [dict(NOTE, type="memo"), dict(NOTE, domain="home"), dict(NOTE, confidence="certain"),
               dict(NOTE, title="two\nlines"), dict(NOTE, title=""), dict(NOTE, body="  "),
               dict(NOTE, key="bare-kebab-key"), dict(NOTE, project="two words"), "a string", dict(NOTE, title="x" * 201)]
        notes, refused = vc.parse_notes(json.dumps(bad + [NOTE]))
        self.assertEqual(notes, [NOTE])
        self.assertEqual(len(refused), len(bad))

    def test_missing_confidence_project_and_key_get_safe_defaults(self):
        item = {k: v for k, v in NOTE.items() if k not in ("confidence", "key", "project")}
        notes, refused = vc.parse_notes(json.dumps([item]))
        self.assertEqual(refused, [])
        self.assertEqual((notes[0]["confidence"], notes[0]["key"], notes[0]["project"]), ("medium", "", ""),
                         "an unstated confidence routes to review, never to high")

    def test_a_key_needs_the_writer_s_routing_prefix(self):
        """vault-write refuses a bare key; the old prompt asked for exactly that."""
        notes, refused = vc.parse_notes(json.dumps([dict(NOTE, key="project:tally"), dict(NOTE, key="network:port-map")]))
        self.assertEqual([n["key"] for n in notes], ["project:tally", "network:port-map"])
        self.assertEqual(refused, [])

    def test_a_pile_is_cut_at_the_limit(self):
        notes, refused = vc.parse_notes(json.dumps([NOTE] * (vc.MAX_NOTES + 3)))
        self.assertEqual(len(notes), vc.MAX_NOTES)
        self.assertIn("over the limit", refused[0])


FAKE_WRITER = r"""#!/usr/bin/env python3
import json, os, sys, pathlib
q = pathlib.Path(os.environ["FAKE_QUEUE"])
if os.environ.get("FAKE_WRITER_FAILS"):
    print("queue is read-only"); sys.exit(1)
body = sys.stdin.read()
n = len(list(q.glob("*.md")))
(q / ("n%d.md" % n)).write_text(body)
(q / ("n%d.argv" % n)).write_text(json.dumps(sys.argv[1:]))
print("queued n%d.md" % n)
"""


class Reconciliation(unittest.TestCase):
    """The model proposes notes; the runner writes them and compares the count to
    the queue. The defects this guards: a reply that claims notes nothing wrote,
    and a note body that a command line could not carry."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "sent").mkdir()
        self.writer = self.tmp / "fake-vault-write"
        self.writer.write_text(FAKE_WRITER)
        self.writer.chmod(0o755)
        self.patches = [mock.patch.object(vc, "QUEUE_DIR", self.tmp), mock.patch.object(vc, "VAULT_WRITE", self.writer),
                        mock.patch.dict(os.environ, {"FAKE_QUEUE": str(self.tmp)})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def _run(self, stream_rows):
        """A fake `claude`: a python one-liner that prints the given stream rows."""
        script = "import json,sys\n[print(json.dumps(r), flush=True) for r in json.loads(sys.argv[1])]\n"
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            vc.run_curator([sys.executable, "-c", script, json.dumps(stream_rows)])
        return out.getvalue()

    @staticmethod
    def _result(text, **extra):
        return dict({"type": "result", "subtype": "success", "is_error": False, "result": text}, **extra)

    def test_notes_are_written_and_counted(self):
        second = dict(NOTE, title="Second", key="project:second")
        out = self._run([self._result(json.dumps([NOTE, second]))])
        self.assertIn("curator: OK - 2 note(s) reached the queue (2 note(s) returned, 0 failed", out)
        self.assertIn("WROTE: A lock file beats a pid check [software/pattern] high", out)

    def test_a_body_with_a_backtick_and_a_newline_arrives_whole(self):
        """The 13 lost notes: the body was inside a shell command, and the permission
        parser refused it. On stdin there is nothing to parse."""
        body = "Run `git status` first.\nThen $(nothing) happens; \"quotes\" and 'more'.\n\n```sh\nls\n```"
        out = self._run([self._result(json.dumps([dict(NOTE, body=body)]))])
        self.assertIn("curator: OK - 1 note(s)", out)
        self.assertEqual((self.tmp / "n0.md").read_text(), body)

    def test_fields_go_as_single_arguments_and_the_body_never_does(self):
        tricky = dict(NOTE, title="--body is a flag; so is --type", key="service:n8n")
        self._run([self._result(json.dumps([tricky]))])
        argv = json.loads((self.tmp / "n0.argv").read_text())
        self.assertEqual(argv, ["--type=pattern", "--domain=software", "--title=--body is a flag; so is --type", "--confidence=high",
                                "--project=tally", "--key=service:n8n"])
        self.assertFalse(any(NOTE["body"] in a for a in argv), "the body is on stdin only")

    def test_a_failed_write_is_called_out(self):
        with mock.patch.dict(os.environ, {"FAKE_WRITER_FAILS": "1"}):
            out = self._run([
                {"type": "assistant", "message": {"content": [{"type": "text", "text": "Three durable patterns."}]}},
                self._result(json.dumps([NOTE])),
            ])
        self.assertIn("FAILED: A lock file beats a pid check", out)
        self.assertIn("queue is read-only", out, "the writer's own words must appear, not just the verdict")
        self.assertIn("WROTE NOTHING", out)
        self.assertIn("1 write(s) failed", out)
        self.assertLess(out.index("Three durable patterns"), out.index("WROTE NOTHING"))

    def test_a_denied_read_is_named_as_the_cause(self):
        """A run whose only tool call was denied still reports success. The denial
        list on the result row is what tells the truth (shape verified live, 2026-07-31)."""
        out = self._run([self._result("I could not read the digest.",
                                      permission_denials=[{"tool_name": "Read", "tool_input": {"file_path": "/tmp/d.md"}}])])
        self.assertIn("WROTE NOTHING", out)
        self.assertIn("DENIED by the permission system", out)
        self.assertIn("DENIED: Read", out)

    def test_refused_notes_are_listed_and_the_good_one_is_still_written(self):
        out = self._run([self._result(json.dumps([dict(NOTE, type="memo"), NOTE]))])
        self.assertIn("REFUSED: note 1: type 'memo'", out)
        self.assertIn("curator: OK - 1 note(s) reached the queue", out)

    def test_only_refused_notes_is_not_a_quiet_nothing(self):
        out = self._run([self._result(json.dumps([dict(NOTE, domain="home")]))])
        self.assertIn("WROTE NOTHING", out)
        self.assertIn("1 note(s) refused", out)

    def test_an_empty_array_is_an_honest_nothing(self):
        out = self._run([self._result("[]")])
        self.assertIn("nothing durable - no notes returned", out)
        self.assertNotIn("WROTE NOTHING", out)

    def test_an_abstention_in_prose_is_told_apart(self):
        out = self._run([{"type": "assistant", "message": {"content": [{"type": "text", "text": "Nothing durable here."}]}}])
        self.assertIn("NO NOTES - the reply held no JSON array", out)
        self.assertNotIn("nothing durable -", out)

    def test_the_final_result_wins_over_earlier_prose(self):
        out = self._run([
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Let me read [the digest] first."}]}},
            self._result(json.dumps([NOTE])),
        ])
        self.assertIn("curator: OK - 1 note(s)", out)

    def test_broken_invocation_is_distinguished_from_honest_abstention(self):
        """Both write zero notes; only the log can tell them apart, and that is
        what would catch a flag rename leaving the curator dead for weeks."""
        argv = [sys.executable, "-c", "import sys; sys.stderr.write('unknown option --output-format\\n'); sys.exit(2)"]
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            vc.run_curator(argv)
        self.assertIn("NO OUTPUT", out.getvalue())
        self.assertIn("exit 2", out.getvalue())
        self.assertNotIn("nothing durable", out.getvalue())

    def test_non_json_output_is_kept_not_dropped(self):
        argv = [sys.executable, "-c", "print('traceback: boom')"]
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            vc.run_curator(argv)
        self.assertIn("traceback: boom", out.getvalue())

    def test_unstartable_child_does_not_raise(self):
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            vc.run_curator(["/nonexistent/binary-xyz"])
        self.assertIn("could not start", out.getvalue())

    def test_a_missing_writer_fails_the_note_and_says_so(self):
        with mock.patch.object(vc, "VAULT_WRITE", self.tmp / "gone"):
            out = self._run([self._result(json.dumps([NOTE]))])
        self.assertIn("FAILED:", out)
        self.assertIn("WROTE NOTHING", out)


class Digest(unittest.TestCase):
    def test_carries_intent_and_actions_not_tool_results(self):
        rows = [
            _msg("user", "fix the flaky test"),
            _msg("assistant", [{"type": "text", "text": "root cause is a shared clock"},
                               _bash("uv run pytest -k flaky")]),
            # a tool_result turn with a huge blob must not land in the digest
            _msg("user", [{"type": "tool_result", "content": "SECRET_TOKEN=hunter2 " + "x" * 5000}]),
        ]
        d = vc.build_digest(rows)
        self.assertIn("USER: fix the flaky test", d)
        self.assertIn("root cause is a shared clock", d)
        self.assertIn("ACTION: $ uv run pytest -k flaky", d)
        self.assertNotIn("hunter2", d)
        self.assertNotIn("xxxxx", d)

    def test_bounded_size_keeps_head_and_tail(self):
        rows = [_msg("user", "ORIGINAL INTENT")]
        for i in range(4000):
            rows.append(_msg("assistant", [_bash("echo step %d" % i)]))
        rows.append(_msg("assistant", [{"type": "text", "text": "FINAL CONCLUSION"}]))
        d = vc.build_digest(rows)
        self.assertLessEqual(len(d.encode("utf-8")), vc.MAX_DIGEST_BYTES + 200)
        self.assertIn("ORIGINAL INTENT", d)      # head: the intent
        self.assertIn("FINAL CONCLUSION", d)      # tail: the payoff

    def test_empty_when_nothing_textual(self):
        self.assertEqual(vc.build_digest([{"noise": 1}]), "")


class MainFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        home = Path(self.tmp)
        (home / ".claude" / "bin").mkdir(parents=True)
        (home / ".claude" / "bin" / "vault-write").write_text("#!/bin/sh\n")
        self.home = home
        self.patchers = [
            mock.patch.object(vc, "HOME", home),
            mock.patch.object(vc, "VAULT_WRITE", home / ".claude" / "bin" / "vault-write"),
            mock.patch.object(vc, "STAMP_DIR", home / ".claude" / "checkpoints"),
            mock.patch.object(vc, "LOG_DIR", home / ".claude" / "vault-curator"),
        ]
        for p in self.patchers:
            p.start()
        self.spawned = []
        self.spawn_patch = mock.patch.object(vc, "_spawn_detached",
                                             lambda argv, sid: self.spawned.append(argv))
        self.spawn_patch.start()

    def tearDown(self):
        self.spawn_patch.stop()
        for p in self.patchers:
            p.stop()

    def _run(self, rows, session_id="s1", env=None):
        path = _write_transcript(rows)
        payload = json.dumps({"transcript_path": path, "session_id": session_id, "cwd": "/repo"})
        out = io.StringIO()
        environ = dict(os.environ)
        environ.pop(vc.GUARD_ENV, None)
        environ.pop(vc.ENABLE_ENV, None)
        if env:
            environ.update(env)
        with mock.patch.object(sys, "stdin", io.StringIO(payload)), \
             mock.patch.object(sys, "stdout", out), \
             mock.patch.dict(os.environ, environ, clear=True), \
             mock.patch.object(vc.shutil, "which", return_value="/usr/bin/claude"):
            vc.main()
        return out.getvalue()

    def test_working_session_spawns_curator(self):
        out = self._run(_rows_working(10))
        self.assertEqual(len(self.spawned), 1, "a substantive session should spawn the curator")
        self.assertEqual(out, "", "spawning must be silent — no nudge, no wait")

    def test_spawns_the_reconciling_runner_not_the_bare_curator(self):
        self._run(_rows_working(10), session_id="runner")
        argv = self.spawned[0]
        self.assertEqual(argv[2], vc.RUN_FLAG,
                         "the hook must spawn the wrapper, or nothing reconciles the result")
        self.assertIn("--output-format", argv)
        self.assertIn("stream-json", argv)

    def test_infra_session_hints_infra_domain(self):
        self._run(_rows_working(10, infra=True))
        prompt = " ".join(self.spawned[0])
        self.assertIn("leaned infra", prompt)

    def test_quiet_session_does_nothing(self):
        out = self._run(_rows_working(2))
        self.assertEqual(self.spawned, [])
        self.assertEqual(out, "")

    def test_already_wrote_is_left_alone(self):
        rows = _rows_working(10)
        rows.append(_msg("assistant", [_bash("~/.claude/bin/vault-write --type note --domain software")]))
        self._run(rows)
        self.assertEqual(self.spawned, [], "don't double-capture what the session already recorded")

    def test_recursion_guard_blocks_child(self):
        out = self._run(_rows_working(10), env={vc.GUARD_ENV: "1"})
        self.assertEqual(self.spawned, [], "a curator child's own Stop must not spawn another")
        self.assertEqual(out, "")

    def test_once_per_session(self):
        self._run(_rows_working(10), session_id="dup")
        self._run(_rows_working(10), session_id="dup")
        self.assertEqual(len(self.spawned), 1, "Stop fires every turn; act at most once")

    def test_disabled_is_silent(self):
        out = self._run(_rows_working(10), env={vc.ENABLE_ENV: "0"})
        self.assertEqual(self.spawned, [])
        self.assertEqual(out, "", "switched off means nothing at all: the reminder is retired")

    def test_prunes_stale_digests_but_keeps_fresh(self):
        vc.LOG_DIR.mkdir(parents=True, exist_ok=True)
        old = vc.LOG_DIR / "old.digest.md"
        new = vc.LOG_DIR / "new.digest.md"
        old.write_text("stale")
        new.write_text("fresh")
        stale = time.time() - 30 * 86400
        os.utime(old, (stale, stale))
        self._run(_rows_working(10), session_id="prune")
        self.assertFalse(old.exists(), "digests older than the window should be pruned")
        self.assertTrue(new.exists(), "recent digests must survive")

    def test_no_vault_installed_is_silent(self):
        (self.home / ".claude" / "bin" / "vault-write").unlink()
        out = self._run(_rows_working(10), session_id="novault")
        self.assertEqual(self.spawned, [])
        self.assertEqual(out, "")


class FailOpen(unittest.TestCase):
    def test_malformed_stdin(self):
        with mock.patch.object(sys, "stdin", io.StringIO("not json")):
            vc.main()  # must not raise

    def test_missing_transcript(self):
        payload = json.dumps({"transcript_path": "/nope/x.jsonl", "session_id": "s"})
        with mock.patch.object(sys, "stdin", io.StringIO(payload)):
            vc.main()  # must not raise


if __name__ == "__main__":
    unittest.main(verbosity=2)
