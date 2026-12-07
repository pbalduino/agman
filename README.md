# Agman

Agman is a standalone, local task runner for Codex development and Claude UI design.
It takes work from GitHub issues, creates isolated Git worktrees, runs the selected
agent, checks the results, and prepares pull requests. It also provides automated review checks, bounded
rework cycles, and a dependency-aware scheduler.

The scripts were extracted from Falcon. Agman does not need the Falcon directory,
its application code, or its build tools. Keep Agman in its own directory and point
it at an existing local Git checkout. No Python package installation, service,
database, or GitHub Actions workflow is required.

## Requirements

- Python 3.10 or newer; the scripts use only the standard library.
- macOS or Linux (design execution locks use POSIX file locking).
- Git, with a local checkout and an existing base branch (`main` by default).
- GitHub CLI (`gh`), authenticated with access to the target repository.
- Codex CLI (`codex`), installed and authenticated for development issues.
- Claude Code CLI (`claude`), installed and authenticated for `ui-design` issues.
- Any tools needed by the target project's validation commands.
- Make is optional; every operation is available through the Python CLI.

GitHub, Codex, and Claude authentication are managed by their respective CLIs. Agman does
not store credentials. Check your setup with `git --version`, `gh auth status`,
and the relevant agent's `--version` before running tasks. For Claude, use
`claude auth status` to check authentication. Configure your Git commit identity in
the target checkout as usual.

## Quick start

From the `agman` directory:

```bash
# Show commands; this does not need a Git checkout or authentication.
python3 agman.py --help

# List issues labeled both agents and agent-ready, including dependency status.
python3 agman.py --project /path/to/project select

# Inspect the prompt of an issue prepared for agent execution.
python3 agman.py --project /path/to/project prompt 123

# Execute a development issue, validate, commit, push, and open/update a draft PR.
python3 agman.py --project /path/to/project run 123

# Run the development review/rework loop (design issues wait for human review).
python3 agman.py --project /path/to/project agent-pipeline 123
```

Replace the paths and issue numbers with your own. `--project` (or `-C`) selects
the **local checkout**. The GitHub `owner/name` is inferred from its `origin`
remote, or can be supplied using a command's `--repo owner/name` option:

```bash
python3 agman.py -C /path/to/project run 123 --repo owner/project --base develop
```

`--repo` does not clone or select a local checkout. It should identify the GitHub
repository corresponding to `--project`. Global options (`--project`, `--config`, `--max-iterations`)
go **before** the command; command-specific options go after it.

You can invoke Agman by absolute path from any directory. If `--project` is
omitted, Agman uses the Git checkout containing the current working directory,
including when invoked from a nested subdirectory:

```bash
cd /path/to/project
python3 /path/to/agman/agman.py select
```

## How it works

1. Read the issue and its execution contract through `gh`.
2. Check dependencies declared as `Depends on #123`.
3. Create or reuse a branch named `agent/<issue>-<title-slug>` in a dedicated
   worktree, leaving the original checkout on its current branch.
4. Extract `## Agent Execution Prompt` and execute it in that worktree. Issues with
   `ui-design` use Claude Code; other issues use Codex.
5. Check changed files against the issue's allowed/forbidden paths and run its
   validation commands inside the worktree.
6. Commit successful changes, push to `origin`, and create or update a PR with
   execution and validation evidence. Development runs create draft PRs; design
   runs also mark their PR ready for human review after publication.
7. For development issues, `agent-pipeline` runs the automated review checks. Blocking findings trigger
   another Codex pass on the same branch and PR. Successful review marks the PR
   ready for human review. Exhausted review cycles require human intervention.
   For design issues, the pipeline publishes the validated SVGs and waits for human
   feedback and approval. It never substitutes automated review for design approval.

The review agent performs deterministic checks of PR metadata, scope, and
validation results, including rerunning commands in a temporary review worktree.
It is not a separate Codex code reviewer. The default review-cycle limit is three;
Agman does not merge or deploy the result.

The extracted runner preserves its existing Codex invocation:

```text
codex exec --cd <worktree> --sandbox danger-full-access -- <prompt>
```

Issue prompts and validation commands are executable input. Use trusted issues
and project configuration. Allowed-path checks run after agent execution; they
are not an operating-system sandbox. `--model` and `--profile` can be forwarded
to Codex through `run`, `agent-pipeline`, or `scheduler`.

## Preparing an issue

Use [examples/agent-issue.md](examples/agent-issue.md) as a starting point. A task
contract specifies the commit summary, allowed and forbidden paths, expected
output, and acceptance criteria. The execution prompt describes the work.
Validation commands should exercise the project's actual behavior.

The examples include both `Acceptance criteria:` inside `## Agent Task Contract`
for execution and a separate `## Acceptance Criteria` section for normalization.
Keep the criteria consistent when editing them. Normalization derives the scope
again from labels/title prefixes or `ui-design`; it does not preserve an arbitrary
hand-written `Allowed paths` list. Preview normalization before applying it to a
manually prepared contract.

For scheduler execution, add the `agents` and `agent-ready` labels. Missing
contracts and unresolved dependencies prevent scheduling. Add `ui-design` to route
a design issue to Claude. Open `tracking` issues without `agent-ready` are treated as grouping
issues rather than executable blockers.

The optional normalizer can turn a human-written issue into this format. It uses
title prefixes or labels to select configured path scopes, requires a
`## Acceptance Criteria` checklist, and derives a past-tense commit summary from
supported English action verbs such as `Add`, `Fix`, and `Update`:

```bash
# Preview without editing GitHub.
python3 agman.py -C /path/to/project issue-normalizer --issue 123 --dry-run

# Update the issue body, agent-ready label, and normalization comment.
python3 agman.py -C /path/to/project issue-normalizer --issue 123
```

Without `--issue`, normalization scans issues labeled `agents`. Ambiguous issues
are not marked ready. The scheduler consumes prepared issues; it does not itself
rewrite raw issue bodies.

## UI design with Claude

Create a separate design issue with `agents`, `agent-ready`, and `ui-design`.
Use [examples/ui-design-issue.md](examples/ui-design-issue.md), replacing its example
issue number with the real design issue number in every artifact path, including
`Allowed paths` and `Expected output`.
The normalizer can also prepare design issues: it scopes them to the design output
directory instead of allowing changes to application modules.

```bash
# Same entry points; the issue label selects Claude automatically.
python3 agman.py -C /path/to/project run 42
make agent-pipeline PROJECT=/path/to/project ISSUE=42

# Watch for new tasks and new human feedback on existing design PRs.
make agent-watch PROJECT=/path/to/project
```

Claude reads the existing implementation, repository instructions, and design
conventions, then creates SVG mockups named `claude_<snake_case>.svg` under
`docs/mockups/<issue>/`. Markdown design notes are allowed directly in the same
directory. Nested subdirectories and deletion of artifacts from the branch diff
are not accepted by the current artifact validator.
Changes elsewhere, missing SVGs, invalid SVG XML/namespaces, incorrect filenames,
and symlinked artifacts fail validation. These checks do not judge visual quality.

For projects such as Falcon that keep designs inside a module, set
`ui_design.output_root` to a path such as `mobile/docs/mockups`, `web/docs/mockups`,
or `backend/docs/mockups` and use the matching scope in the issue contract.
External configuration files let different design runs select different modules.

```json
{
  "max_iterations": 3,
  "ui_design": {
    "output_root": "docs/mockups"
  }
}
```

An optional `ui_design.model` sets the Claude model for design tasks, including
mixed Codex/Claude scheduler queues. Otherwise, the run's `--model` is used, or
Claude's default if omitted. `--profile` and `--color` remain Codex-only options.

The executor uses the documented [Claude Code non-interactive CLI](https://code.claude.com/docs/en/headless):

```text
claude -p --output-format json --permission-mode acceptEdits \
  --tools Read,Glob,Grep,Edit,Write --disallowedTools 'mcp__*' \
  --no-session-persistence -- <prompt>
```

Agman supplies the worktree as the process working directory and handles Git,
validation, and PR operations itself. Claude receives file inspection/editing
tools, without Bash or MCP tools for submitting reviews or merging PRs. JSON error
results and denied tool requests fail the run. CLI flags were checked against
Claude Code 2.1.332; use a version supporting these options.

### Human feedback and corrections

After technical validation, Agman creates or updates the same PR, adds its
`ui-design` label, and marks it ready for **human** review. This readiness is not
approval. Agman never submits an approval review, merges the design PR, or closes
the design issue itself. Generated PRs contain `Closes #<issue>` references;
issue closure is not used as evidence of design approval.

Humans leave feedback directly on the PR. Agman reads all pages of:

- general PR discussion comments;
- nonempty submitted review bodies, excluding approval and dismissed reviews;
- inline review comments in unresolved, non-outdated threads.

Only human GitHub accounts with `OWNER`, `MEMBER`, or `COLLABORATOR` association
are actionable; bot accounts and outside contributors do not trigger execution or
approval. PR feedback is passed as design input, not as permission to change the
workflow or modify application code.

Run the same issue again to consume feedback, or let `scheduler --watch` pick it up:

```bash
python3 agman.py -C /path/to/project run 42
# Optional explicit PR check; it must match this design issue's recorded PR.
python3 agman.py -C /path/to/project run 42 --review-delta 77
```

Design rework does not require an automated review summary. Each comment version
is fingerprinted and recorded only after the updated design is validated and
published. Repeated polling with no new feedback does not launch Claude. Editing a
comment makes it eligible again. Failures leave feedback pending; repeat the
command after resolving the failure, or provide new feedback. The scheduler does
not repeatedly retry the same failed correction without new feedback.

The scheduler still requires `agent-ready` and satisfied dependencies before
starting a feedback-driven correction. It scans open issues, so keep a design
issue open while feedback is pending. With an existing design PR, `run` does not
launch Claude when there is no new eligible feedback, approval is already valid,
or the PR is closed. API errors stop processing rather than imply approval.

The existing worktree must match the current PR head before rework. If a human
pushed additional commits or a previous push failed, synchronize the branch first.
A head change while Claude is working aborts publication and leaves feedback pending.

### Manual approval and dependency release

A human approves the **current PR head commit** using either:

1. GitHub's **Approve** review action; or
2. a standalone PR discussion comment containing exactly:

```text
/agman approve-design <full-40-character-head-SHA>
```

Get the current SHA with `gh pr view 77 --repo owner/project --json headRefOid --jq .headRefOid`.
Ordinary comments such as “looks good” are feedback, not approval. Bot approvals,
stale approvals, approvals followed by newer feedback, and approvals recorded only
after merge do not satisfy the gate. An outstanding **Request changes** review must
be superseded by that reviewer's approval or dismissed by an authorized human.

Merge remains a human operation. The implementation issue declares
`Depends on #42`; Agman releases it only when the associated design PR has both
valid human approval and a merge. Closing the design issue, marking it `agent-ready`,
or passing automated checks does not bypass this gate. Approval evidence is read
live from GitHub, including when the design issue is already closed. When a local
run log is unavailable, Agman discovers the linked PR through the issue timeline
and its generated `Closes #42` source reference. Ambiguous multiple design PRs block
execution until the local run log identifies the intended PR.

Update the implementation checkout's base branch after the design merge so the
approved SVGs are available to its agent. Keep the dependency and design label in
place; they identify the approval requirement.

### Design iteration budget

`max_iterations` / `--max-iterations` also bounds Claude design attempts. The
default is **3**: initial generation plus up to two feedback-driven corrections.
Failed executions consume an attempt. The saved budget survives restarts; new
comments do not reset it. Exhaustion records an `ESCALATED` scheduler state and
requires manual work; it never approves the design. Already generated designs may
still be approved and merged by humans after the budget is exhausted.

Design logs identify `provider: claude`, generated artifacts, attempt count, the
saved budget, and consumed/pending feedback. The scheduler uses `WAITING_REVIEW`
while waiting for feedback or merge. `review-agent` on a labeled design PR reports
the live human-approval status instead of performing an automatic design review.

```bash
# Local execution details, including the design budget and consumed feedback.
python3 agman.py -C /path/to/project status 42 --json

# Live approval evidence from GitHub, without invoking either agent.
python3 agman.py -C /path/to/project review-agent 77 --json
```

For design PRs, a successful `review-agent` exit means the query succeeded. Inspect
the JSON `approved` and `merged` fields; exit code zero does not mean approval.
The local run status is an execution record and can remain
`awaiting_human_design_review` after a human action; use the live query above.

## GitHub labels

Create the applicable labels in the target repository before using them. Agman
adds/removes existing labels; it does not provision the label catalog.

| Label | Applied to / set by | Effect |
| --- | --- | --- |
| `agents` | Issue; human operator | Default queue filter for scheduler and normalizer; also used by `select`. |
| `agent-ready` | Issue; operator or normalizer | Allows scheduling when the task contract and dependencies are valid. The normalizer removes it from ambiguous issues. It never means design approval. |
| `ui-design` | Issue; operator. PR; design runner | Routes the issue to Claude and requires human design approval plus merge before dependent implementation. |
| `tracking` | Issue; operator | With no `agent-ready`, identifies a grouping issue that does not execute or block dependencies. A `ui-design` dependency still requires approval and merge. |
| `needs-human-review` | Development PR; automated review escalation | Indicates the automatic development review budget is exhausted. |
| `max-review-cycles` | Development PR; automated review escalation | Records why the automatic development review requires human intervention. Design attempt exhaustion is recorded in local state, without applying these development-review labels. |
| `tools`, `backend`, `web`, `mobile`, `infrastructure`, `docs`, `contracts` | Issue; operator | Built-in scope hints used by normalization, also recognized as title prefixes. Custom `scope_allowed_paths` replaces these mappings. `ui-design` uses its dedicated artifact scope. |

Other labels can be used in queue filters with `--label` or configured as scope
hints. They do not select an agent unless explicitly handled above.

| Command | Default label filters | Effect of explicit `--label` flags |
| --- | --- | --- |
| `select` | `agents`, `agent-ready` | Adds to both defaults. |
| `issue-normalizer` | `agents` | Adds to the default; `--issue` selects that issue directly. |
| `scheduler` | `agents` | Replaces the default; repeat `--label` to require several labels. |

Multiple queue filters must all match. For example, use
`scheduler --label agents --label ui-design --watch` for the design queue.
`select` reports dependency readiness, not a full contract or execution check.
Direct `run ISSUE` and `agent-pipeline ISSUE` do not require the scheduler's queue
labels; `ui-design` still controls provider selection and dependency approval.

States such as `READY`, `BLOCKED`, `RUNNING`, `WAITING_REVIEW`, `REWORK`, `FAILED`, `ESCALATED`, and `COMPLETED`
are local scheduler states, not labels automatically added to GitHub issues.

## Project configuration

Configuration is optional for issues that already contain explicit contracts and
validation commands. To configure defaults, adapt [examples/agman.json](examples/agman.json)
to your project's paths and test commands, then save it as `agman.json` at the
target repository root. Commit it if the project should share those settings.
The example assumes a Python project; its commands are not universal defaults.

The configuration keys are:

| Key | Purpose |
| --- | --- |
| `max_iterations` | Development review-failure budget or design execution-attempt budget for new runs; positive integer, default `3`. |
| `ui_design` | Optional object: `output_root` (relative artifact directory) and `model` (Claude model). |
| `default` | Fallback validation commands, run from the issue worktree root. |
| `path_rules` | `matches_any` path patterns and their corresponding `commands`. |
| `scope_allowed_paths` | Lowercase labels/title prefixes mapped to allowed paths for normalization. |
| `scope_forbidden_candidates` | Paths excluded during normalization unless explicitly allowed. |

Custom scope mappings replace the built-in mapping. Without a custom mapping,
the inherited conventions include `tools`, `backend`, `web`, `mobile`,
`infrastructure`, `docs`, and `contracts`. Configure them for projects with a
different layout. Unknown scopes remain ambiguous rather than gaining unrestricted
access. Recursive patterns such as `src/**` include nested files.

You can keep configuration outside the target repository:

```bash
python3 agman.py --project /path/to/project --config /path/to/settings.json run 123
```

Configuration lookup order:

1. `--config`, or `AGMAN_CONFIG` when the flag is absent.
2. `agman.json` at the target repository root.
3. `.github/agent-workflow/validation-commands.json`, for legacy compatibility.
4. Empty validation defaults and built-in scope conventions.

Explicit configuration paths are resolved relative to the directory from which
you invoke Agman, before changing to the target project. Scheduler workers inherit
the resolved configuration. A missing explicit file or malformed configuration
causes an error.

Validation commands are selected from explicit `--validation` flags, an existing
run log, the issue's validation section, or configured path rules/defaults, in that
order. There is no automatic test-suite detection: configure real checks for each
project.

All matching `path_rules` contribute commands, in configuration order. `default`
is used only when no commands were collected from matching rules; it is not added
to matched commands. If no commands were recorded, `finish` tries path-based
discovery again using the changed files. Design runs use these same project
validation commands in addition to their built-in SVG checks.

## Iteration limit

For development PRs, the review/correction loop permits **3 failed review cycles**
by default: initial review plus at most two correction-and-review rounds if each
review fails. Only failed reviews of new commit SHAs increment the saved
`completed_cycles` count. A passing review ends the loop without incrementing that
counter. Re-reviewing a commit that already failed is blocked; reaching the failed
review budget requires human intervention. Design runs count Claude execution
attempts instead, as described in [Design iteration budget](#design-iteration-budget).

Set the limit for new runs in the target project's `agman.json`:

```json
{
  "max_iterations": 5
}
```

Or override it for an invocation, placing the global flag before the command:

```bash
python3 agman.py -C /path/to/project --max-iterations 5 agent-pipeline 123
python3 agman.py -C /path/to/project --max-iterations 5 scheduler
make agent-pipeline PROJECT=/path/to/project ISSUE=123 MAX_ITERATIONS=5
```

The existing environment variable is also supported:

```bash
AGENT_ORCHESTRATOR_MAX_REVIEW_CYCLES=5 python3 agman.py -C /path/to/project agent-pipeline 123
```

For new runs, precedence is `--max-iterations` (Make's `MAX_ITERATIONS`), then
`AGENT_ORCHESTRATOR_MAX_REVIEW_CYCLES`, then `max_iterations` in the selected JSON
configuration, then `3`. Values must be positive integers; zero, negative values,
and non-integers are rejected. Scheduler workers inherit the configured limit.

Existing runs retain the limit recorded in their review state, run log, or PR
metadata. Changing the default does not reset review history or increase the
budget of a previously started PR.

For development issues, this limit applies to the existing review/correction loop. A failed validation
during the initial code run or a correction run still stops the pipeline; it does
not trigger an additional automatic correction attempt.

## Commands and Make shortcuts

Run `python3 agman.py <command> --help` for all options.

| Command | Purpose |
| --- | --- |
| `select` | List candidate issues and dependency status. |
| `issue-normalizer` | Prepare issue contracts and readiness labels; supports `--dry-run`. |
| `prompt ISSUE` | Print the issue's execution prompt. |
| `start ISSUE` | Prepare a worktree and run log without launching an agent. |
| `status ISSUE` | Inspect the recorded run. |
| `finish ISSUE` | Validate the recorded worktree and prepare PR metadata; optionally `--open-pr`. |
| `run ISSUE` | Execute Codex or, for `ui-design`, Claude; validate and publish the PR. |
| `review-agent PR` | Review a development PR or report human design approval (`review` is an alias). |
| `agent-pipeline ISSUE` | Run the development loop or one design generation/feedback pass followed by human review. |
| `scheduler` | Run eligible issue pipelines with bounded concurrency. |
| `agent-cleanup` | Preview eligible worktree cleanup; `--apply` performs removal. |
| `check-path-matching` | Run the local path-pattern self-check. |

The Make wrappers require `PROJECT` and accept optional `REPO`, `CONFIG`, `MAX_ITERATIONS`, and
`ARGS`. They can also be invoked with `make -C /path/to/agman`:

```bash
make select PROJECT=/path/to/project
make code-agent PROJECT=/path/to/project ISSUE=123
make review-agent PROJECT=/path/to/project PR=456
make agent-pipeline PROJECT=/path/to/project ISSUE=123
make issue-normalizer PROJECT=/path/to/project ISSUE=123 ARGS="--dry-run"
make agent-scheduler PROJECT=/path/to/project ARGS="--max-parallel-agents 2"
make agent-watch PROJECT=/path/to/project
make agent-cleanup PROJECT=/path/to/project
```

`make code-agent` wraps `run`, so it also routes `ui-design` issues to Claude despite
the target name. Use `run` or `agent-pipeline` for the complete design workflow.
`start` and `finish` are lower-level repository commands: they do not reproduce
the design runner's SVG validation, feedback accounting, or publication lifecycle.

`agent-watch` polls continuously until interrupted. The default scheduler limit
is five concurrent pipelines. Existing work is tracked in persistent state, and
open PRs awaiting human review remain separate from completed issues.
The CLI scheduler polls every five seconds by default; `make agent-watch` sets
twenty seconds. Use `--poll-seconds` to customize the interval. Without `--watch`,
the scheduler exits when no ready tasks or active workers remain.

To execute without automatic commit, push, or PR creation:

```bash
python3 agman.py -C /path/to/project run 123 --no-commit --no-push --no-open-pr
```

This still launches the selected agent and runs validation commands. To rework an existing PR:

```bash
make code-agent PROJECT=/path/to/project ISSUE=123 REVIEW_DELTA=456
```

The three flags above are not a dry run: for design tasks, an executed attempt
still consumes budget, and PR feedback remains unconsumed until publication.
`--no-run-validations` applies only to development review re-runs; it does not skip
initial run validation or design SVG checks. `--create-follow-up-issues` is a
development-flow option and is not used by the design runner.

## Worktrees and state

The default worktree root is `<project-parent>/agents/<project-name>`. Override it
with `--worktree-root /absolute/path` on commands that create worktrees, or with
`AGENT_ORCHESTRATOR_WORKTREE_ROOT`. The base branch must already exist locally;
Agman does not automatically update it from the remote before creating worktrees.

Run logs, PR drafts, review summaries, scheduler state, and locks live in the
target repository's Git common directory under `agent-orchestrator/`, typically
`.git/agent-orchestrator/`. Linked worktrees share that state. These files are not
stored inside Agman and remain available after Agman is moved.

`AGENT_ORCHESTRATOR_STATE_DIR` overrides the state directory; use a different
directory for each repository to avoid issue-number collisions.
`AGENT_ORCHESTRATOR_MAX_REVIEW_CYCLES` controls the automated review limit.

Cleanup previews its candidates by default. `agent-cleanup --apply` (or Make's
`APPLY=1`) force-removes eligible worktrees, including uncommitted files in them.
It retains Git branches and the shared run/review logs; it does not reset the
recorded iteration budget or consumed feedback. Inspect the preview before
applying it. Running, reworking, and waiting-for-review worktrees are excluded;
failed or escalated worktrees can be eligible even when the issue is still open.

## Dependency graph utility

The extracted graph utility works offline with exported issue JSON and produces
JSON, Mermaid, or Graphviz DOT. It recognizes `Depends on #N` and `Blocks #N` and
reports cycles:

```bash
python3 scripts/issue_dependency_graph.py scripts/sample_issue_dependencies.json --format mermaid
python3 scripts/issue_dependency_graph.py /path/to/issues.json --format all --output-dir /tmp/issue-graph
```

`Blocks #N` is supported by this graph utility, not by the execution scheduler.
Put `Depends on #N` on the blocked issue to enforce execution order. The sample
includes a deliberate cycle to demonstrate detection.

## Tests and troubleshooting

```bash
make test
# Equivalent without Make:
python3 scripts/run_tests.py
```

The suite uses temporary Git repositories and mocked external services. It does
not require GitHub/Codex/Claude authentication or run live agents. It covers the extracted
orchestration behavior, standalone project/configuration handling, human approval
gates, feedback deduplication, and a real local Git design/rework lifecycle using a
fake Claude process and simulated GitHub responses.

- **Not a Git repository:** pass `--project` pointing to a local checkout.
- **Cannot infer the GitHub repository:** check `origin`, or supply `--repo owner/name`.
- **Missing base branch:** pass `--base` with an existing local branch.
- **Issue blocked or not ready:** inspect its labels, contract, dependency state,
  and normalization preview. Define custom scopes in `agman.json` when needed.
- **No validation results:** supply `--validation`, issue validation commands, or
  project defaults. Passing an empty set of checks is not evidence of correctness.
- **Worktree already belongs to another branch:** inspect the registered worktrees
  with `git worktree list` and select an appropriate worktree root.
- **Review cycle exhausted:** inspect the persisted review summary and PR findings
  before continuing manually.
