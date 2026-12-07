#!/usr/bin/env python3
"""Smoke tests for agent_orchestrator select parsing and empty-state messaging."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
from argparse import Namespace
from contextlib import redirect_stdout
from pathlib import Path


SCRIPT_PATH = Path(__file__).with_name("agent_orchestrator.py")
FIXTURE_PATH = Path(__file__).with_name("testdata").joinpath("select_missing_state.json")

spec = importlib.util.spec_from_file_location("agent_orchestrator", SCRIPT_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Could not load module from {SCRIPT_PATH}")
agent_orchestrator = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = agent_orchestrator
spec.loader.exec_module(agent_orchestrator)


def test_parse_issue_allows_missing_optional_fields() -> None:
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    issue = agent_orchestrator.parse_issue(payload)
    assert issue.number == 153
    assert issue.title == "AGENTS: Fix select parser"
    assert issue.body == "Depends on #140"
    assert issue.url == "https://github.com/pbalduino/falcon/issues/153"
    assert issue.state == "UNKNOWN"
    assert issue.labels == ["agents", "agent-ready"]


def test_select_reports_no_executable_issues() -> None:
    args = Namespace(repo="pbalduino/falcon", limit=20, labels=["agents", "agent-ready"], json=False)
    captured = io.StringIO()

    original_gh_available = agent_orchestrator.ensure_gh_available
    original_resolve_repo = agent_orchestrator.resolve_repo
    original_list = agent_orchestrator.gh_issue_list_json
    original_view = agent_orchestrator.gh_issue_json
    try:
        agent_orchestrator.ensure_gh_available = lambda: None
        agent_orchestrator.resolve_repo = lambda repo: repo or "pbalduino/falcon"
        agent_orchestrator.gh_issue_list_json = lambda repo, limit, labels: [
            json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        ]
        agent_orchestrator.gh_issue_json = lambda repo, issue_number: {
            "number": issue_number,
            "title": "Dependency",
            "url": f"https://github.com/pbalduino/falcon/issues/{issue_number}",
            "state": "OPEN",
            "labels": [],
        }

        with redirect_stdout(captured):
            exit_code = agent_orchestrator.command_select(args)
    finally:
        agent_orchestrator.ensure_gh_available = original_gh_available
        agent_orchestrator.resolve_repo = original_resolve_repo
        agent_orchestrator.gh_issue_list_json = original_list
        agent_orchestrator.gh_issue_json = original_view

    output = captured.getvalue()
    assert exit_code == 0
    assert "#153 [blocked] AGENTS: Fix select parser" in output
    assert "No executable issues were found." in output
    assert "blocked by open dependencies" in output


def main() -> int:
    test_parse_issue_allows_missing_optional_fields()
    test_select_reports_no_executable_issues()
    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
