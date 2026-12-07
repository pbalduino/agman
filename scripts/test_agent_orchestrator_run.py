#!/usr/bin/env python3
"""Focused smoke tests for prompt extraction and PR body context."""

from __future__ import annotations

import importlib.util
import argparse
import contextlib
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path


SCRIPT_PATH = Path(__file__).with_name("agent_orchestrator.py")

spec = importlib.util.spec_from_file_location("agent_orchestrator", SCRIPT_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Could not load module from {SCRIPT_PATH}")
agent_orchestrator = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = agent_orchestrator
spec.loader.exec_module(agent_orchestrator)


ISSUE_BODY = """## Agent Execution Prompt

Implement prompt extraction and non-interactive Codex execution.
Respect the task contract and update the documentation.

## Execution Mode

repo-mutation

## Agent Task Contract

Commit summary: Added non-interactive execution from issue

Allowed paths:
- .github/scripts/**
- docs/**

Forbidden paths:
- backend/**
- mobile/**

Expected output:
- prompt extraction support
- non-interactive Codex execution support

Acceptance criteria:
- The orchestrator can extract `## Agent Execution Prompt` from an issue.
- The orchestrator can run `codex exec` with the extracted prompt.
"""


def test_extract_prompt_reads_named_issue_section() -> None:
    prompt = agent_orchestrator.extract_prompt(ISSUE_BODY)
    assert "Implement prompt extraction" in prompt
    assert "## Agent Task Contract" not in prompt


def test_validate_issue_prompt_rejects_mismatched_issue_number() -> None:
    issue = agent_orchestrator.IssueContext(
        number=257,
        title="TOOLS: Added issue-normalizer agent and agent-ready gating",
        body="",
        url="https://github.com/pbalduino/falcon/issues/257",
        state="OPEN",
        labels=[],
    )
    prompt = "You are working on pbalduino/falcon issue #253.\n\nGoal:\nDo the work."

    try:
        agent_orchestrator.validate_issue_prompt(issue, prompt)
    except agent_orchestrator.OrchestratorError as exc:
        assert "found #253, expected #257" in str(exc)
    else:
        raise AssertionError("Expected mismatched prompt issue number to raise OrchestratorError.")


def test_extract_contract_block_reads_expected_output_and_acceptance_criteria() -> None:
    expected_output = agent_orchestrator.extract_contract_block(ISSUE_BODY, "Expected output")
    acceptance = agent_orchestrator.extract_contract_block(ISSUE_BODY, "Acceptance criteria")

    assert expected_output == [
        "prompt extraction support",
        "non-interactive Codex execution support",
    ]
    assert acceptance == [
        "The orchestrator can extract `## Agent Execution Prompt` from an issue.",
        "The orchestrator can run `codex exec` with the extracted prompt.",
    ]


def test_extract_contract_value_reads_commit_summary() -> None:
    commit_summary = agent_orchestrator.extract_contract_value(ISSUE_BODY, "Commit summary")
    assert commit_summary == "Added non-interactive execution from issue"


def test_extract_execution_mode_defaults_to_repo_mutation() -> None:
    assert agent_orchestrator.extract_execution_mode("## Agent Execution Prompt\n\nDo work.\n") == "repo-mutation"


def test_extract_execution_mode_reads_github_mutation() -> None:
    body = """## Execution Mode

github-mutation
"""
    assert agent_orchestrator.extract_execution_mode(body) == "github-mutation"


def test_build_pr_body_includes_review_context() -> None:
    body = agent_orchestrator.build_pr_body(
        {
            "issue": {
                "number": 165,
                "title": "AGENTS: Add non-interactive execution from issue",
                "url": "https://github.com/pbalduino/falcon/issues/165",
            },
            "execution_mode": "github-mutation",
            "repo": "pbalduino/falcon",
            "base_branch": "main",
            "branch": "agent/165-added-non-interactive-codex-execution-from-issue",
            "dependencies": [],
            "allowed_paths": [".github/scripts/**", "docs/**"],
            "forbidden_paths": ["backend/**", "mobile/**"],
            "changed_files": [".github/scripts/agent_orchestrator.py", "docs/AGENT_ORCHESTRATION_WORKFLOW.md"],
            "validation_results": [
                {"command": "python3 .github/scripts/agent_orchestrator.py --help", "passed": True}
            ],
            "execution_prompt": "Implement prompt extraction and non-interactive Codex execution.\n\nAdditional orchestration instructions:\n- If you create or propose a commit message, use exactly this format: `Added non-interactive execution from issue (#165)`.\n- The commit subject must be a past tense summary followed by the GitHub issue reference in parentheses.",
            "task_contract": {
                "commit_summary": "Added non-interactive execution from issue",
                "expected_output": ["prompt extraction support"],
                "acceptance_criteria": ["The orchestrator can run `codex exec` with the extracted prompt."],
            },
            "codex": {
                "command": "codex exec --cd /tmp/worktree prompt",
                "exit_code": 0,
            },
            "mutated_issues": [
                {"number": 165, "changed_fields": ["body", "labels"]},
            ],
            "commit": {"sha": "abc123", "message": "Added non-interactive execution from issue (#165)"},
            "pr": {"draft": True},
        }
    )

    assert "## Review Context" in body
    assert "## Acceptance Criteria" in body
    assert "## Review Cycle" in body
    assert "## Follow-up Issues\nNone." in body
    assert "## Scope Guardrails" in body
    assert "- .github/scripts/**" in body
    assert "- backend/**" in body
    assert "- Maximum automated review cycles: 3" in body
    assert "Repeat automated review of the same PR head SHA is blocked to prevent review loops." in body
    assert "## Agent Execution Prompt" in body
    assert "## Automation" in body
    assert "## GitHub Issue Mutations" in body
    assert "- Execution mode: `github-mutation`" in body
    assert "#165 (body, labels)" in body
    assert "This PR was prepared by the local agent orchestrator and is never auto-merged." in body


def test_build_commit_message_uses_past_tense_summary_with_issue_number() -> None:
    message = agent_orchestrator.build_commit_message(
        agent_orchestrator.IssueContext(
            number=165,
            title="AGENTS: Add non-interactive execution from issue",
            body="## Agent Task Contract\n\nCommit summary: Added non-interactive execution from issue\n",
            url="https://github.com/pbalduino/falcon/issues/165",
            state="OPEN",
            labels=[],
        )
    )

    assert message == "Added non-interactive execution from issue (#165)"


def test_build_commit_message_falls_back_to_issue_title_when_commit_summary_missing() -> None:
    message = agent_orchestrator.build_commit_message(
        agent_orchestrator.IssueContext(
            number=165,
            title="AGENTS: Added non-interactive execution from issue",
            body="",
            url="https://github.com/pbalduino/falcon/issues/165",
            state="OPEN",
            labels=[],
        )
    )

    assert message == "Added non-interactive execution from issue (#165)"


def test_build_execution_prompt_appends_commit_message_instructions() -> None:
    prompt = agent_orchestrator.build_execution_prompt(
        agent_orchestrator.IssueContext(
            number=165,
            title="AGENTS: Add non-interactive execution from issue",
            body="## Agent Task Contract\n\nCommit summary: Added non-interactive execution from issue\n",
            url="https://github.com/pbalduino/falcon/issues/165",
            state="OPEN",
            labels=[],
        ),
        "Implement prompt extraction and non-interactive Codex execution.",
    )

    assert "Implement prompt extraction and non-interactive Codex execution." in prompt
    assert "Added non-interactive execution from issue (#165)" in prompt
    assert "past tense summary" in prompt
    assert "Always keep the trailing `(#165)` suffix unchanged." in prompt


def test_build_rework_prompt_includes_structured_review_delta_and_inline_comments() -> None:
    prompt = agent_orchestrator.build_rework_prompt(
        agent_orchestrator.IssueContext(
            number=238,
            title="AGENTS: Add code-agent rework mode from PR feedback",
            body="## Agent Task Contract\n\nCommit summary: Added code-agent rework mode from PR feedback\n",
            url="https://github.com/pbalduino/falcon/issues/238",
            state="OPEN",
            labels=[],
        ),
        "Apply the requested rework.",
        {
            "pr": {
                "number": 301,
                "title": "Closes #238: Rework target",
                "url": "https://github.com/pbalduino/falcon/pull/301",
                "base_branch": "main",
                "head_branch": "agent/238-added-code-agent-rework-mode-from-pr-feedback",
                "head_sha": "sha-301",
                "is_draft": True,
            },
            "source_issue": 238,
            "structured_summary": {
                "review_outcome": {
                    "overall_outcome": "fail",
                }
            },
            "inline_comments": [
                {
                    "id": 44,
                    "path": ".github/scripts/agent_orchestrator.py",
                    "line": 123,
                    "side": "RIGHT",
                    "commit_id": "sha-301",
                    "created_at": "2026-05-14T12:00:00+00:00",
                    "url": "https://github.com/pbalduino/falcon/pull/301#discussion_r44",
                    "author": "reviewer",
                    "body": "Please reuse the existing PR metadata.",
                }
            ],
        },
    )

    assert "Review-delta rework instructions:" in prompt
    assert "existing PR #301" in prompt
    assert "Preserve the existing PR branch `agent/238-added-code-agent-rework-mode-from-pr-feedback`" in prompt
    assert '"overall_outcome": "fail"' in prompt
    assert '"path": ".github/scripts/agent_orchestrator.py"' in prompt
    assert "Please reuse the existing PR metadata." in prompt


def test_gh_pr_review_comments_fetches_all_pages() -> None:
    original_run_command = agent_orchestrator.run_command
    captured_commands: list[list[str]] = []

    class Completed:
        def __init__(self, stdout: str) -> None:
            self.stdout = stdout

    try:
        def fake_run_command(command, cwd=None, capture_output=True, check=True):
            captured_commands.append(command)
            return Completed('[[{"id": 1, "body": "first"}], [{"id": 2, "body": "second"}]]')

        agent_orchestrator.run_command = fake_run_command
        comments = agent_orchestrator.gh_pr_review_comments("pbalduino/falcon", 301)
    finally:
        agent_orchestrator.run_command = original_run_command

    assert captured_commands == [
        [
            "gh",
            "api",
            "--paginate",
            "--slurp",
            "repos/pbalduino/falcon/pulls/301/comments?per_page=100",
        ]
    ]
    assert comments == [
        {"id": 1, "body": "first"},
        {"id": 2, "body": "second"},
    ]


def test_run_gh_read_command_retries_transient_timeout() -> None:
    original_run_command = agent_orchestrator.run_command
    original_sleep = agent_orchestrator.time.sleep
    calls: list[list[str]] = []
    sleeps: list[int] = []

    class Completed:
        def __init__(self, stdout: str) -> None:
            self.stdout = stdout

    try:
        def fake_run_command(command, cwd=None, capture_output=True, check=True):
            calls.append(command)
            if len(calls) == 1:
                raise subprocess.CalledProcessError(
                    1,
                    command,
                    output="",
                    stderr='Post "https://api.github.com/graphql": dial tcp 4.228.31.149:443: i/o timeout',
                )
            return Completed('{"ok": true}')

        agent_orchestrator.run_command = fake_run_command
        agent_orchestrator.time.sleep = lambda seconds: sleeps.append(seconds)

        completed = agent_orchestrator.run_gh_read_command(["gh", "issue", "view", "63"])
    finally:
        agent_orchestrator.run_command = original_run_command
        agent_orchestrator.time.sleep = original_sleep

    assert completed.stdout == '{"ok": true}'
    assert calls == [["gh", "issue", "view", "63"], ["gh", "issue", "view", "63"]]
    assert sleeps == [agent_orchestrator.GH_FETCH_RETRY_DELAY_SECONDS]


def test_run_gh_read_command_does_not_retry_non_transient_failure() -> None:
    original_run_command = agent_orchestrator.run_command
    original_sleep = agent_orchestrator.time.sleep
    calls: list[list[str]] = []
    sleeps: list[int] = []

    try:
        def fake_run_command(command, cwd=None, capture_output=True, check=True):
            calls.append(command)
            raise subprocess.CalledProcessError(
                1,
                command,
                output="",
                stderr="authentication failed",
            )

        agent_orchestrator.run_command = fake_run_command
        agent_orchestrator.time.sleep = lambda seconds: sleeps.append(seconds)

        try:
            agent_orchestrator.run_gh_read_command(["gh", "pr", "view", "228"])
            raise AssertionError("expected CalledProcessError")
        except subprocess.CalledProcessError as exc:
            assert exc.stderr == "authentication failed"
    finally:
        agent_orchestrator.run_command = original_run_command
        agent_orchestrator.time.sleep = original_sleep

    assert calls == [["gh", "pr", "view", "228"]]
    assert sleeps == []


def test_gh_issue_json_uses_rest_issue_payload() -> None:
    original_run_gh_read_command = agent_orchestrator.run_gh_read_command
    captured_commands: list[list[str]] = []

    class Completed:
        def __init__(self, stdout: str) -> None:
            self.stdout = stdout

    try:
        def fake_run_gh_read_command(command, attempts=3, delay_seconds=2):
            captured_commands.append(command)
            return Completed(
                json.dumps(
                    {
                        "number": 63,
                        "title": "Issue title",
                        "body": "Issue body",
                        "html_url": "https://github.com/pbalduino/falcon/issues/63",
                        "state": "open",
                        "labels": [{"name": "agents"}],
                    }
                )
            )

        agent_orchestrator.run_gh_read_command = fake_run_gh_read_command
        payload = agent_orchestrator.gh_issue_json("pbalduino/falcon", 63)
    finally:
        agent_orchestrator.run_gh_read_command = original_run_gh_read_command

    assert captured_commands == [["gh", "api", "repos/pbalduino/falcon/issues/63"]]
    assert payload == {
        "number": 63,
        "title": "Issue title",
        "body": "Issue body",
        "url": "https://github.com/pbalduino/falcon/issues/63",
        "state": "open",
        "labels": [{"name": "agents"}],
    }


def test_gh_pr_json_uses_rest_pull_and_issue_payloads() -> None:
    original_run_gh_read_command = agent_orchestrator.run_gh_read_command
    captured_commands: list[list[str]] = []

    class Completed:
        def __init__(self, stdout: str) -> None:
            self.stdout = stdout

    try:
        def fake_run_gh_read_command(command, attempts=3, delay_seconds=2):
            captured_commands.append(command)
            if command == ["gh", "api", "repos/pbalduino/falcon/pulls/228"]:
                return Completed(
                    json.dumps(
                        {
                            "number": 228,
                            "title": "Pull title",
                            "body": "Pull body",
                            "html_url": "https://github.com/pbalduino/falcon/pull/228",
                            "draft": True,
                            "base": {"ref": "main"},
                            "head": {"ref": "agent/63-branch", "sha": "sha-228"},
                        }
                    )
                )
            return Completed(
                json.dumps(
                    {
                        "title": "Issue-backed PR title",
                        "body": "Issue-backed PR body",
                        "html_url": "https://github.com/pbalduino/falcon/pull/228",
                        "labels": [{"name": "agents"}],
                    }
                )
            )

        agent_orchestrator.run_gh_read_command = fake_run_gh_read_command
        payload = agent_orchestrator.gh_pr_json("pbalduino/falcon", 228)
    finally:
        agent_orchestrator.run_gh_read_command = original_run_gh_read_command

    assert captured_commands == [
        ["gh", "api", "repos/pbalduino/falcon/pulls/228"],
        ["gh", "api", "repos/pbalduino/falcon/issues/228"],
    ]
    assert payload == {
        "number": 228,
        "title": "Issue-backed PR title",
        "body": "Issue-backed PR body",
        "url": "https://github.com/pbalduino/falcon/pull/228",
        "baseRefName": "main",
        "headRefName": "agent/63-branch",
        "headRefOid": "sha-228",
        "isDraft": True,
        "labels": [{"name": "agents"}],
    }


def test_load_review_delta_filters_outdated_and_resolved_review_comments() -> None:
    original_gh_pr_json = agent_orchestrator.gh_pr_json
    original_read_review_log = agent_orchestrator.read_review_log
    original_gh_pr_review_comments = agent_orchestrator.gh_pr_review_comments
    original_gh_pr_review_threads = agent_orchestrator.gh_pr_review_threads
    try:
        agent_orchestrator.gh_pr_json = lambda repo, pr_number: {
            "number": 301,
            "title": "Closes #238: Rework target",
            "body": "## Summary\n- Closes #238\n",
            "url": "https://github.com/pbalduino/falcon/pull/301",
            "baseRefName": "main",
            "headRefName": "agent/238-added-code-agent-rework-mode-from-pr-feedback",
            "headRefOid": "sha-301",
            "isDraft": True,
            "labels": [],
        }
        agent_orchestrator.read_review_log = lambda pr_number: {
            "pr": {"head_sha": "sha-301"},
            "structured_summary": {"review_outcome": {"overall_outcome": "fail"}},
        }
        agent_orchestrator.gh_pr_review_comments = lambda repo, pr_number: [
            {
                "id": 44,
                "node_id": "node-44",
                "path": ".github/scripts/agent_orchestrator.py",
                "line": 123,
                "side": "RIGHT",
                "commit_id": "sha-301",
                "created_at": "2026-05-14T12:00:00+00:00",
                "html_url": "https://github.com/pbalduino/falcon/pull/301#discussion_r44",
                "user": {"login": "reviewer"},
                "body": "Please reuse the existing PR metadata.",
            },
            {
                "id": 45,
                "node_id": "node-45",
                "path": ".github/scripts/agent_orchestrator.py",
                "line": 124,
                "side": "RIGHT",
                "commit_id": "sha-old",
                "created_at": "2026-05-14T12:05:00+00:00",
                "html_url": "https://github.com/pbalduino/falcon/pull/301#discussion_r45",
                "user": {"login": "reviewer"},
                "body": "This outdated thread should be ignored.",
            },
            {
                "id": 46,
                "node_id": "node-46",
                "path": ".github/scripts/agent_orchestrator.py",
                "line": 125,
                "side": "RIGHT",
                "commit_id": "sha-301",
                "created_at": "2026-05-14T12:10:00+00:00",
                "html_url": "https://github.com/pbalduino/falcon/pull/301#discussion_r46",
                "user": {"login": "reviewer"},
                "body": "This resolved thread should be ignored.",
            },
        ]
        agent_orchestrator.gh_pr_review_threads = lambda repo, pr_number: [
            {
                "isResolved": False,
                "isOutdated": False,
                "comments": {"nodes": [{"id": "node-44", "databaseId": 44}]},
            },
            {
                "isResolved": False,
                "isOutdated": True,
                "comments": {"nodes": [{"id": "node-45", "databaseId": 45}]},
            },
            {
                "isResolved": True,
                "isOutdated": False,
                "comments": {"nodes": [{"id": "node-46", "databaseId": 46}]},
            },
        ]

        review_delta = agent_orchestrator.load_review_delta("pbalduino/falcon", 301)
    finally:
        agent_orchestrator.gh_pr_json = original_gh_pr_json
        agent_orchestrator.read_review_log = original_read_review_log
        agent_orchestrator.gh_pr_review_comments = original_gh_pr_review_comments
        agent_orchestrator.gh_pr_review_threads = original_gh_pr_review_threads

    assert review_delta["inline_comments"] == [
        {
            "id": 44,
            "path": ".github/scripts/agent_orchestrator.py",
            "line": 123,
            "side": "RIGHT",
            "commit_id": "sha-301",
            "created_at": "2026-05-14T12:00:00+00:00",
            "url": "https://github.com/pbalduino/falcon/pull/301#discussion_r44",
            "author": "reviewer",
            "body": "Please reuse the existing PR metadata.",
        }
    ]


def test_compare_issue_snapshots_detects_body_and_label_updates() -> None:
    changed = agent_orchestrator.compare_issue_snapshots(
        [
            {
                "number": 182,
                "title": "Normalize backlog",
                "body": "before",
                "url": "https://github.com/pbalduino/falcon/issues/182",
                "state": "OPEN",
                "labels": ["agents"],
                "assignees": [],
                "milestone": "",
            }
        ],
        [
            {
                "number": 182,
                "title": "Normalize backlog",
                "body": "after",
                "url": "https://github.com/pbalduino/falcon/issues/182",
                "state": "OPEN",
                "labels": ["agent-ready", "agents"],
                "assignees": [],
                "milestone": "",
            }
        ],
    )

    assert changed == [
        {
            "number": 182,
            "url": "https://github.com/pbalduino/falcon/issues/182",
            "changed_fields": ["body", "labels"],
        }
    ]


def test_normalize_issue_for_execution_builds_deterministic_agent_ready_contract() -> None:
    issue = agent_orchestrator.IssueContext(
        number=257,
        title="TOOLS: Add issue-normalizer agent and agent-ready gating",
        body="""## Summary

Normalize raw GitHub issues into deterministic execution contracts for the agent orchestrator.

## Acceptance Criteria

- [ ] Raw issues are transformed into a stable contract shape.
- [ ] The original human-authored issue content is preserved verbatim.
""",
        url="https://github.com/pbalduino/falcon/issues/257",
        state="OPEN",
        labels=["agents", "tools"],
    )

    normalized = agent_orchestrator.normalize_issue_for_execution(issue)

    assert normalized.successful is True
    assert normalized.commit_summary == "Added issue-normalizer agent and agent-ready gating"
    assert normalized.allowed_paths == [".github/**", "docs/**", "scripts/**", "README.md", "Makefile"]
    assert "backend/**" in normalized.forbidden_paths
    assert normalized.acceptance_criteria == [
        "Raw issues are transformed into a stable contract shape.",
        "The original human-authored issue content is preserved verbatim.",
    ]
    assert normalized.normalized_body is not None
    assert "## Agent Task Contract" in normalized.normalized_body
    assert "Commit summary: Added issue-normalizer agent and agent-ready gating" in normalized.normalized_body
    assert "## Agent Execution Prompt" in normalized.normalized_body
    assert "## Original Human Issue" in normalized.normalized_body
    assert "Normalize raw GitHub issues into deterministic execution contracts" in normalized.normalized_body


def test_normalize_issue_for_execution_detects_operational_ambiguity() -> None:
    issue = agent_orchestrator.IssueContext(
        number=258,
        title="Improve issue normalization",
        body="""## Summary

Make the backlog cleaner.
""",
        url="https://github.com/pbalduino/falcon/issues/258",
        state="OPEN",
        labels=["agents"],
    )

    normalized = agent_orchestrator.normalize_issue_for_execution(issue)

    assert normalized.successful is False
    assert normalized.normalized_body is None
    assert "Normalization requires at least one bullet or checklist item in `## Acceptance Criteria`." in normalized.ambiguities
    assert "No deterministic path scope could be inferred from the issue title prefix or labels." in normalized.ambiguities


def test_apply_issue_normalization_gates_agent_ready_and_posts_audit_comment() -> None:
    original_snapshot = agent_orchestrator.gh_issue_snapshot_json
    original_update = agent_orchestrator.gh_update_issue_contract
    original_comment = agent_orchestrator.gh_issue_comment
    updates: list[dict[str, object]] = []
    comments: list[str] = []
    state = {
        "number": 257,
        "title": "TOOLS: Add issue-normalizer agent and agent-ready gating",
        "body": "before",
        "url": "https://github.com/pbalduino/falcon/issues/257",
        "state": "OPEN",
        "labels": [{"name": "agents"}],
        "assignees": [],
        "milestone": None,
    }
    try:
        agent_orchestrator.gh_issue_snapshot_json = lambda repo, issue_number: dict(state)

        def fake_update(repo, issue_number, body=None, add_labels=None, remove_labels=None):
            updates.append(
                {
                    "repo": repo,
                    "issue": issue_number,
                    "body": body,
                    "add_labels": list(add_labels or []),
                    "remove_labels": list(remove_labels or []),
                }
            )
            if body is not None:
                state["body"] = body
            labels = {
                item["name"]
                for item in state["labels"]
                if isinstance(item, dict) and item.get("name")
            }
            labels.update(add_labels or [])
            labels.difference_update(remove_labels or [])
            state["labels"] = [{"name": value} for value in sorted(labels)]

        agent_orchestrator.gh_update_issue_contract = fake_update
        agent_orchestrator.gh_issue_comment = lambda repo, issue_number, body: comments.append(body)

        issue = agent_orchestrator.IssueContext(
            number=257,
            title="TOOLS: Add issue-normalizer agent and agent-ready gating",
            body="""## Summary

Normalize raw GitHub issues into deterministic execution contracts for the agent orchestrator.

## Acceptance Criteria

- [ ] Raw issues are transformed into a stable contract shape.
""",
            url="https://github.com/pbalduino/falcon/issues/257",
            state="OPEN",
            labels=["agents", "tools"],
        )
        normalization = agent_orchestrator.normalize_issue_for_execution(issue)

        result = agent_orchestrator.apply_issue_normalization(
            "pbalduino/falcon",
            issue,
            normalization,
        )
    finally:
        agent_orchestrator.gh_issue_snapshot_json = original_snapshot
        agent_orchestrator.gh_update_issue_contract = original_update
        agent_orchestrator.gh_issue_comment = original_comment

    assert updates[0]["add_labels"] == ["agent-ready"]
    assert updates[0]["remove_labels"] == []
    assert isinstance(updates[0]["body"], str) and "## Agent Task Contract" in str(updates[0]["body"])
    assert result["successful"] is True
    assert result["label_action"] == "added"
    assert result["changed_fields"] == ["body", "labels"]
    assert comments
    assert "Issue normalization completed for #257." in comments[0]
    assert "- Agent-ready label: `added`" in comments[0]


def test_gh_update_issue_contract_skips_empty_edit() -> None:
    original_run_command = agent_orchestrator.run_command
    calls: list[list[str]] = []
    try:
        agent_orchestrator.run_command = lambda args, **kwargs: calls.append(list(args))
        agent_orchestrator.gh_update_issue_contract("pbalduino/falcon", 258)
    finally:
        agent_orchestrator.run_command = original_run_command

    assert calls == []


def test_parse_follow_up_issues_reads_structured_entries() -> None:
    body = """# PR for issue #168

## Follow-up Issues

- Title: BACKEND: Added authorization middleware for role checks
  Labels: backend, security, task, agent-ready
  Depends on: #157
  Summary: Add middleware to require one or more canonical roles on protected routes.
"""
    follow_ups = agent_orchestrator.parse_follow_up_issues(body)

    assert follow_ups == [
        {
            "title": "BACKEND: Added authorization middleware for role checks",
            "labels": ["backend", "security", "task", "agent-ready"],
            "depends_on": 157,
            "summary": "Add middleware to require one or more canonical roles on protected routes.",
        }
    ]


def test_build_follow_up_issue_body_includes_dependency_metadata() -> None:
    body = agent_orchestrator.build_follow_up_issue_body(
        {
            "title": "BACKEND: Added authorization middleware for role checks",
            "labels": ["backend", "security"],
            "depends_on": 157,
            "summary": "Add middleware to require one or more canonical roles on protected routes.",
        },
        {
            "issue": {
                "number": 168,
                "title": "TOOLS: Added follow-up issue creation from agent runs",
                "url": "https://github.com/pbalduino/falcon/issues/168",
            },
            "branch": "agent/168-added-follow-up-issue-creation-from-agent-runs",
            "pr": {"url": "https://github.com/pbalduino/falcon/pull/200"},
        },
    )

    assert "Depends on #157" in body
    assert "Discovered while completing #168" in body
    assert "Source PR: https://github.com/pbalduino/falcon/pull/200" in body


def test_create_follow_up_issues_deduplicates_by_full_identity_not_title_only() -> None:
    original_ensure_gh_available = agent_orchestrator.ensure_gh_available
    original_gh_create_issue = agent_orchestrator.gh_create_issue
    created_titles: list[str] = []
    try:
        agent_orchestrator.ensure_gh_available = lambda: None
        agent_orchestrator.gh_create_issue = lambda repo, title, body, labels: (
            created_titles.append(title) or {"number": len(created_titles), "title": title}
        )

        created = agent_orchestrator.create_follow_up_issues(
            {
                "repo": "pbalduino/falcon",
                "branch": "agent/256-added-issue-normalizer-agent-and-agent-ready-gating",
                "issue": {
                    "number": 256,
                    "title": "TOOLS: Added issue-normalizer agent and agent-ready gating",
                    "url": "https://github.com/pbalduino/falcon/issues/256",
                },
                "follow_up_issues": [
                    {
                        "title": "BACKEND: Added authorization middleware for role checks",
                        "summary": "Protect routes with one-or-more canonical roles.",
                        "labels": ["backend", "security"],
                    },
                    {
                        "title": "BACKEND: Added authorization middleware for role checks",
                        "summary": "Backfill authorization coverage for schedule routes.",
                        "labels": ["backend", "security"],
                    },
                ],
            }
        )
    finally:
        agent_orchestrator.ensure_gh_available = original_ensure_gh_available
        agent_orchestrator.gh_create_issue = original_gh_create_issue

    assert created_titles == [
        "BACKEND: Added authorization middleware for role checks",
        "BACKEND: Added authorization middleware for role checks",
    ]
    assert len(created) == 2
    assert created[0]["summary"] != created[1]["summary"]


def test_build_codex_exec_command_uses_separator_before_prompt() -> None:
    original_ensure_codex_available = agent_orchestrator.ensure_codex_available
    try:
        agent_orchestrator.ensure_codex_available = lambda: None
        args = argparse.Namespace(model="gpt-5", profile="fast", color="never")
        command = agent_orchestrator.build_codex_exec_command(
            "Fix parsing.\n- allowed\n- docs",
            Path("/tmp/worktree"),
            args,
        )
    finally:
        agent_orchestrator.ensure_codex_available = original_ensure_codex_available

    assert command == [
        "codex",
        "exec",
        "--cd",
        "/tmp/worktree",
        "--sandbox",
        "danger-full-access",
        "--model",
        "gpt-5",
        "--profile",
        "fast",
        "--color",
        "never",
        "--",
        "Fix parsing.\n- allowed\n- docs",
    ]


def test_review_summary_extractors_parse_pr_body_sections() -> None:
    body = """# PR for issue #165

## Summary
- Closes #165

## Follow-up Issues
None.

## Scope Guardrails
Allowed paths:
- .github/scripts/**
Forbidden paths:
- backend/**

## Dependency Check
- #155 (closed)

## Validation
- `python3 -m py_compile .github/scripts/agent_orchestrator.py` (passed)

## Changed Files
- `.github/scripts/agent_orchestrator.py`
"""

    assert agent_orchestrator.extract_source_issue_number_from_pr_body(body) == 165
    assert agent_orchestrator.extract_changed_files_from_pr_body(body) == [
        ".github/scripts/agent_orchestrator.py"
    ]
    assert agent_orchestrator.extract_validation_results_from_pr_body(body) == [
        {
            "command": "python3 -m py_compile .github/scripts/agent_orchestrator.py",
            "passed": True,
        }
    ]
    assert agent_orchestrator.extract_dependency_results_from_pr_body(body) == [
        {"issue": 155, "state": "closed"}
    ]
    assert agent_orchestrator.extract_path_block(body, "Allowed paths") == [
        ".github/scripts/**"
    ]
    assert agent_orchestrator.extract_path_block(body, "Forbidden paths") == [
        "backend/**"
    ]


def test_review_summary_extractors_parse_validation_results_heading() -> None:
    body = """# PR for issue #248

## Summary
- Closes #248

## Validation Results
- `python3 -m py_compile .github/scripts/agent_orchestrator.py` ✅
- `python3 .github/scripts/test_agent_orchestrator_run.py` ✅
"""

    assert agent_orchestrator.extract_validation_results_from_pr_body(body) == [
        {
            "command": "python3 -m py_compile .github/scripts/agent_orchestrator.py",
            "passed": True,
        },
        {
            "command": "python3 .github/scripts/test_agent_orchestrator_run.py",
            "passed": True,
        },
    ]


def test_extract_path_block_strips_inline_code_fences() -> None:
    body = """## Scope Guardrails
Allowed paths:
- `.github/scripts/**`
- `docs/**`
- `Makefile`
Forbidden paths:
- `backend/**`
"""

    assert agent_orchestrator.extract_path_block(body, "Allowed paths") == [
        ".github/scripts/**",
        "docs/**",
        "Makefile",
    ]
    assert agent_orchestrator.extract_path_block(body, "Forbidden paths") == [
        "backend/**"
    ]


def test_extract_path_block_ignores_none_recorded_sentinels() -> None:
    body = """## Scope Guardrails
Allowed paths:
- None recorded.
Forbidden paths:
- None.
"""

    assert agent_orchestrator.extract_path_block(body, "Allowed paths") == []
    assert agent_orchestrator.extract_path_block(body, "Forbidden paths") == []


def test_validation_commands_for_paths_matches_backend_rule() -> None:
    original_load_validation_config = agent_orchestrator.load_validation_config

    try:
        agent_orchestrator.load_validation_config = lambda: {
            "default": [],
            "path_rules": [
                {
                    "matches_any": ["backend/**", "README.md"],
                    "commands": ["cd backend && go test ./..."],
                }
            ],
        }

        commands = agent_orchestrator.validation_commands_for_paths(
            ["backend/pkg/config/config.go", "README.md"]
        )
    finally:
        agent_orchestrator.load_validation_config = original_load_validation_config

    assert commands == ["cd backend && go test ./..."]


def test_review_pull_request_fails_when_validation_mutates_tracked_files() -> None:
    pr = agent_orchestrator.PullRequestContext(
        number=228,
        title="Review target",
        body="""## Summary
- Closes #228

## Scope Guardrails
Allowed paths:
- .github/scripts/**
Forbidden paths:
- backend/**

## Dependency Check
- #200 (closed)

## Validation
- `python3 -m py_compile .github/scripts/agent_orchestrator.py` (passed)

## Changed Files
- `.github/scripts/agent_orchestrator.py`
""",
        url="https://github.com/pbalduino/falcon/pull/228",
        base_branch="main",
        head_branch="agent/228-review",
        head_sha="abc123",
        is_draft=True,
    )

    original_changed_files = agent_orchestrator.gh_pr_changed_files
    original_create_review_worktree = agent_orchestrator.create_review_worktree
    original_run_validations = agent_orchestrator.run_validations
    original_tracked_worktree_modifications = agent_orchestrator.tracked_worktree_modifications
    original_remove_review_worktree = agent_orchestrator.remove_review_worktree
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.gh_pr_changed_files = lambda repo, pr_number: [
                ".github/scripts/agent_orchestrator.py"
            ]
            agent_orchestrator.create_review_worktree = lambda pr_number, head_sha: Path("/tmp/review-worktree")
            agent_orchestrator.run_validations = lambda commands, cwd=None: [
                {
                    "command": "python3 -m py_compile .github/scripts/agent_orchestrator.py",
                    "exit_code": 0,
                    "passed": True,
                    "stdout": "",
                    "stderr": "",
                }
            ]
            agent_orchestrator.tracked_worktree_modifications = lambda cwd: [
                ".github/scripts/agent_orchestrator.py"
            ]
            agent_orchestrator.remove_review_worktree = lambda cwd: None

            review_log = agent_orchestrator.review_pull_request(
                pr,
                repo="pbalduino/falcon",
                run_validation_commands=True,
            )
    finally:
        agent_orchestrator.gh_pr_changed_files = original_changed_files
        agent_orchestrator.create_review_worktree = original_create_review_worktree
        agent_orchestrator.run_validations = original_run_validations
        agent_orchestrator.tracked_worktree_modifications = original_tracked_worktree_modifications
        agent_orchestrator.remove_review_worktree = original_remove_review_worktree
        agent_orchestrator.shared_state_dir = original_shared_state_dir

    assert review_log["overall_outcome"] == agent_orchestrator.REVIEW_STATUS_FAIL
    assert review_log["validation_side_effects"] == [
        ".github/scripts/agent_orchestrator.py"
    ]
    validation_entry = next(
        item for item in review_log["checklist"] if item["name"] == "Validation Success"
    )
    assert validation_entry["status"] == agent_orchestrator.REVIEW_STATUS_FAIL
    assert validation_entry["findings"] == [
        {
            "check": "Validation Success",
            "severity": agent_orchestrator.REVIEW_SEVERITY_CRITICAL,
            "summary": "Recorded validation evidence is missing, failing, or mutates tracked files.",
            "details": "validation re-run modified tracked files in the detached review worktree: .github/scripts/agent_orchestrator.py",
            "blocking": True,
        }
    ]
    assert "modified tracked files" in validation_entry["evidence"]
    assert review_log["findings"] == validation_entry["findings"]
    assert review_log["validation_re_run_requested"] is True
    assert review_log["recorded_validation_results"] == [
        {
            "command": "python3 -m py_compile .github/scripts/agent_orchestrator.py",
            "passed": True,
        }
    ]
    assert review_log["structured_summary"]["validations"] == {
        "re_run_requested": True,
        "recorded_validations_count": 1,
        "re_run_validations_count": 1,
        "passed_re_runs_count": 1,
        "failed_re_runs_count": 0,
        "side_effect_count": 1,
        "side_effects": [".github/scripts/agent_orchestrator.py"],
        "results": [
            {
                "command": "python3 -m py_compile .github/scripts/agent_orchestrator.py",
                "exit_code": 0,
                "passed": True,
                "stdout": "",
                "stderr": "",
            }
        ],
    }


def test_review_pull_request_reuses_validate_paths_semantics() -> None:
    pr = agent_orchestrator.PullRequestContext(
        number=243,
        title="Review target",
        body="""## Summary
- Closes #243

## Scope Guardrails
Allowed paths:
- backend/**
- .github/scripts/agent_orchestrator.py
Forbidden paths:
- docs/**

## Dependency Check
None.

## Validation
None.

## Changed Files
- `backend/internal/domain/role.go`
- `.github/scripts/agent_orchestrator.py`
- `docs/AGENT_ORCHESTRATION_WORKFLOW.md`
""",
        url="https://github.com/pbalduino/falcon/pull/243",
        base_branch="main",
        head_branch="agent/243-review",
        head_sha="abc123",
        is_draft=True,
    )

    changed_files = [
        "backend/internal/domain/role.go",
        ".github/scripts/agent_orchestrator.py",
        "docs/AGENT_ORCHESTRATION_WORKFLOW.md",
    ]
    expected_violations = agent_orchestrator.collect_path_violations(
        changed_files,
        ["backend/**", ".github/scripts/agent_orchestrator.py"],
        ["docs/**"],
    )

    original_changed_files = agent_orchestrator.gh_pr_changed_files
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.gh_pr_changed_files = lambda repo, pr_number: list(changed_files)
            review_log = agent_orchestrator.review_pull_request(
                pr,
                repo="pbalduino/falcon",
                run_validation_commands=False,
            )
    finally:
        agent_orchestrator.gh_pr_changed_files = original_changed_files
        agent_orchestrator.shared_state_dir = original_shared_state_dir

    assert expected_violations == [
        "docs/AGENT_ORCHESTRATION_WORKFLOW.md matched forbidden paths"
    ]
    scope_entry = next(
        item for item in review_log["checklist"] if item["name"] == "Scope Discipline"
    )
    allowed_paths_entry = next(
        item for item in review_log["checklist"] if item["name"] == "Allowed Path Compliance"
    )

    assert review_log["overall_outcome"] == agent_orchestrator.REVIEW_STATUS_FAIL
    assert scope_entry["status"] == agent_orchestrator.REVIEW_STATUS_FAIL
    assert allowed_paths_entry["status"] == agent_orchestrator.REVIEW_STATUS_FAIL
    for violation in expected_violations:
        assert violation in scope_entry["evidence"]
        assert violation in allowed_paths_entry["evidence"]


def test_review_pull_request_records_non_blocking_follow_up_findings() -> None:
    pr = agent_orchestrator.PullRequestContext(
        number=244,
        title="Review target",
        body="""## Summary
- Closes #244

## Follow-up Issues
- Title: Add deeper semantic unrelated-change detection
  Labels: agents, tooling
  Summary: Extend automated review so it can classify semantic cleanup that is currently left to human review.

## Scope Guardrails
Allowed paths:
- .github/scripts/**
Forbidden paths:
- backend/**

## Dependency Check
- #200 (closed)

## Validation
- `python3 -m py_compile .github/scripts/agent_orchestrator.py` (passed)

## Changed Files
- `.github/scripts/agent_orchestrator.py`
""",
        url="https://github.com/pbalduino/falcon/pull/244",
        base_branch="main",
        head_branch="agent/244-review",
        head_sha="abc123",
        is_draft=True,
    )

    original_changed_files = agent_orchestrator.gh_pr_changed_files
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.gh_pr_changed_files = lambda repo, pr_number: [
                ".github/scripts/agent_orchestrator.py"
            ]
            review_log = agent_orchestrator.review_pull_request(
                pr,
                repo="pbalduino/falcon",
                run_validation_commands=False,
            )
    finally:
        agent_orchestrator.gh_pr_changed_files = original_changed_files
        agent_orchestrator.shared_state_dir = original_shared_state_dir

    assert review_log["overall_outcome"] == agent_orchestrator.REVIEW_OUTCOME_PASS_WITH_FINDINGS
    assert review_log["findings"] == [
        {
            "check": "Follow-Up Issue Quality",
            "severity": agent_orchestrator.REVIEW_SEVERITY_MEDIUM,
            "summary": "Deferred work was intentionally tracked outside the current PR.",
            "details": "structured follow-up entries: 1",
            "blocking": False,
        }
    ]

    follow_up_entry = next(
        item for item in review_log["checklist"] if item["name"] == "Follow-Up Issue Quality"
    )
    assert follow_up_entry["status"] == agent_orchestrator.REVIEW_STATUS_FOLLOW_UP
    assert follow_up_entry["findings"] == review_log["findings"]
    assert review_log["follow_up_issues"] == [
        {
            "title": "Add deeper semantic unrelated-change detection",
            "labels": ["agents", "tooling"],
            "depends_on": None,
            "summary": "Extend automated review so it can classify semantic cleanup that is currently left to human review.",
        }
    ]
    assert review_log["structured_summary"]["review_outcome"] == {
        "overall_outcome": agent_orchestrator.REVIEW_OUTCOME_PASS_WITH_FINDINGS,
        "blocking_findings_count": 0,
        "warning_findings_count": 0,
        "follow_up_findings_count": 1,
        "pr_number": 244,
        "pr_title": "Review target",
        "pr_url": "https://github.com/pbalduino/falcon/pull/244",
        "base_branch": "main",
        "head_branch": "agent/244-review",
        "source_issue": 244,
    }
    assert review_log["structured_summary"]["follow_ups"] == {
        "findings": review_log["findings"],
        "entries": review_log["follow_up_issues"],
    }


def test_build_review_summary_uses_stable_structured_sections() -> None:
    review_log = {
        "reviewed_at": "2026-05-14T12:00:00+00:00",
        "overall_outcome": agent_orchestrator.REVIEW_OUTCOME_PASS_WITH_FINDINGS,
        "source_issue": 244,
        "repo": "pbalduino/falcon",
        "validation_re_run_requested": False,
        "recorded_validation_results": [
            {"command": "make test", "passed": True}
        ],
        "follow_up_issues": [
            {
                "title": "Add deeper semantic unrelated-change detection",
                "labels": ["agents", "tooling"],
                "depends_on": None,
                "summary": "Extend automated review so it can classify semantic cleanup that is currently left to human review.",
            }
        ],
        "pr": {
            "number": 244,
            "title": "Review target",
            "url": "https://github.com/pbalduino/falcon/pull/244",
            "base_branch": "main",
            "head_branch": "agent/244-review",
            "head_sha": "abc123",
            "is_draft": True,
        },
        "changed_files": [".github/scripts/agent_orchestrator.py"],
        "checklist": [],
        "findings": [
            {
                "check": "Follow-Up Issue Quality",
                "severity": agent_orchestrator.REVIEW_SEVERITY_MEDIUM,
                "summary": "Deferred work was intentionally tracked outside the current PR.",
                "details": "structured follow-up entries: 1",
                "blocking": False,
            }
        ],
        "validation_runs": [],
        "validation_side_effects": [],
        "summary_path": "/tmp/pr-244-review.md",
        "log_path": "/tmp/pr-244-review.json",
    }
    review_log["structured_summary"] = agent_orchestrator.normalize_review_summary(review_log)

    summary = agent_orchestrator.build_review_summary(review_log)

    assert "## Review Outcome" in summary
    assert "## Validations" in summary
    assert "## Blockers" in summary
    assert "## Warnings" in summary
    assert "## Follow-Ups" in summary
    assert "## Review-Cycle Metadata" in summary
    assert "## Blocking Findings" not in summary
    assert "## Non-Blocking Findings" not in summary
    assert "- Re-run requested: `false`" in summary
    assert "- Validation commands were not re-run." in summary
    assert "- None." in summary
    assert "Add deeper semantic unrelated-change detection" in summary
    assert "- Summary path: `/tmp/pr-244-review.md`" in summary


def test_review_pull_request_blocks_repeat_review_of_same_head_sha() -> None:
    pr = agent_orchestrator.PullRequestContext(
        number=245,
        title="Review target",
        body="""## Summary
- Closes #245

## Scope Guardrails
Allowed paths:
- .github/scripts/**
Forbidden paths:
- backend/**

## Validation
- `python3 -m py_compile .github/scripts/agent_orchestrator.py` (passed)

## Changed Files
- `.github/scripts/agent_orchestrator.py`
""",
        url="https://github.com/pbalduino/falcon/pull/245",
        base_branch="main",
        head_branch="agent/245-review",
        head_sha="repeat-sha",
        is_draft=True,
    )

    original_changed_files = agent_orchestrator.gh_pr_changed_files
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.write_json(
                agent_orchestrator.review_cycle_state_path(pr.number),
                {
                    "max_cycles": 3,
                    "cycles": [
                        {
                            "cycle": 1,
                            "head_sha": "repeat-sha",
                            "reviewed_at": "2026-05-14T10:00:00+00:00",
                            "overall_outcome": "fail",
                            "summary_path": "/tmp/pr-245-review.md",
                            "log_path": "/tmp/pr-245-review.json",
                        }
                    ],
                },
            )
            agent_orchestrator.gh_pr_changed_files = lambda repo, pr_number: [
                ".github/scripts/agent_orchestrator.py"
            ]

            review_log = agent_orchestrator.review_pull_request(
                pr,
                repo="pbalduino/falcon",
                run_validation_commands=False,
            )
    finally:
        agent_orchestrator.gh_pr_changed_files = original_changed_files
        agent_orchestrator.shared_state_dir = original_shared_state_dir

    assert review_log["overall_outcome"] == agent_orchestrator.REVIEW_STATUS_FAIL
    assert review_log["review_cycle"]["automated_review_blocked"] is True
    assert review_log["review_cycle"]["escalation_required"] is False
    assert review_log["review_cycle"]["current_cycle"] == 1
    assert review_log["review_cycle"]["attempted_cycle"] == 1
    assert review_log["review_cycle"]["completed_cycles"] == 1
    assert review_log["validation_runs"] == []
    assert review_log["findings"] == [
        {
            "check": "Review Cycle Control",
            "severity": agent_orchestrator.REVIEW_SEVERITY_CRITICAL,
            "summary": "Automated review loop prevention blocked this review.",
            "details": (
                "current automated cycle: 1; attempted automated cycle: 1; maximum automated cycles: 3; "
                "PR head SHA `repeat-sha` was already reviewed in automated cycle 1. "
                "Push a new commit before requesting another automated review."
            ),
            "blocking": True,
        }
    ]


def test_review_pull_request_blocks_repeat_review_of_any_previously_reviewed_head_sha() -> None:
    pr = agent_orchestrator.PullRequestContext(
        number=247,
        title="Review target",
        body="""## Summary
- Closes #247

## Scope Guardrails
Allowed paths:
- .github/scripts/**
Forbidden paths:
- backend/**

## Validation
- `python3 -m py_compile .github/scripts/agent_orchestrator.py` (passed)

## Changed Files
- `.github/scripts/agent_orchestrator.py`
""",
        url="https://github.com/pbalduino/falcon/pull/247",
        base_branch="main",
        head_branch="agent/247-review",
        head_sha="sha-1",
        is_draft=True,
    )

    original_changed_files = agent_orchestrator.gh_pr_changed_files
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.write_json(
                agent_orchestrator.review_cycle_state_path(pr.number),
                {
                    "max_cycles": 3,
                    "cycles": [
                        {"cycle": 1, "head_sha": "sha-1"},
                        {"cycle": 2, "head_sha": "sha-2"},
                    ],
                },
            )
            agent_orchestrator.gh_pr_changed_files = lambda repo, pr_number: [
                ".github/scripts/agent_orchestrator.py"
            ]

            review_log = agent_orchestrator.review_pull_request(
                pr,
                repo="pbalduino/falcon",
                run_validation_commands=False,
            )
    finally:
        agent_orchestrator.gh_pr_changed_files = original_changed_files
        agent_orchestrator.shared_state_dir = original_shared_state_dir

    assert review_log["overall_outcome"] == agent_orchestrator.REVIEW_STATUS_FAIL
    assert review_log["review_cycle"]["automated_review_blocked"] is True
    assert review_log["review_cycle"]["escalation_required"] is False
    assert review_log["review_cycle"]["current_cycle"] == 1
    assert review_log["review_cycle"]["attempted_cycle"] == 1
    assert review_log["review_cycle"]["completed_cycles"] == 2
    assert review_log["review_cycle"]["last_reviewed_head_sha"] == "sha-2"
    assert review_log["findings"] == [
        {
            "check": "Review Cycle Control",
            "severity": agent_orchestrator.REVIEW_SEVERITY_CRITICAL,
            "summary": "Automated review loop prevention blocked this review.",
            "details": (
                "current automated cycle: 1; attempted automated cycle: 1; maximum automated cycles: 3; "
                "PR head SHA `sha-1` was already reviewed in automated cycle 1. "
                "Push a new commit before requesting another automated review."
            ),
            "blocking": True,
        }
    ]


def test_review_pull_request_escalates_to_human_after_max_review_cycles() -> None:
    pr = agent_orchestrator.PullRequestContext(
        number=246,
        title="Review target",
        body="""## Summary
- Closes #246

## Scope Guardrails
Allowed paths:
- .github/scripts/**
Forbidden paths:
- backend/**

## Validation
- `python3 -m py_compile .github/scripts/agent_orchestrator.py` (passed)

## Changed Files
- `.github/scripts/agent_orchestrator.py`
""",
        url="https://github.com/pbalduino/falcon/pull/246",
        base_branch="main",
        head_branch="agent/246-review",
        head_sha="new-sha",
        is_draft=True,
    )

    original_changed_files = agent_orchestrator.gh_pr_changed_files
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.write_json(
                agent_orchestrator.review_cycle_state_path(pr.number),
                {
                    "max_cycles": 3,
                    "cycles": [
                        {"cycle": 1, "head_sha": "sha-1"},
                        {"cycle": 2, "head_sha": "sha-2"},
                        {"cycle": 3, "head_sha": "sha-3"},
                    ],
                },
            )
            agent_orchestrator.gh_pr_changed_files = lambda repo, pr_number: [
                ".github/scripts/agent_orchestrator.py"
            ]

            review_log = agent_orchestrator.review_pull_request(
                pr,
                repo="pbalduino/falcon",
                run_validation_commands=False,
            )
    finally:
        agent_orchestrator.gh_pr_changed_files = original_changed_files
        agent_orchestrator.shared_state_dir = original_shared_state_dir

    assert review_log["overall_outcome"] == agent_orchestrator.REVIEW_STATUS_FAIL
    assert review_log["review_cycle"]["automated_review_blocked"] is True
    assert review_log["review_cycle"]["escalation_required"] is True
    assert review_log["review_cycle"]["completed_cycles"] == 3
    assert review_log["review_cycle"]["current_cycle"] == 3
    assert review_log["review_cycle"]["attempted_cycle"] == 4
    assert review_log["review_cycle"]["last_reviewed_head_sha"] == "sha-3"
    assert review_log["review_cycle"]["next_action"] == (
        "Request human review instead of starting another automated review cycle."
    )
    assert review_log["findings"] == [
        {
            "check": "Review Cycle Control",
            "severity": agent_orchestrator.REVIEW_SEVERITY_CRITICAL,
            "summary": "Automated review cycle budget was exhausted and human review is required.",
            "details": (
                "current automated cycle: 3; attempted automated cycle: 4; maximum automated cycles: 3; "
                "PR #246 already consumed 3 automated review cycles, which meets the configured maximum of 3. "
                "Escalate to human review."
            ),
            "blocking": True,
        }
    ]


def test_review_pull_request_escalates_when_current_failed_review_reaches_max_cycles() -> None:
    pr = agent_orchestrator.PullRequestContext(
        number=248,
        title="Review target",
        body="""## Summary
- Closes #248

## Scope Guardrails
Allowed paths:
- .github/scripts/**
Forbidden paths:
- backend/**

## Validation
- `python3 -m py_compile .github/scripts/agent_orchestrator.py` (failed)

## Changed Files
- `.github/scripts/agent_orchestrator.py`
""",
        url="https://github.com/pbalduino/falcon/pull/248",
        base_branch="main",
        head_branch="agent/248-review",
        head_sha="sha-2",
        is_draft=True,
    )

    original_changed_files = agent_orchestrator.gh_pr_changed_files
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.write_json(
                agent_orchestrator.review_cycle_state_path(pr.number),
                {
                    "max_cycles": 2,
                    "cycles": [
                        {"cycle": 1, "head_sha": "sha-1"},
                    ],
                },
            )
            agent_orchestrator.gh_pr_changed_files = lambda repo, pr_number: [
                ".github/scripts/agent_orchestrator.py"
            ]

            review_log = agent_orchestrator.review_pull_request(
                pr,
                repo="pbalduino/falcon",
                run_validation_commands=False,
            )
    finally:
        agent_orchestrator.gh_pr_changed_files = original_changed_files
        agent_orchestrator.shared_state_dir = original_shared_state_dir

    assert review_log["overall_outcome"] == agent_orchestrator.REVIEW_STATUS_FAIL
    assert review_log["review_cycle"]["completed_cycles"] == 2
    assert review_log["review_cycle"]["attempted_cycle"] == 2
    assert review_log["review_cycle"]["automated_review_blocked"] is True
    assert review_log["review_cycle"]["escalation_required"] is True
    assert review_log["review_cycle"]["max_cycles_reached"] is True
    assert review_log["review_cycle"]["escalation_labels"] == [
        agent_orchestrator.NEEDS_HUMAN_REVIEW_LABEL,
        agent_orchestrator.MAX_REVIEW_CYCLES_LABEL,
    ]
    assert review_log["review_cycle"]["title_prefix_required"] is True
    assert review_log["review_cycle"]["next_action"] == (
        "Request human review instead of starting another automated review cycle."
    )


def test_review_pull_request_pass_does_not_increment_review_cycle() -> None:
    pr = agent_orchestrator.PullRequestContext(
        number=249,
        title="Review target",
        body="""## Summary
- Closes #249

## Scope Guardrails
Allowed paths:
- .github/scripts/**
Forbidden paths:
- backend/**

## Validation
- `python3 -m py_compile .github/scripts/agent_orchestrator.py` (passed)

## Changed Files
- `.github/scripts/agent_orchestrator.py`
""",
        url="https://github.com/pbalduino/falcon/pull/249",
        base_branch="main",
        head_branch="agent/249-review",
        head_sha="sha-pass",
        is_draft=True,
    )

    original_changed_files = agent_orchestrator.gh_pr_changed_files
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.write_json(
                agent_orchestrator.review_cycle_state_path(pr.number),
                {
                    "max_cycles": 3,
                    "cycles": [
                        {"cycle": 1, "head_sha": "sha-1"},
                    ],
                },
            )
            agent_orchestrator.gh_pr_changed_files = lambda repo, pr_number: [
                ".github/scripts/agent_orchestrator.py"
            ]

            review_log = agent_orchestrator.review_pull_request(
                pr,
                repo="pbalduino/falcon",
                run_validation_commands=False,
            )
    finally:
        agent_orchestrator.gh_pr_changed_files = original_changed_files
        agent_orchestrator.shared_state_dir = original_shared_state_dir

    assert review_log["overall_outcome"] == agent_orchestrator.REVIEW_STATUS_PASS
    assert review_log["review_cycle"]["completed_cycles"] == 1
    assert review_log["review_cycle"]["attempted_cycle"] == 2
    assert review_log["review_cycle"]["automated_review_blocked"] is False
    assert review_log["review_cycle"]["escalation_required"] is False
    assert review_log["review_cycle"]["last_reviewed_head_sha"] == "sha-1"


def test_prepare_review_cycle_uses_run_log_max_cycles_configuration() -> None:
    pr = agent_orchestrator.PullRequestContext(
        number=250,
        title="Review target",
        body="""## Summary
- Closes #250

## Review Cycle
- Maximum automated review cycles: 3
""",
        url="https://github.com/pbalduino/falcon/pull/250",
        base_branch="main",
        head_branch="agent/250-review",
        head_sha="sha-1",
        is_draft=True,
    )

    original_shared_state_dir = agent_orchestrator.shared_state_dir
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.write_json(
                agent_orchestrator.run_log_path(250),
                {
                    "review_cycle": {
                        "max_cycles": 5,
                    }
                },
            )
            review_cycle = agent_orchestrator.prepare_review_cycle(
                pr,
                "pbalduino/falcon",
                250,
            )
    finally:
        agent_orchestrator.shared_state_dir = original_shared_state_dir

    assert review_cycle["max_cycles"] == 5
    assert review_cycle["attempted_cycle"] == 1


def test_start_run_preserves_existing_pr_metadata_and_review_cycle_state() -> None:
    original_ensure_gh_available = agent_orchestrator.ensure_gh_available
    original_repo_root = agent_orchestrator.repo_root
    original_resolve_repo = agent_orchestrator.resolve_repo
    original_gh_issue_json = agent_orchestrator.gh_issue_json
    original_ensure_dependency_states = agent_orchestrator.ensure_dependency_states
    original_build_branch_name = agent_orchestrator.build_branch_name
    original_ensure_local_branch = agent_orchestrator.ensure_local_branch
    original_resolve_worktree_root = agent_orchestrator.resolve_worktree_root
    original_ensure_issue_worktree = agent_orchestrator.ensure_issue_worktree
    original_read_run_log = agent_orchestrator.read_run_log
    original_discover_validation_commands = agent_orchestrator.discover_validation_commands

    try:
        agent_orchestrator.ensure_gh_available = lambda: None
        agent_orchestrator.repo_root = lambda: Path("/tmp/repo")
        agent_orchestrator.resolve_repo = lambda repo: repo or "pbalduino/falcon"
        agent_orchestrator.gh_issue_json = lambda repo, issue_number: {
            "number": issue_number,
            "title": "AGENTS: Add code-agent rework mode from PR feedback",
            "body": """## Agent Execution Prompt

Apply the requested rework.

## Agent Task Contract

Commit summary: Added code-agent rework mode from PR feedback
Allowed paths:
- .github/scripts/**
""",
            "url": "https://github.com/pbalduino/falcon/issues/238",
            "state": "OPEN",
            "labels": [],
        }
        agent_orchestrator.ensure_dependency_states = lambda repo, dependencies: []
        agent_orchestrator.build_branch_name = (
            lambda issue: "agent/238-added-code-agent-rework-mode-from-pr-feedback"
        )
        agent_orchestrator.ensure_local_branch = lambda base_branch: None
        agent_orchestrator.resolve_worktree_root = (
            lambda requested_root, repo, repository_root: Path("/tmp/worktrees")
        )
        agent_orchestrator.ensure_issue_worktree = (
            lambda base_branch, branch_name, worktree_root, issue_number: Path("/tmp/worktrees/agent-238")
        )
        agent_orchestrator.read_run_log = lambda issue_number: {
            "created_follow_up_issues": [{"title": "Existing follow-up"}],
            "review_cycle": {
                "max_cycles": 4,
                "current_cycle": 2,
                "attempted_cycle": 3,
                "cycles": [
                    {"cycle": 1, "head_sha": "sha-1"},
                    {"cycle": 2, "head_sha": "sha-2"},
                ],
                "last_reviewed_head_sha": "sha-2",
            },
            "pr": {
                "title": "[HUMAN REVIEW REQUIRED] Closes #238: Rework target",
                "draft": False,
                "url": "https://github.com/pbalduino/falcon/pull/301",
                "number": 301,
            },
        }
        agent_orchestrator.discover_validation_commands = (
            lambda issue, explicit_commands, existing_log: ["python3 -m py_compile .github/scripts/agent_orchestrator.py"]
        )

        log_payload = agent_orchestrator.start_run(
            agent_orchestrator.StartOptions(
                issue_number=238,
                repo="pbalduino/falcon",
                base_branch="main",
                worktree_root=None,
                no_worktree=False,
                validation_commands=[],
                create_follow_up_issues=False,
            )
        )
    finally:
        agent_orchestrator.ensure_gh_available = original_ensure_gh_available
        agent_orchestrator.repo_root = original_repo_root
        agent_orchestrator.resolve_repo = original_resolve_repo
        agent_orchestrator.gh_issue_json = original_gh_issue_json
        agent_orchestrator.ensure_dependency_states = original_ensure_dependency_states
        agent_orchestrator.build_branch_name = original_build_branch_name
        agent_orchestrator.ensure_local_branch = original_ensure_local_branch
        agent_orchestrator.resolve_worktree_root = original_resolve_worktree_root
        agent_orchestrator.ensure_issue_worktree = original_ensure_issue_worktree
        agent_orchestrator.read_run_log = original_read_run_log
        agent_orchestrator.discover_validation_commands = original_discover_validation_commands

    assert log_payload["created_follow_up_issues"] == [{"title": "Existing follow-up"}]
    assert log_payload["review_cycle"]["max_cycles"] == 4
    assert log_payload["review_cycle"]["completed_cycles"] == 2
    assert log_payload["review_cycle"]["last_reviewed_head_sha"] == "sha-2"
    assert log_payload["pr"] == {
        "title": "[HUMAN REVIEW REQUIRED] Closes #238: Rework target",
        "body_path": str(agent_orchestrator.pr_body_path(238)),
        "draft": False,
        "url": "https://github.com/pbalduino/falcon/pull/301",
        "number": 301,
    }


def test_start_run_resets_non_orchestrated_existing_pr_title_to_issue_title() -> None:
    original_ensure_gh_available = agent_orchestrator.ensure_gh_available
    original_repo_root = agent_orchestrator.repo_root
    original_resolve_repo = agent_orchestrator.resolve_repo
    original_gh_issue_json = agent_orchestrator.gh_issue_json
    original_ensure_dependency_states = agent_orchestrator.ensure_dependency_states
    original_build_branch_name = agent_orchestrator.build_branch_name
    original_ensure_local_branch = agent_orchestrator.ensure_local_branch
    original_resolve_worktree_root = agent_orchestrator.resolve_worktree_root
    original_ensure_issue_worktree = agent_orchestrator.ensure_issue_worktree
    original_read_run_log = agent_orchestrator.read_run_log
    original_discover_validation_commands = agent_orchestrator.discover_validation_commands

    try:
        agent_orchestrator.ensure_gh_available = lambda: None
        agent_orchestrator.repo_root = lambda: Path("/tmp/repo")
        agent_orchestrator.resolve_repo = lambda repo: repo or "pbalduino/falcon"
        agent_orchestrator.gh_issue_json = lambda repo, issue_number: {
            "number": issue_number,
            "title": "AGENTS: Added environment-based external service configuration",
            "body": """## Agent Execution Prompt

Apply the requested change.

## Agent Task Contract

Commit summary: Added environment-based external service configuration
Allowed paths:
- .github/scripts/**
""",
            "url": "https://github.com/pbalduino/falcon/issues/12",
            "state": "OPEN",
            "labels": [],
        }
        agent_orchestrator.ensure_dependency_states = lambda repo, dependencies: []
        agent_orchestrator.build_branch_name = (
            lambda issue: "agent/12-added-environment-based-external-service-configuration"
        )
        agent_orchestrator.ensure_local_branch = lambda base_branch: None
        agent_orchestrator.resolve_worktree_root = (
            lambda requested_root, repo, repository_root: Path("/tmp/worktrees")
        )
        agent_orchestrator.ensure_issue_worktree = (
            lambda base_branch, branch_name, worktree_root, issue_number: Path("/tmp/worktrees/agent-12")
        )
        agent_orchestrator.read_run_log = lambda issue_number: {
            "pr": {
                "title": "[codex] Added environment-based external service configuration",
                "draft": True,
                "url": "https://github.com/pbalduino/falcon/pull/12",
                "number": 12,
            },
        }
        agent_orchestrator.discover_validation_commands = (
            lambda issue, explicit_commands, existing_log: []
        )

        log_payload = agent_orchestrator.start_run(
            agent_orchestrator.StartOptions(
                issue_number=12,
                repo="pbalduino/falcon",
                base_branch="main",
                worktree_root=None,
                no_worktree=False,
                validation_commands=[],
                create_follow_up_issues=False,
            )
        )
    finally:
        agent_orchestrator.ensure_gh_available = original_ensure_gh_available
        agent_orchestrator.repo_root = original_repo_root
        agent_orchestrator.resolve_repo = original_resolve_repo
        agent_orchestrator.gh_issue_json = original_gh_issue_json
        agent_orchestrator.ensure_dependency_states = original_ensure_dependency_states
        agent_orchestrator.build_branch_name = original_build_branch_name
        agent_orchestrator.ensure_local_branch = original_ensure_local_branch
        agent_orchestrator.resolve_worktree_root = original_resolve_worktree_root
        agent_orchestrator.ensure_issue_worktree = original_ensure_issue_worktree
        agent_orchestrator.read_run_log = original_read_run_log
        agent_orchestrator.discover_validation_commands = original_discover_validation_commands

    assert log_payload["pr"]["title"] == (
        "Closes #12: Added environment-based external service configuration"
    )


def test_resolve_issue_worktree_branch_reuses_alternate_branch_for_same_issue() -> None:
    original_list_worktrees = agent_orchestrator.list_worktrees
    try:
        agent_orchestrator.list_worktrees = lambda: [
            agent_orchestrator.WorktreeInfo(
                path=Path("/tmp/worktrees/agent-66-hardened-backend-side-xss-protections"),
                branch="agent/66-hardened-backend-side-xss-protections-clean",
            )
        ]
        resolved = agent_orchestrator.resolve_issue_worktree_branch(
            66,
            "agent/66-hardened-backend-side-xss-protections",
            Path("/tmp/worktrees"),
        )
    finally:
        agent_orchestrator.list_worktrees = original_list_worktrees

    assert resolved == "agent/66-hardened-backend-side-xss-protections-clean"


def test_finish_run_reconciles_alternate_branch_for_same_issue() -> None:
    original_ensure_logged_into_worktree = agent_orchestrator.ensure_logged_into_worktree
    original_current_branch_in_dir = agent_orchestrator.current_branch_in_dir
    original_combine_changed_files = agent_orchestrator.combine_changed_files
    original_validate_paths = agent_orchestrator.validate_paths
    original_run_validations = agent_orchestrator.run_validations
    original_validate_execution_outcome = agent_orchestrator.validate_execution_outcome
    original_pr_body_path = agent_orchestrator.pr_body_path
    original_run_log_path = agent_orchestrator.run_log_path
    original_write_json = agent_orchestrator.write_json

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            agent_orchestrator.ensure_logged_into_worktree = lambda log_payload: tmp
            agent_orchestrator.current_branch_in_dir = lambda cwd: "agent/66-hardened-backend-side-xss-protections-clean"
            agent_orchestrator.combine_changed_files = (
                lambda base_branch, cwd: ["backend/internal/infrastructure/http/request_validation.go"]
            )
            agent_orchestrator.validate_paths = lambda changed, allowed, forbidden: None
            agent_orchestrator.run_validations = lambda commands, cwd: []
            agent_orchestrator.validate_execution_outcome = lambda log_payload, changed_files: []
            agent_orchestrator.pr_body_path = lambda issue_number: tmp / f"issue-{issue_number}-pr.md"
            agent_orchestrator.run_log_path = lambda issue_number: tmp / f"issue-{issue_number}.json"
            agent_orchestrator.write_json = lambda path, payload: path.write_text(json.dumps(payload), encoding="utf-8")

            log_payload = {
                "issue": {
                    "number": 66,
                    "title": "BACKEND: Hardened backend-side XSS protections",
                    "url": "https://github.com/pbalduino/falcon/issues/66",
                },
                "repo": "pbalduino/falcon",
                "branch": "agent/66-hardened-backend-side-xss-protections",
                "base_branch": "main",
                "repository_root": str(tmp),
                "worktree": {"path": str(tmp)},
                "execution_mode": "repo-mutation",
                "allowed_paths": [],
                "forbidden_paths": [],
                "validation_commands": [],
                "pr": {
                    "title": "Closes #66: Hardened backend-side XSS protections",
                    "draft": True,
                },
                "follow_up_issues": [],
            }

            finished_payload, _, failed = agent_orchestrator.finish_run(log_payload, 66)
    finally:
        agent_orchestrator.ensure_logged_into_worktree = original_ensure_logged_into_worktree
        agent_orchestrator.current_branch_in_dir = original_current_branch_in_dir
        agent_orchestrator.combine_changed_files = original_combine_changed_files
        agent_orchestrator.validate_paths = original_validate_paths
        agent_orchestrator.run_validations = original_run_validations
        agent_orchestrator.validate_execution_outcome = original_validate_execution_outcome
        agent_orchestrator.pr_body_path = original_pr_body_path
        agent_orchestrator.run_log_path = original_run_log_path
        agent_orchestrator.write_json = original_write_json

    assert failed == []
    assert finished_payload["branch"] == "agent/66-hardened-backend-side-xss-protections-clean"
    assert finished_payload["status"] == "validated"


def test_sync_review_escalation_pr_metadata_adds_labels_and_title_prefix() -> None:
    pr = agent_orchestrator.PullRequestContext(
        number=251,
        title="Closes #251: Review target",
        body="",
        url="https://github.com/pbalduino/falcon/pull/251",
        base_branch="main",
        head_branch="agent/251-review",
        head_sha="sha-1",
        is_draft=True,
        labels=["agents"],
    )
    review_log = {
        "review_cycle": {
            "escalation_labels": [
                agent_orchestrator.NEEDS_HUMAN_REVIEW_LABEL,
                agent_orchestrator.MAX_REVIEW_CYCLES_LABEL,
            ],
            "title_prefix_required": True,
        }
    }

    original_run_command = agent_orchestrator.run_command
    captured_commands: list[list[str]] = []

    class Completed:
        stdout = ""

    try:
        def fake_run_command(command, **kwargs):
            captured_commands.append(command)
            return Completed()

        agent_orchestrator.run_command = fake_run_command
        result = agent_orchestrator.sync_review_escalation_pr_metadata(
            "pbalduino/falcon",
            pr,
            review_log,
        )
    finally:
        agent_orchestrator.run_command = original_run_command

    assert result == {
        "labels_added": [
            agent_orchestrator.NEEDS_HUMAN_REVIEW_LABEL,
            agent_orchestrator.MAX_REVIEW_CYCLES_LABEL,
        ],
        "title_before": "Closes #251: Review target",
        "title_after": "[HUMAN REVIEW REQUIRED] Closes #251: Review target",
        "title_changed": True,
        "updated": True,
    }
    assert captured_commands == [
        [
            "gh",
            "pr",
            "edit",
            "251",
            "--repo",
            "pbalduino/falcon",
            "--title",
            "[HUMAN REVIEW REQUIRED] Closes #251: Review target",
            "--add-label",
            "needs-human-review",
            "--add-label",
            "max-review-cycles",
        ]
    ]


def test_sync_review_ready_for_review_marks_approved_draft_pr_ready() -> None:
    pr = agent_orchestrator.PullRequestContext(
        number=252,
        title="Closes #252: Review target",
        body="",
        url="https://github.com/pbalduino/falcon/pull/252",
        base_branch="main",
        head_branch="agent/252-review",
        head_sha="sha-1",
        is_draft=True,
        labels=["agents"],
    )
    review_log = {"overall_outcome": agent_orchestrator.REVIEW_STATUS_PASS}

    original_run_command = agent_orchestrator.run_command
    captured_commands: list[list[str]] = []

    class Completed:
        stdout = ""

    try:
        def fake_run_command(command, **kwargs):
            captured_commands.append(command)
            return Completed()

        agent_orchestrator.run_command = fake_run_command
        result = agent_orchestrator.sync_review_ready_for_review(
            "pbalduino/falcon",
            pr,
            review_log,
        )
    finally:
        agent_orchestrator.run_command = original_run_command

    assert result == {
        "approved_outcome": True,
        "draft_before": True,
        "draft_after": False,
        "updated": True,
    }
    assert captured_commands == [
        [
            "gh",
            "pr",
            "ready",
            "252",
            "--repo",
            "pbalduino/falcon",
        ]
    ]


def test_sync_review_ready_for_review_preserves_failed_review_draft_state() -> None:
    pr = agent_orchestrator.PullRequestContext(
        number=253,
        title="Closes #253: Review target",
        body="",
        url="https://github.com/pbalduino/falcon/pull/253",
        base_branch="main",
        head_branch="agent/253-review",
        head_sha="sha-1",
        is_draft=True,
        labels=["agents"],
    )

    result = agent_orchestrator.sync_review_ready_for_review(
        "pbalduino/falcon",
        pr,
        {"overall_outcome": agent_orchestrator.REVIEW_STATUS_FAIL},
    )

    assert result == {
        "approved_outcome": False,
        "draft_before": True,
        "draft_after": True,
        "updated": False,
    }


def test_command_review_marks_approved_pr_ready_and_syncs_run_log_draft_state() -> None:
    original_ensure_gh_available = agent_orchestrator.ensure_gh_available
    original_resolve_repo = agent_orchestrator.resolve_repo
    original_gh_pr_json = agent_orchestrator.gh_pr_json
    original_review_pull_request = agent_orchestrator.review_pull_request
    original_sync_review_escalation_pr_metadata = agent_orchestrator.sync_review_escalation_pr_metadata
    original_sync_review_ready_for_review = agent_orchestrator.sync_review_ready_for_review
    original_review_cycle_state_path = agent_orchestrator.review_cycle_state_path
    original_sync_review_cycle_to_run_log = agent_orchestrator.sync_review_cycle_to_run_log
    original_write_json = agent_orchestrator.write_json
    original_build_review_summary = agent_orchestrator.build_review_summary
    original_sync_review_pr_draft_to_run_log = agent_orchestrator.sync_review_pr_draft_to_run_log
    original_shared_state_dir = agent_orchestrator.shared_state_dir

    synced_draft_states: list[tuple[int | None, bool]] = []

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            summary_path = state_dir / "pr-254-review.md"
            log_path = state_dir / "pr-254-review.json"
            state_path = state_dir / "pr-254-review-cycle.json"
            agent_orchestrator.shared_state_dir = lambda: state_dir
            run_log = agent_orchestrator.run_log_path(236)
            run_log.parent.mkdir(parents=True, exist_ok=True)
            run_log.write_text('{"pr": {"draft": true}}\n', encoding="utf-8")

            agent_orchestrator.ensure_gh_available = lambda: None
            agent_orchestrator.resolve_repo = lambda repo: repo or "pbalduino/falcon"
            agent_orchestrator.gh_pr_json = lambda repo, pr_number: {
                "number": 254,
                "title": "Closes #236: Review target",
                "body": "",
                "url": "https://github.com/pbalduino/falcon/pull/254",
                "baseRefName": "main",
                "headRefName": "agent/236-review",
                "headRefOid": "sha-1",
                "isDraft": True,
                "labels": [],
            }
            agent_orchestrator.review_pull_request = lambda pr, repo, run_validation_commands: {
                "reviewed_at": "2026-05-14T12:00:00+00:00",
                "overall_outcome": agent_orchestrator.REVIEW_STATUS_PASS,
                "source_issue": 236,
                "repo": repo,
                "validation_re_run_requested": run_validation_commands,
                "recorded_validation_results": [],
                "follow_up_issues": [],
                "pr": {
                    "number": pr.number,
                    "title": pr.title,
                    "url": pr.url,
                    "base_branch": pr.base_branch,
                    "head_branch": pr.head_branch,
                    "head_sha": pr.head_sha,
                    "is_draft": pr.is_draft,
                },
                "changed_files": [".github/scripts/agent_orchestrator.py"],
                "findings": [],
                "validation_runs": [],
                "validation_side_effects": [],
                "checklist": [],
                "review_cycle": {
                    "reviewed_at": "2026-05-14T12:00:00+00:00",
                    "repo": repo,
                    "pr_number": pr.number,
                    "pr_head_sha": pr.head_sha,
                    "pr_is_draft": pr.is_draft,
                    "completed_cycles": 0,
                    "current_cycle": 0,
                    "attempted_cycle": 1,
                    "max_cycles": 3,
                    "current_head_previously_reviewed": False,
                    "automated_review_blocked": False,
                    "automation_status": agent_orchestrator.REVIEW_AUTOMATION_STATUS_COMPLETED,
                    "escalation_required": False,
                    "escalation_status": agent_orchestrator.REVIEW_ESCALATION_STATUS_NOT_REQUIRED,
                    "escalation_reason": "None.",
                    "escalation_reason_code": "none",
                    "max_cycles_reached": False,
                    "escalation_labels": [],
                    "title_prefix_required": False,
                    "title_prefix_applied": False,
                    "escalation_pr_title": pr.title,
                    "next_action": "Automated review passed. Continue with human review or the next workflow step.",
                    "checklist_count": 0,
                    "total_findings_count": 0,
                    "state_path": str(state_path),
                },
                "summary_path": str(summary_path),
                "log_path": str(log_path),
            }
            agent_orchestrator.sync_review_escalation_pr_metadata = lambda repo, pr, review_log: {
                "labels_added": [],
                "title_before": pr.title,
                "title_after": pr.title,
                "title_changed": False,
                "updated": False,
            }
            agent_orchestrator.sync_review_ready_for_review = lambda repo, pr, review_log: {
                "approved_outcome": True,
                "draft_before": True,
                "draft_after": False,
                "updated": True,
            }
            agent_orchestrator.review_cycle_state_path = lambda pr_number: state_path
            agent_orchestrator.sync_review_cycle_to_run_log = lambda source_issue, review_cycle: None
            agent_orchestrator.write_json = original_write_json
            agent_orchestrator.build_review_summary = lambda review_log: "summary"

            def capture_sync_review_pr_draft_to_run_log(source_issue: int | None, is_draft: bool) -> None:
                synced_draft_states.append((source_issue, is_draft))
                original_sync_review_pr_draft_to_run_log(source_issue, is_draft)

            agent_orchestrator.sync_review_pr_draft_to_run_log = capture_sync_review_pr_draft_to_run_log

            args = argparse.Namespace(
                repo="pbalduino/falcon",
                pr=254,
                no_run_validations=False,
                json=False,
            )
            result = agent_orchestrator.command_review(args)

            persisted_run_log = agent_orchestrator.read_run_log(236)
    finally:
        agent_orchestrator.ensure_gh_available = original_ensure_gh_available
        agent_orchestrator.resolve_repo = original_resolve_repo
        agent_orchestrator.gh_pr_json = original_gh_pr_json
        agent_orchestrator.review_pull_request = original_review_pull_request
        agent_orchestrator.sync_review_escalation_pr_metadata = original_sync_review_escalation_pr_metadata
        agent_orchestrator.sync_review_ready_for_review = original_sync_review_ready_for_review
        agent_orchestrator.review_cycle_state_path = original_review_cycle_state_path
        agent_orchestrator.sync_review_cycle_to_run_log = original_sync_review_cycle_to_run_log
        agent_orchestrator.write_json = original_write_json
        agent_orchestrator.build_review_summary = original_build_review_summary
        agent_orchestrator.sync_review_pr_draft_to_run_log = original_sync_review_pr_draft_to_run_log
        agent_orchestrator.shared_state_dir = original_shared_state_dir

    assert result == 0
    assert synced_draft_states == [(236, False)]
    assert persisted_run_log["pr"]["draft"] is False


def test_command_run_review_delta_reuses_existing_pr_and_appends_rework_context() -> None:
    original_start_run = agent_orchestrator.start_run
    original_ensure_logged_into_worktree = agent_orchestrator.ensure_logged_into_worktree
    original_gh_issue_json = agent_orchestrator.gh_issue_json
    original_parse_issue = agent_orchestrator.parse_issue
    original_extract_prompt = agent_orchestrator.extract_prompt
    original_load_review_delta = agent_orchestrator.load_review_delta
    original_run_codex_exec = agent_orchestrator.run_codex_exec
    original_finish_run = agent_orchestrator.finish_run
    original_write_json = agent_orchestrator.write_json
    original_run_log_path = agent_orchestrator.run_log_path

    captured_payloads: list[dict[str, object]] = []

    try:
        agent_orchestrator.start_run = lambda options: {
            "issue": {
                "number": 238,
                "title": "AGENTS: Add code-agent rework mode from PR feedback",
                "url": "https://github.com/pbalduino/falcon/issues/238",
            },
            "repo": "pbalduino/falcon",
            "branch": "agent/238-added-code-agent-rework-mode-from-pr-feedback",
            "worktree": {"path": "/tmp/worktrees/agent-238"},
            "base_branch": "main",
            "pr": {
                "title": "Closes #238: Rework target",
                "draft": True,
                "url": None,
                "number": None,
            },
            "review_cycle": agent_orchestrator.default_review_cycle_payload(),
        }
        agent_orchestrator.ensure_logged_into_worktree = lambda log_payload: Path("/tmp/worktrees/agent-238")
        agent_orchestrator.gh_issue_json = lambda repo, issue_number: {
            "number": 238,
            "title": "AGENTS: Add code-agent rework mode from PR feedback",
            "body": "ignored",
            "url": "https://github.com/pbalduino/falcon/issues/238",
            "state": "OPEN",
            "labels": [],
        }
        agent_orchestrator.parse_issue = lambda payload: agent_orchestrator.IssueContext(
            number=238,
            title="AGENTS: Add code-agent rework mode from PR feedback",
            body="ignored",
            url="https://github.com/pbalduino/falcon/issues/238",
            state="OPEN",
            labels=[],
        )
        agent_orchestrator.extract_prompt = lambda body: "Apply the requested rework."
        agent_orchestrator.load_review_delta = lambda repo, pr_number: {
            "pr": {
                "number": 301,
                "title": "[HUMAN REVIEW REQUIRED] Closes #238: Rework target",
                "url": "https://github.com/pbalduino/falcon/pull/301",
                "base_branch": "main",
                "head_branch": "agent/238-added-code-agent-rework-mode-from-pr-feedback",
                "head_sha": "sha-301",
                "is_draft": False,
            },
            "source_issue": 238,
            "persisted_head_sha": "sha-301",
            "structured_summary": {"review_outcome": {"overall_outcome": "fail"}},
            "inline_comments": [{"id": 1, "path": ".github/scripts/agent_orchestrator.py", "body": "Address this."}],
            "review_log_path": "/tmp/pr-301-review.json",
        }

        def fake_write_json(path: Path, payload: dict[str, object]) -> None:
            captured_payloads.append(json.loads(json.dumps(payload)))

        agent_orchestrator.write_json = fake_write_json
        agent_orchestrator.run_codex_exec = lambda prompt, worktree_path, args: {
            "command": "codex exec",
            "exit_code": 0,
            "worktree": str(worktree_path),
            "prompt": prompt,
        }
        agent_orchestrator.finish_run = lambda log_payload, issue_number: (log_payload, Path("/tmp/pr.md"), [])
        agent_orchestrator.run_log_path = lambda issue_number: Path(f"/tmp/issue-{issue_number}.json")

        result = agent_orchestrator.command_run(
            argparse.Namespace(
                issue=238,
                repo="pbalduino/falcon",
                base="main",
                worktree_root=None,
                no_worktree=False,
                validation=None,
                model=None,
                profile=None,
                color="auto",
                no_commit=True,
                no_push=True,
                no_open_pr=True,
                create_follow_up_issues=False,
                review_delta=301,
                json=True,
            )
        )
    finally:
        agent_orchestrator.start_run = original_start_run
        agent_orchestrator.ensure_logged_into_worktree = original_ensure_logged_into_worktree
        agent_orchestrator.gh_issue_json = original_gh_issue_json
        agent_orchestrator.parse_issue = original_parse_issue
        agent_orchestrator.extract_prompt = original_extract_prompt
        agent_orchestrator.load_review_delta = original_load_review_delta
        agent_orchestrator.run_codex_exec = original_run_codex_exec
        agent_orchestrator.finish_run = original_finish_run
        agent_orchestrator.write_json = original_write_json
        agent_orchestrator.run_log_path = original_run_log_path

    assert result == 0
    assert captured_payloads
    prompt_payload = captured_payloads[0]
    assert prompt_payload["pr"]["title"] == "[HUMAN REVIEW REQUIRED] Closes #238: Rework target"
    assert prompt_payload["pr"]["draft"] is False
    assert prompt_payload["pr"]["url"] == "https://github.com/pbalduino/falcon/pull/301"
    assert prompt_payload["pr"]["number"] == 301
    assert prompt_payload["review_delta"]["pr"]["number"] == 301
    assert "Review-delta rework instructions:" in str(prompt_payload["execution_prompt"])
    assert "Structured review summary:" in str(prompt_payload["execution_prompt"])


def test_command_run_treats_existing_pr_and_issue_commit_as_idempotent_success() -> None:
    original_start_run = agent_orchestrator.start_run
    original_ensure_logged_into_worktree = agent_orchestrator.ensure_logged_into_worktree
    original_gh_issue_json = agent_orchestrator.gh_issue_json
    original_parse_issue = agent_orchestrator.parse_issue
    original_extract_prompt = agent_orchestrator.extract_prompt
    original_run_codex_exec = agent_orchestrator.run_codex_exec
    original_finish_run = agent_orchestrator.finish_run
    original_find_existing_pr = agent_orchestrator.find_existing_pr
    original_branch_has_issue_commit = agent_orchestrator.branch_has_issue_commit
    original_pending_worktree_changes = agent_orchestrator.pending_worktree_changes
    original_commit_all_changes = agent_orchestrator.commit_all_changes
    original_push_branch = agent_orchestrator.push_branch
    original_create_or_update_pr = agent_orchestrator.create_or_update_pr
    original_write_json = agent_orchestrator.write_json
    original_run_log_path = agent_orchestrator.run_log_path

    commit_called = {"value": False}
    push_called = {"value": False}
    pr_update_calls: list[tuple[dict[str, object], Path]] = []

    try:
        agent_orchestrator.start_run = lambda options: {
            "issue": {
                "number": 229,
                "title": "AGENTS: Fix pipeline PR title normalization",
                "url": "https://github.com/pbalduino/falcon/issues/229",
            },
            "repo": "pbalduino/falcon",
            "branch": "agent/229-fix-pipeline-pr-title-normalization",
            "worktree": {"path": "/tmp/worktrees/agent-229"},
            "base_branch": "main",
            "pr": {
                "title": "Closes #229: Fix pipeline PR title normalization",
                "draft": False,
                "url": None,
                "number": None,
            },
            "review_cycle": agent_orchestrator.default_review_cycle_payload(),
        }
        agent_orchestrator.ensure_logged_into_worktree = lambda log_payload: Path("/tmp/worktrees/agent-229")
        agent_orchestrator.gh_issue_json = lambda repo, issue_number: {
            "number": 229,
            "title": "AGENTS: Fix pipeline PR title normalization",
            "body": "ignored",
            "url": "https://github.com/pbalduino/falcon/issues/229",
            "state": "OPEN",
            "labels": [],
        }
        agent_orchestrator.parse_issue = lambda payload: agent_orchestrator.IssueContext(
            number=229,
            title="AGENTS: Fix pipeline PR title normalization",
            body="ignored",
            url="https://github.com/pbalduino/falcon/issues/229",
            state="OPEN",
            labels=[],
        )
        agent_orchestrator.extract_prompt = lambda body: "Apply the requested rework."
        agent_orchestrator.run_codex_exec = lambda prompt, worktree_path, args: {
            "command": "codex exec",
            "exit_code": 0,
            "worktree": str(worktree_path),
        }
        agent_orchestrator.finish_run = lambda log_payload, issue_number: (
            {
                **log_payload,
                "changed_files": [],
                "validation_results": [],
                "status": "validated",
            },
            Path("/tmp/pr.md"),
            [],
        )
        agent_orchestrator.find_existing_pr = lambda repo, branch_name: {
            "number": 229,
            "url": "https://github.com/pbalduino/falcon/pull/229",
        }
        agent_orchestrator.branch_has_issue_commit = lambda cwd, base_branch, issue_number: True
        agent_orchestrator.pending_worktree_changes = lambda cwd: []

        def fake_commit_all_changes(cwd: Path, message: str) -> str:
            commit_called["value"] = True
            return "unexpected"

        def fake_push_branch(cwd: Path, branch_name: str) -> None:
            push_called["value"] = True

        def fake_create_or_update_pr(log_payload: dict[str, object], pr_path: Path) -> dict[str, object]:
            pr_update_calls.append((json.loads(json.dumps(log_payload)), pr_path))
            return {"number": 229, "url": "https://github.com/pbalduino/falcon/pull/229", "created": False}

        agent_orchestrator.commit_all_changes = fake_commit_all_changes
        agent_orchestrator.push_branch = fake_push_branch
        agent_orchestrator.create_or_update_pr = fake_create_or_update_pr
        agent_orchestrator.write_json = lambda path, payload: None
        agent_orchestrator.run_log_path = lambda issue_number: Path(f"/tmp/issue-{issue_number}.json")

        result = agent_orchestrator.command_run(
            argparse.Namespace(
                issue=229,
                repo="pbalduino/falcon",
                base="main",
                worktree_root=None,
                no_worktree=False,
                validation=None,
                model=None,
                profile=None,
                color="auto",
                no_commit=False,
                no_push=False,
                no_open_pr=False,
                create_follow_up_issues=False,
                review_delta=None,
                json=True,
            )
        )
    finally:
        agent_orchestrator.start_run = original_start_run
        agent_orchestrator.ensure_logged_into_worktree = original_ensure_logged_into_worktree
        agent_orchestrator.gh_issue_json = original_gh_issue_json
        agent_orchestrator.parse_issue = original_parse_issue
        agent_orchestrator.extract_prompt = original_extract_prompt
        agent_orchestrator.run_codex_exec = original_run_codex_exec
        agent_orchestrator.finish_run = original_finish_run
        agent_orchestrator.find_existing_pr = original_find_existing_pr
        agent_orchestrator.branch_has_issue_commit = original_branch_has_issue_commit
        agent_orchestrator.pending_worktree_changes = original_pending_worktree_changes
        agent_orchestrator.commit_all_changes = original_commit_all_changes
        agent_orchestrator.push_branch = original_push_branch
        agent_orchestrator.create_or_update_pr = original_create_or_update_pr
        agent_orchestrator.write_json = original_write_json
        agent_orchestrator.run_log_path = original_run_log_path

    assert result == 0
    assert commit_called["value"] is False
    assert push_called["value"] is False
    assert len(pr_update_calls) == 1
    assert pr_update_calls[0][0]["pr"]["number"] == 229
    assert pr_update_calls[0][0]["pr"]["url"] == "https://github.com/pbalduino/falcon/pull/229"


def test_command_run_rejects_empty_completion_without_existing_pr_state() -> None:
    original_start_run = agent_orchestrator.start_run
    original_ensure_logged_into_worktree = agent_orchestrator.ensure_logged_into_worktree
    original_gh_issue_json = agent_orchestrator.gh_issue_json
    original_parse_issue = agent_orchestrator.parse_issue
    original_extract_prompt = agent_orchestrator.extract_prompt
    original_run_codex_exec = agent_orchestrator.run_codex_exec
    original_finish_run = agent_orchestrator.finish_run
    original_find_existing_pr = agent_orchestrator.find_existing_pr
    original_branch_has_issue_commit = agent_orchestrator.branch_has_issue_commit
    original_pending_worktree_changes = agent_orchestrator.pending_worktree_changes
    original_write_json = agent_orchestrator.write_json
    original_run_log_path = agent_orchestrator.run_log_path

    try:
        agent_orchestrator.start_run = lambda options: {
            "issue": {
                "number": 229,
                "title": "AGENTS: Fix pipeline PR title normalization",
                "url": "https://github.com/pbalduino/falcon/issues/229",
            },
            "repo": "pbalduino/falcon",
            "branch": "agent/229-fix-pipeline-pr-title-normalization",
            "worktree": {"path": "/tmp/worktrees/agent-229"},
            "base_branch": "main",
            "pr": {
                "title": "Closes #229: Fix pipeline PR title normalization",
                "draft": False,
                "url": None,
                "number": None,
            },
            "review_cycle": agent_orchestrator.default_review_cycle_payload(),
        }
        agent_orchestrator.ensure_logged_into_worktree = lambda log_payload: Path("/tmp/worktrees/agent-229")
        agent_orchestrator.gh_issue_json = lambda repo, issue_number: {
            "number": 229,
            "title": "AGENTS: Fix pipeline PR title normalization",
            "body": "ignored",
            "url": "https://github.com/pbalduino/falcon/issues/229",
            "state": "OPEN",
            "labels": [],
        }
        agent_orchestrator.parse_issue = lambda payload: agent_orchestrator.IssueContext(
            number=229,
            title="AGENTS: Fix pipeline PR title normalization",
            body="ignored",
            url="https://github.com/pbalduino/falcon/issues/229",
            state="OPEN",
            labels=[],
        )
        agent_orchestrator.extract_prompt = lambda body: "Apply the requested rework."
        agent_orchestrator.run_codex_exec = lambda prompt, worktree_path, args: {
            "command": "codex exec",
            "exit_code": 0,
            "worktree": str(worktree_path),
        }
        agent_orchestrator.finish_run = lambda log_payload, issue_number: (
            {
                **log_payload,
                "changed_files": [],
                "validation_results": [],
                "status": "validated",
            },
            Path("/tmp/pr.md"),
            [],
        )
        agent_orchestrator.find_existing_pr = lambda repo, branch_name: None
        agent_orchestrator.branch_has_issue_commit = lambda cwd, base_branch, issue_number: False
        agent_orchestrator.pending_worktree_changes = lambda cwd: []
        agent_orchestrator.write_json = lambda path, payload: None
        agent_orchestrator.run_log_path = lambda issue_number: Path(f"/tmp/issue-{issue_number}.json")

        try:
            agent_orchestrator.command_run(
                argparse.Namespace(
                    issue=229,
                    repo="pbalduino/falcon",
                    base="main",
                    worktree_root=None,
                    no_worktree=False,
                    validation=None,
                    model=None,
                    profile=None,
                    color="auto",
                    no_commit=False,
                    no_push=False,
                    no_open_pr=False,
                    create_follow_up_issues=False,
                    review_delta=None,
                    json=True,
                )
            )
        except agent_orchestrator.OrchestratorError as exc:
            assert str(exc) == (
                "No pending changes were found after validation, and the branch is not in an idempotent "
                "completion state. Refusing to create an empty commit."
            )
        else:
            raise AssertionError("Expected command_run to reject empty completion without existing PR state.")
    finally:
        agent_orchestrator.start_run = original_start_run
        agent_orchestrator.ensure_logged_into_worktree = original_ensure_logged_into_worktree
        agent_orchestrator.gh_issue_json = original_gh_issue_json
        agent_orchestrator.parse_issue = original_parse_issue
        agent_orchestrator.extract_prompt = original_extract_prompt
        agent_orchestrator.run_codex_exec = original_run_codex_exec
        agent_orchestrator.finish_run = original_finish_run
        agent_orchestrator.find_existing_pr = original_find_existing_pr
        agent_orchestrator.branch_has_issue_commit = original_branch_has_issue_commit
        agent_orchestrator.pending_worktree_changes = original_pending_worktree_changes
        agent_orchestrator.write_json = original_write_json
        agent_orchestrator.run_log_path = original_run_log_path


def test_command_run_rejects_ui_design_issues_before_starting() -> None:
    original_resolve_repo = agent_orchestrator.resolve_repo
    original_gh_issue_json = agent_orchestrator.gh_issue_json
    original_parse_issue = agent_orchestrator.parse_issue
    original_start_run = agent_orchestrator.start_run

    try:
        agent_orchestrator.resolve_repo = lambda repo: "pbalduino/falcon"
        agent_orchestrator.gh_issue_json = lambda repo, issue_number: {
            "number": 322,
            "title": "MOBILE: Added settings screen and preference UI",
            "body": "ignored",
            "url": "https://github.com/pbalduino/falcon/issues/322",
            "state": "OPEN",
            "labels": [{"name": "mobile-piloto"}, {"name": "ui-design"}],
        }
        agent_orchestrator.parse_issue = lambda payload: agent_orchestrator.IssueContext(
            number=322,
            title="MOBILE: Added settings screen and preference UI",
            body="ignored",
            url="https://github.com/pbalduino/falcon/issues/322",
            state="OPEN",
            labels=["mobile-piloto", "ui-design"],
        )
        agent_orchestrator.start_run = lambda options: (_ for _ in ()).throw(
            AssertionError("start_run should not be called for ui-design issues")
        )

        try:
            agent_orchestrator.command_run(
                argparse.Namespace(
                    issue=322,
                    repo="pbalduino/falcon",
                    base="main",
                    worktree_root=None,
                    no_worktree=False,
                    validation=None,
                    model=None,
                    profile=None,
                    color="auto",
                    no_commit=True,
                    no_push=True,
                    no_open_pr=True,
                    create_follow_up_issues=False,
                    review_delta=None,
                    json=True,
                )
            )
        except agent_orchestrator.OrchestratorError as exc:
            assert str(exc) == (
                "Issue #322 is labeled `ui-design` and must be handled by the design agent instead of `code-agent`."
            )
        else:
            raise AssertionError("Expected command_run to reject ui-design issues before starting.")
    finally:
        agent_orchestrator.resolve_repo = original_resolve_repo
        agent_orchestrator.gh_issue_json = original_gh_issue_json
        agent_orchestrator.parse_issue = original_parse_issue
        agent_orchestrator.start_run = original_start_run


def test_validate_review_delta_rejects_stale_persisted_head_sha() -> None:
    log_payload = {
        "issue": {"number": 238},
        "branch": "agent/238-added-code-agent-rework-mode-from-pr-feedback",
    }
    review_delta = {
        "pr": {
            "number": 301,
            "head_branch": "agent/238-added-code-agent-rework-mode-from-pr-feedback",
            "head_sha": "live-sha",
        },
        "source_issue": 238,
        "persisted_head_sha": "persisted-sha",
    }

    try:
        agent_orchestrator.validate_review_delta(log_payload, review_delta)
    except agent_orchestrator.OrchestratorError as exc:
        assert str(exc) == (
            "Review delta PR #301 is stale: persisted review log head SHA `persisted-sha` "
            "does not match live PR head SHA `live-sha`."
        )
    else:
        raise AssertionError("Expected validate_review_delta to reject stale review-delta SHA.")


def test_command_run_review_delta_rejects_stale_persisted_head_sha() -> None:
    original_start_run = agent_orchestrator.start_run
    original_ensure_logged_into_worktree = agent_orchestrator.ensure_logged_into_worktree
    original_gh_issue_json = agent_orchestrator.gh_issue_json
    original_parse_issue = agent_orchestrator.parse_issue
    original_extract_prompt = agent_orchestrator.extract_prompt
    original_load_review_delta = agent_orchestrator.load_review_delta
    original_run_codex_exec = agent_orchestrator.run_codex_exec
    original_finish_run = agent_orchestrator.finish_run
    original_write_json = agent_orchestrator.write_json
    original_run_log_path = agent_orchestrator.run_log_path

    captured_payloads: list[dict[str, object]] = []
    run_codex_called = {"value": False}

    try:
        agent_orchestrator.start_run = lambda options: {
            "issue": {
                "number": 238,
                "title": "AGENTS: Add code-agent rework mode from PR feedback",
                "url": "https://github.com/pbalduino/falcon/issues/238",
            },
            "repo": "pbalduino/falcon",
            "branch": "agent/238-added-code-agent-rework-mode-from-pr-feedback",
            "worktree": {"path": "/tmp/worktrees/agent-238"},
            "base_branch": "main",
            "pr": {
                "title": "Closes #238: Rework target",
                "draft": True,
                "url": None,
                "number": None,
            },
            "review_cycle": agent_orchestrator.default_review_cycle_payload(),
        }
        agent_orchestrator.ensure_logged_into_worktree = lambda log_payload: Path("/tmp/worktrees/agent-238")
        agent_orchestrator.gh_issue_json = lambda repo, issue_number: {
            "number": 238,
            "title": "AGENTS: Add code-agent rework mode from PR feedback",
            "body": "ignored",
            "url": "https://github.com/pbalduino/falcon/issues/238",
            "state": "OPEN",
            "labels": [],
        }
        agent_orchestrator.parse_issue = lambda payload: agent_orchestrator.IssueContext(
            number=238,
            title="AGENTS: Add code-agent rework mode from PR feedback",
            body="ignored",
            url="https://github.com/pbalduino/falcon/issues/238",
            state="OPEN",
            labels=[],
        )
        agent_orchestrator.extract_prompt = lambda body: "Apply the requested rework."
        agent_orchestrator.load_review_delta = lambda repo, pr_number: {
            "pr": {
                "number": 301,
                "title": "[HUMAN REVIEW REQUIRED] Closes #238: Rework target",
                "url": "https://github.com/pbalduino/falcon/pull/301",
                "base_branch": "main",
                "head_branch": "agent/238-added-code-agent-rework-mode-from-pr-feedback",
                "head_sha": "live-sha",
                "is_draft": False,
            },
            "source_issue": 238,
            "persisted_head_sha": "persisted-sha",
            "structured_summary": {"review_outcome": {"overall_outcome": "fail"}},
            "inline_comments": [{"id": 1, "path": ".github/scripts/agent_orchestrator.py", "body": "Address this."}],
            "review_log_path": "/tmp/pr-301-review.json",
        }

        def fake_write_json(path: Path, payload: dict[str, object]) -> None:
            captured_payloads.append(json.loads(json.dumps(payload)))

        agent_orchestrator.write_json = fake_write_json

        def fake_run_codex_exec(prompt, worktree_path, args):
            run_codex_called["value"] = True
            return {
                "command": "codex exec",
                "exit_code": 0,
                "worktree": str(worktree_path),
                "prompt": prompt,
            }

        agent_orchestrator.run_codex_exec = fake_run_codex_exec
        agent_orchestrator.finish_run = lambda log_payload, issue_number: (log_payload, Path("/tmp/pr.md"), [])
        agent_orchestrator.run_log_path = lambda issue_number: Path(f"/tmp/issue-{issue_number}.json")

        try:
            agent_orchestrator.command_run(
                argparse.Namespace(
                    issue=238,
                    repo="pbalduino/falcon",
                    base="main",
                    worktree_root=None,
                    no_worktree=False,
                    validation=None,
                    model=None,
                    profile=None,
                    color="auto",
                    no_commit=True,
                    no_push=True,
                    no_open_pr=True,
                    create_follow_up_issues=False,
                    review_delta=301,
                    json=True,
                )
            )
        except agent_orchestrator.OrchestratorError as exc:
            assert str(exc) == (
                "Review delta PR #301 is stale: persisted review log head SHA `persisted-sha` "
                "does not match live PR head SHA `live-sha`."
            )
        else:
            raise AssertionError("Expected command_run to reject stale review-delta SHA.")
    finally:
        agent_orchestrator.start_run = original_start_run
        agent_orchestrator.ensure_logged_into_worktree = original_ensure_logged_into_worktree
        agent_orchestrator.gh_issue_json = original_gh_issue_json
        agent_orchestrator.parse_issue = original_parse_issue
        agent_orchestrator.extract_prompt = original_extract_prompt
        agent_orchestrator.load_review_delta = original_load_review_delta
        agent_orchestrator.run_codex_exec = original_run_codex_exec
        agent_orchestrator.finish_run = original_finish_run
        agent_orchestrator.write_json = original_write_json
        agent_orchestrator.run_log_path = original_run_log_path

    assert captured_payloads == []
    assert run_codex_called["value"] is False


def test_tracked_worktree_modifications_ignores_untracked_files() -> None:
    original_run_command = agent_orchestrator.run_command
    captured_calls: list[list[str]] = []

    class Completed:
        def __init__(self, stdout: str) -> None:
            self.stdout = stdout

    try:
        def fake_run_command(command, cwd=None, capture_output=True):
            captured_calls.append(command)
            return Completed(" M .github/scripts/agent_orchestrator.py\n")

        agent_orchestrator.run_command = fake_run_command
        modified = agent_orchestrator.tracked_worktree_modifications(Path("/tmp/review-worktree"))
    finally:
        agent_orchestrator.run_command = original_run_command

    assert captured_calls == [["git", "status", "--short", "--untracked-files=no"]]
    assert modified == [".github/scripts/agent_orchestrator.py"]


def test_pending_worktree_changes_includes_untracked_files() -> None:
    original_run_command = agent_orchestrator.run_command
    captured_calls: list[list[str]] = []

    class Completed:
        def __init__(self, stdout: str) -> None:
            self.stdout = stdout

    try:
        def fake_run_command(command, cwd=None, capture_output=True, check=True):
            captured_calls.append(command)
            return Completed(" M .github/scripts/agent_orchestrator.py\n?? backend/new_file.go\n")

        agent_orchestrator.run_command = fake_run_command
        pending = agent_orchestrator.pending_worktree_changes(Path("/tmp/review-worktree"))
    finally:
        agent_orchestrator.run_command = original_run_command

    assert captured_calls == [["git", "status", "--short"]]
    assert pending == [".github/scripts/agent_orchestrator.py", "backend/new_file.go"]


def test_build_parser_accepts_review_agent_alias() -> None:
    parser = agent_orchestrator.build_parser()
    args = parser.parse_args(["review-agent", "228", "--repo", "pbalduino/falcon"])

    assert args.command == "review-agent"
    assert args.pr == 228
    assert args.repo == "pbalduino/falcon"
    assert args.func == agent_orchestrator.command_review


def test_build_parser_accepts_run_review_delta_flag() -> None:
    parser = agent_orchestrator.build_parser()
    args = parser.parse_args(
        ["run", "238", "--repo", "pbalduino/falcon", "--review-delta", "301"]
    )

    assert args.command == "run"
    assert args.issue == 238
    assert args.review_delta == 301
    assert args.func == agent_orchestrator.command_run


def test_create_or_update_pr_records_number_for_new_pr() -> None:
    original_ensure_gh_available = agent_orchestrator.ensure_gh_available
    original_find_existing_pr = agent_orchestrator.find_existing_pr
    original_run_command = agent_orchestrator.run_command

    class Completed:
        def __init__(self, stdout: str) -> None:
            self.stdout = stdout

    captured_commands: list[list[str]] = []
    find_calls = {"count": 0}

    try:
        agent_orchestrator.ensure_gh_available = lambda: None

        def fake_find_existing_pr(repo: str, branch_name: str):
            find_calls["count"] += 1
            if find_calls["count"] == 1:
                return None
            return {"number": 254, "url": "https://github.com/pbalduino/falcon/pull/254"}

        def fake_run_command(command, cwd=None, capture_output=True):
            captured_commands.append(command)
            return Completed("https://github.com/pbalduino/falcon/pull/254\n")

        agent_orchestrator.find_existing_pr = fake_find_existing_pr
        agent_orchestrator.run_command = fake_run_command

        result = agent_orchestrator.create_or_update_pr(
            {
                "repo": "pbalduino/falcon",
                "branch": "agent/237-added-full-agent-pipeline-command",
                "base_branch": "main",
                "pr": {"title": "Closes #237: Pipeline", "draft": True},
            },
            Path("/tmp/pr.md"),
        )
    finally:
        agent_orchestrator.ensure_gh_available = original_ensure_gh_available
        agent_orchestrator.find_existing_pr = original_find_existing_pr
        agent_orchestrator.run_command = original_run_command

    assert captured_commands == [
        [
            "gh",
            "pr",
            "create",
            "--repo",
            "pbalduino/falcon",
            "--base",
            "main",
            "--head",
            "agent/237-added-full-agent-pipeline-command",
            "--title",
            "Closes #237: Pipeline",
            "--body-file",
            "/tmp/pr.md",
            "--draft",
        ]
    ]
    assert result == {
        "number": 254,
        "url": "https://github.com/pbalduino/falcon/pull/254",
        "created": True,
    }


def test_command_pipeline_runs_review_agent_against_generated_pr() -> None:
    original_command_run = agent_orchestrator.command_run
    original_command_review = agent_orchestrator.command_review
    original_shared_state_dir = agent_orchestrator.shared_state_dir

    captured_review_args: list[tuple[int, bool, str | None]] = []

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir

            def fake_command_run(args):
                agent_orchestrator.write_json(
                    agent_orchestrator.run_log_path(args.issue),
                    {
                        "issue": {"number": args.issue},
                        "repo": args.repo,
                        "status": "pr_opened",
                        "pr": {
                            "number": 254,
                            "url": "https://github.com/pbalduino/falcon/pull/254",
                            "draft": True,
                        },
                    },
                )
                return 0

            def fake_command_review(args):
                captured_review_args.append((args.pr, args.no_run_validations, args.repo))
                review_log = {
                    "overall_outcome": agent_orchestrator.REVIEW_STATUS_PASS,
                    "review_cycle": {
                        **agent_orchestrator.default_review_cycle_payload(),
                        "current_cycle": 1,
                        "attempted_cycle": 1,
                        "completed_cycles": 0,
                        "next_action": "Automated review passed.",
                    },
                }
                agent_orchestrator.write_json(agent_orchestrator.review_log_path(args.pr), review_log)
                return 0

            agent_orchestrator.command_run = fake_command_run
            agent_orchestrator.command_review = fake_command_review

            result = agent_orchestrator.command_pipeline(
                argparse.Namespace(
                    issue=237,
                    repo="pbalduino/falcon",
                    base="main",
                    worktree_root=None,
                    no_worktree=False,
                    validation=None,
                    model=None,
                    profile=None,
                    color="auto",
                    create_follow_up_issues=False,
                    no_run_validations=False,
                    json=False,
                )
            )

            persisted_run_log = agent_orchestrator.read_run_log(237)
    finally:
        agent_orchestrator.command_run = original_command_run
        agent_orchestrator.command_review = original_command_review
        agent_orchestrator.shared_state_dir = original_shared_state_dir

    assert result == 0
    assert captured_review_args == [(254, False, "pbalduino/falcon")]
    assert persisted_run_log["pipeline"] == {
        "name": agent_orchestrator.PIPELINE_NAME,
        "status": agent_orchestrator.PIPELINE_STAGE_STATUS_COMPLETED,
        "updated_at": persisted_run_log["pipeline"]["updated_at"],
        "stages": [
            {
                "name": agent_orchestrator.PIPELINE_STAGE_CODE_AGENT,
                "status": agent_orchestrator.PIPELINE_STAGE_STATUS_COMPLETED,
                "issue": 237,
            },
            {
                "name": agent_orchestrator.PIPELINE_STAGE_REVIEW_AGENT,
                "status": agent_orchestrator.PIPELINE_STAGE_STATUS_COMPLETED,
                "issue": 237,
                "pr": 254,
            },
        ],
    }


def test_command_pipeline_loops_rework_until_review_passes() -> None:
    original_command_run = agent_orchestrator.command_run
    original_command_review = agent_orchestrator.command_review
    original_shared_state_dir = agent_orchestrator.shared_state_dir

    run_calls: list[int | None] = []
    review_calls: list[int] = []

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir

            def fake_command_run(args):
                run_calls.append(getattr(args, "review_delta", None))
                agent_orchestrator.write_json(
                    agent_orchestrator.run_log_path(args.issue),
                    {
                        "issue": {"number": args.issue},
                        "repo": args.repo,
                        "status": "pr_opened",
                        "pr": {
                            "number": 254,
                            "url": "https://github.com/pbalduino/falcon/pull/254",
                            "draft": True,
                        },
                    },
                )
                return 0

            def fake_command_review(args):
                review_calls.append(args.pr)
                if len(review_calls) == 1:
                    review_log = {
                        "overall_outcome": agent_orchestrator.REVIEW_STATUS_FAIL,
                        "review_cycle": {
                            **agent_orchestrator.default_review_cycle_payload(),
                            "current_cycle": 1,
                            "attempted_cycle": 1,
                            "completed_cycles": 1,
                            "escalation_required": False,
                            "max_cycles_reached": False,
                            "next_action": "Address the blocking review findings in code-agent, push a new commit, then re-run `review-agent`.",
                        },
                    }
                else:
                    review_log = {
                        "overall_outcome": agent_orchestrator.REVIEW_STATUS_PASS,
                        "review_cycle": {
                            **agent_orchestrator.default_review_cycle_payload(),
                            "current_cycle": 2,
                            "attempted_cycle": 2,
                            "completed_cycles": 1,
                            "escalation_required": False,
                            "max_cycles_reached": False,
                            "next_action": "Automated review passed.",
                        },
                    }
                agent_orchestrator.write_json(agent_orchestrator.review_log_path(args.pr), review_log)
                return 0 if review_log["overall_outcome"] != agent_orchestrator.REVIEW_STATUS_FAIL else 1

            agent_orchestrator.command_run = fake_command_run
            agent_orchestrator.command_review = fake_command_review

            result = agent_orchestrator.command_pipeline(
                argparse.Namespace(
                    issue=237,
                    repo="pbalduino/falcon",
                    base="main",
                    worktree_root=None,
                    no_worktree=False,
                    validation=None,
                    model=None,
                    profile=None,
                    color="auto",
                    create_follow_up_issues=False,
                    no_run_validations=False,
                    json=False,
                )
            )

            persisted_run_log = agent_orchestrator.read_run_log(237)
    finally:
        agent_orchestrator.command_run = original_command_run
        agent_orchestrator.command_review = original_command_review
        agent_orchestrator.shared_state_dir = original_shared_state_dir

    assert result == 0
    assert run_calls == [None, 254]
    assert review_calls == [254, 254]
    assert persisted_run_log["pipeline"] == {
        "name": agent_orchestrator.PIPELINE_NAME,
        "status": agent_orchestrator.PIPELINE_STAGE_STATUS_COMPLETED,
        "updated_at": persisted_run_log["pipeline"]["updated_at"],
        "stages": [
            {
                "name": agent_orchestrator.PIPELINE_STAGE_CODE_AGENT,
                "status": agent_orchestrator.PIPELINE_STAGE_STATUS_COMPLETED,
                "issue": 237,
            },
            {
                "name": agent_orchestrator.PIPELINE_STAGE_REVIEW_AGENT,
                "status": agent_orchestrator.PIPELINE_STAGE_STATUS_COMPLETED,
                "issue": 237,
                "pr": 254,
            },
        ],
    }


def test_command_pipeline_fails_after_max_review_cycles() -> None:
    original_command_run = agent_orchestrator.command_run
    original_command_review = agent_orchestrator.command_review
    original_shared_state_dir = agent_orchestrator.shared_state_dir

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir

            def fake_command_run(args):
                agent_orchestrator.write_json(
                    agent_orchestrator.run_log_path(args.issue),
                    {
                        "issue": {"number": args.issue},
                        "repo": args.repo,
                        "status": "pr_opened",
                        "pr": {
                            "number": 254,
                            "url": "https://github.com/pbalduino/falcon/pull/254",
                            "draft": True,
                        },
                    },
                )
                return 0

            def fake_command_review(args):
                review_log = {
                    "overall_outcome": agent_orchestrator.REVIEW_STATUS_FAIL,
                    "review_cycle": {
                        **agent_orchestrator.default_review_cycle_payload(),
                        "current_cycle": 3,
                        "attempted_cycle": 3,
                        "completed_cycles": 3,
                        "escalation_required": True,
                        "max_cycles_reached": True,
                        "next_action": "Request human review instead of starting another automated review cycle.",
                    },
                }
                agent_orchestrator.write_json(agent_orchestrator.review_log_path(args.pr), review_log)
                return 1

            agent_orchestrator.command_run = fake_command_run
            agent_orchestrator.command_review = fake_command_review

            result = agent_orchestrator.command_pipeline(
                argparse.Namespace(
                    issue=237,
                    repo="pbalduino/falcon",
                    base="main",
                    worktree_root=None,
                    no_worktree=False,
                    validation=None,
                    model=None,
                    profile=None,
                    color="auto",
                    create_follow_up_issues=False,
                    no_run_validations=False,
                    json=False,
                )
            )

            persisted_run_log = agent_orchestrator.read_run_log(237)
    finally:
        agent_orchestrator.command_run = original_command_run
        agent_orchestrator.command_review = original_command_review
        agent_orchestrator.shared_state_dir = original_shared_state_dir

    assert result == 1
    assert persisted_run_log["pipeline"] == {
        "name": agent_orchestrator.PIPELINE_NAME,
        "status": agent_orchestrator.PIPELINE_STAGE_STATUS_FAILED,
        "updated_at": persisted_run_log["pipeline"]["updated_at"],
        "stages": [
            {
                "name": agent_orchestrator.PIPELINE_STAGE_CODE_AGENT,
                "status": agent_orchestrator.PIPELINE_STAGE_STATUS_COMPLETED,
                "issue": 237,
            },
            {
                "name": agent_orchestrator.PIPELINE_STAGE_REVIEW_AGENT,
                "status": agent_orchestrator.PIPELINE_STAGE_STATUS_FAILED,
                "issue": 237,
                "pr": 254,
                "reason": "Request human review instead of starting another automated review cycle.",
            },
        ],
    }


def test_normalize_scheduler_issues_blocks_missing_agent_ready_and_releases_completed_dependency() -> None:
    original_read_run_log = agent_orchestrator.read_run_log
    original_gh_issue_json = agent_orchestrator.gh_issue_json
    try:
        agent_orchestrator.read_run_log = lambda issue_number: None
        agent_orchestrator.gh_issue_json = lambda repo, issue_number: {
            "number": issue_number,
            "title": f"Issue {issue_number}",
            "body": "",
            "url": f"https://github.com/pbalduino/falcon/issues/{issue_number}",
            "state": "closed" if issue_number == 401 else "open",
            "labels": [],
        }
        state = agent_orchestrator.default_scheduler_state()
        state["completed"] = [401]
        issues = [
            agent_orchestrator.IssueContext(
                number=401,
                title="AGENTS: First issue",
                body="",
                url="https://github.com/pbalduino/falcon/issues/401",
                state="CLOSED",
                labels=["agents", "agent-ready"],
            ),
            agent_orchestrator.IssueContext(
                number=402,
                title="AGENTS: Second issue",
                body="""## Agent Execution Prompt

You are working on pbalduino/falcon issue #402.

## Execution Mode

repo-mutation

Depends on #401

## Agent Task Contract

Commit summary: Added second issue handling

Acceptance criteria:
- The issue is ready after dependency closure.
""",
                url="https://github.com/pbalduino/falcon/issues/402",
                state="OPEN",
                labels=["agents", "agent-ready"],
            ),
            agent_orchestrator.IssueContext(
                number=403,
                title="AGENTS: Third issue",
                body="",
                url="https://github.com/pbalduino/falcon/issues/403",
                state="OPEN",
                labels=["agents"],
            ),
        ]

        normalized, cycle = agent_orchestrator.normalize_scheduler_issues(
            repo="pbalduino/falcon",
            issues=issues,
            scheduler_state=state,
        )
    finally:
        agent_orchestrator.read_run_log = original_read_run_log
        agent_orchestrator.gh_issue_json = original_gh_issue_json

    assert cycle == []
    assert normalized["401"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_COMPLETED
    assert normalized["402"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_READY
    assert normalized["402"]["blocked_by"] == []
    assert normalized["403"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_BLOCKED
    assert normalized["403"]["blocked_reason"] == "missing `agent-ready` label"


def test_normalize_scheduler_issues_marks_invalid_execution_mode_without_aborting_batch() -> None:
    original_read_run_log = agent_orchestrator.read_run_log
    try:
        agent_orchestrator.read_run_log = lambda issue_number: None
        state = agent_orchestrator.default_scheduler_state()
        issues = [
            agent_orchestrator.IssueContext(
                number=501,
                title="AGENTS: Invalid execution mode",
                body="""## Execution Mode

normalized issues must declare execution mode explicitly.
""",
                url="https://github.com/pbalduino/falcon/issues/501",
                state="OPEN",
                labels=["agents", "agent-ready"],
            ),
            agent_orchestrator.IssueContext(
                number=502,
                title="AGENTS: Valid sibling issue",
                body="""## Agent Execution Prompt

You are working on pbalduino/falcon issue #502.

## Execution Mode

github-mutation

## Agent Execution Prompt

Apply a GitHub mutation.

## Agent Task Contract

Commit summary: Added valid sibling issue

Acceptance criteria:
- The issue declares a valid execution mode.
""",
                url="https://github.com/pbalduino/falcon/issues/502",
                state="OPEN",
                labels=["agents", "agent-ready"],
            ),
        ]

        normalized, cycle = agent_orchestrator.normalize_scheduler_issues(
            repo="pbalduino/falcon",
            issues=issues,
            scheduler_state=state,
        )
    finally:
        agent_orchestrator.read_run_log = original_read_run_log

    assert cycle == []
    assert normalized["501"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_FAILED
    assert normalized["501"]["blocked_reason"] == (
        "Execution Mode must be `repo-mutation` or `github-mutation`."
    )
    assert normalized["501"]["execution_mode"] == agent_orchestrator.EXECUTION_MODE_REPO_MUTATION
    assert normalized["502"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_READY
    assert normalized["502"]["execution_mode"] == agent_orchestrator.EXECUTION_MODE_GITHUB_MUTATION


def test_normalize_scheduler_issues_marks_mismatched_prompt_issue_number_as_failed() -> None:
    original_read_run_log = agent_orchestrator.read_run_log
    try:
        agent_orchestrator.read_run_log = lambda issue_number: None
        state = agent_orchestrator.default_scheduler_state()
        issues = [
            agent_orchestrator.IssueContext(
                number=257,
                title="TOOLS: Added issue-normalizer agent and agent-ready gating",
                body="""## Agent Execution Prompt

You are working on pbalduino/falcon issue #253.

## Execution Mode

repo-mutation

## Agent Task Contract

Commit summary: Added issue-normalizer agent and agent-ready gating

Acceptance criteria:
- The issue remains tied to its own prompt.
""",
                url="https://github.com/pbalduino/falcon/issues/257",
                state="OPEN",
                labels=["agents", "agent-ready"],
            )
        ]

        normalized, cycle = agent_orchestrator.normalize_scheduler_issues(
            repo="pbalduino/falcon",
            issues=issues,
            scheduler_state=state,
        )
    finally:
        agent_orchestrator.read_run_log = original_read_run_log

    assert cycle == []
    assert normalized["257"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_FAILED
    assert normalized["257"]["blocked_reason"] == (
        "Agent Execution Prompt references a different issue number "
        "(found #253, expected #257)."
    )

def test_normalize_scheduler_issues_rejects_agent_ready_issue_without_normalized_contract() -> None:
    original_read_run_log = agent_orchestrator.read_run_log
    try:
        agent_orchestrator.read_run_log = lambda issue_number: None
        state = agent_orchestrator.default_scheduler_state()
        issues = [
            agent_orchestrator.IssueContext(
                number=503,
                title="AGENTS: Missing normalized contract",
                body="## Summary\n\nThis issue was labeled ready too early.\n",
                url="https://github.com/pbalduino/falcon/issues/503",
                state="OPEN",
                labels=["agents", "agent-ready"],
            )
        ]

        normalized, cycle = agent_orchestrator.normalize_scheduler_issues(
            repo="pbalduino/falcon",
            issues=issues,
            scheduler_state=state,
        )
    finally:
        agent_orchestrator.read_run_log = original_read_run_log

    assert cycle == []
    assert normalized["503"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_FAILED
    assert normalized["503"]["blocked_reason"] == (
        "Issue body is missing a non-empty `## Agent Execution Prompt` section."
    )
def test_normalize_scheduler_issues_keeps_dependents_blocked_until_blocker_issue_is_closed() -> None:
    original_read_run_log = agent_orchestrator.read_run_log
    try:
        agent_orchestrator.read_run_log = lambda issue_number: {
            "pipeline": {
                "status": agent_orchestrator.PIPELINE_STAGE_STATUS_COMPLETED,
                "stages": [
                    {
                        "name": agent_orchestrator.PIPELINE_STAGE_CODE_AGENT,
                        "status": agent_orchestrator.PIPELINE_STAGE_STATUS_COMPLETED,
                    },
                    {
                        "name": agent_orchestrator.PIPELINE_STAGE_REVIEW_AGENT,
                        "status": agent_orchestrator.PIPELINE_STAGE_STATUS_COMPLETED,
                    },
                ],
            },
            "review_cycle": agent_orchestrator.default_review_cycle_payload(),
            "pr": {"number": 601, "url": "https://github.com/pbalduino/falcon/pull/601"},
        } if issue_number == 601 else None
        state = agent_orchestrator.default_scheduler_state()
        issues = [
            agent_orchestrator.IssueContext(
                number=601,
                title="AGENTS: Blocker with approved PR",
                body="",
                url="https://github.com/pbalduino/falcon/issues/601",
                state="OPEN",
                labels=["agents", "agent-ready"],
            ),
            agent_orchestrator.IssueContext(
                number=602,
                title="AGENTS: Dependent issue",
                body="""Depends on #601

## Agent Execution Prompt

Implement the dependent task after the blocker closes.

## Agent Task Contract

Commit summary: Added dependent issue handling

Acceptance criteria:
- The issue remains blocked until dependency closure.
""",
                url="https://github.com/pbalduino/falcon/issues/602",
                state="OPEN",
                labels=["agents", "agent-ready"],
            ),
        ]

        normalized, cycle = agent_orchestrator.normalize_scheduler_issues(
            repo="pbalduino/falcon",
            issues=issues,
            scheduler_state=state,
        )
    finally:
        agent_orchestrator.read_run_log = original_read_run_log

    assert cycle == []
    assert normalized["601"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_WAITING_REVIEW
    assert normalized["601"]["blocked_reason"] == "waiting for human review, merge, and issue closure"
    assert normalized["602"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_BLOCKED
    assert normalized["602"]["blocked_by"] == [601]


def test_normalize_scheduler_issues_does_not_block_on_tracking_dependencies() -> None:
    original_read_run_log = agent_orchestrator.read_run_log
    try:
        agent_orchestrator.read_run_log = lambda issue_number: None
        state = agent_orchestrator.default_scheduler_state()
        issues = [
            agent_orchestrator.IssueContext(
                number=701,
                title="TRACKING: Parent coordination issue",
                body="## Summary\n\nTracking only.\n",
                url="https://github.com/pbalduino/falcon/issues/701",
                state="OPEN",
                labels=["agents", "tracking"],
            ),
            agent_orchestrator.IssueContext(
                number=702,
                title="AGENTS: Dependent executable issue",
                body="""Depends on #701

## Agent Execution Prompt

You are working on pbalduino/falcon issue #702.

## Agent Task Contract

Commit summary: Added dependent issue handling

Acceptance criteria:
- The issue becomes ready even when the dependency is tracking-only.
""",
                url="https://github.com/pbalduino/falcon/issues/702",
                state="OPEN",
                labels=["agents", "agent-ready"],
            ),
        ]

        normalized, cycle = agent_orchestrator.normalize_scheduler_issues(
            repo="pbalduino/falcon",
            issues=issues,
            scheduler_state=state,
        )
    finally:
        agent_orchestrator.read_run_log = original_read_run_log

    assert cycle == []
    assert normalized["701"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_COMPLETED
    assert normalized["701"]["blocked_reason"] == "tracking issue is not schedulable"
    assert normalized["702"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_READY
    assert normalized["702"]["blocked_by"] == []


def test_normalize_scheduler_issues_does_not_block_on_tracking_dependencies_outside_cache() -> None:
    original_read_run_log = agent_orchestrator.read_run_log
    original_gh_issue_json = agent_orchestrator.gh_issue_json
    try:
        agent_orchestrator.read_run_log = lambda issue_number: None

        def fake_issue_json(repo: str, issue_number: int) -> dict[str, object]:
            if issue_number == 801:
                return {
                    "number": 801,
                    "title": "TRACKING: Parent coordination issue",
                    "body": "## Summary\n\nTracking only.\n",
                    "url": "https://github.com/pbalduino/falcon/issues/801",
                    "state": "open",
                    "labels": [
                        {"name": "agents"},
                        {"name": "tracking"},
                    ],
                }
            if issue_number == 802:
                return {
                    "number": 802,
                    "title": "AGENTS: Dependent executable issue",
                    "body": """Depends on #801

## Agent Execution Prompt

You are working on pbalduino/falcon issue #802.

## Agent Task Contract

Commit summary: Added dependent issue handling

Acceptance criteria:
- The issue becomes ready even when the dependency is tracking-only and outside the local cache.
""",
                    "url": "https://github.com/pbalduino/falcon/issues/802",
                    "state": "open",
                    "labels": ["agents", "agent-ready"],
                }
            raise AssertionError(issue_number)

        agent_orchestrator.gh_issue_json = fake_issue_json
        state = agent_orchestrator.default_scheduler_state()
        issues = [
            agent_orchestrator.IssueContext(
                number=802,
                title="AGENTS: Dependent executable issue",
                body="""Depends on #801

## Agent Execution Prompt

You are working on pbalduino/falcon issue #802.

## Agent Task Contract

Commit summary: Added dependent issue handling

Acceptance criteria:
- The issue becomes ready even when the dependency is tracking-only and outside the local cache.
""",
                url="https://github.com/pbalduino/falcon/issues/802",
                state="OPEN",
                labels=["agents", "agent-ready"],
            )
        ]

        normalized, cycle = agent_orchestrator.normalize_scheduler_issues(
            repo="pbalduino/falcon",
            issues=issues,
            scheduler_state=state,
        )
    finally:
        agent_orchestrator.read_run_log = original_read_run_log
        agent_orchestrator.gh_issue_json = original_gh_issue_json

    assert cycle == []
    assert normalized["802"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_READY
    assert normalized["802"]["blocked_by"] == []


def test_normalize_scheduler_issues_keeps_closed_issue_running_while_worker_is_active() -> None:
    original_read_run_log = agent_orchestrator.read_run_log
    try:
        agent_orchestrator.read_run_log = lambda issue_number: {
            "pipeline": {
                "status": agent_orchestrator.PIPELINE_STAGE_STATUS_COMPLETED,
                "stages": [
                    {
                        "name": agent_orchestrator.PIPELINE_STAGE_CODE_AGENT,
                        "status": agent_orchestrator.PIPELINE_STAGE_STATUS_COMPLETED,
                    },
                    {
                        "name": agent_orchestrator.PIPELINE_STAGE_REVIEW_AGENT,
                        "status": agent_orchestrator.PIPELINE_STAGE_STATUS_COMPLETED,
                    },
                ],
            },
        } if issue_number == 611 else None
        state = agent_orchestrator.default_scheduler_state()
        state["workers"] = [{"id": 9, "issue": 611, "active": True}]
        issues = [
            agent_orchestrator.IssueContext(
                number=611,
                title="AGENTS: Closed but still running",
                body="",
                url="https://github.com/pbalduino/falcon/issues/611",
                state="CLOSED",
                labels=["agents", "agent-ready"],
            )
        ]

        normalized, cycle = agent_orchestrator.normalize_scheduler_issues(
            repo="pbalduino/falcon",
            issues=issues,
            scheduler_state=state,
        )
    finally:
        agent_orchestrator.read_run_log = original_read_run_log

    assert cycle == []
    assert normalized["611"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_WAITING_REVIEW
    assert normalized["611"]["worker_id"] == 9


def test_normalize_scheduler_issues_revalidates_stale_failed_issue_state() -> None:
    original_read_run_log = agent_orchestrator.read_run_log
    try:
        agent_orchestrator.read_run_log = lambda issue_number: None
        state = agent_orchestrator.default_scheduler_state()
        state["issues"] = {
            "901": {
                "number": 901,
                "orchestration_state": agent_orchestrator.ISSUE_STATE_FAILED,
                "blocked_reason": "Issue body is missing a non-empty `## Agent Execution Prompt` section.",
                "dependencies": [],
            }
        }
        issues = [
            agent_orchestrator.IssueContext(
                number=901,
                title="AGENTS: Revalidated stale failed issue",
                body="""## Agent Execution Prompt

You are working on pbalduino/falcon issue #901.

## Agent Task Contract

Commit summary: Added stale failed issue revalidation

Acceptance criteria:
- The issue is re-evaluated instead of staying stuck in FAILED state.
""",
                url="https://github.com/pbalduino/falcon/issues/901",
                state="OPEN",
                labels=["agents", "agent-ready"],
            )
        ]

        normalized, cycle = agent_orchestrator.normalize_scheduler_issues(
            repo="pbalduino/falcon",
            issues=issues,
            scheduler_state=state,
        )
    finally:
        agent_orchestrator.read_run_log = original_read_run_log

    assert cycle == []
    assert normalized["901"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_READY
    assert normalized["901"]["blocked_reason"] is None


def test_normalize_scheduler_issues_revalidates_stale_failed_pipeline_log() -> None:
    original_read_run_log = agent_orchestrator.read_run_log
    try:
        agent_orchestrator.read_run_log = lambda issue_number: {
            "pipeline": {
                "status": agent_orchestrator.PIPELINE_STAGE_STATUS_FAILED,
                "stages": [
                    {
                        "name": agent_orchestrator.PIPELINE_STAGE_CODE_AGENT,
                        "status": agent_orchestrator.PIPELINE_STAGE_STATUS_FAILED,
                        "issue": issue_number,
                    },
                    {
                        "name": agent_orchestrator.PIPELINE_STAGE_REVIEW_AGENT,
                        "status": agent_orchestrator.PIPELINE_STAGE_STATUS_SKIPPED,
                        "issue": issue_number,
                    },
                ],
            },
            "review_cycle": agent_orchestrator.default_review_cycle_payload(),
        }
        state = agent_orchestrator.default_scheduler_state()
        issues = [
            agent_orchestrator.IssueContext(
                number=902,
                title="AGENTS: Revalidated stale failed pipeline log",
                body="""## Agent Execution Prompt

You are working on pbalduino/falcon issue #902.

## Agent Task Contract

Commit summary: Revalidated stale failed pipeline log

Acceptance criteria:
- The issue is re-evaluated instead of staying stuck in FAILED state from an old pipeline log.
""",
                url="https://github.com/pbalduino/falcon/issues/902",
                state="OPEN",
                labels=["agents", "agent-ready"],
            )
        ]

        normalized, cycle = agent_orchestrator.normalize_scheduler_issues(
            repo="pbalduino/falcon",
            issues=issues,
            scheduler_state=state,
        )
    finally:
        agent_orchestrator.read_run_log = original_read_run_log

    assert cycle == []
    assert normalized["902"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_READY
    assert normalized["902"]["blocked_reason"] is None


def test_normalize_scheduler_issues_keeps_escalated_pipeline_log_with_open_pr_context() -> None:
    original_read_run_log = agent_orchestrator.read_run_log
    try:
        agent_orchestrator.read_run_log = lambda issue_number: {
            "pipeline": {
                "status": agent_orchestrator.PIPELINE_STAGE_STATUS_FAILED,
                "stages": [
                    {
                        "name": agent_orchestrator.PIPELINE_STAGE_CODE_AGENT,
                        "status": agent_orchestrator.PIPELINE_STAGE_STATUS_COMPLETED,
                        "issue": issue_number,
                    },
                    {
                        "name": agent_orchestrator.PIPELINE_STAGE_REVIEW_AGENT,
                        "status": agent_orchestrator.PIPELINE_STAGE_STATUS_FAILED,
                        "issue": issue_number,
                        "pr": 999,
                    },
                ],
            },
            "review_cycle": {
                **agent_orchestrator.default_review_cycle_payload(),
                "pr_number": 999,
                "escalation_required": True,
                "max_cycles_reached": True,
                "automation_status": agent_orchestrator.REVIEW_AUTOMATION_STATUS_BLOCKED,
            },
            "pr": {"number": 999},
        }
        state = agent_orchestrator.default_scheduler_state()
        issues = [
            agent_orchestrator.IssueContext(
                number=903,
                title="AGENTS: Preserved escalated pipeline review context",
                body="""## Agent Execution Prompt

You are working on pbalduino/falcon issue #903.

## Agent Task Contract

Commit summary: Preserved escalated pipeline review context

Acceptance criteria:
- Escalated issues with an active PR context stay escalated.
""",
                url="https://github.com/pbalduino/falcon/issues/903",
                state="OPEN",
                labels=["agents", "agent-ready"],
            )
        ]

        normalized, cycle = agent_orchestrator.normalize_scheduler_issues(
            repo="pbalduino/falcon",
            issues=issues,
            scheduler_state=state,
        )
    finally:
        agent_orchestrator.read_run_log = original_read_run_log

    assert cycle == []
    assert normalized["903"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_ESCALATED


def test_normalize_scheduler_issues_preserves_waiting_review_context_for_active_worker_without_run_log() -> None:
    original_read_run_log = agent_orchestrator.read_run_log
    try:
        agent_orchestrator.read_run_log = lambda issue_number: None
        state = agent_orchestrator.default_scheduler_state()
        state["workers"] = [{"id": 37, "issue": 904, "active": True}]
        state["issues"] = {
            "904": {
                "number": 904,
                "orchestration_state": agent_orchestrator.ISSUE_STATE_RUNNING,
                "pr_number": 1234,
                "pr_url": "https://github.com/pbalduino/falcon/pull/1234",
                "review_cycle": {
                    **agent_orchestrator.default_review_cycle_payload(),
                    "completed_cycles": 1,
                    "current_cycle": 1,
                    "attempted_cycle": 1,
                    "automation_status": agent_orchestrator.REVIEW_AUTOMATION_STATUS_BLOCKED,
                },
            }
        }
        issues = [
            agent_orchestrator.IssueContext(
                number=904,
                title="AGENTS: Preserve waiting review state for stale active worker",
                body="""## Agent Execution Prompt

You are working on pbalduino/falcon issue #904.

## Agent Task Contract

Commit summary: Preserved waiting review context for stale active worker

Acceptance criteria:
- Issues with an open PR and completed review cycles stay in waiting review.
""",
                url="https://github.com/pbalduino/falcon/issues/904",
                state="OPEN",
                labels=["agents", "agent-ready"],
            )
        ]

        normalized, cycle = agent_orchestrator.normalize_scheduler_issues(
            repo="pbalduino/falcon",
            issues=issues,
            scheduler_state=state,
        )
    finally:
        agent_orchestrator.read_run_log = original_read_run_log

    assert cycle == []
    assert normalized["904"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_WAITING_REVIEW
    assert normalized["904"]["pr_number"] == 1234
    assert normalized["904"]["worker_id"] == 37


def test_refresh_scheduler_workers_preserves_waiting_review_context_for_alive_worker_without_run_log() -> None:
    original_read_run_log = agent_orchestrator.read_run_log
    original_is_process_alive = agent_orchestrator.is_process_alive
    try:
        agent_orchestrator.read_run_log = lambda issue_number: None
        agent_orchestrator.is_process_alive = lambda pid: pid == 4321
        state = agent_orchestrator.default_scheduler_state()
        state["workers"] = [
            {
                "id": 38,
                "issue": 905,
                "pid": 4321,
                "active": True,
                "result_path": "/tmp/nonexistent-scheduler-result.json",
            }
        ]
        state["issues"] = {
            "905": {
                "number": 905,
                "orchestration_state": agent_orchestrator.ISSUE_STATE_RUNNING,
                "pr_number": 1235,
                "pr_url": "https://github.com/pbalduino/falcon/pull/1235",
                "review_cycle": {
                    **agent_orchestrator.default_review_cycle_payload(),
                    "completed_cycles": 1,
                    "current_cycle": 1,
                    "attempted_cycle": 1,
                    "automation_status": agent_orchestrator.REVIEW_AUTOMATION_STATUS_BLOCKED,
                },
            }
        }

        refreshed = agent_orchestrator.refresh_scheduler_workers(state)
    finally:
        agent_orchestrator.read_run_log = original_read_run_log
        agent_orchestrator.is_process_alive = original_is_process_alive

    issue_entry = refreshed["issues"]["905"]
    assert issue_entry["orchestration_state"] == agent_orchestrator.ISSUE_STATE_WAITING_REVIEW
    assert issue_entry["worker_id"] == 38
    assert refreshed["waiting_review"] == [905]


def test_scheduler_lock_reclaims_stale_lock_file() -> None:
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir
            lock_path = state_dir / "scheduler.lock"
            lock_path.write_text("999999\n", encoding="utf-8")

            with agent_orchestrator.scheduler_lock():
                assert lock_path.exists()
                assert lock_path.read_text(encoding="utf-8").strip() == str(agent_orchestrator.os.getpid())

            assert not lock_path.exists()
    finally:
        agent_orchestrator.shared_state_dir = original_shared_state_dir


def test_command_scheduler_defaults_to_agents_label_and_tracks_missing_agent_ready_as_blocked() -> None:
    original_resolve_repo = agent_orchestrator.resolve_repo
    original_ensure_gh_available = agent_orchestrator.ensure_gh_available
    original_gh_issue_list_json = agent_orchestrator.gh_issue_list_json
    original_refresh_scheduler_workers = agent_orchestrator.refresh_scheduler_workers
    original_spawn_scheduler_worker = agent_orchestrator.spawn_scheduler_worker
    original_scheduler_lock = agent_orchestrator.scheduler_lock
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    original_read_run_log = agent_orchestrator.read_run_log
    original_time_sleep = agent_orchestrator.time.sleep

    captured_labels: list[str] = []

    @contextlib.contextmanager
    def fake_lock():
        yield

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.resolve_repo = lambda repo: "pbalduino/falcon"
            agent_orchestrator.ensure_gh_available = lambda: None
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.scheduler_lock = fake_lock
            agent_orchestrator.read_run_log = lambda issue_number: None
            agent_orchestrator.time.sleep = lambda seconds: None
            agent_orchestrator.spawn_scheduler_worker = lambda **kwargs: (_ for _ in ()).throw(
                AssertionError("scheduler should not spawn workers in this scenario")
            )
            agent_orchestrator.refresh_scheduler_workers = lambda state: agent_orchestrator.rebuild_scheduler_indexes(state)

            def fake_issue_list(repo, limit, labels):
                captured_labels.extend(labels)
                return [
                    {
                        "number": 701,
                        "title": "AGENTS: Missing ready label",
                        "body": "",
                        "url": "https://github.com/pbalduino/falcon/issues/701",
                        "state": "open",
                        "labels": [{"name": "agents"}],
                    }
                ]

            agent_orchestrator.gh_issue_list_json = fake_issue_list

            result = agent_orchestrator.command_scheduler(
                argparse.Namespace(
                    repo="pbalduino/falcon",
                    base="main",
                    worktree_root=None,
                    no_worktree=False,
                    labels=None,
                    limit=100,
                    max_parallel_agents=1,
                    poll_seconds=0,
                    validation=None,
                    model=None,
                    profile=None,
                    color="auto",
                    create_follow_up_issues=False,
                    no_run_validations=False,
                    json=False,
                )
            )

            state = agent_orchestrator.read_scheduler_state()
    finally:
        agent_orchestrator.resolve_repo = original_resolve_repo
        agent_orchestrator.ensure_gh_available = original_ensure_gh_available
        agent_orchestrator.gh_issue_list_json = original_gh_issue_list_json
        agent_orchestrator.spawn_scheduler_worker = original_spawn_scheduler_worker
        agent_orchestrator.refresh_scheduler_workers = original_refresh_scheduler_workers
        agent_orchestrator.scheduler_lock = original_scheduler_lock
        agent_orchestrator.shared_state_dir = original_shared_state_dir
        agent_orchestrator.read_run_log = original_read_run_log
        agent_orchestrator.time.sleep = original_time_sleep

    assert result == 0
    assert captured_labels == ["agents"]
    assert state is not None
    assert state["blocked"] == [701]
    assert state["issues"]["701"]["blocked_reason"] == "missing `agent-ready` label"


def test_normalize_scheduler_issues_blocks_ui_design_issues_for_code_agent() -> None:
    issues = [
        agent_orchestrator.IssueContext(
            number=801,
            title="MOBILE: Presentation-only design slice",
            body="""## Agent Execution Prompt

Implement the UI slice.

## Agent Task Contract

Commit summary: Added presentation-only design slice

Acceptance criteria:
- The presentation slice is ready for a design agent.
""",
            url="https://github.com/pbalduino/falcon/issues/801",
            state="OPEN",
            labels=["agents", "agent-ready", "ui-design"],
        )
    ]

    normalized, cycle = agent_orchestrator.normalize_scheduler_issues(
        repo="pbalduino/falcon",
        issues=issues,
        scheduler_state=agent_orchestrator.default_scheduler_state(),
    )

    assert cycle == []
    assert normalized["801"]["orchestration_state"] == agent_orchestrator.ISSUE_STATE_BLOCKED
    assert normalized["801"]["blocked_reason"] == "reserved for ui-design work"


def test_evaluate_cleanup_candidates_skips_invalid_run_log_entries() -> None:
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    original_gh_issue_json = agent_orchestrator.gh_issue_json
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.gh_issue_json = lambda repo, issue_number: {"state": "open"}
            (state_dir / "issue-900.json").write_text("{invalid json", encoding="utf-8")

            candidates = agent_orchestrator.evaluate_cleanup_candidates(
                repo="pbalduino/falcon",
                scheduler_state=agent_orchestrator.default_scheduler_state(),
            )
    finally:
        agent_orchestrator.shared_state_dir = original_shared_state_dir
        agent_orchestrator.gh_issue_json = original_gh_issue_json

    assert len(candidates) == 1
    assert candidates[0]["eligible"] is False
    assert candidates[0]["reason"].startswith("invalid run log:")


def test_command_cleanup_dry_run_keeps_waiting_review_and_marks_terminal_worktree_for_removal() -> None:
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    original_resolve_repo = agent_orchestrator.resolve_repo
    original_ensure_gh_available = agent_orchestrator.ensure_gh_available
    original_gh_issue_json = agent_orchestrator.gh_issue_json
    original_read_scheduler_state = agent_orchestrator.read_scheduler_state
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            worktree_root = state_dir / "worktrees"
            waiting_path = worktree_root / "agent-801"
            failed_path = worktree_root / "agent-802"
            waiting_path.mkdir(parents=True)
            failed_path.mkdir(parents=True)

            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.resolve_repo = lambda repo: "pbalduino/falcon"
            agent_orchestrator.ensure_gh_available = lambda: None
            agent_orchestrator.gh_issue_json = lambda repo, issue_number: {
                "state": "open",
            }
            agent_orchestrator.read_scheduler_state = lambda: {
                "issues": {
                    "801": {"number": 801, "orchestration_state": agent_orchestrator.ISSUE_STATE_WAITING_REVIEW},
                    "802": {"number": 802, "orchestration_state": agent_orchestrator.ISSUE_STATE_FAILED},
                },
                "workers": [],
            }

            agent_orchestrator.write_json(
                agent_orchestrator.run_log_path(801),
                {
                    "issue": {"number": 801, "title": "Waiting review", "state": "OPEN"},
                    "branch": "agent/801-waiting-review",
                    "worktree": {"enabled": True, "path": str(waiting_path)},
                },
            )
            agent_orchestrator.write_json(
                agent_orchestrator.run_log_path(802),
                {
                    "issue": {"number": 802, "title": "Failed terminal", "state": "OPEN"},
                    "branch": "agent/802-failed-terminal",
                    "worktree": {"enabled": True, "path": str(failed_path)},
                },
            )

            result = agent_orchestrator.command_cleanup(
                argparse.Namespace(repo="pbalduino/falcon", apply=False, json=True)
            )
            assert result == 0
            assert waiting_path.exists()
            assert failed_path.exists()
    finally:
        agent_orchestrator.shared_state_dir = original_shared_state_dir
        agent_orchestrator.resolve_repo = original_resolve_repo
        agent_orchestrator.ensure_gh_available = original_ensure_gh_available
        agent_orchestrator.gh_issue_json = original_gh_issue_json
        agent_orchestrator.read_scheduler_state = original_read_scheduler_state


def test_create_review_worktree_cleans_up_partially_created_directory_on_failure() -> None:
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    original_run_command = agent_orchestrator.run_command
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir

            def fake_run_command(args, **kwargs):
                if args[:3] == ["git", "worktree", "remove"]:
                    review_path = Path(args[4])
                    if review_path.exists():
                        agent_orchestrator.shutil.rmtree(review_path, ignore_errors=True)
                    return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")
                if args[:3] == ["git", "worktree", "add"]:
                    review_path = Path(args[4])
                    review_path.mkdir(parents=True, exist_ok=True)
                    (review_path / "partial.txt").write_text("x", encoding="utf-8")
                    raise RuntimeError("boom")
                return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

            agent_orchestrator.run_command = fake_run_command

            try:
                agent_orchestrator.create_review_worktree(901, "deadbeef")
                raise AssertionError("expected create_review_worktree to fail")
            except RuntimeError as exc:
                assert str(exc) == "boom"

            leftover = list(state_dir.glob("pr-901-review-*"))
            assert leftover == []
    finally:
        agent_orchestrator.shared_state_dir = original_shared_state_dir
        agent_orchestrator.run_command = original_run_command


def test_command_cleanup_apply_removes_closed_issue_worktree() -> None:
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    original_resolve_repo = agent_orchestrator.resolve_repo
    original_ensure_gh_available = agent_orchestrator.ensure_gh_available
    original_gh_issue_json = agent_orchestrator.gh_issue_json
    original_read_scheduler_state = agent_orchestrator.read_scheduler_state
    original_remove_issue_worktree = agent_orchestrator.remove_issue_worktree
    removed_paths: list[Path] = []
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            worktree_root = state_dir / "worktrees"
            closed_path = worktree_root / "agent-803"
            closed_path.mkdir(parents=True)

            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.resolve_repo = lambda repo: "pbalduino/falcon"
            agent_orchestrator.ensure_gh_available = lambda: None
            agent_orchestrator.gh_issue_json = lambda repo, issue_number: {
                "state": "closed",
            }
            agent_orchestrator.read_scheduler_state = lambda: {"issues": {}, "workers": []}

            def fake_remove_issue_worktree(path: Path) -> None:
                removed_paths.append(path)
                path.rmdir()

            agent_orchestrator.remove_issue_worktree = fake_remove_issue_worktree
            agent_orchestrator.write_json(
                agent_orchestrator.run_log_path(803),
                {
                    "issue": {"number": 803, "title": "Closed issue", "state": "OPEN"},
                    "branch": "agent/803-closed-issue",
                    "worktree": {"enabled": True, "path": str(closed_path)},
                },
            )

            result = agent_orchestrator.command_cleanup(
                argparse.Namespace(repo="pbalduino/falcon", apply=True, json=False)
            )
            assert result == 0
            assert removed_paths == [closed_path]
            assert not closed_path.exists()
    finally:
        agent_orchestrator.shared_state_dir = original_shared_state_dir
        agent_orchestrator.resolve_repo = original_resolve_repo
        agent_orchestrator.ensure_gh_available = original_ensure_gh_available
        agent_orchestrator.gh_issue_json = original_gh_issue_json
        agent_orchestrator.read_scheduler_state = original_read_scheduler_state
        agent_orchestrator.remove_issue_worktree = original_remove_issue_worktree


def test_command_finish_updates_status_after_opening_pr_and_follow_ups() -> None:
    original_read_run_log = agent_orchestrator.read_run_log
    original_finish_run = agent_orchestrator.finish_run
    original_create_or_update_pr = agent_orchestrator.create_or_update_pr
    original_create_follow_up_issues = agent_orchestrator.create_follow_up_issues
    original_write_json = agent_orchestrator.write_json
    writes: list[dict[str, object]] = []
    try:
        pr_path = Path("/tmp/issue-999-pr.md")
        agent_orchestrator.read_run_log = lambda issue_number: {
            "issue": {"number": issue_number},
            "execution_mode": agent_orchestrator.EXECUTION_MODE_REPO_MUTATION,
            "changed_files": ["README.md"],
            "follow_up_issue_config": {"create": True},
            "pr": {},
        }
        agent_orchestrator.finish_run = lambda log_payload, issue_number: (
            log_payload,
            pr_path,
            [],
        )
        agent_orchestrator.create_or_update_pr = lambda log_payload, path: {"number": 42, "url": "https://example/pr/42"}
        agent_orchestrator.create_follow_up_issues = lambda log_payload: [{"number": 77}]
        agent_orchestrator.write_json = lambda path, payload: writes.append(dict(payload))

        result = agent_orchestrator.command_finish(
            argparse.Namespace(issue=999, open_pr=True, create_follow_up_issues=False, json=False)
        )
    finally:
        agent_orchestrator.read_run_log = original_read_run_log
        agent_orchestrator.finish_run = original_finish_run
        agent_orchestrator.create_or_update_pr = original_create_or_update_pr
        agent_orchestrator.create_follow_up_issues = original_create_follow_up_issues
        agent_orchestrator.write_json = original_write_json

    assert result == 0
    assert writes[0]["status"] == "pr_opened"
    assert writes[-1]["status"] == "follow_up_issues_created"


def test_read_scheduler_state_returns_none_for_invalid_json() -> None:
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.scheduler_state_path().write_text("{invalid", encoding="utf-8")

            result = agent_orchestrator.read_scheduler_state()
    finally:
        agent_orchestrator.shared_state_dir = original_shared_state_dir

    assert result is None


def test_read_review_cycle_state_rejects_invalid_json() -> None:
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.review_cycle_state_path(231).write_text("{invalid", encoding="utf-8")

            try:
                agent_orchestrator.read_review_cycle_state(231)
            except agent_orchestrator.OrchestratorError as exc:
                assert "Review cycle state is not valid JSON" in str(exc)
            else:
                raise AssertionError("Expected invalid review cycle JSON to raise OrchestratorError.")
    finally:
        agent_orchestrator.shared_state_dir = original_shared_state_dir


def test_command_scheduler_watch_polls_until_interrupted_when_idle() -> None:
    original_resolve_repo = agent_orchestrator.resolve_repo
    original_ensure_gh_available = agent_orchestrator.ensure_gh_available
    original_gh_issue_list_json = agent_orchestrator.gh_issue_list_json
    original_spawn_scheduler_worker = agent_orchestrator.spawn_scheduler_worker
    original_refresh_scheduler_workers = agent_orchestrator.refresh_scheduler_workers
    original_scheduler_lock = agent_orchestrator.scheduler_lock
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    original_read_run_log = agent_orchestrator.read_run_log
    original_time_sleep = agent_orchestrator.time.sleep
    sleep_calls = {"value": 0}
    stdout_buffer = io.StringIO()

    @contextlib.contextmanager
    def fake_lock():
        yield

    def fake_sleep(seconds: int) -> None:
        sleep_calls["value"] += 1
        if sleep_calls["value"] >= 2:
            raise KeyboardInterrupt()

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.resolve_repo = lambda repo: "pbalduino/falcon"
            agent_orchestrator.ensure_gh_available = lambda: None
            agent_orchestrator.gh_issue_list_json = lambda repo, limit, labels: []
            agent_orchestrator.spawn_scheduler_worker = lambda **kwargs: (_ for _ in ()).throw(
                AssertionError("Watch mode should not spawn workers for an empty queue.")
            )
            agent_orchestrator.refresh_scheduler_workers = lambda state: state
            agent_orchestrator.scheduler_lock = fake_lock
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.read_run_log = lambda issue_number: None
            agent_orchestrator.time.sleep = fake_sleep

            with contextlib.redirect_stdout(stdout_buffer):
                result = agent_orchestrator.command_scheduler(
                    argparse.Namespace(
                        repo="pbalduino/falcon",
                        base="main",
                        worktree_root=None,
                        no_worktree=False,
                        labels=None,
                        limit=100,
                        max_parallel_agents=1,
                        poll_seconds=0,
                        watch=True,
                        validation=None,
                        model=None,
                        profile=None,
                        color="auto",
                        create_follow_up_issues=False,
                        no_run_validations=False,
                        json=False,
                    )
                )

            state = agent_orchestrator.read_scheduler_state()
    finally:
        agent_orchestrator.resolve_repo = original_resolve_repo
        agent_orchestrator.ensure_gh_available = original_ensure_gh_available
        agent_orchestrator.gh_issue_list_json = original_gh_issue_list_json
        agent_orchestrator.spawn_scheduler_worker = original_spawn_scheduler_worker
        agent_orchestrator.refresh_scheduler_workers = original_refresh_scheduler_workers
        agent_orchestrator.scheduler_lock = original_scheduler_lock
        agent_orchestrator.shared_state_dir = original_shared_state_dir
        agent_orchestrator.read_run_log = original_read_run_log
        agent_orchestrator.time.sleep = original_time_sleep

    assert result == 0
    assert sleep_calls["value"] == 2
    assert state is not None
    assert state["scheduler_mode"] == "watch"
    assert state["watch"] is True
    assert state["watch_active"] is False
    assert state["stop_reason"] == "interrupted"
    assert state["tick_count"] >= 2
    assert state["idle_since"] is not None
    assert state["watch_started_at"] is not None
    assert state["watch_stopped_at"] is not None
    output = stdout_buffer.getvalue()
    assert "[watch] tick=1" in output
    assert "idle=true" in output
    assert "Scheduler watch stopped" in output


def test_command_scheduler_watch_shows_waiting_queue_items() -> None:
    original_resolve_repo = agent_orchestrator.resolve_repo
    original_ensure_gh_available = agent_orchestrator.ensure_gh_available
    original_gh_issue_list_json = agent_orchestrator.gh_issue_list_json
    original_spawn_scheduler_worker = agent_orchestrator.spawn_scheduler_worker
    original_refresh_scheduler_workers = agent_orchestrator.refresh_scheduler_workers
    original_scheduler_lock = agent_orchestrator.scheduler_lock
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    original_read_run_log = agent_orchestrator.read_run_log
    original_time_sleep = agent_orchestrator.time.sleep
    sleep_calls = {"value": 0}
    stdout_buffer = io.StringIO()

    @contextlib.contextmanager
    def fake_lock():
        yield

    def fake_sleep(seconds: int) -> None:
        sleep_calls["value"] += 1
        if sleep_calls["value"] >= 2:
            raise KeyboardInterrupt()

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.resolve_repo = lambda repo: "pbalduino/falcon"
            agent_orchestrator.ensure_gh_available = lambda: None
            agent_orchestrator.gh_issue_list_json = lambda repo, limit, labels: [
                {
                    "number": 601,
                    "title": "AGENTS: Waiting issue",
                    "body": """## Agent Execution Prompt

You are working on pbalduino/falcon issue #601.

## Execution Mode

repo-mutation

## Agent Task Contract

Commit summary: Added waiting issue handling

Acceptance criteria:
- The issue can remain queued for scheduling.
""",
                    "url": "https://github.com/pbalduino/falcon/issues/601",
                    "state": "open",
                    "labels": [{"name": "agents"}, {"name": "agent-ready"}],
                }
            ]
            agent_orchestrator.spawn_scheduler_worker = lambda **kwargs: (_ for _ in ()).throw(
                AssertionError("Watch mode should not spawn workers when no slots are available.")
            )

            def fake_refresh_scheduler_workers(state):
                state = dict(state)
                state["workers"] = [
                    {
                        "id": "worker-1",
                        "issue": 999,
                        "pid": 1999,
                        "active": True,
                        "state": agent_orchestrator.ISSUE_STATE_RUNNING,
                        "result_path": str(state_dir / "worker-999.json"),
                        "log_path": str(state_dir / "worker-999.log"),
                    }
                ]
                return state

            agent_orchestrator.refresh_scheduler_workers = fake_refresh_scheduler_workers
            agent_orchestrator.scheduler_lock = fake_lock
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.read_run_log = lambda issue_number: None
            agent_orchestrator.time.sleep = fake_sleep

            with contextlib.redirect_stdout(stdout_buffer):
                result = agent_orchestrator.command_scheduler(
                    argparse.Namespace(
                        repo="pbalduino/falcon",
                        base="main",
                        worktree_root=None,
                        no_worktree=False,
                        labels=None,
                        limit=100,
                        max_parallel_agents=1,
                        poll_seconds=0,
                        watch=True,
                        validation=None,
                        model=None,
                        profile=None,
                        color="auto",
                        create_follow_up_issues=False,
                        no_run_validations=False,
                        json=False,
                    )
                )

            state = agent_orchestrator.read_scheduler_state()
    finally:
        agent_orchestrator.resolve_repo = original_resolve_repo
        agent_orchestrator.ensure_gh_available = original_ensure_gh_available
        agent_orchestrator.gh_issue_list_json = original_gh_issue_list_json
        agent_orchestrator.spawn_scheduler_worker = original_spawn_scheduler_worker
        agent_orchestrator.refresh_scheduler_workers = original_refresh_scheduler_workers
        agent_orchestrator.scheduler_lock = original_scheduler_lock
        agent_orchestrator.shared_state_dir = original_shared_state_dir
        agent_orchestrator.read_run_log = original_read_run_log
        agent_orchestrator.time.sleep = original_time_sleep

    assert result == 0
    assert sleep_calls["value"] == 2
    assert state is not None
    assert state["scheduler_mode"] == "watch"
    assert state["watch"] is True
    assert state["watch_active"] is False
    assert state["stop_reason"] == "interrupted"
    output = stdout_buffer.getvalue()
    assert "[watch] tick=1" in output
    assert "waiting=#601" in output
    assert "idle=true" not in output
    assert "Scheduler watch stopped" in output


def test_command_scheduler_watch_shows_failed_queue_items() -> None:
    original_resolve_repo = agent_orchestrator.resolve_repo
    original_ensure_gh_available = agent_orchestrator.ensure_gh_available
    original_gh_issue_list_json = agent_orchestrator.gh_issue_list_json
    original_spawn_scheduler_worker = agent_orchestrator.spawn_scheduler_worker
    original_refresh_scheduler_workers = agent_orchestrator.refresh_scheduler_workers
    original_scheduler_lock = agent_orchestrator.scheduler_lock
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    original_read_run_log = agent_orchestrator.read_run_log
    original_time_sleep = agent_orchestrator.time.sleep
    sleep_calls = {"value": 0}
    stdout_buffer = io.StringIO()

    @contextlib.contextmanager
    def fake_lock():
        yield

    def fake_sleep(seconds: int) -> None:
        sleep_calls["value"] += 1
        if sleep_calls["value"] >= 2:
            raise KeyboardInterrupt()

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.resolve_repo = lambda repo: "pbalduino/falcon"
            agent_orchestrator.ensure_gh_available = lambda: None
            agent_orchestrator.gh_issue_list_json = lambda repo, limit, labels: [
                {
                    "number": 602,
                    "title": "AGENTS: Failed issue",
                    "body": """## Agent Execution Prompt

You are working on pbalduino/falcon issue #602.

## Execution Mode

not-a-valid-mode

## Agent Task Contract

Commit summary: Added failed issue handling

Acceptance criteria:
- The issue is present in the failed queue.
""",
                    "url": "https://github.com/pbalduino/falcon/issues/602",
                    "state": "open",
                    "labels": [{"name": "agents"}, {"name": "agent-ready"}],
                }
            ]
            agent_orchestrator.spawn_scheduler_worker = lambda **kwargs: (_ for _ in ()).throw(
                AssertionError("Watch mode should not spawn workers for a failed issue.")
            )
            agent_orchestrator.refresh_scheduler_workers = lambda state: state
            agent_orchestrator.scheduler_lock = fake_lock
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.read_run_log = lambda issue_number: None
            agent_orchestrator.time.sleep = fake_sleep

            with contextlib.redirect_stdout(stdout_buffer):
                result = agent_orchestrator.command_scheduler(
                    argparse.Namespace(
                        repo="pbalduino/falcon",
                        base="main",
                        worktree_root=None,
                        no_worktree=False,
                        labels=None,
                        limit=100,
                        max_parallel_agents=1,
                        poll_seconds=0,
                        watch=True,
                        validation=None,
                        model=None,
                        profile=None,
                        color="auto",
                        create_follow_up_issues=False,
                        no_run_validations=False,
                        json=False,
                    )
                )

            state = agent_orchestrator.read_scheduler_state()
    finally:
        agent_orchestrator.resolve_repo = original_resolve_repo
        agent_orchestrator.ensure_gh_available = original_ensure_gh_available
        agent_orchestrator.gh_issue_list_json = original_gh_issue_list_json
        agent_orchestrator.spawn_scheduler_worker = original_spawn_scheduler_worker
        agent_orchestrator.refresh_scheduler_workers = original_refresh_scheduler_workers
        agent_orchestrator.scheduler_lock = original_scheduler_lock
        agent_orchestrator.shared_state_dir = original_shared_state_dir
        agent_orchestrator.read_run_log = original_read_run_log
        agent_orchestrator.time.sleep = original_time_sleep

    assert result == 0
    assert sleep_calls["value"] == 2
    assert state is not None
    assert state["scheduler_mode"] == "watch"
    assert state["watch"] is True
    assert state["watch_active"] is False
    assert state["stop_reason"] == "interrupted"
    output = stdout_buffer.getvalue()
    assert "[watch] tick=1" in output
    assert "failed_items=#602" in output
    assert "idle=true" in output
    assert "Scheduler watch stopped" in output


def test_command_scheduler_watch_returns_success_when_interrupted_with_failed_issues() -> None:
    original_resolve_repo = agent_orchestrator.resolve_repo
    original_ensure_gh_available = agent_orchestrator.ensure_gh_available
    original_gh_issue_list_json = agent_orchestrator.gh_issue_list_json
    original_spawn_scheduler_worker = agent_orchestrator.spawn_scheduler_worker
    original_refresh_scheduler_workers = agent_orchestrator.refresh_scheduler_workers
    original_scheduler_lock = agent_orchestrator.scheduler_lock
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    original_read_run_log = agent_orchestrator.read_run_log
    original_time_sleep = agent_orchestrator.time.sleep

    @contextlib.contextmanager
    def fake_lock():
        yield

    def fake_sleep(seconds: int) -> None:
        raise KeyboardInterrupt()

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.resolve_repo = lambda repo: "pbalduino/falcon"
            agent_orchestrator.ensure_gh_available = lambda: None
            agent_orchestrator.gh_issue_list_json = lambda repo, limit, labels: []
            agent_orchestrator.spawn_scheduler_worker = lambda **kwargs: (_ for _ in ()).throw(
                AssertionError("Interrupted watch should not spawn workers here.")
            )
            agent_orchestrator.refresh_scheduler_workers = lambda state: state
            agent_orchestrator.scheduler_lock = fake_lock
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.read_run_log = lambda issue_number: None
            agent_orchestrator.time.sleep = fake_sleep
            agent_orchestrator.write_json(
                agent_orchestrator.scheduler_state_path(),
                {
                    "max_parallel_agents": 5,
                    "issues": {
                        "901": {
                            "number": 901,
                            "orchestration_state": agent_orchestrator.ISSUE_STATE_FAILED,
                        }
                    },
                    "workers": [],
                },
            )

            result = agent_orchestrator.command_scheduler(
                argparse.Namespace(
                    repo="pbalduino/falcon",
                    base="main",
                    worktree_root=None,
                    no_worktree=False,
                    labels=None,
                    limit=100,
                    max_parallel_agents=1,
                    poll_seconds=0,
                    watch=True,
                    validation=None,
                    model=None,
                    profile=None,
                    color="auto",
                    create_follow_up_issues=False,
                    no_run_validations=False,
                    json=False,
                )
            )
    finally:
        agent_orchestrator.resolve_repo = original_resolve_repo
        agent_orchestrator.ensure_gh_available = original_ensure_gh_available
        agent_orchestrator.gh_issue_list_json = original_gh_issue_list_json
        agent_orchestrator.spawn_scheduler_worker = original_spawn_scheduler_worker
        agent_orchestrator.refresh_scheduler_workers = original_refresh_scheduler_workers
        agent_orchestrator.scheduler_lock = original_scheduler_lock
        agent_orchestrator.shared_state_dir = original_shared_state_dir
        agent_orchestrator.read_run_log = original_read_run_log
        agent_orchestrator.time.sleep = original_time_sleep

    assert result == 0


def test_start_run_rejects_mismatched_prompt_issue_number_before_execution() -> None:
    original_ensure_gh_available = agent_orchestrator.ensure_gh_available
    original_repo_root = agent_orchestrator.repo_root
    original_resolve_repo = agent_orchestrator.resolve_repo
    original_gh_issue_json = agent_orchestrator.gh_issue_json
    original_ensure_dependency_states = agent_orchestrator.ensure_dependency_states
    original_ensure_local_branch = agent_orchestrator.ensure_local_branch
    try:
        agent_orchestrator.ensure_gh_available = lambda: None
        agent_orchestrator.repo_root = lambda: Path("/tmp/repo")
        agent_orchestrator.resolve_repo = lambda repo: "pbalduino/falcon"
        agent_orchestrator.gh_issue_json = lambda repo, issue_number: {
            "number": issue_number,
            "title": "TOOLS: Added issue-normalizer agent and agent-ready gating",
            "body": """## Agent Execution Prompt

You are working on pbalduino/falcon issue #253.

## Execution Mode

repo-mutation
""",
            "url": f"https://github.com/pbalduino/falcon/issues/{issue_number}",
            "state": "OPEN",
            "labels": ["agents", "agent-ready"],
        }
        agent_orchestrator.ensure_dependency_states = lambda repo, dependencies: []
        agent_orchestrator.ensure_local_branch = lambda branch: None

        try:
            agent_orchestrator.start_run(
                agent_orchestrator.StartOptions(
                    issue_number=257,
                    repo="pbalduino/falcon",
                    base_branch="main",
                    worktree_root=None,
                    no_worktree=True,
                    validation_commands=[],
                    create_follow_up_issues=False,
                )
            )
        except agent_orchestrator.OrchestratorError as exc:
            assert "found #253, expected #257" in str(exc)
        else:
            raise AssertionError("Expected mismatched prompt issue number to stop start_run.")
    finally:
        agent_orchestrator.ensure_gh_available = original_ensure_gh_available
        agent_orchestrator.repo_root = original_repo_root
        agent_orchestrator.resolve_repo = original_resolve_repo
        agent_orchestrator.gh_issue_json = original_gh_issue_json
        agent_orchestrator.ensure_dependency_states = original_ensure_dependency_states
        agent_orchestrator.ensure_local_branch = original_ensure_local_branch


def test_command_scheduler_respects_parallel_limit_and_releases_dependencies() -> None:
    original_resolve_repo = agent_orchestrator.resolve_repo
    original_ensure_gh_available = agent_orchestrator.ensure_gh_available
    original_gh_issue_list_json = agent_orchestrator.gh_issue_list_json
    original_spawn_scheduler_worker = agent_orchestrator.spawn_scheduler_worker
    original_refresh_scheduler_workers = agent_orchestrator.refresh_scheduler_workers
    original_scheduler_lock = agent_orchestrator.scheduler_lock
    original_shared_state_dir = agent_orchestrator.shared_state_dir
    original_read_run_log = agent_orchestrator.read_run_log
    original_time_sleep = agent_orchestrator.time.sleep

    launched_issues: list[int] = []
    refresh_count = {"value": 0}
    closed_issues: set[int] = set()

    @contextlib.contextmanager
    def fake_lock():
        yield

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.resolve_repo = lambda repo: "pbalduino/falcon"
            agent_orchestrator.ensure_gh_available = lambda: None
            agent_orchestrator.shared_state_dir = lambda: state_dir
            agent_orchestrator.scheduler_lock = fake_lock
            agent_orchestrator.read_run_log = lambda issue_number: None
            agent_orchestrator.time.sleep = lambda seconds: None
            agent_orchestrator.gh_issue_list_json = lambda repo, limit, labels: [
                {
                    "number": 501,
                    "title": "AGENTS: First issue",
                    "body": """## Agent Execution Prompt

You are working on pbalduino/falcon issue #501.

## Execution Mode

repo-mutation

## Agent Task Contract

Commit summary: Added first issue handling

Acceptance criteria:
- The first issue can be scheduled immediately.
""",
                    "url": "https://github.com/pbalduino/falcon/issues/501",
                    "state": "closed" if 501 in closed_issues else "open",
                    "labels": [{"name": "agents"}, {"name": "agent-ready"}],
                },
                {
                    "number": 502,
                    "title": "AGENTS: Second issue",
                    "body": """## Agent Execution Prompt

You are working on pbalduino/falcon issue #502.

## Execution Mode

repo-mutation

Depends on #501

## Agent Task Contract

Commit summary: Added second issue handling

Acceptance criteria:
- The second issue waits for the first issue to complete.
""",
                    "url": "https://github.com/pbalduino/falcon/issues/502",
                    "state": "closed" if 502 in closed_issues else "open",
                    "labels": [{"name": "agents"}, {"name": "agent-ready"}],
                },
            ]

            def fake_spawn_scheduler_worker(**kwargs):
                issue_number = int(kwargs["issue_entry"]["number"])
                assert len(set(launched_issues) - closed_issues) == 0
                launched_issues.append(issue_number)
                return {
                    "id": kwargs["worker_id"],
                    "issue": issue_number,
                    "pid": 999 + issue_number,
                    "active": True,
                    "state": agent_orchestrator.ISSUE_STATE_RUNNING,
                    "result_path": str(state_dir / f"worker-{issue_number}.json"),
                    "log_path": str(state_dir / f"worker-{issue_number}.log"),
                }

            def fake_refresh_scheduler_workers(state):
                refresh_count["value"] += 1
                assert refresh_count["value"] <= 6, "scheduler did not drain"
                if refresh_count["value"] == 2:
                    closed_issues.add(501)
                    for worker in state.get("workers") or []:
                        if worker.get("issue") == 501 and worker.get("active"):
                            worker["active"] = False
                            worker["state"] = agent_orchestrator.ISSUE_STATE_COMPLETED
                            issue_entry = dict(state["issues"].get("501") or {})
                            issue_entry["orchestration_state"] = agent_orchestrator.ISSUE_STATE_COMPLETED
                            issue_entry["worker_id"] = None
                            state["issues"]["501"] = issue_entry
                elif refresh_count["value"] == 4:
                    closed_issues.add(502)
                    for worker in state.get("workers") or []:
                        if worker.get("issue") == 502 and worker.get("active"):
                            worker["active"] = False
                            worker["state"] = agent_orchestrator.ISSUE_STATE_COMPLETED
                            issue_entry = dict(state["issues"].get("502") or {})
                            issue_entry["orchestration_state"] = agent_orchestrator.ISSUE_STATE_COMPLETED
                            issue_entry["worker_id"] = None
                            state["issues"]["502"] = issue_entry
                return agent_orchestrator.rebuild_scheduler_indexes(state)

            agent_orchestrator.spawn_scheduler_worker = fake_spawn_scheduler_worker
            agent_orchestrator.refresh_scheduler_workers = fake_refresh_scheduler_workers

            result = agent_orchestrator.command_scheduler(
                argparse.Namespace(
                    repo="pbalduino/falcon",
                    base="main",
                    worktree_root=None,
                    no_worktree=False,
                    labels=["agents", "agent-ready"],
                    limit=100,
                    max_parallel_agents=1,
                    poll_seconds=0,
                    validation=None,
                    model=None,
                    profile=None,
                    color="auto",
                    create_follow_up_issues=False,
                    no_run_validations=False,
                    json=False,
                )
            )

            state = agent_orchestrator.read_scheduler_state()
    finally:
        agent_orchestrator.resolve_repo = original_resolve_repo
        agent_orchestrator.ensure_gh_available = original_ensure_gh_available
        agent_orchestrator.gh_issue_list_json = original_gh_issue_list_json
        agent_orchestrator.spawn_scheduler_worker = original_spawn_scheduler_worker
        agent_orchestrator.refresh_scheduler_workers = original_refresh_scheduler_workers
        agent_orchestrator.scheduler_lock = original_scheduler_lock
        agent_orchestrator.shared_state_dir = original_shared_state_dir
        agent_orchestrator.read_run_log = original_read_run_log
        agent_orchestrator.time.sleep = original_time_sleep

    assert result == 0
    assert launched_issues == [501, 502]
    assert state is not None
    assert state["completed"] == [501, 502]
    assert state["running"] == []


def test_command_pipeline_skips_review_after_code_agent_failure() -> None:
    original_command_run = agent_orchestrator.command_run
    original_command_review = agent_orchestrator.command_review
    original_shared_state_dir = agent_orchestrator.shared_state_dir

    review_called = {"value": False}

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_dir = Path(tmpdir)
            agent_orchestrator.shared_state_dir = lambda: state_dir

            def fake_command_run(args):
                agent_orchestrator.write_json(
                    agent_orchestrator.run_log_path(args.issue),
                    {
                        "issue": {"number": args.issue},
                        "repo": args.repo,
                        "status": "codex_failed",
                    },
                )
                raise agent_orchestrator.OrchestratorError("Codex execution failed.")

            def fake_command_review(args):
                review_called["value"] = True
                return 0

            agent_orchestrator.command_run = fake_command_run
            agent_orchestrator.command_review = fake_command_review

            try:
                agent_orchestrator.command_pipeline(
                    argparse.Namespace(
                        issue=237,
                        repo="pbalduino/falcon",
                        base="main",
                        worktree_root=None,
                        no_worktree=False,
                        validation=None,
                        model=None,
                        profile=None,
                        color="auto",
                        create_follow_up_issues=False,
                        no_run_validations=False,
                        json=False,
                    )
                )
            except agent_orchestrator.OrchestratorError as exc:
                assert str(exc) == "Codex execution failed."
            else:
                raise AssertionError("Expected command_pipeline to raise OrchestratorError.")

            persisted_run_log = agent_orchestrator.read_run_log(237)
    finally:
        agent_orchestrator.command_run = original_command_run
        agent_orchestrator.command_review = original_command_review
        agent_orchestrator.shared_state_dir = original_shared_state_dir

    assert review_called["value"] is False
    assert persisted_run_log["pipeline"] == {
        "name": agent_orchestrator.PIPELINE_NAME,
        "status": agent_orchestrator.PIPELINE_STAGE_STATUS_FAILED,
        "updated_at": persisted_run_log["pipeline"]["updated_at"],
        "stages": [
            {
                "name": agent_orchestrator.PIPELINE_STAGE_CODE_AGENT,
                "status": agent_orchestrator.PIPELINE_STAGE_STATUS_FAILED,
                "issue": 237,
            },
            {
                "name": agent_orchestrator.PIPELINE_STAGE_REVIEW_AGENT,
                "status": agent_orchestrator.PIPELINE_STAGE_STATUS_SKIPPED,
                "issue": 237,
                "reason": "Skipped because code-agent did not complete successfully.",
            },
        ],
    }


def test_build_parser_accepts_agent_pipeline() -> None:
    parser = agent_orchestrator.build_parser()
    args = parser.parse_args(["agent-pipeline", "237", "--repo", "pbalduino/falcon"])

    assert args.command == "agent-pipeline"
    assert args.issue == 237
    assert args.repo == "pbalduino/falcon"
    assert args.func == agent_orchestrator.command_pipeline


def test_build_parser_accepts_scheduler_watch() -> None:
    parser = agent_orchestrator.build_parser()
    args = parser.parse_args(["scheduler", "--repo", "pbalduino/falcon", "--watch"])

    assert args.command == "scheduler"
    assert args.repo == "pbalduino/falcon"
    assert args.watch is True
    assert args.labels is None
    assert args.func == agent_orchestrator.command_scheduler


def test_build_parser_accepts_issue_normalizer_issue_filter() -> None:
    parser = agent_orchestrator.build_parser()
    args = parser.parse_args(
        ["issue-normalizer", "--repo", "pbalduino/falcon", "--issue", "260"]
    )

    assert args.command == "issue-normalizer"
    assert args.repo == "pbalduino/falcon"
    assert args.issue == 260
    assert args.func == agent_orchestrator.command_issue_normalizer


def test_command_issue_normalizer_logs_progress_for_single_issue() -> None:
    original_ensure_gh_available = agent_orchestrator.ensure_gh_available
    original_resolve_repo = agent_orchestrator.resolve_repo
    original_gh_issue_json = agent_orchestrator.gh_issue_json
    stdout_buffer = io.StringIO()
    try:
        agent_orchestrator.ensure_gh_available = lambda: None
        agent_orchestrator.resolve_repo = lambda repo: "pbalduino/falcon"
        agent_orchestrator.gh_issue_json = lambda repo, issue_number: {
            "number": issue_number,
            "title": "TOOLS: Add issue-normalizer progress logging",
            "body": """## Summary

Make issue-normalizer show progress while it works.

## Acceptance Criteria

- [ ] The command reports which issue it is processing.
""",
            "url": f"https://github.com/pbalduino/falcon/issues/{issue_number}",
            "state": "OPEN",
            "labels": [{"name": "agents"}, {"name": "tools"}],
        }

        with contextlib.redirect_stdout(stdout_buffer):
            result = agent_orchestrator.command_issue_normalizer(
                argparse.Namespace(
                    repo="pbalduino/falcon",
                    labels=["agents"],
                    issue=260,
                    limit=100,
                    dry_run=True,
                    json=False,
                )
            )
    finally:
        agent_orchestrator.ensure_gh_available = original_ensure_gh_available
        agent_orchestrator.resolve_repo = original_resolve_repo
        agent_orchestrator.gh_issue_json = original_gh_issue_json

    output = stdout_buffer.getvalue()
    assert result == 0
    assert "Starting issue-normalizer for issue #260" in output
    assert "[1/1] normalizing #260 TOOLS: Add issue-normalizer progress logging" in output
    assert "normalized: yes" in output


def main() -> int:
    test_extract_prompt_reads_named_issue_section()
    test_validate_issue_prompt_rejects_mismatched_issue_number()
    test_extract_contract_block_reads_expected_output_and_acceptance_criteria()
    test_extract_contract_value_reads_commit_summary()
    test_extract_execution_mode_defaults_to_repo_mutation()
    test_extract_execution_mode_reads_github_mutation()
    test_build_pr_body_includes_review_context()
    test_build_commit_message_uses_past_tense_summary_with_issue_number()
    test_build_commit_message_falls_back_to_issue_title_when_commit_summary_missing()
    test_build_execution_prompt_appends_commit_message_instructions()
    test_build_rework_prompt_includes_structured_review_delta_and_inline_comments()
    test_gh_pr_review_comments_fetches_all_pages()
    test_load_review_delta_filters_outdated_and_resolved_review_comments()
    test_compare_issue_snapshots_detects_body_and_label_updates()
    test_normalize_issue_for_execution_builds_deterministic_agent_ready_contract()
    test_normalize_issue_for_execution_detects_operational_ambiguity()
    test_apply_issue_normalization_gates_agent_ready_and_posts_audit_comment()
    test_parse_follow_up_issues_reads_structured_entries()
    test_build_follow_up_issue_body_includes_dependency_metadata()
    test_create_follow_up_issues_deduplicates_by_full_identity_not_title_only()
    test_build_codex_exec_command_uses_separator_before_prompt()
    test_review_summary_extractors_parse_pr_body_sections()
    test_review_pull_request_fails_when_validation_mutates_tracked_files()
    test_review_pull_request_reuses_validate_paths_semantics()
    test_review_pull_request_records_non_blocking_follow_up_findings()
    test_build_review_summary_uses_stable_structured_sections()
    test_review_pull_request_blocks_repeat_review_of_same_head_sha()
    test_review_pull_request_blocks_repeat_review_of_any_previously_reviewed_head_sha()
    test_review_pull_request_escalates_to_human_after_max_review_cycles()
    test_review_pull_request_escalates_when_current_failed_review_reaches_max_cycles()
    test_review_pull_request_pass_does_not_increment_review_cycle()
    test_prepare_review_cycle_uses_run_log_max_cycles_configuration()
    test_start_run_preserves_existing_pr_metadata_and_review_cycle_state()
    test_start_run_resets_non_orchestrated_existing_pr_title_to_issue_title()
    test_resolve_issue_worktree_branch_reuses_alternate_branch_for_same_issue()
    test_finish_run_reconciles_alternate_branch_for_same_issue()
    test_sync_review_escalation_pr_metadata_adds_labels_and_title_prefix()
    test_sync_review_ready_for_review_marks_approved_draft_pr_ready()
    test_sync_review_ready_for_review_preserves_failed_review_draft_state()
    test_command_review_marks_approved_pr_ready_and_syncs_run_log_draft_state()
    test_tracked_worktree_modifications_ignores_untracked_files()
    test_build_parser_accepts_review_agent_alias()
    test_build_parser_accepts_run_review_delta_flag()
    test_create_or_update_pr_records_number_for_new_pr()
    test_command_run_review_delta_reuses_existing_pr_and_appends_rework_context()
    test_validate_review_delta_rejects_stale_persisted_head_sha()
    test_command_run_review_delta_rejects_stale_persisted_head_sha()
    test_pending_worktree_changes_includes_untracked_files()
    test_command_pipeline_runs_review_agent_against_generated_pr()
    test_command_pipeline_loops_rework_until_review_passes()
    test_command_pipeline_fails_after_max_review_cycles()
    test_normalize_scheduler_issues_blocks_missing_agent_ready_and_releases_completed_dependency()
    test_normalize_scheduler_issues_marks_invalid_execution_mode_without_aborting_batch()
    test_normalize_scheduler_issues_rejects_agent_ready_issue_without_normalized_contract()
    test_normalize_scheduler_issues_marks_mismatched_prompt_issue_number_as_failed()
    test_normalize_scheduler_issues_keeps_dependents_blocked_until_blocker_issue_is_closed()
    test_normalize_scheduler_issues_keeps_closed_issue_running_while_worker_is_active()
    test_normalize_scheduler_issues_revalidates_stale_failed_issue_state()
    test_normalize_scheduler_issues_revalidates_stale_failed_pipeline_log()
    test_normalize_scheduler_issues_keeps_escalated_pipeline_log_with_open_pr_context()
    test_scheduler_lock_reclaims_stale_lock_file()
    test_command_scheduler_defaults_to_agents_label_and_tracks_missing_agent_ready_as_blocked()
    test_evaluate_cleanup_candidates_skips_invalid_run_log_entries()
    test_command_cleanup_dry_run_keeps_waiting_review_and_marks_terminal_worktree_for_removal()
    test_create_review_worktree_cleans_up_partially_created_directory_on_failure()
    test_command_cleanup_apply_removes_closed_issue_worktree()
    test_command_finish_updates_status_after_opening_pr_and_follow_ups()
    test_read_scheduler_state_returns_none_for_invalid_json()
    test_read_review_cycle_state_rejects_invalid_json()
    test_command_scheduler_watch_polls_until_interrupted_when_idle()
    test_command_scheduler_watch_returns_success_when_interrupted_with_failed_issues()
    test_start_run_rejects_mismatched_prompt_issue_number_before_execution()
    test_command_scheduler_respects_parallel_limit_and_releases_dependencies()
    test_command_pipeline_skips_review_after_code_agent_failure()
    test_build_parser_accepts_agent_pipeline()
    test_build_parser_accepts_scheduler_watch()
    test_build_parser_accepts_issue_normalizer_issue_filter()
    test_command_issue_normalizer_logs_progress_for_single_issue()
    test_command_run_treats_existing_pr_and_issue_commit_as_idempotent_success()
    test_command_run_rejects_empty_completion_without_existing_pr_state()
    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
