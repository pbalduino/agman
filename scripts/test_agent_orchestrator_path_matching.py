#!/usr/bin/env python3
"""Focused smoke tests for agent_orchestrator path matching."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


SCRIPT_PATH = Path(__file__).with_name("agent_orchestrator.py")

spec = importlib.util.spec_from_file_location("agent_orchestrator", SCRIPT_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Could not load module from {SCRIPT_PATH}")
agent_orchestrator = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = agent_orchestrator
spec.loader.exec_module(agent_orchestrator)


def test_recursive_allowed_patterns_match_nested_files() -> None:
    assert agent_orchestrator.path_matches_pattern(
        "backend/internal/domain/role.go", "backend/**"
    )
    assert agent_orchestrator.path_matches_pattern("contracts/auth.yaml", "contracts/**")


def test_recursive_patterns_reject_paths_outside_scope() -> None:
    assert not agent_orchestrator.path_matches_pattern(
        "docs/AGENT_ORCHESTRATION_WORKFLOW.md", "backend/**"
    )
    assert not agent_orchestrator.path_matches_pattern(
        "mobile/lib/main.dart", "contracts/**"
    )


def test_forbidden_paths_still_take_precedence() -> None:
    try:
        agent_orchestrator.validate_paths(
            ["backend/internal/domain/role.go", "contracts/auth.yaml"],
            ["backend/**", "contracts/**"],
            ["backend/internal/**"],
        )
    except agent_orchestrator.OrchestratorError as exc:
        message = str(exc)
    else:
        raise AssertionError("Expected forbidden path validation to fail.")

    assert "backend/internal/domain/role.go matched forbidden paths" in message
    assert "contracts/auth.yaml" not in message


def test_exact_file_patterns_match_only_the_named_file() -> None:
    assert agent_orchestrator.path_matches_pattern(
        ".github/scripts/agent_orchestrator.py",
        ".github/scripts/agent_orchestrator.py",
    )
    assert not agent_orchestrator.path_matches_pattern(
        ".github/scripts/test_agent_orchestrator_run.py",
        ".github/scripts/agent_orchestrator.py",
    )


def test_validate_paths_accepts_recursive_globs_and_exact_file_matches() -> None:
    agent_orchestrator.validate_paths(
        [
            "backend/internal/domain/role.go",
            ".github/scripts/agent_orchestrator.py",
        ],
        [
            "backend/**",
            ".github/scripts/agent_orchestrator.py",
        ],
        [],
    )


def main() -> int:
    test_recursive_allowed_patterns_match_nested_files()
    test_recursive_patterns_reject_paths_outside_scope()
    test_forbidden_paths_still_take_precedence()
    test_exact_file_patterns_match_only_the_named_file()
    test_validate_paths_accepts_recursive_globs_and_exact_file_matches()
    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
