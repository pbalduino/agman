"""Exercise the standalone entry point against real temporary Git checkouts."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import agent_orchestrator as orchestrator


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "agman.py"


class StandaloneTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="agman-project-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.project = self.root / "target project"
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        (self.project / "nested").mkdir()

    def cli(self, *args, cwd=None, env=None):
        return subprocess.run(
            [sys.executable, str(CLI), *map(str, args)],
            cwd=cwd or self.root, env=env, text=True, capture_output=True,
        )

    def test_help_and_self_check_work_outside_git(self):
        result = self.cli("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--project", result.stdout)
        result = self.cli("check-path-matching", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        json.loads(result.stdout)

    def test_target_state_is_used_from_unrelated_directory_and_nested_checkout(self):
        state = self.project / ".git/agent-orchestrator"
        state.mkdir()
        (state / "issue-42.json").write_text(json.dumps({"marker": "target-only"}))
        for args, cwd in [
            (["--project", self.project, "status", "42", "--json"], self.root),
            (["status", "42", "--json"], self.project / "nested"),
        ]:
            result = self.cli(*args, cwd=cwd)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["marker"], "target-only")

    def test_invalid_project_and_missing_external_config_fail_clearly(self):
        result = self.cli("--project", self.root / "absent", "status", "1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Project directory does not exist", result.stderr)
        result = self.cli("--project", self.project, "--config", "missing.json", "status", "1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Could not read configuration", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_project_config_is_found_from_nested_directory(self):
        (self.project / "agman.json").write_text('{"default": "invalid"}')
        result = self.cli("status", "1", cwd=self.project / "nested")
        self.assertEqual(result.returncode, 1)
        self.assertIn("`default`", result.stderr)

    def test_external_config_is_relative_to_invocation_directory(self):
        (self.root / "settings.json").write_text('{"scope_allowed_paths": []}')
        result = self.cli("--project", self.project, "--config", "settings.json", "status", "1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("`scope_allowed_paths`", result.stderr)

    def test_custom_scope_and_validation_commands(self):
        config = self.root / "settings.json"
        config.write_text(json.dumps({
            "default": ["make check"],
            "path_rules": [{"matches_any": ["src/**"], "commands": ["make test"]}],
            "scope_allowed_paths": {"app": ["src/**", "tests/**"]},
            "scope_forbidden_candidates": ["src/**", "infra/**"],
        }))
        issue = orchestrator.IssueContext(1, "APP: Add feature", "", "", "OPEN", ["app"])
        with patch.dict(os.environ, {"AGMAN_CONFIG": str(config)}):
            self.assertEqual(orchestrator.infer_scope_paths(issue),
                             (["src/**", "tests/**"], ["infra/**"], []))
            self.assertEqual(orchestrator.validation_commands_for_paths(["src/main.py"]), ["make test"])
            self.assertEqual(orchestrator.validation_commands_for_paths(["README.md"]), ["make check"])
            issue.labels = []
            issue.title = "BACKEND: Add feature"
            self.assertTrue(orchestrator.infer_scope_paths(issue)[2])

    def test_config_validation_rejects_invalid_shapes(self):
        config = self.root / "settings.json"
        for payload in [[], {"default": [None]}, {"path_rules": [None]},
                        {"scope_allowed_paths": {"app": []}}, {"scope_forbidden_candidates": "src/**"}]:
            with self.subTest(payload=payload):
                config.write_text(json.dumps(payload))
                with patch.dict(os.environ, {"AGMAN_CONFIG": str(config)}):
                    with self.assertRaises(orchestrator.OrchestratorError):
                        orchestrator.load_validation_config()

    def test_default_worktree_root_is_portable_for_every_repository(self):
        with patch.dict(os.environ, {"AGENT_ORCHESTRATOR_WORKTREE_ROOT": ""}):
            for repository in ["example/project", "pbalduino/falcon"]:
                self.assertEqual(orchestrator.default_worktree_root_for_repo(repository, self.project),
                                 self.project.parent / "agents" / self.project.name)

    def test_iteration_default_config_and_environment_precedence(self):
        config = self.root / "settings.json"
        config.write_text("{}")
        with patch.dict(os.environ, {"AGMAN_CONFIG": str(config), orchestrator.MAX_REVIEW_CYCLES_ENV: ""}):
            self.assertEqual(orchestrator.default_review_cycle_payload()["max_cycles"], 3)
            config.write_text('{"max_iterations": 5}')
            self.assertEqual(orchestrator.default_review_cycle_payload()["max_cycles"], 5)
            with patch.dict(os.environ, {orchestrator.MAX_REVIEW_CYCLES_ENV: "2"}):
                self.assertEqual(orchestrator.default_review_cycle_payload()["max_cycles"], 2)

    def test_iteration_limit_rejects_invalid_json_and_cli_values(self):
        config = self.project / "agman.json"
        for value in [0, -1, 1.5, True, "5", None]:
            with self.subTest(value=value):
                config.write_text(json.dumps({"max_iterations": value}))
                result = self.cli("-C", self.project, "status", "1")
                self.assertEqual(result.returncode, 1)
                self.assertIn("`max_iterations`", result.stderr)
        config.write_text("{}")
        for value in ["0", "-1", "1.5", "invalid"]:
            with self.subTest(value=value):
                result = self.cli("-C", self.project, "--max-iterations", value, "status", "1")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("--max-iterations", result.stderr)
        result = self.cli("-C", self.project, "status", "1",
                          env=dict(os.environ, AGENT_ORCHESTRATOR_MAX_REVIEW_CYCLES="invalid"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("AGENT_ORCHESTRATOR_MAX_REVIEW_CYCLES", result.stderr)

    def test_review_limit_is_enforced_and_persisted_budget_is_preserved(self):
        config = self.root / "settings.json"
        config.write_text('{"max_iterations": 1}')
        pr = orchestrator.PullRequestContext(1, "Review", "", "", "main", "agent/1-test", "second", True)
        with patch.dict(os.environ, {"AGMAN_CONFIG": str(config), orchestrator.MAX_REVIEW_CYCLES_ENV: ""}), \
                patch.object(orchestrator, "read_review_cycle_state", return_value=None):
            state = orchestrator.prepare_review_cycle(pr, "example/project")
            self.assertEqual(state["max_cycles"], 1)
            self.assertFalse(state["automated_review_blocked"])
        state["cycles"] = [{"cycle": 1, "head_sha": "first", "overall_outcome": "fail"}]
        config.write_text('{"max_iterations": 10}')
        with patch.dict(os.environ, {"AGMAN_CONFIG": str(config)}), \
                patch.object(orchestrator, "read_review_cycle_state", return_value=state):
            next_state = orchestrator.prepare_review_cycle(pr, "example/project")
            self.assertEqual(next_state["max_cycles"], 1)
            self.assertTrue(next_state["automated_review_blocked"])
            self.assertTrue(next_state["escalation_required"])

    def test_scheduler_worker_uses_standalone_script_and_inherits_config(self):
        config = self.root / "settings.json"
        config.write_text('{"default": "invalid"}')
        command = orchestrator.worker_command_args(
            issue=1, repo="example/project", base="main", worktree_root=None,
            no_worktree=False, validation=None, model=None, profile=None, color=None,
            create_follow_up_issues=False, no_run_validations=False, worker_id=1,
        )
        self.assertEqual(Path(command[1]), ROOT / "scripts/agent_orchestrator.py")
        environment = dict(os.environ, AGMAN_CONFIG=str(config))
        result = subprocess.run(command, cwd=self.project, env=environment, text=True, capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("`default`", result.stderr)

    def test_run_uses_real_isolated_worktree_with_fake_external_clis(self):
        def git(*args):
            return subprocess.run(["git", "-C", str(self.project), *args],
                                  check=True, text=True, capture_output=True)

        git("symbolic-ref", "HEAD", "refs/heads/main")
        (self.project / "README.md").write_text("Test project\n")
        git("add", "README.md")
        git("-c", "user.name=Agman Test", "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "-m", "Initial test fixture")
        git("remote", "add", "origin", "https://github.com/example/project.git")
        before = git("rev-parse", "HEAD").stdout

        issue = {
            "number": 123, "title": "APP: Add feature", "state": "open",
            "html_url": "https://github.com/example/project/issues/123",
            "labels": [{"name": "agents"}, {"name": "agent-ready"}],
            "body": (ROOT / "examples/agent-issue.md").read_text().split("## Validation Commands")[0],
        }
        binaries = self.root / "fake-bin"
        binaries.mkdir()
        # A shell launcher keeps paths with spaces valid in the Python interpreter path.
        import shlex
        for name, source in {
            "gh": (
                "import json, sys\n"
                "if sys.argv[1:] == ['--version']: print('fake gh')\n"
                "elif sys.argv[1:] == ['api', 'repos/example/project/issues/123']:\n"
                f"    print({json.dumps(issue)!r})\n"
                "else: raise SystemExit('Unexpected gh operation: ' + repr(sys.argv[1:]))\n"
            ),
            "codex": (
                "import sys\nfrom pathlib import Path\n"
                "if sys.argv[1:] == ['--version']: print('fake codex')\n"
                "else:\n"
                "    assert sys.argv[1] == 'exec'\n"
                "    assert Path(sys.argv[sys.argv.index('--cd') + 1]) == Path.cwd()\n"
                "    Path('src').mkdir(exist_ok=True)\n"
                "    Path('src/feature.txt').write_text('implemented')\n"
            ),
        }.items():
            implementation = binaries / f"{name}.py"
            implementation.write_text(source)
            launcher = binaries / name
            launcher.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(implementation))} \"$@\"\n")
            launcher.chmod(0o755)
        settings = self.root / "settings.json"
        settings.write_text(json.dumps({"max_iterations": 5, "default": [
            f"{shlex.quote(sys.executable)} -c \"from pathlib import Path; assert Path('src/feature.txt').read_text() == 'implemented'\""
        ]}))
        result = self.cli(
            "-C", self.project, "--config", settings, "--max-iterations", "2", "run", "123",
            "--no-commit", "--no-push", "--no-open-pr", "--json",
            env=dict(os.environ, PATH=str(binaries) + os.pathsep + os.environ["PATH"],
                     AGENT_ORCHESTRATOR_MAX_REVIEW_CYCLES="4"),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        log = json.loads(result.stdout)
        worktree = Path(log["worktree"]["path"])
        self.assertEqual(worktree.parent, self.project.parent / "agents" / self.project.name)
        self.assertEqual(log["repo"], "example/project")
        self.assertEqual(log["review_cycle"]["max_cycles"], 2)
        self.assertEqual(log["changed_files"], ["src/feature.txt"])
        self.assertTrue(log["validation_results"][0]["passed"])
        self.assertTrue((self.project / ".git/agent-orchestrator/issue-123.json").exists())
        self.assertFalse((self.project / "src").exists())
        self.assertEqual(git("rev-parse", "HEAD").stdout, before)
        self.assertEqual(git("branch", "--show-current").stdout.strip(), "main")
        (worktree / "infrastructure").mkdir()
        (worktree / "infrastructure/forbidden.txt").write_text("outside the issue scope")
        result = self.cli("-C", self.project, "finish", "123", "--json")
        self.assertEqual(result.returncode, 1)
        self.assertIn("infrastructure/forbidden.txt matched forbidden paths", result.stderr)


if __name__ == "__main__":
    unittest.main()
