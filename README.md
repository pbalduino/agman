# Agman

Agman is a standalone, local task runner for Codex agents. It takes work from
GitHub issues, creates isolated Git worktrees, runs Codex, checks the results,
and prepares pull requests. It also provides automated review checks, bounded
rework cycles, and a dependency-aware scheduler.

The scripts were extracted from Falcon. Agman does not need the Falcon directory,
its application code, or its build tools. Keep Agman in its own directory and point
it at an existing local Git checkout. No Python package installation, service,
database, or GitHub Actions workflow is required.

## Requirements

- Python 3.10 or newer; the scripts use only the standard library.
- Git, with a local checkout and an existing base branch (`main` by default).
- GitHub CLI (`gh`), authenticated with access to the target repository.
- Codex CLI (`codex`), installed and authenticated for agent execution.
- Any tools needed by the target project's validation commands.
- Make is optional; every operation is available through the Python CLI.

GitHub and Codex authentication are managed by their respective CLIs. Agman does
not store credentials. Check your setup with `git --version`, `gh auth status`,
and `codex --version` before running tasks. Configure your Git commit identity in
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

# Execute that issue, validate, commit, push, and open/update a draft PR.
python3 agman.py --project /path/to/project run 123

# Execute and then run the review/rework loop.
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
4. Extract `## Agent Execution Prompt` and pass it to `codex exec` in that worktree.
5. Check changed files against the issue's allowed/forbidden paths and run its
   validation commands inside the worktree.
6. For a normal `run`, commit successful changes, push to `origin`, and create or
   update a draft PR with execution and validation evidence.
7. For `agent-pipeline`, run the automated review checks. Blocking findings trigger
   another Codex pass on the same branch and PR. Successful review marks the PR
   ready for human review. Exhausted review cycles require human intervention.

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

For scheduler execution, add the `agents` and `agent-ready` labels. Missing
contracts, unresolved dependencies, and reserved `ui-design` issues prevent
scheduling. Open `tracking` issues without `agent-ready` are treated as grouping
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

## Project configuration

Configuration is optional for issues that already contain explicit contracts and
validation commands. To configure defaults, adapt [examples/agman.json](examples/agman.json)
to your project's paths and test commands, then save it as `agman.json` at the
target repository root. Commit it if the project should share those settings.
The example assumes a Python project; its commands are not universal defaults.

The configuration keys are:

| Key | Purpose |
| --- | --- |
| `max_iterations` | Maximum automated review iterations for new runs; positive integer, default `3`. |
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

## Iteration limit

The review/correction loop defaults to **3 iterations per PR**: the initial
review plus at most two correction-and-review rounds. Each newly reviewed commit
uses one iteration. A passing review ends the loop early; exhausting the limit
requires human review. Re-reviewing the same commit does not start another iteration.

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

This limit applies to the existing review/correction loop. A failed validation
during the initial code run or a correction run still stops the pipeline; it does
not trigger an additional automatic correction attempt.

## Commands and Make shortcuts

Run `python3 agman.py <command> --help` for all options.

| Command | Purpose |
| --- | --- |
| `select` | List candidate issues and dependency status. |
| `issue-normalizer` | Prepare issue contracts and readiness labels; supports `--dry-run`. |
| `prompt ISSUE` | Print the issue's execution prompt. |
| `start ISSUE` | Prepare a worktree and run log without launching Codex. |
| `status ISSUE` | Inspect the recorded run. |
| `finish ISSUE` | Validate the recorded worktree and prepare PR metadata; optionally `--open-pr`. |
| `run ISSUE` | Execute Codex and complete the commit/push/draft-PR flow. |
| `review-agent PR` | Review an existing PR (`review` is an alias). |
| `agent-pipeline ISSUE` | Run the code/review/rework loop. |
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

`agent-watch` polls continuously until interrupted. The default scheduler limit
is five concurrent pipelines. Existing work is tracked in persistent state, and
open PRs awaiting human review remain separate from completed issues.

To execute without automatic commit, push, or PR creation:

```bash
python3 agman.py -C /path/to/project run 123 --no-commit --no-push --no-open-pr
```

This still launches Codex and runs validation commands. To rework an existing PR:

```bash
make code-agent PROJECT=/path/to/project ISSUE=123 REVIEW_DELTA=456
```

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
`APPLY=1`) force-removes eligible worktrees and their run artifacts, so inspect the
preview before applying it.

## Dependency graph utility

The extracted graph utility works offline with exported issue JSON and produces
JSON, Mermaid, or Graphviz DOT. It recognizes `Depends on #N` and `Blocks #N` and
reports cycles:

```bash
python3 scripts/issue_dependency_graph.py scripts/sample_issue_dependencies.json --format mermaid
python3 scripts/issue_dependency_graph.py /path/to/issues.json --format all --output-dir /tmp/issue-graph
```

## Tests and troubleshooting

```bash
make test
# Equivalent without Make:
python3 scripts/run_tests.py
```

The suite uses temporary Git repositories and mocked external services. It does
not require GitHub/Codex authentication or run live agents. It covers the extracted
orchestration behavior and standalone project/configuration handling.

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
