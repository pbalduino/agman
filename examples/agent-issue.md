## Summary

Add the requested feature to the application and cover its behavior with tests.

## Agent Execution Prompt

Implement the feature described in this issue. Follow the target repository's
AGENTS.md and requirements. Keep changes within the task contract and run the
listed validation commands. Report unclear requirements instead of guessing.

## Execution Mode

repo-mutation

## Agent Task Contract

Commit summary: Added the requested application feature

Allowed paths:
- src/**
- tests/**
- docs/**

Forbidden paths:
- infrastructure/**

Expected output:
- An implementation and regression tests for the requested behavior.

Acceptance criteria:
- The documented behavior is implemented and covered by passing tests.
- Existing behavior continues to pass the project's test suite.

## Acceptance Criteria

- The documented behavior is implemented and covered by passing tests.
- Existing behavior continues to pass the project's test suite.

## Validation Commands

- `python3 -m unittest discover -s tests`

## Dependencies

None.
