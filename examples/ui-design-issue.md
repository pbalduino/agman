## Summary

Design the settings screen using the existing application's visual conventions.
Replace issue number 42 in every artifact path below with this design issue's
actual number. Match the root to `ui_design.output_root` if configured, and apply
the labels `agents`, `agent-ready`, and `ui-design`.

## Agent Execution Prompt

Read AGENTS.md, requirements, the existing settings implementation, and current
design artifacts before drawing. Create SVG mockups for the settings screen,
including loading, empty, populated, and error states. Preserve the application's
existing visual language. Include notes explaining the states and implementation
details. Use subsequent human PR comments as feedback for design revisions.
Do not implement the screen. The design must be approved by a human on its PR.

## Execution Mode

repo-mutation

## Agent Task Contract

Commit summary: Added settings screen design

Allowed paths:
- docs/mockups/42/**

Forbidden paths:
- src/**
- infrastructure/**

Expected output:
- docs/mockups/42/claude_settings_screen.svg
- Design notes in the same directory.

Acceptance criteria:
- The SVG presents the requested states consistently with the existing product.
- The design contains enough detail to implement after human approval.
- Implementation remains a separate issue blocked by this design issue.

## Acceptance Criteria

- The SVG presents loading, empty, populated, and error states.
- A human approves the current design commit on the PR before merge.

## Dependencies

None.
