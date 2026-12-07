"""Design lifecycle tests: feedback, human approval, Claude, and dependency gates."""

import argparse
import contextlib
import copy
import io
import json
import os
import shlex
import sys
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import agent_orchestrator as engine
import ui_design as design


HEAD = "a" * 40
OLD_HEAD = "b" * 40


def issue(number=42, labels=None, body=None):
    return engine.IssueContext(number, "DESIGN: Add settings mockup", body or f"""## Agent Execution Prompt
Design settings with empty and error states.
## Agent Task Contract
Commit summary: Added settings mockup
Allowed paths:
- docs/mockups/{number}/**
Acceptance criteria:
- The SVG shows all requested states.
""", "https://github.com/example/project/issues/42", "OPEN", labels or ["agents", "agent-ready", "ui-design"])


def human(body, ident=1, at="2026-12-07T10:00:00Z", **kwargs):
    return {"id": ident, "body": body, "created_at": at, "updated_at": at,
            "submitted_at": at, "user": {"login": "reviewer", "type": "User"},
            "author_association": "COLLABORATOR", "html_url": f"https://example.test/comment/{ident}", **kwargs}


class DesignTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agman-design-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.api = engine.design_api()
        self.pr = {"number": 7, "state": "open", "merged_at": None, "draft": False,
                   "head": {"sha": HEAD, "ref": "agent/42-settings"},
                   "html_url": "https://github.com/example/project/pull/7",
                   "body": "## Summary\n- Closes #42\n"}

    def snapshot(self, comments=(), reviews=(), inline=(), threads=()):
        def read_api(api_engine, repo, path, **kwargs):
            if path == "pulls/7":
                return self.pr
            if path.startswith("issues/7/comments"):
                return list(comments)
            if path.startswith("pulls/7/reviews"):
                return list(reviews)
            if path.startswith("pulls/7/comments"):
                return list(inline)
            raise AssertionError(path)
        with patch.object(design, "api", side_effect=read_api), \
                patch.object(self.api, "gh_pr_review_threads", return_value=list(threads)):
            return design.review_snapshot(self.api, "example/project", 7)

    def test_only_explicit_trusted_human_approval_of_current_head_counts(self):
        for comment in [human("Looks good"), human(f"/agman approve-design {OLD_HEAD}"),
                        human(f"/agman approve-design {HEAD}", user={"login": "robot", "type": "Bot"}),
                        human(f"/agman approve-design {HEAD}", author_association="CONTRIBUTOR")]:
            with self.subTest(comment=comment):
                self.assertFalse(self.snapshot([comment])["approved"])
        approved = self.snapshot([human(f"/agman approve-design {HEAD}")])
        self.assertTrue(approved["approved"])
        self.assertFalse(approved["merged"])
        self.assertEqual(approved["feedback"], [])

    def test_formal_reviews_are_bound_to_head_latest_state_and_human(self):
        approval = human("Approved", state="APPROVED", commit_id=HEAD)
        self.assertTrue(self.snapshot(reviews=[approval])["approved"])
        self.assertFalse(self.snapshot(reviews=[dict(approval, commit_id=OLD_HEAD)])["approved"])
        for state in ["CHANGES_REQUESTED", "DISMISSED"]:
            newer = human("Revisit spacing", ident=2, at="2026-12-07T11:00:00Z", state=state, commit_id=HEAD)
            self.assertFalse(self.snapshot(reviews=[approval, newer])["approved"])

    def test_new_feedback_invalidates_approval_and_post_merge_approval_is_rejected(self):
        approval = human(f"/agman approve-design {HEAD}")
        feedback = human("Increase contrast", ident=2, at="2026-12-07T11:00:00Z")
        self.assertFalse(self.snapshot([approval, feedback])["approved"])
        self.pr["merged_at"] = "2026-12-07T09:00:00Z"
        self.assertFalse(self.snapshot([approval])["approved"])
        self.pr["merged_at"] = "2026-12-07T12:00:00Z"
        self.assertTrue(self.snapshot([approval])["approved"])

    def test_feedback_covers_discussion_review_and_only_active_inline_threads(self):
        comments = [human("Make the button blue"), human("bot", ident=8, user={"login": "bot", "type": "Bot"})]
        reviews = [human("Reduce visual density", ident=2, state="CHANGES_REQUESTED")]
        inline = [human("Align label", ident=3, path="docs/mockups/42/claude_settings.svg"),
                  human("Old note", ident=4), human("Resolved note", ident=5)]
        threads = [{"isResolved": False, "isOutdated": False, "comments": {"nodes": [{"databaseId": 3}]}},
                   {"isResolved": False, "isOutdated": True, "comments": {"nodes": [{"databaseId": 4}]}},
                   {"isResolved": True, "isOutdated": False, "comments": {"nodes": [{"databaseId": 5}]}}]
        feedback = self.snapshot(comments, reviews, inline, threads)["feedback"]
        self.assertEqual({item["id"] for item in feedback}, {1, 2, 3})
        self.assertEqual({item["kind"] for item in feedback}, {"comment", "review", "inline"})
        before = design.feedback_item("comment", comments[0])["key"]
        self.assertNotEqual(before, design.feedback_item("comment", dict(comments[0], body="Use green"))["key"])

    def test_pagination_reads_all_pages(self):
        with patch.object(self.api, "run_gh_read_command", return_value=subprocess.CompletedProcess([], 0, '[[{"id":1}],[{"id":2}]]')) as command:
            self.assertEqual(design.api(self.api, "example/project", "issues/7/comments", paginated=True), [{"id": 1}, {"id": 2}])
        self.assertEqual(command.call_args.args[0][-2:], ["--paginate", "--slurp"])

    def test_design_scope_and_svg_validation(self):
        target = self.root / "docs/mockups/42"
        target.mkdir(parents=True)
        svg = target / "claude_settings.svg"
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10"/></svg>')
        names = ["docs/mockups/42/claude_settings.svg"]
        self.assertEqual(design.validate_artifacts(self.api, issue(), self.root, names), names)
        for paths in [[], ["src/main.py"], ["docs/mockups/99/claude_settings.svg"]]:
            with self.assertRaises(engine.OrchestratorError):
                design.validate_artifacts(self.api, issue(), self.root, paths)
        svg.write_text("<svg broken")
        with self.assertRaises(engine.OrchestratorError):
            design.validate_artifacts(self.api, issue(), self.root, names)
        svg.unlink()
        outside = self.root / "external.svg"
        outside.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
        svg.symlink_to(outside)
        with self.assertRaises(engine.OrchestratorError):
            design.validate_artifacts(self.api, issue(), self.root, names)

    def test_normalizer_scopes_design_to_artifacts_only(self):
        allowed, forbidden, ambiguity = engine.infer_scope_paths(issue())
        self.assertEqual(allowed, ["docs/mockups/42/**"])
        self.assertEqual(ambiguity, [])
        self.assertEqual(forbidden, [])

    def test_claude_runner_uses_file_tools_and_does_not_forward_codex_profile(self):
        args = argparse.Namespace(model="test-model", profile="codex-only")
        with patch.object(self.api, "run_command", return_value=subprocess.CompletedProcess([], 0, '{"result":"done","is_error":false}', "")) as command:
            result = design.run_claude(self.api, "- feedback", self.root, args)
        call = command.call_args
        self.assertEqual(call.kwargs["cwd"], self.root)
        argv = call.args[0]
        self.assertEqual(argv[0:2], ["claude", "-p"])
        self.assertIn("Read,Glob,Grep,Edit,Write", argv)
        self.assertNotIn("--profile", argv)
        self.assertNotIn("Bash", argv)
        self.assertEqual(argv[-2:], ["--", "- feedback"])
        self.assertEqual(result["exit_code"], 0)

    def test_claude_missing_cli_failed_result_and_permission_denial_fail_closed(self):
        args = argparse.Namespace(model=None)
        with patch.object(self.api, "run_command", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(engine.OrchestratorError, "Claude Code CLI"):
                design.run_claude(self.api, "prompt", self.root, args)
        for output in ['not json', '[]', '{"is_error":true}', '{"permission_denials":[{}]}']:
            with patch.object(self.api, "run_command", return_value=subprocess.CompletedProcess([], 0, output, "")):
                self.assertNotEqual(design.run_claude(self.api, "prompt", self.root, args)["exit_code"], 0)

    def test_scheduler_waits_deduplicates_and_schedules_edited_feedback(self):
        snapshot = self.snapshot([human("Use blue")])
        log = {"pr": {"number": 7}, "design": {"attempts": 1, "max_iterations": 3, "consumed_feedback": []}}
        with patch.object(design, "review_snapshot", return_value=snapshot):
            self.assertEqual(design.scheduler_state(self.api, "example/project", issue(), log)[0], engine.ISSUE_STATE_READY)
            log["design"]["consumed_feedback"] = [snapshot["feedback"][0]["key"]]
            self.assertEqual(design.scheduler_state(self.api, "example/project", issue(), log)[0], engine.ISSUE_STATE_WAITING_REVIEW)
            snapshot["feedback"][0]["key"] = "edited-comment"
            self.assertEqual(design.scheduler_state(self.api, "example/project", issue(), log)[0], engine.ISSUE_STATE_READY)
            log["design"]["attempts"] = 3
            self.assertEqual(design.scheduler_state(self.api, "example/project", issue(), log)[0], engine.ISSUE_STATE_ESCALATED)
            snapshot.update(approved=True, merged=False)
            self.assertEqual(design.scheduler_state(self.api, "example/project", issue(), log)[0], engine.ISSUE_STATE_WAITING_REVIEW)
            snapshot["merged"] = True
            self.assertEqual(design.scheduler_state(self.api, "example/project", issue(), log)[0], engine.ISSUE_STATE_COMPLETED)

    def test_dependency_requires_approval_and_merge_even_for_closed_issue(self):
        payload = {"number": 42, "state": "closed", "title": "Design", "url": "", "labels": [{"name": "ui-design"}]}
        with patch.object(engine, "gh_issue_json", return_value=payload), \
                patch.object(design, "design_pr_number", return_value=7):
            for approved, merged in [(False, False), (True, False), (False, True), (True, True)]:
                snapshot = {"pr": self.pr, "approved": approved, "merged": merged}
                with patch.object(design, "review_snapshot", return_value=snapshot):
                    if approved and merged:
                        self.assertFalse(engine.ensure_dependency_states("example/project", [42])[0]["blocking"])
                    else:
                        with self.assertRaises(engine.OrchestratorError):
                            engine.ensure_dependency_states("example/project", [42])

    def test_scheduler_cannot_bypass_gate_with_cached_completed_dependency(self):
        implementation = issue(43, ["agents", "agent-ready"], issue(43).body + "\nDepends on #42\n")
        payload = {"number": 42, "state": "closed", "title": "Design", "url": "", "labels": ["ui-design"]}
        state = engine.default_scheduler_state()
        state["completed"] = [42]
        with patch.object(engine, "gh_issue_json", return_value=payload), \
                patch.object(design, "dependency_approval", return_value=False):
            rows, _ = engine.normalize_scheduler_issues(repo="example/project", issues=[implementation], scheduler_state=state)
        self.assertEqual(rows["43"]["orchestration_state"], engine.ISSUE_STATE_BLOCKED)

    def test_new_design_feedback_still_requires_readiness_and_dependencies(self):
        snapshot = self.snapshot([human("Use blue")])
        log = {"provider": "claude", "status": "awaiting_human_design_review", "pr": {"number": 7},
               "design": {"attempts": 1, "max_iterations": 3}}
        for item in [issue(labels=["agents", "ui-design"]),
                     issue(body=issue().body + "\nDepends on #100\n")]:
            with patch.object(engine, "read_run_log", return_value=log), \
                    patch.object(design, "review_snapshot", return_value=snapshot), \
                    patch.object(engine, "gh_issue_json", return_value={"state": "open", "labels": []}):
                rows, _ = engine.normalize_scheduler_issues(repo="example/project", issues=[item], scheduler_state=engine.default_scheduler_state())
            self.assertEqual(rows["42"]["orchestration_state"], engine.ISSUE_STATE_BLOCKED)

    def test_command_run_routes_design_and_pipeline_does_not_auto_review_it(self):
        args = engine.build_parser().parse_args(["run", "42", "--repo", "example/project"])
        with patch.object(engine, "gh_issue_json", return_value={}), patch.object(engine, "parse_issue", return_value=issue()), \
                patch.object(design, "run", return_value=0) as run, patch.object(engine, "run_codex_exec") as codex:
            self.assertEqual(engine.command_run(args), 0)
            run.assert_called_once()
            codex.assert_not_called()
        args = engine.build_parser().parse_args(["agent-pipeline", "42", "--repo", "example/project"])
        with patch.object(engine, "command_run", return_value=0), \
                patch.object(engine, "read_run_log", return_value={"provider": "claude"}), \
                patch.object(engine, "command_review") as review:
            self.assertEqual(engine.command_pipeline(args), 0)
            review.assert_not_called()

    def test_issue_lock_prevents_concurrent_design_runs(self):
        with patch.object(self.api, "shared_state_dir", return_value=self.root):
            with design.issue_lock(self.api, 42):
                with self.assertRaises(engine.OrchestratorError):
                    with design.issue_lock(self.api, 42):
                        self.fail("second lock acquired")

    def test_failed_design_is_not_retried_forever_by_scheduler(self):
        log = {"status": "design_failed", "design": {"attempts": 1, "max_iterations": 3}}
        self.assertEqual(design.scheduler_state(self.api, "example/project", issue(), log)[0], engine.ISSUE_STATE_FAILED)
        log["design"]["attempts"] = 3
        self.assertEqual(design.scheduler_state(self.api, "example/project", issue(), log)[0], engine.ISSUE_STATE_ESCALATED)
        snapshot = self.snapshot([human("Try a different layout")])
        log["pr"] = {"number": 7}
        log["design"].update(attempts=2, pending_feedback=snapshot["feedback"])
        with patch.object(design, "review_snapshot", return_value=snapshot):
            self.assertEqual(design.scheduler_state(self.api, "example/project", issue(), log)[0], engine.ISSUE_STATE_FAILED)
            snapshot["feedback"] = [design.feedback_item("comment", human("Use a vertical layout", ident=2))]
            self.assertEqual(design.scheduler_state(self.api, "example/project", issue(), log)[0], engine.ISSUE_STATE_READY)

    def test_dependency_discovery_without_local_logs_and_ambiguous_prs(self):
        event = {"source": {"issue": {"number": 7, "body": "## Summary\n- Closes #42\n",
                                       "pull_request": {"url": "https://api.github.com/repos/example/project/pulls/7"}}}}
        with patch.object(self.api, "read_run_log", return_value=None), \
                patch.object(design, "api", return_value=[event]) as api:
            self.assertEqual(design.design_pr_number(self.api, "example/project", 42), 7)
            duplicate = copy.deepcopy(event)
            duplicate["source"]["issue"]["number"] = 8
            api.return_value = [event, duplicate]
            with self.assertRaisesRegex(engine.OrchestratorError, "Multiple design PRs"):
                design.design_pr_number(self.api, "example/project", 42)

    def test_design_review_command_never_invokes_automatic_review(self):
        pr = engine.PullRequestContext(7, "Design", "", "", "main", "agent/42-settings", HEAD, False, ["ui-design"])
        args = argparse.Namespace(repo="example/project", pr=7, json=True, no_run_validations=False)
        with patch.object(engine, "ensure_gh_available"), patch.object(engine, "gh_pr_json", return_value={}), \
                patch.object(engine, "parse_pull_request", return_value=pr), \
                patch.object(design, "review_snapshot", return_value={"approved": False, "merged": False, "approval": None}), \
                patch.object(engine, "review_pull_request") as automatic, contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(engine.command_review(args), 0)
            automatic.assert_not_called()
            self.assertFalse(json.loads(output.getvalue())["approved"])

    def test_design_configuration_rejects_escaping_artifact_roots(self):
        config = self.root / "settings.json"
        for value in ["../outside", "/absolute", ".git/hooks", "docs/*", ".", None]:
            config.write_text(json.dumps({"ui_design": {"output_root": value}}))
            with patch.dict(os.environ, {"AGMAN_CONFIG": str(config)}):
                with self.assertRaises(engine.OrchestratorError):
                    engine.load_validation_config()

    def test_real_git_lifecycle_with_fake_claude_and_github(self):
        project = self.root / "project"
        remote = self.root / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        subprocess.run(["git", "init", "-q", str(project)], check=True)

        def git(*args):
            return subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True, text=True).stdout.strip()

        git("symbolic-ref", "HEAD", "refs/heads/main")
        git("config", "user.name", "Agman Test")
        git("config", "user.email", "test@example.invalid")
        git("config", "commit.gpgsign", "false")
        (project / "README.md").write_text("Product\n")
        git("add", "README.md")
        git("commit", "-m", "Initial test fixture")
        initial = git("rev-parse", "HEAD")
        git("remote", "add", "origin", str(remote))
        git("push", "-q", "origin", "main")
        binaries = self.root / "bin"
        binaries.mkdir()
        script = binaries / "claude.py"
        script.write_text('''import json, os, sys
from pathlib import Path
if sys.argv[1:] == ['--version']:
    print('fake Claude')
else:
    assert sys.argv[1] == '-p'
    prompt = sys.argv[-1]
    target = Path('docs/mockups/42')
    target.mkdir(parents=True, exist_ok=True)
    color = 'blue' if 'Make it blue' in prompt else 'red'
    (target / 'claude_settings.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"><rect fill="' + color + '"/></svg>')
    if os.environ.get('AGMAN_TEST_BAD_SVG'):
        (target / 'claude_settings.svg').write_text('<broken')
    with Path('claude-prompts.log').open('a') as log:
        log.write(json.dumps(prompt) + '\\n')
    print(json.dumps({'result':'done', 'is_error':False}))
''')
        # Keep test diagnostics outside the tracked design worktree.
        script.write_text(script.read_text().replace("Path('claude-prompts.log')", f"Path({str(self.root / 'claude-prompts.log')!r})"))
        launcher = binaries / "claude"
        launcher.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(script))} \"$@\"\n")
        launcher.chmod(0o755)
        store = {"pr": None, "comments": [], "reviews": []}
        commands = []
        original_command = engine.run_command

        def fake_github(command, **kwargs):
            if command[0] != "gh":
                return original_command(command, **kwargs)
            commands.append(command)
            if command[1:] == ["--version"]:
                return subprocess.CompletedProcess(command, 0, "fake gh", "")
            if command[1:3] == ["pr", "list"]:
                payload = [] if store["pr"] is None else [{"number": 7, "url": self.pr["html_url"]}]
            elif command[1:3] == ["pr", "create"]:
                branch = command[command.index("--head") + 1]
                store["pr"] = dict(self.pr, head={"ref": branch, "sha": git("rev-parse", branch)}, draft=True,
                                   body=Path(command[command.index("--body-file") + 1]).read_text())
                return subprocess.CompletedProcess(command, 0, self.pr["html_url"] + "\n", "")
            elif command[1:3] == ["pr", "edit"]:
                if "--body-file" in command:
                    store["pr"]["body"] = Path(command[command.index("--body-file") + 1]).read_text()
                store["pr"]["head"]["sha"] = git("rev-parse", store["pr"]["head"]["ref"])
                payload = {}
            elif command[1:3] == ["pr", "ready"]:
                store["pr"]["draft"] = False
                payload = {}
            elif command[1] == "api":
                path = command[2].removeprefix("repos/example/project/")
                if path == "issues/42":
                    item = issue()
                    payload = {"number": 42, "title": item.title, "body": item.body, "state": "open",
                               "labels": item.labels, "html_url": item.url}
                elif path == "pulls/7":
                    payload = store["pr"]
                elif path.startswith("issues/7/comments"):
                    payload = [store["comments"]]
                elif path.startswith("pulls/7/reviews"):
                    payload = [store["reviews"]]
                elif path.startswith("pulls/7/comments"):
                    payload = [[]]
                else:
                    raise AssertionError(command)
            else:
                raise AssertionError(command)
            return subprocess.CompletedProcess(command, 0, json.dumps(payload), "")

        previous = Path.cwd()
        try:
            os.chdir(project)
            args = engine.build_parser().parse_args(["agent-pipeline", "42", "--repo", "example/project"])
            with patch.dict(os.environ, {"PATH": str(binaries) + os.pathsep + os.environ["PATH"]}), \
                    patch.object(engine, "run_command", side_effect=fake_github), \
                    patch.object(engine, "command_review", side_effect=AssertionError("Design must not be auto-approved")), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(engine.command_pipeline(args), 0)
                log = engine.read_run_log(42)
                self.assertEqual(log["provider"], "claude")
                self.assertEqual(log["design"]["attempts"], 1)
                self.assertFalse(store["pr"]["draft"])
                self.assertEqual(git("rev-parse", "HEAD"), initial)
                self.assertFalse((project / "docs").exists())
                store["comments"] = [human("Make it blue")]
                with patch.dict(os.environ, {"AGMAN_TEST_BAD_SVG": "1"}):
                    with self.assertRaisesRegex(engine.OrchestratorError, "Invalid SVG"):
                        engine.command_pipeline(args)
                failed_log = engine.read_run_log(42)
                self.assertEqual(failed_log["status"], "design_failed")
                self.assertEqual(failed_log["design"]["consumed_feedback"], [])
                self.assertEqual(failed_log["design"]["attempts"], 2)
                self.assertEqual(engine.command_pipeline(args), 0)
                log = engine.read_run_log(42)
                self.assertEqual(log["design"]["attempts"], 3)
                self.assertEqual(len(log["design"]["consumed_feedback"]), 1)
                self.assertIn('fill="blue"', (Path(log["worktree"]["path"]) / "docs/mockups/42/claude_settings.svg").read_text())
                self.assertEqual(engine.command_pipeline(args), 0)
                self.assertEqual(engine.read_run_log(42)["design"]["attempts"], 3)
                store["comments"].append(human(f"/agman approve-design {store['pr']['head']['sha']}", ident=2, at="2026-12-07T11:00:00Z"))
                self.assertFalse(design.dependency_approval(engine.design_api(), "example/project", 42))
                store["pr"]["merged_at"] = "2026-12-07T12:00:00Z"
                store["pr"]["state"] = "closed"
                self.assertTrue(design.dependency_approval(engine.design_api(), "example/project", 42))
                prompts = (self.root / "claude-prompts.log").read_text().splitlines()
                self.assertEqual(len(prompts), 3)
                self.assertIn("Make it blue", json.loads(prompts[1]))
                self.assertEqual(sum(command[1:3] == ["pr", "create"] for command in commands), 1)
                self.assertFalse(any(command[1:3] in [["pr", "merge"], ["pr", "review"], ["issue", "close"]] for command in commands))
        finally:
            os.chdir(previous)
