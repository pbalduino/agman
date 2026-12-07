#!/usr/bin/env python3
"""Standalone local orchestration for semi-autonomous agent runs."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import tempfile
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Sequence
from types import SimpleNamespace

if __package__:
    from . import ui_design
else:
    import ui_design


def design_api():
    """Pass the current orchestration functions, including test overrides, to the design workflow."""
    return SimpleNamespace(**globals())


CONFIG_PATH = Path(".github/agent-workflow/validation-commands.json")
STANDALONE_CONFIG_PATH = Path("agman.json")
CONFIG_ENV = "AGMAN_CONFIG"
SHARED_STATE_DIRNAME = "agent-orchestrator"
DEPENDS_ON_PATTERN = re.compile(r"(?im)\bDepends on\s+#(\d+)\b")
REMOTE_REPO_PATTERN = re.compile(
    r"(?:github\.com[:/])(?P<owner>[^/]+)/(?P<repo>[^/.]+?)(?:\.git)?$"
)
ISSUE_PREFIX_PATTERN = re.compile(r"^[A-Z][A-Z0-9 _-]{1,20}:\s*")
FOLLOW_UP_TITLE_PATTERN = re.compile(r"^-\s+Title:\s+(.+)$")
FOLLOW_UP_FIELD_PATTERN = re.compile(r"^(Labels|Depends on|Summary):\s+(.+)$")
ISSUE_URL_NUMBER_PATTERN = re.compile(r"/issues/(\d+)$")
EXECUTION_MODE_PATTERN = re.compile(r"^(repo-mutation|github-mutation)$")
ISSUE_REFERENCE_PATTERN = re.compile(r"(?<![A-Za-z0-9_])#(\d+)\b")
PROMPT_ISSUE_NUMBER_PATTERN = re.compile(
    r"(?im)^\s*You are working on\s+.+\s+issue\s+#(\d+)\.\s*$"
)
PR_CLOSES_PATTERN = re.compile(r"(?im)^\s*-\s+Closes\s+#(\d+)\s*$")
VALIDATION_RESULT_PATTERN = re.compile(
    r"^-\s+`(.+?)`\s+(?:\((passed|failed)\)|(✅|❌))\s*$"
)
DEPENDENCY_RESULT_PATTERN = re.compile(r"^-\s+#(\d+)\s+\(([^)]+)\)\s*$")
COMMIT_MESSAGE_SUFFIX_PATTERN = re.compile(r"\s+\(#\d+\)\s*$")
REVIEW_CYCLE_MAX_PATTERN = re.compile(r"^-\s+Maximum automated review cycles:\s+(\d+)\s*$", re.IGNORECASE)
CHECKLIST_ITEM_PATTERN = re.compile(r"^(?:[-*]|\d+\.)\s+(?:\[[ xX]\]\s+)?(.+)$")
TRANSIENT_GH_ERROR_PATTERN = re.compile(
    r"(i/o timeout|context deadline exceeded|tls handshake timeout|connection reset by peer|temporary failure|eof|dial tcp)",
    re.IGNORECASE,
)

EXECUTION_MODE_REPO_MUTATION = "repo-mutation"
EXECUTION_MODE_GITHUB_MUTATION = "github-mutation"
REVIEW_STATUS_PASS = "pass"
REVIEW_STATUS_FAIL = "fail"
REVIEW_STATUS_FOLLOW_UP = "follow-up"
REVIEW_STATUS_NOT_APPLICABLE = "not-applicable"
REVIEW_OUTCOME_PASS_WITH_FINDINGS = "pass-with-findings"
REVIEW_SEVERITY_CRITICAL = "critical"
REVIEW_SEVERITY_HIGH = "high"
REVIEW_SEVERITY_MEDIUM = "medium"
REVIEW_SEVERITY_LOW = "low"
DEFAULT_MAX_REVIEW_CYCLES = 3
DEFAULT_MAX_PARALLEL_AGENTS = 5
REVIEW_AUTOMATION_STATUS_PENDING = "pending"
REVIEW_AUTOMATION_STATUS_COMPLETED = "completed"
REVIEW_AUTOMATION_STATUS_BLOCKED = "blocked"
REVIEW_ESCALATION_STATUS_NOT_REQUIRED = "not-required"
REVIEW_ESCALATION_STATUS_HUMAN_REQUIRED = "human-review-required"
REVIEW_CYCLE_ESCALATION_REASON_MAX_CYCLES = "max-review-cycles"
NEEDS_HUMAN_REVIEW_LABEL = "needs-human-review"
MAX_REVIEW_CYCLES_LABEL = "max-review-cycles"
HUMAN_REVIEW_TITLE_PREFIX = "[HUMAN REVIEW REQUIRED] "
MAX_REVIEW_CYCLES_ENV = "AGENT_ORCHESTRATOR_MAX_REVIEW_CYCLES"
MAX_PARALLEL_AGENTS_ENV = "AGENT_ORCHESTRATOR_MAX_PARALLEL_AGENTS"
ISSUE_NORMALIZER_COMMENT_TAG = "<!-- agent-orchestrator:issue-normalizer -->"
ISSUE_NORMALIZER_VERSION = 1
ISSUE_NORMALIZER_DEFAULT_LABEL = "agent-ready"
NORMALIZED_ISSUE_SOURCE_HEADING = "## Original Human Issue"
SCOPE_ALLOWED_PATHS = {
    "tools": [".github/**", "docs/**", "scripts/**", "README.md", "Makefile"],
    "backend": ["backend/**", "docs/**"],
    "web": ["web/**", "docs/**"],
    "mobile": ["mobile/**", "docs/**"],
    "infrastructure": ["infrastructure/**", "docs/**"],
    "docs": ["docs/**", "README.md"],
    "contracts": ["contracts/**", "docs/**"],
}
SCOPE_FORBIDDEN_CANDIDATES = [
    ".github/**",
    "backend/**",
    "web/**",
    "mobile/**",
    "infrastructure/**",
    "contracts/**",
    "scripts/**",
]
COMMIT_SUMMARY_VERB_MAP = [
    ("clean up", "Cleaned up"),
    ("set up", "Set up"),
    ("follow up", "Followed up"),
    ("add", "Added"),
    ("implement", "Implemented"),
    ("fix", "Fixed"),
    ("update", "Updated"),
    ("create", "Created"),
    ("normalize", "Normalized"),
    ("refactor", "Refactored"),
    ("improve", "Improved"),
    ("remove", "Removed"),
    ("support", "Supported"),
    ("enable", "Enabled"),
    ("disable", "Disabled"),
    ("migrate", "Migrated"),
    ("document", "Documented"),
]
SCHEDULER_LOCK_FILENAME = "scheduler.lock"
GH_FETCH_MAX_ATTEMPTS = 3
GH_FETCH_RETRY_DELAY_SECONDS = 2
PIPELINE_NAME = "agent-pipeline"
PIPELINE_STAGE_CODE_AGENT = "code-agent"
PIPELINE_STAGE_REVIEW_AGENT = "review-agent"
PIPELINE_STAGE_STATUS_PENDING = "pending"
PIPELINE_STAGE_STATUS_COMPLETED = "completed"
PIPELINE_STAGE_STATUS_REWORK_REQUIRED = "rework-required"
PIPELINE_STAGE_STATUS_FAILED = "failed"
PIPELINE_STAGE_STATUS_SKIPPED = "skipped"
ISSUE_STATE_READY = "READY"
ISSUE_STATE_BLOCKED = "BLOCKED"
ISSUE_STATE_RUNNING = "RUNNING"
ISSUE_STATE_WAITING_REVIEW = "WAITING_REVIEW"
ISSUE_STATE_REWORK = "REWORK"
ISSUE_STATE_COMPLETED = "COMPLETED"
ISSUE_STATE_FAILED = "FAILED"
ISSUE_STATE_ESCALATED = "ESCALATED"
PR_REVIEW_THREADS_QUERY = """\
query(
  $owner: String!,
  $repo: String!,
  $number: Int!,
  $cursor: String
) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      reviewThreads(first: 100, after: $cursor) {
        pageInfo {
          hasNextPage
          endCursor
        }
        nodes {
          isResolved
          isOutdated
          comments(first: 100) {
            nodes {
              id
              databaseId
            }
          }
        }
      }
    }
  }
}
"""


class OrchestratorError(RuntimeError):
    """Raised for expected workflow failures."""


@dataclass
class IssueContext:
    number: int
    title: str
    body: str
    url: str
    state: str
    labels: list[str]


@dataclass
class WorktreeInfo:
    path: Path
    branch: str | None


@dataclass
class StartOptions:
    issue_number: int
    repo: str | None
    base_branch: str
    worktree_root: str | None
    no_worktree: bool
    validation_commands: list[str]
    create_follow_up_issues: bool


@dataclass
class PullRequestContext:
    number: int
    title: str
    body: str
    url: str
    base_branch: str
    head_branch: str
    head_sha: str
    is_draft: bool
    labels: list[str] = field(default_factory=list)


@dataclass
class IssueNormalization:
    issue_number: int
    source_body: str
    normalized_body: str | None
    execution_mode: str
    commit_summary: str | None
    allowed_paths: list[str]
    forbidden_paths: list[str]
    expected_output: list[str]
    acceptance_criteria: list[str]
    ambiguities: list[str]

    @property
    def successful(self) -> bool:
        return not self.ambiguities and self.normalized_body is not None


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def configured_max_review_cycles() -> int:
    raw_value = os.environ.get(MAX_REVIEW_CYCLES_ENV, "").strip()
    if not raw_value:
        return load_validation_config().get("max_iterations", DEFAULT_MAX_REVIEW_CYCLES)
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise OrchestratorError(
            f"`{MAX_REVIEW_CYCLES_ENV}` must be an integer greater than zero."
        ) from exc
    if value <= 0:
        raise OrchestratorError(
            f"`{MAX_REVIEW_CYCLES_ENV}` must be an integer greater than zero."
        )
    return value


def configured_max_parallel_agents() -> int:
    raw_value = os.environ.get(MAX_PARALLEL_AGENTS_ENV, "").strip()
    if not raw_value:
        return DEFAULT_MAX_PARALLEL_AGENTS
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise OrchestratorError(
            f"`{MAX_PARALLEL_AGENTS_ENV}` must be an integer greater than zero."
        ) from exc
    if value <= 0:
        raise OrchestratorError(
            f"`{MAX_PARALLEL_AGENTS_ENV}` must be an integer greater than zero."
        )
    return value


def run_command(
    args: list[str],
    *,
    capture_output: bool = True,
    check: bool = True,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        text=True,
        capture_output=capture_output,
        check=check,
    )


def run_shell_command(command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        text=True,
        shell=True,
        capture_output=True,
        check=False,
    )


def is_transient_gh_error(message: str) -> bool:
    return bool(TRANSIENT_GH_ERROR_PATTERN.search(message or ""))


def run_gh_read_command(
    args: list[str],
    *,
    attempts: int = GH_FETCH_MAX_ATTEMPTS,
    delay_seconds: int = GH_FETCH_RETRY_DELAY_SECONDS,
) -> subprocess.CompletedProcess[str]:
    last_error: subprocess.CalledProcessError | None = None

    for attempt in range(1, max(attempts, 1) + 1):
        try:
            return run_command(args)
        except subprocess.CalledProcessError as exc:
            combined_output = "\n".join(
                value for value in [exc.stdout or "", exc.stderr or ""] if value
            ).strip()
            if not is_transient_gh_error(combined_output) or attempt >= attempts:
                raise
            last_error = exc
            time.sleep(delay_seconds)

    if last_error is not None:
        raise last_error
    raise OrchestratorError("GitHub read command failed without an actionable error.")


def git_output(*args: str, cwd: Path | None = None) -> str:
    return run_command(["git", *args], cwd=cwd).stdout.strip()


def resolve_git_path(raw_path: str, cwd: Path | None = None) -> Path:
    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        return candidate
    base = cwd or Path.cwd()
    return (base / candidate).resolve()


def repo_root() -> Path:
    return resolve_git_path(git_output("rev-parse", "--show-toplevel"))


def git_common_dir() -> Path:
    return resolve_git_path(git_output("rev-parse", "--git-common-dir"))


def shared_state_dir() -> Path:
    override = os.environ.get("AGENT_ORCHESTRATOR_STATE_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return git_common_dir() / SHARED_STATE_DIRNAME


def current_branch() -> str:
    return git_output("branch", "--show-current")


def ensure_gh_available() -> None:
    try:
        run_command(["gh", "--version"])
    except FileNotFoundError as exc:
        raise OrchestratorError("GitHub CLI `gh` is required for this workflow.") from exc


def ensure_codex_available() -> None:
    try:
        run_command(["codex", "--version"])
    except FileNotFoundError as exc:
        raise OrchestratorError("Codex CLI `codex` is required for non-interactive execution.") from exc


def resolve_repo(repo: str | None) -> str:
    if repo:
        return repo

    remote = git_output("remote", "get-url", "origin")
    match = REMOTE_REPO_PATTERN.search(remote)
    if not match:
        raise OrchestratorError(
            "Could not infer GitHub repository from `git remote get-url origin`."
        )
    return f"{match.group('owner')}/{match.group('repo')}"


def gh_issue_json(repo: str, issue_number: int) -> dict[str, Any]:
    payload = json.loads(
        run_gh_read_command(["gh", "api", f"repos/{repo}/issues/{issue_number}"]).stdout
    )
    return {
        "number": payload.get("number"),
        "title": payload.get("title"),
        "body": payload.get("body"),
        "url": payload.get("html_url") or payload.get("url"),
        "state": payload.get("state"),
        "labels": payload.get("labels") or [],
    }


def gh_issue_list_json(repo: str, limit: int, labels: list[str]) -> list[dict[str, Any]]:
    command = [
        "gh",
        "issue",
        "list",
        "--repo",
        repo,
        "--state",
        "open",
        "--limit",
        str(limit),
        "--json",
        "number,title,body,url,state,labels",
    ]
    for label in labels:
        command.extend(["--label", label])
    output = run_gh_read_command(command).stdout
    return json.loads(output)


def parse_issue(issue_json: dict[str, Any]) -> IssueContext:
    if "number" not in issue_json:
        raise OrchestratorError("GitHub issue payload was missing required field `number`.")

    return IssueContext(
        number=int(issue_json["number"]),
        title=str(issue_json.get("title") or f"Issue #{issue_json['number']}"),
        body=issue_json.get("body") or "",
        url=str(issue_json.get("url") or ""),
        state=str(issue_json.get("state") or "UNKNOWN"),
        labels=normalize_issue_labels(issue_json.get("labels", [])),
    )


def normalize_issue_labels(raw_labels: Any) -> list[str]:
    labels: list[str] = []
    for label in raw_labels or []:
        if isinstance(label, dict):
            name = label.get("name")
        else:
            name = label
        if name:
            labels.append(str(name))
    return labels


def gh_pr_json(repo: str, pr_number: int) -> dict[str, Any]:
    pull_payload = json.loads(
        run_gh_read_command(["gh", "api", f"repos/{repo}/pulls/{pr_number}"]).stdout
    )
    issue_payload = json.loads(
        run_gh_read_command(["gh", "api", f"repos/{repo}/issues/{pr_number}"]).stdout
    )
    return {
        "number": pull_payload.get("number"),
        "title": issue_payload.get("title") or pull_payload.get("title"),
        "body": issue_payload.get("body") or pull_payload.get("body"),
        "url": issue_payload.get("html_url") or pull_payload.get("html_url") or pull_payload.get("url"),
        "baseRefName": ((pull_payload.get("base") or {}).get("ref")),
        "headRefName": ((pull_payload.get("head") or {}).get("ref")),
        "headRefOid": ((pull_payload.get("head") or {}).get("sha")),
        "isDraft": bool(pull_payload.get("draft")),
        "labels": issue_payload.get("labels") or [],
    }


def gh_pr_changed_files(repo: str, pr_number: int) -> list[str]:
    output = run_gh_read_command(
        [
            "gh",
            "pr",
            "diff",
            str(pr_number),
            "--repo",
            repo,
            "--name-only",
        ]
    ).stdout
    return sorted(line.strip() for line in output.splitlines() if line.strip())


def gh_pr_review_comments(repo: str, pr_number: int) -> list[dict[str, Any]]:
    output = run_gh_read_command(
        [
            "gh",
            "api",
            "--paginate",
            "--slurp",
            f"repos/{repo}/pulls/{pr_number}/comments?per_page=100",
        ]
    ).stdout
    payload = json.loads(output or "[]")
    if not isinstance(payload, list):
        return []

    comments: list[dict[str, Any]] = []
    for page in payload:
        if isinstance(page, list):
            comments.extend(item for item in page if isinstance(item, dict))
        elif isinstance(page, dict):
            comments.append(page)
    return comments


def split_repo_full_name(repo: str) -> tuple[str, str]:
    parts = repo.split("/", 1)
    if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
        raise OrchestratorError(
            f"Repository `{repo}` must use the `owner/name` format."
        )
    return parts[0].strip(), parts[1].strip()


def gh_graphql_json(query: str, fields: dict[str, Any]) -> dict[str, Any]:
    command = ["gh", "api", "graphql", "-f", f"query={query}"]
    for key, value in fields.items():
        if value is None:
            continue
        command.extend(["-F", f"{key}={value}"])
    output = run_command(command).stdout
    return json.loads(output or "{}")


def gh_pr_review_threads(repo: str, pr_number: int) -> list[dict[str, Any]]:
    owner, repo_name = split_repo_full_name(repo)
    cursor: str | None = None
    threads: list[dict[str, Any]] = []

    while True:
        payload = gh_graphql_json(
            PR_REVIEW_THREADS_QUERY,
            {
                "owner": owner,
                "repo": repo_name,
                "number": pr_number,
                "cursor": cursor,
            },
        )
        if payload.get("errors"):
            raise OrchestratorError(
                "GitHub GraphQL returned errors while fetching PR review threads."
            )

        pull_request = (
            ((payload.get("data") or {}).get("repository") or {}).get("pullRequest") or {}
        )
        review_threads = pull_request.get("reviewThreads") or {}
        nodes = review_threads.get("nodes") or []
        if isinstance(nodes, list):
            threads.extend(node for node in nodes if isinstance(node, dict))

        page_info = review_threads.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            break
        cursor = str(page_info.get("endCursor") or "").strip() or None
        if cursor is None:
            break

    return threads


def parse_pull_request(pr_json: dict[str, Any]) -> PullRequestContext:
    if "number" not in pr_json:
        raise OrchestratorError("GitHub PR payload was missing required field `number`.")

    labels: list[str] = []
    for label in pr_json.get("labels", []):
        if isinstance(label, dict):
            name = label.get("name")
            if name:
                labels.append(str(name))

    return PullRequestContext(
        number=int(pr_json["number"]),
        title=str(pr_json.get("title") or f"PR #{pr_json['number']}"),
        body=pr_json.get("body") or "",
        url=str(pr_json.get("url") or ""),
        base_branch=str(pr_json.get("baseRefName") or "main"),
        head_branch=str(pr_json.get("headRefName") or ""),
        head_sha=str(pr_json.get("headRefOid") or ""),
        is_draft=bool(pr_json.get("isDraft")),
        labels=labels,
    )


def build_no_executable_issues_message(rows: list[dict[str, Any]], labels: list[str]) -> str:
    label_summary = ", ".join(labels) if labels else "(none)"
    if not rows:
        return (
            "No executable issues were found. No open issues matched the current selector "
            f"labels: {label_summary}. Next steps: confirm the repository has open issues "
            "with those labels, increase `--limit` if needed, or pass different `--label` values."
        )

    return (
        "No executable issues were found. Matching issues were returned, but each one is still "
        "blocked by open dependencies. Next steps: close the blocking dependency issues listed "
        "above, or confirm the issue bodies still use the expected `Depends on #N` format."
    )


def extract_dependencies(body: str) -> list[int]:
    return sorted({int(match) for match in DEPENDS_ON_PATTERN.findall(body)})


def slugify_issue_title(title: str, max_length: int = 48) -> str:
    title = ISSUE_PREFIX_PATTERN.sub("", title).strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", title).strip("-")
    if not slug:
        return "issue"

    words: list[str] = []
    current = ""
    for word in slug.split("-"):
        candidate = word if not current else f"{current}-{word}"
        if len(candidate) > max_length:
            break
        words.append(word)
        current = candidate

    if current:
        return current
    return slug[:max_length].rstrip("-") or "issue"


def build_branch_name(issue: IssueContext) -> str:
    return f"agent/{issue.number}-{slugify_issue_title(issue.title)}"


def issue_branch_prefix(issue_number: int) -> str:
    return f"agent/{issue_number}-"


def branch_belongs_to_issue(branch_name: str | None, issue_number: int) -> bool:
    if not branch_name:
        return False
    return str(branch_name).startswith(issue_branch_prefix(issue_number))


def extract_section_lines(body: str, heading_pattern: str) -> list[str]:
    lines = body.splitlines()
    heading_re = re.compile(heading_pattern, re.IGNORECASE)
    in_section = False
    collected: list[str] = []

    for line in lines:
        if re.match(r"^##+\s+", line):
            if in_section:
                break
            if heading_re.match(line.strip()):
                in_section = True
            continue

        if in_section:
            collected.append(line.rstrip())

    return collected


def extract_validation_commands(body: str) -> list[str]:
    section_lines = extract_section_lines(
        body,
        r"^##+\s+Validation(?: Commands| Results)?\s*$",
    )
    if not section_lines:
        return []

    commands: list[str] = []
    in_fence = False
    for line in section_lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if not stripped:
            continue
        if in_fence:
            commands.append(stripped)
            continue
        bullet_match = re.match(r"^(?:[-*]|\d+\.)\s+`?(.+?)`?$", stripped)
        if bullet_match:
            commands.append(bullet_match.group(1).strip())
    return commands


def extract_preserved_original_issue_body(body: str) -> str | None:
    lines = extract_section_lines(body, rf"^{re.escape(NORMALIZED_ISSUE_SOURCE_HEADING)}\s*$")
    if not lines:
        return None

    in_fence = False
    preserved: list[str] = []
    for line in lines:
        stripped = line.rstrip()
        if stripped.startswith("```"):
            if not in_fence:
                in_fence = True
                continue
            break
        if in_fence:
            preserved.append(line)

    preserved_body = "\n".join(preserved).strip()
    return preserved_body or None


def source_issue_body(body: str) -> str:
    preserved = extract_preserved_original_issue_body(body)
    return preserved if preserved is not None else body.strip()


def extract_checklist_section(body: str, heading_pattern: str) -> list[str]:
    values: list[str] = []
    for raw_line in extract_section_lines(body, heading_pattern):
        stripped = raw_line.strip()
        if not stripped:
            continue
        match = CHECKLIST_ITEM_PATTERN.match(stripped)
        if match is None:
            continue
        value = match.group(1).strip()
        if value:
            values.append(value)
    return values


def extract_acceptance_criteria_items(body: str) -> list[str]:
    return extract_checklist_section(body, r"^##+\s+Acceptance Criteria\s*$")


def extract_summary_lines(body: str) -> list[str]:
    section_lines = extract_section_lines(body, r"^##+\s+Summary\s*$")
    if section_lines:
        candidates = section_lines
    else:
        candidates = body.splitlines()

    lines: list[str] = []
    for raw_line in candidates:
        stripped = raw_line.strip()
        if not stripped:
            if lines:
                break
            continue
        if stripped.startswith("```"):
            continue
        if re.match(r"^##+\s+", stripped):
            if lines:
                break
            continue
        if CHECKLIST_ITEM_PATTERN.match(stripped):
            continue
        lines.append(stripped)
    return lines


def normalized_issue_title_summary(issue: IssueContext) -> str:
    return ISSUE_PREFIX_PATTERN.sub("", issue.title).strip()


def infer_commit_summary_from_title(issue: IssueContext) -> str | None:
    summary = normalized_issue_title_summary(issue)
    if not summary:
        return None

    lowered = summary.lower()
    for infinitive, past_tense in COMMIT_SUMMARY_VERB_MAP:
        if lowered == infinitive:
            return past_tense
        prefix = f"{infinitive} "
        if lowered.startswith(prefix):
            return f"{past_tense} {summary[len(prefix):].strip()}".strip()

    first_word = summary.split(" ", 1)[0]
    if first_word.lower().endswith("ed"):
        return summary
    return None


def scope_tokens_for_issue(issue: IssueContext) -> list[str]:
    tokens: list[str] = []
    title_prefix = issue.title.split(":", 1)[0].strip().lower() if ":" in issue.title else ""
    if title_prefix:
        tokens.append(title_prefix)
    tokens.extend(label.strip().lower() for label in issue.labels if label.strip())
    return tokens


def infer_scope_paths(issue: IssueContext) -> tuple[list[str], list[str], list[str]]:
    if ui_design.LABEL in issue.labels:
        return [f"{ui_design.output_directory(design_api(), issue)}/**"], [], []
    config = load_validation_config()
    scope_paths = config.get("scope_allowed_paths", SCOPE_ALLOWED_PATHS)
    forbidden_candidates = config.get("scope_forbidden_candidates", SCOPE_FORBIDDEN_CANDIDATES)
    allowed: list[str] = []
    used_tokens: list[str] = []
    for token in scope_tokens_for_issue(issue):
        paths = scope_paths.get(token)
        if not paths:
            continue
        used_tokens.append(token)
        for path_value in paths:
            if path_value not in allowed:
                allowed.append(path_value)

    if not allowed:
        return [], [], [
            "No deterministic path scope could be inferred from the issue title prefix or labels."
        ]

    forbidden = [
        candidate
        for candidate in forbidden_candidates
        if candidate not in allowed
    ]
    return allowed, forbidden, []


def build_normalized_execution_prompt(
    issue: IssueContext,
    summary_lines: list[str],
    acceptance_criteria: list[str],
    allowed_paths: list[str],
) -> str:
    prompt_lines = [
        f"Implement issue #{issue.number} using the preserved original issue content below as the source of truth.",
        f"Keep changes within: {', '.join(f'`{path}`' for path in allowed_paths)}.",
    ]
    if summary_lines:
        prompt_lines.append(f"Primary objective: {summary_lines[0]}")
    if acceptance_criteria:
        prompt_lines.append("Satisfy every acceptance criterion in the normalized task contract.")
    prompt_lines.append(
        "If the preserved original issue content is operationally ambiguous, stop and surface the ambiguity instead of broadening scope."
    )
    return "\n".join(prompt_lines)


def build_normalized_issue_body(
    issue: IssueContext,
    *,
    source_body: str,
    commit_summary: str,
    execution_mode: str,
    allowed_paths: list[str],
    forbidden_paths: list[str],
    expected_output: list[str],
    acceptance_criteria: list[str],
) -> str:
    summary_lines = extract_summary_lines(source_body)
    expected_lines = [f"- {value}" for value in expected_output] if expected_output else ["- none recorded"]
    acceptance_lines = [f"- {value}" for value in acceptance_criteria] if acceptance_criteria else ["- none recorded"]
    allowed_lines = [f"- `{value}`" for value in allowed_paths] if allowed_paths else ["- none recorded"]
    forbidden_lines = [f"- `{value}`" for value in forbidden_paths] if forbidden_paths else ["- none recorded"]
    prompt = build_normalized_execution_prompt(issue, summary_lines, acceptance_criteria, allowed_paths)
    source_lines = source_body.splitlines() if source_body else []

    return "\n".join(
        [
            "## Normalization Metadata",
            f"- Contract version: `{ISSUE_NORMALIZER_VERSION}`",
            "- Status: `agent-ready`",
            "- This issue body was normalized deterministically for the orchestration pipeline.",
            "",
            "## Execution Mode",
            "",
            execution_mode,
            "",
            "## Agent Task Contract",
            f"Commit summary: {commit_summary}",
            "",
            "Allowed paths:",
            *allowed_lines,
            "",
            "Forbidden paths:",
            *forbidden_lines,
            "",
            "Expected output:",
            *expected_lines,
            "",
            "Acceptance criteria:",
            *acceptance_lines,
            "",
            "## Agent Execution Prompt",
            prompt,
            "",
            NORMALIZED_ISSUE_SOURCE_HEADING,
            "```md",
            *source_lines,
            "```",
            "",
        ]
    ).strip() + "\n"


def normalize_issue_for_execution(issue: IssueContext) -> IssueNormalization:
    source_body = source_issue_body(issue.body)
    ambiguities: list[str] = []
    acceptance_criteria = extract_acceptance_criteria_items(source_body)
    if not acceptance_criteria:
        ambiguities.append(
            "Normalization requires at least one bullet or checklist item in `## Acceptance Criteria`."
        )

    commit_summary = extract_contract_value(issue.body, "Commit summary")
    if commit_summary is None:
        commit_summary = infer_commit_summary_from_title(issue)
    if commit_summary is None:
        ambiguities.append(
            "Normalization could not derive a deterministic past-tense commit summary from the issue title."
        )

    allowed_paths, forbidden_paths, scope_ambiguities = infer_scope_paths(issue)
    ambiguities.extend(scope_ambiguities)

    summary_lines = extract_summary_lines(source_body)
    expected_output = summary_lines[:1] if summary_lines else []
    if not expected_output:
        expected_output = [normalized_issue_title_summary(issue)] if normalized_issue_title_summary(issue) else []
    if not expected_output:
        ambiguities.append("Normalization could not derive deterministic expected output from the issue body.")

    normalized_body = None
    if not ambiguities and commit_summary is not None:
        normalized_body = build_normalized_issue_body(
            issue,
            source_body=source_body,
            commit_summary=commit_summary,
            execution_mode=EXECUTION_MODE_REPO_MUTATION,
            allowed_paths=allowed_paths,
            forbidden_paths=forbidden_paths,
            expected_output=expected_output,
            acceptance_criteria=acceptance_criteria,
        )

    return IssueNormalization(
        issue_number=issue.number,
        source_body=source_body,
        normalized_body=normalized_body,
        execution_mode=EXECUTION_MODE_REPO_MUTATION,
        commit_summary=commit_summary,
        allowed_paths=allowed_paths,
        forbidden_paths=forbidden_paths,
        expected_output=expected_output,
        acceptance_criteria=acceptance_criteria,
        ambiguities=ambiguities,
    )


def extract_prompt(body: str) -> str:
    lines = extract_section_lines(body, r"^##+\s+Agent Execution Prompt\s*$")
    prompt = "\n".join(lines).strip()
    if not prompt:
        raise OrchestratorError("Issue body is missing a non-empty `## Agent Execution Prompt` section.")
    return prompt


def extract_prompt_issue_number(prompt: str) -> int | None:
    match = PROMPT_ISSUE_NUMBER_PATTERN.search(prompt)
    if not match:
        return None
    return int(match.group(1))


def validate_issue_prompt(issue: IssueContext, prompt: str) -> None:
    prompt_issue_number = extract_prompt_issue_number(prompt)
    if prompt_issue_number is None:
        return
    if prompt_issue_number != issue.number:
        raise OrchestratorError(
            "Agent Execution Prompt references a different issue number "
            f"(found #{prompt_issue_number}, expected #{issue.number})."
        )


def extract_execution_mode(body: str) -> str:
    lines = extract_section_lines(body, r"^##+\s+Execution Mode\s*$")
    for line in lines:
        value = line.strip().lower()
        if not value:
            continue
        if EXECUTION_MODE_PATTERN.fullmatch(value):
            return value
        raise OrchestratorError(
            "Execution Mode must be `repo-mutation` or `github-mutation`."
        )
    return EXECUTION_MODE_REPO_MUTATION


def extract_contract_block(body: str, label: str) -> list[str]:
    section_lines = extract_section_lines(body, rf"^##+\s+Agent Task Contract\s*$")
    return extract_labeled_block(section_lines, label)


def extract_labeled_block(section_lines: list[str], label: str) -> list[str]:
    if not section_lines:
        return []

    active = False
    values: list[str] = []
    for raw_line in section_lines:
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.lower() == f"{label.lower()}:":
            active = True
            continue
        if active:
            if re.match(r"^[A-Za-z].*:$", stripped):
                active = False
                continue
            bullet_match = re.match(r"^-\s+(.+)$", stripped)
            if bullet_match:
                values.append(bullet_match.group(1).strip())
    return values


def extract_contract_value(body: str, label: str) -> str | None:
    section_lines = extract_section_lines(body, rf"^##+\s+Agent Task Contract\s*$")
    if not section_lines:
        return None

    field_pattern = re.compile(rf"^{re.escape(label)}:\s+(.+)$", re.IGNORECASE)
    for raw_line in section_lines:
        stripped = raw_line.strip()
        if not stripped:
            continue
        match = field_pattern.match(stripped)
        if match:
            value = match.group(1).strip()
            return value or None
    return None


def extract_path_block(body: str, label: str) -> list[str]:
    for heading_pattern in (
        r"^##+\s+Scope Guardrails\s*$",
        r"^##+\s+Agent Task Contract\s*$",
    ):
        values = extract_labeled_block(extract_section_lines(body, heading_pattern), label)
        if values:
            normalized_values: list[str] = []
            for value in values:
                normalized = strip_inline_code_fence(value)
                if normalized and not is_none_recorded_value(normalized):
                    normalized_values.append(normalized)
            return normalized_values
    return []


def strip_inline_code_fence(value: str) -> str:
    stripped = value.strip()
    if len(stripped) >= 2 and stripped.startswith("`") and stripped.endswith("`"):
        return stripped[1:-1].strip()
    return stripped


def is_none_recorded_value(value: str) -> bool:
    normalized = value.strip().rstrip(".").lower()
    return normalized in {"none", "none recorded"}


def resolve_commit_summary(issue: IssueContext) -> str:
    explicit_summary = extract_contract_value(issue.body, "Commit summary")
    summary = explicit_summary if explicit_summary else ISSUE_PREFIX_PATTERN.sub("", issue.title).strip()
    summary = ISSUE_PREFIX_PATTERN.sub("", summary).strip()
    summary = COMMIT_MESSAGE_SUFFIX_PATTERN.sub("", summary).strip()
    if not summary:
        raise OrchestratorError(
            f"Issue #{issue.number} is missing a usable commit summary. "
            "Set `Commit summary:` in `## Agent Task Contract` or provide a non-empty issue title."
        )
    return summary


def validate_agent_ready_issue(issue: IssueContext) -> None:
    extract_prompt(issue.body)
    resolve_commit_summary(issue)
    acceptance_criteria = extract_contract_block(issue.body, "Acceptance criteria")
    if not acceptance_criteria:
        raise OrchestratorError(
            "Agent-ready issues must declare at least one `Acceptance criteria:` bullet in `## Agent Task Contract`."
        )


def validate_code_agent_issue(issue: IssueContext) -> None:
    if "ui-design" in issue.labels:
        raise OrchestratorError(
            f"Issue #{issue.number} is labeled `ui-design` and must be handled by the design agent instead of `code-agent`."
        )


def extract_referenced_issue_numbers(body: str) -> list[int]:
    referenced = {int(match) for match in ISSUE_REFERENCE_PATTERN.findall(body)}
    referenced.update(int(match) for match in ISSUE_URL_NUMBER_PATTERN.findall(body))
    return sorted(referenced)


def parse_follow_up_issues(body: str) -> list[dict[str, Any]]:
    section_lines = extract_section_lines(body, r"^##+\s+Follow-up Issues\s*$")
    if not section_lines:
        return []

    non_empty = [line.strip() for line in section_lines if line.strip()]
    if not non_empty:
        return []
    if len(non_empty) == 1 and non_empty[0].rstrip(".").lower() == "none":
        return []

    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    def finalize(entry: dict[str, Any] | None) -> None:
        if entry is None:
            return
        if not entry.get("summary"):
            raise OrchestratorError(
                f"Follow-up issue `{entry.get('title') or '(missing title)'}` is missing a `Summary:` line."
            )
        entries.append(entry)

    for raw_line in section_lines:
        stripped = raw_line.strip()
        if not stripped:
            continue

        title_match = FOLLOW_UP_TITLE_PATTERN.match(stripped)
        if title_match:
            finalize(current)
            current = {
                "title": title_match.group(1).strip(),
                "labels": [],
                "depends_on": None,
                "summary": "",
            }
            continue

        field_match = FOLLOW_UP_FIELD_PATTERN.match(stripped)
        if field_match is None or current is None:
            raise OrchestratorError(
                "Follow-up Issues section must use the structured format with `- Title:` entries "
                "followed by optional `Labels:`, `Depends on:`, and required `Summary:` lines."
            )

        field_name, field_value = field_match.groups()
        value = field_value.strip()
        if field_name == "Labels":
            current["labels"] = [label.strip() for label in value.split(",") if label.strip()]
        elif field_name == "Depends on":
            dependency_match = re.fullmatch(r"#(\d+)", value)
            if dependency_match is None:
                raise OrchestratorError(
                    f"Follow-up issue `{current['title']}` must use `Depends on: #<issue-number>`."
                )
            current["depends_on"] = int(dependency_match.group(1))
        elif field_name == "Summary":
            current["summary"] = value

    finalize(current)
    return entries


def render_follow_up_issues(entries: list[dict[str, Any]]) -> list[str]:
    if not entries:
        return ["None."]

    lines: list[str] = []
    for entry in entries:
        lines.append(f"- Title: {entry['title']}")
        labels = entry.get("labels") or []
        if labels:
            lines.append(f"  Labels: {', '.join(labels)}")
        depends_on = entry.get("depends_on")
        if depends_on is not None:
            lines.append(f"  Depends on: #{depends_on}")
        lines.append(f"  Summary: {entry['summary']}")
    return lines


def extract_changed_files_from_pr_body(body: str) -> list[str]:
    lines = extract_section_lines(body, r"^##+\s+Changed Files\s*$")
    files: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped == "- No tracked changes yet.":
            continue
        bullet_match = re.match(r"^-\s+`(.+?)`\s*$", stripped)
        if bullet_match:
            files.append(bullet_match.group(1))
    return files


def extract_validation_results_from_pr_body(body: str) -> list[dict[str, Any]]:
    lines = extract_section_lines(
        body,
        r"^##+\s+Validation(?: Results)?\s*$",
    )
    results: list[dict[str, Any]] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped == "- No validation commands were recorded.":
            continue
        match = VALIDATION_RESULT_PATTERN.match(stripped)
        if match is None:
            continue
        command, status, passed_icon = match.groups()
        results.append({"command": command, "passed": status == "passed" or passed_icon == "✅"})
    return results


def extract_dependency_results_from_pr_body(body: str) -> list[dict[str, Any]]:
    lines = extract_section_lines(body, r"^##+\s+Dependency Check\s*$")
    dependencies: list[dict[str, Any]] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped == "- None":
            continue
        match = DEPENDENCY_RESULT_PATTERN.match(stripped)
        if match is None:
            continue
        issue_number, state = match.groups()
        dependencies.append({"issue": int(issue_number), "state": state.strip()})
    return dependencies


def extract_source_issue_number_from_pr_body(body: str) -> int | None:
    match = PR_CLOSES_PATTERN.search(body)
    if match is None:
        return None
    return int(match.group(1))


def format_review_evidence(items: list[str]) -> str:
    return "; ".join(item for item in items if item).strip() or "No evidence recorded."


def review_entry(
    name: str,
    status: str,
    rule: str,
    evidence_items: list[str],
    next_action: str,
) -> dict[str, Any]:
    return {
        "name": name,
        "status": status,
        "rule": rule,
        "evidence": format_review_evidence(evidence_items),
        "next_action": next_action,
        "findings": [],
    }


def review_finding(
    *,
    check: str,
    severity: str,
    summary: str,
    details: list[str],
    blocking: bool,
) -> dict[str, Any]:
    return {
        "check": check,
        "severity": severity,
        "summary": summary,
        "details": format_review_evidence(details),
        "blocking": blocking,
    }


def attach_review_findings(
    entry: dict[str, Any],
    findings: list[dict[str, Any]],
) -> dict[str, Any]:
    entry["findings"] = findings
    return entry


def collect_review_findings(checklist: list[dict[str, Any]]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for item in checklist:
        for finding in item.get("findings") or []:
            findings.append(finding)
    return findings


def load_validation_config() -> dict[str, Any]:
    override = os.environ.get(CONFIG_ENV, "").strip()
    config_path = Path(override).expanduser() if override else (
        STANDALONE_CONFIG_PATH if STANDALONE_CONFIG_PATH.exists() else CONFIG_PATH
    )
    if not config_path.exists() and not override:
        return {"default": [], "path_rules": []}
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise OrchestratorError(
            f"Could not read configuration {config_path}: {exc}"
        ) from exc
    if not isinstance(config, dict):
        raise OrchestratorError(f"Configuration must be a JSON object: {config_path}")
    max_iterations = config.get("max_iterations", DEFAULT_MAX_REVIEW_CYCLES)
    if type(max_iterations) is not int or max_iterations <= 0:
        raise OrchestratorError("Configuration `max_iterations` must be an integer greater than zero.")
    design_config = config.get("ui_design", {})
    if not isinstance(design_config, dict):
        raise OrchestratorError("Configuration `ui_design` must be an object.")
    output_root = design_config.get("output_root", "docs/mockups")
    if (not isinstance(output_root, str) or not output_root.strip()
            or PurePosixPath(output_root).is_absolute()
            or any(part in {"..", ".git"} for part in PurePosixPath(output_root).parts)
            or any(char in output_root for char in "*?[]\\") or output_root == "."):
        raise OrchestratorError("`ui_design.output_root` must be a relative directory inside the project.")
    if "model" in design_config and (not isinstance(design_config["model"], str) or not design_config["model"].strip()):
        raise OrchestratorError("`ui_design.model` must be a nonempty string.")

    def string_list(value: Any) -> bool:
        return isinstance(value, list) and all(isinstance(item, str) and item.strip() for item in value)

    if not string_list(config.get("default", [])):
        raise OrchestratorError("Configuration `default` must be a list of nonempty commands.")
    rules = config.get("path_rules", [])
    if not isinstance(rules, list) or any(
        not isinstance(rule, dict)
        or not string_list(rule.get("matches_any", []))
        or not string_list(rule.get("commands", []))
        for rule in rules
    ):
        raise OrchestratorError("Configuration `path_rules` must contain matches_any and commands lists.")
    scopes = config.get("scope_allowed_paths", {})
    if not isinstance(scopes, dict) or any(
        not key.strip() or not string_list(paths) or not paths
        for key, paths in scopes.items()
    ):
        raise OrchestratorError("Configuration `scope_allowed_paths` must map labels to nonempty path lists.")
    if not string_list(config.get("scope_forbidden_candidates", [])):
        raise OrchestratorError("Configuration `scope_forbidden_candidates` must be a list of paths.")
    return config


def normalize_posix_path(value: str) -> str:
    normalized = PurePosixPath(value).as_posix()
    if normalized == ".":
        return ""
    return normalized.lstrip("./")


def path_matches_pattern(path_value: str, pattern: str) -> bool:
    normalized_path = normalize_posix_path(path_value)
    normalized_pattern = normalize_posix_path(pattern)

    if normalized_pattern.endswith("/**"):
        prefix = normalized_pattern[:-3].rstrip("/")
        return bool(prefix) and normalized_path.startswith(f"{prefix}/")

    pure_path = PurePosixPath(normalized_path)
    return pure_path.match(normalized_pattern)


def path_matches_any(path_value: str, patterns: list[str]) -> bool:
    return any(path_matches_pattern(path_value, pattern) for pattern in patterns)


def collect_path_violations(
    changed_files: list[str],
    allowed_paths: list[str],
    forbidden_paths: list[str],
) -> list[str]:
    violations: list[str] = []

    for path_value in changed_files:
        if forbidden_paths and path_matches_any(path_value, forbidden_paths):
            violations.append(f"{path_value} matched forbidden paths")
            continue
        if allowed_paths and not path_matches_any(path_value, allowed_paths):
            violations.append(f"{path_value} was outside allowed paths")

    return violations


def path_match_self_check_cases() -> list[dict[str, Any]]:
    return [
        {
            "path": "backend/internal/domain/role.go",
            "pattern": "backend/**",
            "expected": True,
        },
        {
            "path": "contracts/auth.yaml",
            "pattern": "contracts/**",
            "expected": True,
        },
        {
            "path": ".github/scripts/agent_orchestrator.py",
            "pattern": ".github/scripts/**",
            "expected": True,
        },
        {
            "path": "docs/AGENT_ORCHESTRATION_WORKFLOW.md",
            "pattern": "docs/**",
            "expected": True,
        },
        {
            "path": "backend/internal/domain/role.go",
            "pattern": "docs/**",
            "expected": False,
        },
        {
            "path": "docs/AGENT_ORCHESTRATION_WORKFLOW.md",
            "pattern": "contracts/**",
            "expected": False,
        },
    ]


def discover_validation_commands(
    *,
    issue: IssueContext,
    explicit_commands: list[str],
    existing_log: dict[str, Any] | None,
) -> list[str]:
    if explicit_commands:
        return explicit_commands

    if existing_log:
        recorded = existing_log.get("validation_commands") or []
        if recorded:
            return [str(command) for command in recorded]

    from_issue = extract_validation_commands(issue.body)
    if from_issue:
        return from_issue

    allowed_paths = extract_path_block(issue.body, "Allowed paths")
    return validation_commands_for_paths(allowed_paths)


def validation_commands_for_paths(paths: list[str]) -> list[str]:
    config = load_validation_config()
    matched: list[str] = []

    for rule in config.get("path_rules", []):
        patterns = [str(pattern) for pattern in rule.get("matches_any", [])]
        if patterns and any(path_matches_any(path, patterns) for path in paths):
            matched.extend(str(command) for command in rule.get("commands", []))

    if matched:
        return matched

    return [str(command) for command in config.get("default", [])]


def read_run_log(issue_number: int) -> dict[str, Any] | None:
    path = run_log_path(issue_number)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise OrchestratorError(f"Run log is not valid JSON: {path}") from exc


def read_review_log(pr_number: int) -> dict[str, Any] | None:
    path = review_log_path(pr_number)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise OrchestratorError(f"Review log is not valid JSON: {path}") from exc


def sync_pipeline_to_run_log(
    issue_number: int,
    *,
    code_agent_status: str,
    review_agent_status: str,
    pr_number: int | None = None,
    review_reason: str | None = None,
) -> dict[str, Any] | None:
    log_payload = read_run_log(issue_number)
    if not log_payload:
        return None

    stages = [
        {
            "name": PIPELINE_STAGE_CODE_AGENT,
            "status": code_agent_status,
            "issue": issue_number,
        },
        {
            "name": PIPELINE_STAGE_REVIEW_AGENT,
            "status": review_agent_status,
            "issue": issue_number,
        },
    ]
    if pr_number is not None:
        stages[1]["pr"] = pr_number
    if review_reason:
        stages[1]["reason"] = review_reason

    overall_status = code_agent_status
    if code_agent_status == PIPELINE_STAGE_STATUS_COMPLETED:
        overall_status = review_agent_status

    log_payload["pipeline"] = {
        "name": PIPELINE_NAME,
        "status": overall_status,
        "updated_at": now_iso(),
        "stages": stages,
    }
    write_json(run_log_path(issue_number), log_payload)
    return log_payload


def run_log_path(issue_number: int) -> Path:
    return shared_state_dir() / f"issue-{issue_number}.json"


def list_run_log_paths() -> list[Path]:
    state_dir = shared_state_dir()
    if not state_dir.exists():
        return []
    return sorted(state_dir.glob("issue-*.json"))


def pr_body_path(issue_number: int) -> Path:
    return shared_state_dir() / f"issue-{issue_number}-pr.md"


def review_log_path(pr_number: int) -> Path:
    return shared_state_dir() / f"pr-{pr_number}-review.json"


def review_summary_path(pr_number: int) -> Path:
    return shared_state_dir() / f"pr-{pr_number}-review.md"


def review_cycle_state_path(pr_number: int) -> Path:
    return shared_state_dir() / f"pr-{pr_number}-review-cycle.json"


def scheduler_state_path() -> Path:
    return shared_state_dir() / "scheduler-state.json"


def scheduler_lock_path() -> Path:
    return shared_state_dir() / SCHEDULER_LOCK_FILENAME


def scheduler_worker_result_path(worker_id: int) -> Path:
    return shared_state_dir() / f"scheduler-worker-{worker_id}.json"


def scheduler_worker_log_path(worker_id: int) -> Path:
    return shared_state_dir() / f"scheduler-worker-{worker_id}.log"


def default_review_cycle_payload(max_cycles: int = DEFAULT_MAX_REVIEW_CYCLES) -> dict[str, Any]:
    if max_cycles == DEFAULT_MAX_REVIEW_CYCLES:
        max_cycles = configured_max_review_cycles()
    return {
        "max_cycles": max_cycles,
        "cycles": [],
        "completed_cycles": 0,
        "current_cycle": 0,
        "attempted_cycle": 0,
        "reviewed_head_shas": [],
        "last_reviewed_head_sha": None,
        "last_reviewed_at": None,
        "current_head_previously_reviewed": False,
        "automated_review_blocked": False,
        "automation_status": REVIEW_AUTOMATION_STATUS_PENDING,
        "escalation_required": False,
        "escalation_status": REVIEW_ESCALATION_STATUS_NOT_REQUIRED,
        "escalation_reason": None,
        "escalation_reason_code": None,
        "max_cycles_reached": False,
        "escalation_labels": [],
        "title_prefix_required": False,
        "title_prefix_applied": False,
        "escalation_pr_title": None,
        "next_action": "Run the first automated review cycle.",
        "state_path": None,
    }


def default_scheduler_state(max_parallel_agents: int = DEFAULT_MAX_PARALLEL_AGENTS) -> dict[str, Any]:
    if max_parallel_agents == DEFAULT_MAX_PARALLEL_AGENTS:
        max_parallel_agents = configured_max_parallel_agents()
    return {
        "max_parallel_agents": max_parallel_agents,
        "label_filter": [],
        "workers": [],
        "issues": {},
        "running": [],
        "ready": [],
        "blocked": [],
        "completed": [],
        "failed": [],
        "escalated": [],
        "dependency_graph": {},
        "scheduler_mode": "batch",
        "watch": False,
        "watch_active": False,
        "watch_started_at": None,
        "watch_stopped_at": None,
        "stop_reason": None,
        "poll_seconds": None,
        "tick_count": 0,
        "idle_since": None,
        "updated_at": None,
        "last_tick_at": None,
        "state_path": str(scheduler_state_path()),
    }


def normalize_scheduler_state(payload: dict[str, Any] | None) -> dict[str, Any]:
    normalized = default_scheduler_state()
    if payload:
        normalized["max_parallel_agents"] = int(
            payload.get("max_parallel_agents") or normalized["max_parallel_agents"]
        )
        normalized["label_filter"] = [
            str(value) for value in payload.get("label_filter") or [] if str(value).strip()
        ]
        normalized["scheduler_mode"] = str(payload.get("scheduler_mode") or normalized["scheduler_mode"])
        normalized["watch"] = bool(payload.get("watch"))
        normalized["watch_active"] = bool(payload.get("watch_active"))
        normalized["watch_started_at"] = payload.get("watch_started_at")
        normalized["watch_stopped_at"] = payload.get("watch_stopped_at")
        normalized["stop_reason"] = payload.get("stop_reason")
        poll_seconds = payload.get("poll_seconds")
        normalized["poll_seconds"] = int(poll_seconds) if poll_seconds is not None else None
        normalized["tick_count"] = int(payload.get("tick_count") or 0)
        normalized["idle_since"] = payload.get("idle_since")
        normalized["updated_at"] = payload.get("updated_at")
        normalized["last_tick_at"] = payload.get("last_tick_at")
        normalized["state_path"] = str(payload.get("state_path") or normalized["state_path"])
        issues = payload.get("issues") or {}
        if isinstance(issues, dict):
            normalized["issues"] = {
                str(key): value for key, value in issues.items() if isinstance(value, dict)
            }
        workers = payload.get("workers") or []
        if isinstance(workers, list):
            normalized["workers"] = [item for item in workers if isinstance(item, dict)]

    return rebuild_scheduler_indexes(normalized)


def read_scheduler_state() -> dict[str, Any] | None:
    path = scheduler_state_path()
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    normalized = normalize_scheduler_state(payload)
    normalized["state_path"] = str(path)
    return normalized


def issue_state_priority(value: str) -> tuple[int, str]:
    ordering = {
        ISSUE_STATE_RUNNING: 0,
        ISSUE_STATE_WAITING_REVIEW: 1,
        ISSUE_STATE_REWORK: 2,
        ISSUE_STATE_READY: 3,
        ISSUE_STATE_BLOCKED: 4,
        ISSUE_STATE_COMPLETED: 5,
        ISSUE_STATE_FAILED: 6,
        ISSUE_STATE_ESCALATED: 7,
    }
    return (ordering.get(value, 999), value)


def rebuild_scheduler_indexes(state: dict[str, Any]) -> dict[str, Any]:
    issues = state.get("issues") or {}
    grouped: dict[str, list[int]] = {
        "running": [],
        "waiting_review": [],
        "rework": [],
        "ready": [],
        "blocked": [],
        "completed": [],
        "failed": [],
        "escalated": [],
    }
    graph: dict[str, list[int]] = {}
    for key, item in issues.items():
        if not isinstance(item, dict):
            continue
        issue_number = int(item.get("number") or key)
        graph[str(issue_number)] = [int(value) for value in item.get("dependencies") or []]
        issue_state = str(item.get("orchestration_state") or ISSUE_STATE_BLOCKED)
        if issue_state == ISSUE_STATE_RUNNING:
            grouped["running"].append(issue_number)
        elif issue_state == ISSUE_STATE_WAITING_REVIEW:
            grouped["waiting_review"].append(issue_number)
        elif issue_state == ISSUE_STATE_REWORK:
            grouped["rework"].append(issue_number)
        elif issue_state == ISSUE_STATE_READY:
            grouped["ready"].append(issue_number)
        elif issue_state == ISSUE_STATE_COMPLETED:
            grouped["completed"].append(issue_number)
        elif issue_state == ISSUE_STATE_FAILED:
            grouped["failed"].append(issue_number)
        elif issue_state == ISSUE_STATE_ESCALATED:
            grouped["escalated"].append(issue_number)
        else:
            grouped["blocked"].append(issue_number)

    for key in grouped:
        grouped[key] = sorted(set(grouped[key]))
        state[key] = grouped[key]
    state["dependency_graph"] = graph
    return state


def normalize_review_cycle_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    normalized = default_review_cycle_payload()
    if payload:
        normalized["max_cycles"] = int(payload.get("max_cycles") or DEFAULT_MAX_REVIEW_CYCLES)
        normalized["last_reviewed_head_sha"] = payload.get("last_reviewed_head_sha")
        normalized["last_reviewed_at"] = payload.get("last_reviewed_at")
        normalized["automation_status"] = str(
            payload.get("automation_status") or REVIEW_AUTOMATION_STATUS_PENDING
        )
        normalized["escalation_required"] = bool(payload.get("escalation_required"))
        normalized["escalation_status"] = str(
            payload.get("escalation_status") or REVIEW_ESCALATION_STATUS_NOT_REQUIRED
        )
        normalized["escalation_reason"] = payload.get("escalation_reason")
        normalized["escalation_reason_code"] = payload.get("escalation_reason_code")
        normalized["max_cycles_reached"] = bool(payload.get("max_cycles_reached"))
        normalized["escalation_labels"] = [
            str(value)
            for value in payload.get("escalation_labels") or []
            if str(value).strip()
        ]
        normalized["title_prefix_required"] = bool(payload.get("title_prefix_required"))
        normalized["title_prefix_applied"] = bool(payload.get("title_prefix_applied"))
        normalized["escalation_pr_title"] = payload.get("escalation_pr_title")
        normalized["next_action"] = str(
            payload.get("next_action") or normalized["next_action"]
        )
        normalized["state_path"] = payload.get("state_path")

        for raw_cycle in payload.get("cycles") or []:
            if not isinstance(raw_cycle, dict):
                continue
            head_sha = str(raw_cycle.get("head_sha") or "").strip()
            if not head_sha:
                continue
            cycle_number = raw_cycle.get("cycle")
            normalized["cycles"].append(
                {
                    "cycle": int(cycle_number) if cycle_number is not None else len(normalized["cycles"]) + 1,
                    "head_sha": head_sha,
                    "reviewed_at": str(raw_cycle.get("reviewed_at") or ""),
                    "overall_outcome": str(raw_cycle.get("overall_outcome") or ""),
                    "summary_path": str(raw_cycle.get("summary_path") or ""),
                    "log_path": str(raw_cycle.get("log_path") or ""),
                    "blocking_findings_count": int(raw_cycle.get("blocking_findings_count") or 0),
                    "warning_findings_count": int(raw_cycle.get("warning_findings_count") or 0),
                    "follow_up_findings_count": int(raw_cycle.get("follow_up_findings_count") or 0),
                }
            )

    reviewed_head_shas: list[str] = []
    for cycle in normalized["cycles"]:
        head_sha = str(cycle.get("head_sha") or "").strip()
        if head_sha and head_sha not in reviewed_head_shas:
            reviewed_head_shas.append(head_sha)
    normalized["reviewed_head_shas"] = reviewed_head_shas
    normalized["completed_cycles"] = len(reviewed_head_shas)
    if reviewed_head_shas and not normalized["last_reviewed_head_sha"]:
        normalized["last_reviewed_head_sha"] = reviewed_head_shas[-1]
    if normalized["cycles"]:
        last_cycle = normalized["cycles"][-1]
        if not normalized["last_reviewed_at"]:
            normalized["last_reviewed_at"] = last_cycle.get("reviewed_at") or None
    normalized["current_cycle"] = int(payload.get("current_cycle") or normalized["completed_cycles"]) if payload else normalized["completed_cycles"]
    normalized["attempted_cycle"] = int(payload.get("attempted_cycle") or normalized["current_cycle"]) if payload else normalized["current_cycle"]
    normalized["current_head_previously_reviewed"] = bool(
        payload.get("current_head_previously_reviewed")
    ) if payload else False
    normalized["automated_review_blocked"] = bool(payload.get("automated_review_blocked")) if payload else False
    return normalized


def extract_review_cycle_max_from_pr_body(body: str) -> int | None:
    for line in extract_section_lines(body, r"^## Review Cycle$"):
        match = REVIEW_CYCLE_MAX_PATTERN.match(line.strip())
        if match:
            return int(match.group(1))
    return None


def resolve_review_cycle_max(
    *,
    source_issue: int | None,
    pr_body: str,
) -> int:
    if source_issue is not None:
        run_log = read_run_log(source_issue)
        if run_log:
            run_cycle = run_log.get("review_cycle") or {}
            max_cycles = run_cycle.get("max_cycles")
            if max_cycles:
                return int(max_cycles)

    body_max = extract_review_cycle_max_from_pr_body(pr_body)
    if body_max is not None:
        return body_max

    return configured_max_review_cycles()


def read_review_cycle_state(pr_number: int) -> dict[str, Any] | None:
    path = review_cycle_state_path(pr_number)
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise OrchestratorError(f"Review cycle state is not valid JSON: {path}") from exc
    normalized = normalize_review_cycle_payload(payload)
    normalized["state_path"] = str(path)
    return normalized


def prepare_review_cycle(pr: PullRequestContext, repo: str, source_issue: int | None = None) -> dict[str, Any]:
    raw_state = read_review_cycle_state(pr.number)
    state = normalize_review_cycle_payload(raw_state)
    state["max_cycles"] = int(
        raw_state.get("max_cycles")
        if raw_state and raw_state.get("max_cycles")
        else resolve_review_cycle_max(source_issue=source_issue, pr_body=pr.body)
    )
    reviewed_head_shas = [str(value) for value in state.get("reviewed_head_shas") or []]
    max_cycles = int(state["max_cycles"])
    completed_cycles = len(reviewed_head_shas)
    existing_cycle = next(
        (index + 1 for index, head_sha in enumerate(reviewed_head_shas) if head_sha == pr.head_sha),
        None,
    )
    latest_reviewed_head_sha = reviewed_head_shas[-1] if reviewed_head_shas else None
    attempted_cycle = existing_cycle if existing_cycle is not None else completed_cycles + 1
    current_cycle = existing_cycle if existing_cycle is not None else min(attempted_cycle, max_cycles)
    automated_review_blocked = False
    escalation_required = False
    escalation_reason: str | None = None
    next_action = "Continue automated review."

    if existing_cycle is not None:
        automated_review_blocked = True
        escalation_reason = (
            f"PR head SHA `{pr.head_sha}` was already reviewed in automated cycle {current_cycle}. "
            "Push a new commit before requesting another automated review."
        )
        next_action = "Push a new commit that addresses the prior findings, then re-run `review-agent`."
    elif existing_cycle is None and completed_cycles >= max_cycles:
        automated_review_blocked = True
        escalation_required = True
        state["max_cycles_reached"] = True
        escalation_reason = (
            f"PR #{pr.number} already consumed {completed_cycles} automated review cycles, "
            f"which meets the configured maximum of {max_cycles}. Escalate to human review."
        )
        next_action = "Request human review instead of starting another automated review cycle."

    state.update(
        {
            "repo": repo,
            "pr_number": pr.number,
            "state_path": str(review_cycle_state_path(pr.number)),
            "completed_cycles": completed_cycles,
            "current_cycle": current_cycle,
            "attempted_cycle": attempted_cycle,
            "reviewed_head_shas": reviewed_head_shas,
            "last_reviewed_head_sha": latest_reviewed_head_sha,
            "current_head_previously_reviewed": existing_cycle is not None,
            "automated_review_blocked": automated_review_blocked,
            "automation_status": (
                REVIEW_AUTOMATION_STATUS_BLOCKED
                if automated_review_blocked
                else REVIEW_AUTOMATION_STATUS_PENDING
            ),
            "escalation_required": escalation_required,
            "escalation_status": (
                REVIEW_ESCALATION_STATUS_HUMAN_REQUIRED
                if escalation_required
                else REVIEW_ESCALATION_STATUS_NOT_REQUIRED
            ),
            "escalation_reason": escalation_reason,
            "escalation_reason_code": (
                REVIEW_CYCLE_ESCALATION_REASON_MAX_CYCLES if escalation_required else None
            ),
            "max_cycles_reached": escalation_required,
            "escalation_labels": (
                [NEEDS_HUMAN_REVIEW_LABEL, MAX_REVIEW_CYCLES_LABEL]
                if escalation_required
                else []
            ),
            "title_prefix_required": escalation_required,
            "title_prefix_applied": False,
            "escalation_pr_title": (
                prefixed_human_review_title(pr.title) if escalation_required else pr.title
            ),
            "next_action": next_action,
        }
    )
    return state


def persist_review_cycle_state(pr: PullRequestContext, review_log: dict[str, Any]) -> dict[str, Any]:
    state = normalize_review_cycle_payload(read_review_cycle_state(pr.number))
    cycle = review_log.get("review_cycle") or {}
    state.update(
        {
            "repo": review_log.get("repo"),
            "pr_number": pr.number,
            "max_cycles": int(cycle.get("max_cycles") or state["max_cycles"]),
            "current_cycle": int(cycle.get("current_cycle") or state["current_cycle"]),
            "attempted_cycle": int(cycle.get("attempted_cycle") or state["attempted_cycle"]),
            "current_head_previously_reviewed": bool(cycle.get("current_head_previously_reviewed")),
            "automated_review_blocked": bool(cycle.get("automated_review_blocked")),
            "automation_status": str(
                cycle.get("automation_status")
                or (
                    REVIEW_AUTOMATION_STATUS_BLOCKED
                    if cycle.get("automated_review_blocked")
                    else REVIEW_AUTOMATION_STATUS_COMPLETED
                )
            ),
            "escalation_required": bool(cycle.get("escalation_required")),
            "escalation_status": str(
                cycle.get("escalation_status")
                or REVIEW_ESCALATION_STATUS_NOT_REQUIRED
            ),
            "escalation_reason": cycle.get("escalation_reason"),
            "escalation_reason_code": cycle.get("escalation_reason_code"),
            "max_cycles_reached": bool(cycle.get("max_cycles_reached")),
            "escalation_labels": [
                str(value)
                for value in cycle.get("escalation_labels") or state.get("escalation_labels") or []
                if str(value).strip()
            ],
            "title_prefix_required": bool(cycle.get("title_prefix_required")),
            "title_prefix_applied": bool(cycle.get("title_prefix_applied")),
            "escalation_pr_title": cycle.get("escalation_pr_title"),
            "next_action": str(cycle.get("next_action") or state["next_action"]),
            "state_path": str(review_cycle_state_path(pr.number)),
        }
    )

    if (
        review_log["overall_outcome"] == REVIEW_STATUS_FAIL
        and not state["automated_review_blocked"]
        and pr.head_sha
    ):
        reviewed_head_shas = [str(value) for value in state.get("reviewed_head_shas") or []]
        if pr.head_sha not in reviewed_head_shas:
            reviewed_head_shas.append(pr.head_sha)
            state["reviewed_head_shas"] = reviewed_head_shas
            state["cycles"].append(
                {
                    "cycle": len(reviewed_head_shas),
                    "head_sha": pr.head_sha,
                    "reviewed_at": review_log["reviewed_at"],
                    "overall_outcome": review_log["overall_outcome"],
                    "summary_path": str(review_log.get("summary_path") or ""),
                    "log_path": str(review_log.get("log_path") or ""),
                    "blocking_findings_count": len(
                        [item for item in review_log.get("findings") or [] if item.get("blocking")]
                    ),
                    "warning_findings_count": len(
                        [
                            item
                            for item in review_log.get("findings") or []
                            if not item.get("blocking")
                            and item.get("check") != "Follow-Up Issue Quality"
                        ]
                    ),
                    "follow_up_findings_count": len(
                        [
                            item
                            for item in review_log.get("findings") or []
                            if not item.get("blocking")
                            and item.get("check") == "Follow-Up Issue Quality"
                        ]
                    ),
                }
            )

    state["completed_cycles"] = len(state.get("reviewed_head_shas") or [])
    if (
        review_log["overall_outcome"] == REVIEW_STATUS_FAIL
        and not state["automated_review_blocked"]
        and pr.head_sha
    ):
        state["last_reviewed_head_sha"] = pr.head_sha
        state["last_reviewed_at"] = review_log["reviewed_at"]
    elif not state.get("last_reviewed_head_sha") and state.get("reviewed_head_shas"):
        state["last_reviewed_head_sha"] = state["reviewed_head_shas"][-1]

    if not state["automated_review_blocked"]:
        if review_log["overall_outcome"] == REVIEW_STATUS_FAIL:
            state["automation_status"] = REVIEW_AUTOMATION_STATUS_COMPLETED
            if state["completed_cycles"] >= int(state["max_cycles"]):
                state["automated_review_blocked"] = True
                state["automation_status"] = REVIEW_AUTOMATION_STATUS_BLOCKED
                state["escalation_required"] = True
                state["escalation_status"] = REVIEW_ESCALATION_STATUS_HUMAN_REQUIRED
                state["escalation_reason_code"] = REVIEW_CYCLE_ESCALATION_REASON_MAX_CYCLES
                state["max_cycles_reached"] = True
                state["escalation_reason"] = (
                    f"PR #{pr.number} reached the maximum automated review-cycle count of "
                    f"{state['max_cycles']} after review cycle {state['completed_cycles']} failed."
                )
                state["escalation_labels"] = [
                    NEEDS_HUMAN_REVIEW_LABEL,
                    MAX_REVIEW_CYCLES_LABEL,
                ]
                state["title_prefix_required"] = True
                state["escalation_pr_title"] = prefixed_human_review_title(pr.title)
                state["next_action"] = (
                    "Request human review instead of starting another automated review cycle."
                )
            else:
                state["escalation_required"] = False
                state["escalation_status"] = REVIEW_ESCALATION_STATUS_NOT_REQUIRED
                state["escalation_reason"] = None
                state["escalation_reason_code"] = None
                state["max_cycles_reached"] = False
                state["escalation_labels"] = []
                state["title_prefix_required"] = False
                state["escalation_pr_title"] = pr.title
                state["next_action"] = (
                    "Address the blocking review findings in code-agent, push a new commit, then re-run `review-agent`."
                )
        else:
            state["automation_status"] = REVIEW_AUTOMATION_STATUS_COMPLETED
            state["escalation_required"] = False
            state["escalation_status"] = REVIEW_ESCALATION_STATUS_NOT_REQUIRED
            state["escalation_reason"] = None
            state["escalation_reason_code"] = None
            state["max_cycles_reached"] = False
            state["escalation_labels"] = []
            state["title_prefix_required"] = False
            state["escalation_pr_title"] = pr.title
            state["next_action"] = (
                "Automated review passed. Continue with human review or the next workflow step."
            )

    write_json(review_cycle_state_path(pr.number), state)
    return state


def sync_review_cycle_to_run_log(source_issue: int | None, review_cycle: dict[str, Any]) -> None:
    if source_issue is None:
        return
    log_payload = read_run_log(source_issue)
    if not log_payload:
        return
    log_payload["review_cycle"] = {
        key: value
        for key, value in review_cycle.items()
        if key not in {"repo", "pr_number"}
    }
    write_json(run_log_path(source_issue), log_payload)


def sync_review_pr_draft_to_run_log(source_issue: int | None, is_draft: bool) -> None:
    if source_issue is None:
        return
    log_payload = read_run_log(source_issue)
    if not log_payload:
        return
    pr_payload = dict(log_payload.get("pr") or {})
    pr_payload["draft"] = bool(is_draft)
    log_payload["pr"] = pr_payload
    write_json(run_log_path(source_issue), log_payload)


def finalize_review_log(
    *,
    pr: PullRequestContext,
    repo: str,
    source_issue: int | None,
    run_validation_commands: bool,
    changed_files: list[str],
    follow_up_issues: list[dict[str, Any]],
    recorded_validation_results: list[dict[str, Any]],
    checklist: list[dict[str, Any]],
    validation_runs: list[dict[str, Any]],
    validation_side_effects: list[str],
    review_cycle: dict[str, Any],
) -> dict[str, Any]:
    findings = collect_review_findings(checklist)
    has_blocking_findings = any(finding["blocking"] for finding in findings)
    has_non_blocking_findings = any(not finding["blocking"] for finding in findings)
    if has_blocking_findings:
        overall_outcome = REVIEW_STATUS_FAIL
    elif has_non_blocking_findings:
        overall_outcome = REVIEW_OUTCOME_PASS_WITH_FINDINGS
    else:
        overall_outcome = REVIEW_STATUS_PASS

    review_log = {
        "reviewed_at": now_iso(),
        "overall_outcome": overall_outcome,
        "source_issue": source_issue,
        "repo": repo,
        "validation_re_run_requested": run_validation_commands,
        "recorded_validation_results": recorded_validation_results,
        "follow_up_issues": follow_up_issues,
        "pr": {
            "number": pr.number,
            "title": pr.title,
            "url": pr.url,
            "base_branch": pr.base_branch,
            "head_branch": pr.head_branch,
            "head_sha": pr.head_sha,
            "is_draft": pr.is_draft,
        },
        "changed_files": changed_files,
        "checklist": checklist,
        "findings": findings,
        "validation_runs": validation_runs,
        "validation_side_effects": validation_side_effects,
        "review_cycle": review_cycle,
    }
    summary_path = review_summary_path(pr.number)
    log_path = review_log_path(pr.number)
    review_log["summary_path"] = str(summary_path)
    review_log["log_path"] = str(log_path)

    review_cycle_state = persist_review_cycle_state(pr, review_log)
    review_log["review_cycle"] = review_cycle_state
    review_log["structured_summary"] = normalize_review_summary(review_log)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(build_review_summary(review_log), encoding="utf-8")
    write_json(log_path, review_log)
    sync_review_cycle_to_run_log(source_issue, review_cycle_state)
    return review_log


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def write_scheduler_state(state: dict[str, Any]) -> dict[str, Any]:
    state = rebuild_scheduler_indexes(normalize_scheduler_state(state))
    state["updated_at"] = now_iso()
    state["state_path"] = str(scheduler_state_path())
    write_json(scheduler_state_path(), state)
    return state


@contextlib.contextmanager
def scheduler_lock() -> Any:
    lock_path = scheduler_lock_path()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    while True:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError as exc:
            stale_pid: int | None = None
            try:
                stale_pid = int(lock_path.read_text(encoding="utf-8").strip())
            except (FileNotFoundError, ValueError):
                stale_pid = None
            if stale_pid is None or not is_process_alive(stale_pid):
                try:
                    lock_path.unlink()
                    continue
                except FileNotFoundError:
                    continue
            raise OrchestratorError(
                f"Scheduler lock `{lock_path}` already exists. Another scheduler process may be active."
            ) from exc
    try:
        os.write(fd, str(os.getpid()).encode("utf-8"))
        os.close(fd)
        yield
    finally:
        try:
            lock_path.unlink()
        except FileNotFoundError:
            pass


def is_process_alive(pid: int | None) -> bool:
    if pid is None or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def candidate_issue_state_from_pipeline(log_payload: dict[str, Any] | None) -> str | None:
    if not log_payload:
        return None
    if log_payload.get("provider") == "claude":
        if log_payload.get("status") == "design_failed":
            return ISSUE_STATE_FAILED
        if log_payload.get("status") == "design_running":
            return ISSUE_STATE_RUNNING
        return ISSUE_STATE_WAITING_REVIEW
    pipeline = log_payload.get("pipeline") or {}
    review_status = None
    code_status = None
    for stage in pipeline.get("stages") or []:
        if not isinstance(stage, dict):
            continue
        if stage.get("name") == PIPELINE_STAGE_CODE_AGENT:
            code_status = stage.get("status")
        elif stage.get("name") == PIPELINE_STAGE_REVIEW_AGENT:
            review_status = stage.get("status")
    if review_status == PIPELINE_STAGE_STATUS_REWORK_REQUIRED:
        return ISSUE_STATE_REWORK
    if review_status == PIPELINE_STAGE_STATUS_PENDING and code_status == PIPELINE_STAGE_STATUS_COMPLETED:
        return ISSUE_STATE_WAITING_REVIEW
    if pipeline.get("status") == PIPELINE_STAGE_STATUS_COMPLETED:
        return ISSUE_STATE_WAITING_REVIEW
    if pipeline.get("status") == PIPELINE_STAGE_STATUS_FAILED:
        review_cycle = normalize_review_cycle_payload(log_payload.get("review_cycle"))
        if review_cycle.get("escalation_required") or review_cycle.get("max_cycles_reached"):
            return ISSUE_STATE_ESCALATED
        return ISSUE_STATE_FAILED
    if code_status == PIPELINE_STAGE_STATUS_FAILED:
        return ISSUE_STATE_FAILED
    if pipeline:
        return ISSUE_STATE_RUNNING
    return None


def pipeline_review_context_pr_number(
    log_payload: dict[str, Any] | None,
    persisted_issue: dict[str, Any] | None = None,
) -> int | None:
    if not log_payload and not persisted_issue:
        return None
    pr_payload = (log_payload or {}).get("pr") or {}
    pr_number = pr_payload.get("number")
    if pr_number:
        return int(pr_number)
    review_cycle = normalize_review_cycle_payload((log_payload or {}).get("review_cycle"))
    pr_number = review_cycle.get("pr_number")
    if pr_number:
        return int(pr_number)
    pr_number = (persisted_issue or {}).get("pr_number")
    if pr_number:
        return int(pr_number)
    return None


def persisted_issue_state_from_review_context(
    persisted_issue: dict[str, Any] | None,
) -> str | None:
    if not persisted_issue:
        return None
    pr_number = pipeline_review_context_pr_number(None, persisted_issue)
    if pr_number is None:
        return None
    review_cycle = normalize_review_cycle_payload((persisted_issue or {}).get("review_cycle"))
    persisted_state = str((persisted_issue or {}).get("orchestration_state") or "")
    if persisted_state == ISSUE_STATE_ESCALATED or review_cycle.get("escalation_required") or review_cycle.get(
        "max_cycles_reached"
    ):
        return ISSUE_STATE_ESCALATED
    if (
        int(review_cycle.get("completed_cycles") or 0) > 0
        or int(review_cycle.get("attempted_cycle") or 0) > 0
        or bool((persisted_issue or {}).get("pr_url"))
    ):
        return ISSUE_STATE_WAITING_REVIEW
    return None


def build_scheduler_issue_entry(
    issue: IssueContext,
    *,
    dependencies: list[int],
    blocked_by: list[int],
    blocked_reason: str | None,
    orchestration_state: str,
    execution_mode: str,
    run_log: dict[str, Any] | None,
    worker_id: int | None,
    persisted_issue: dict[str, Any] | None = None,
) -> dict[str, Any]:
    review_cycle = normalize_review_cycle_payload(
        (run_log or {}).get("review_cycle") or (persisted_issue or {}).get("review_cycle")
    )
    pr_payload = (run_log or {}).get("pr") or {}
    pr_number = pr_payload.get("number") or (persisted_issue or {}).get("pr_number")
    pr_url = pr_payload.get("url") or (persisted_issue or {}).get("pr_url")
    return {
        "number": issue.number,
        "title": issue.title,
        "url": issue.url,
        "labels": issue.labels,
        "dependencies": dependencies,
        "blocked_by": blocked_by,
        "blocked_reason": blocked_reason,
        "execution_mode": execution_mode,
        "branch": build_branch_name(issue),
        "orchestration_state": orchestration_state,
        "worker_id": worker_id,
        "pr_number": pr_number,
        "pr_url": pr_url,
        "review_cycle": {
            "completed_cycles": int(review_cycle.get("completed_cycles") or 0),
            "current_cycle": int(review_cycle.get("current_cycle") or 0),
            "attempted_cycle": int(review_cycle.get("attempted_cycle") or 0),
            "last_reviewed_head_sha": review_cycle.get("last_reviewed_head_sha"),
            "max_cycles": int(review_cycle.get("max_cycles") or DEFAULT_MAX_REVIEW_CYCLES),
            "automation_status": review_cycle.get("automation_status"),
        },
        "updated_at": now_iso(),
    }


def detect_dependency_cycle(nodes: dict[int, list[int]]) -> list[int]:
    visited: set[int] = set()
    active: list[int] = []
    active_set: set[int] = set()

    def walk(node: int) -> list[int]:
        if node in active_set:
            index = active.index(node)
            return active[index:] + [node]
        if node in visited:
            return []
        visited.add(node)
        active.append(node)
        active_set.add(node)
        for dependency in sorted(nodes.get(node, [])):
            cycle = walk(dependency)
            if cycle:
                return cycle
        active.pop()
        active_set.remove(node)
        return []

    for node in sorted(nodes):
        cycle = walk(node)
        if cycle:
            return cycle
    return []


def ensure_clean_worktree() -> None:
    if git_output("status", "--short"):
        raise OrchestratorError(
            "Worktree is not clean. Commit or stash changes before starting an agent run."
        )


def ensure_local_branch(base_branch: str) -> None:
    try:
        run_command(["git", "rev-parse", "--verify", base_branch])
    except subprocess.CalledProcessError as exc:
        raise OrchestratorError(
            f"Base branch `{base_branch}` does not exist locally."
        ) from exc


def dependency_is_schedulable_tracking_issue(issue_payload: dict[str, Any]) -> bool:
    labels = {
        str(label).strip().lower()
        for label in normalize_issue_labels(issue_payload.get("labels", []))
    }
    return "tracking" in labels and "agent-ready" not in labels


def ensure_dependency_states(repo: str, dependencies: list[int]) -> list[dict[str, Any]]:
    status_rows: list[dict[str, Any]] = []
    blocking: list[int] = []

    for dependency in dependencies:
        issue_json = gh_issue_json(repo, dependency)
        state = str(issue_json["state"]).lower()
        skip_blocking = state != "closed" and dependency_is_schedulable_tracking_issue(issue_json)
        row = {
            "issue": dependency,
            "title": issue_json["title"],
            "state": state,
            "url": issue_json["url"],
            "blocking": state != "closed" and not skip_blocking,
        }
        if ui_design.LABEL in normalize_issue_labels(issue_json.get("labels", [])):
            row["blocking"] = not ui_design.dependency_approval(design_api(), repo, dependency)
            row["design_approved_and_merged"] = not row["blocking"]
        status_rows.append(row)
        if row["blocking"]:
            blocking.append(dependency)

    if blocking:
        blocked_values = ", ".join(f"#{issue}" for issue in blocking)
        raise OrchestratorError(f"Execution blocked by open dependencies: {blocked_values}")

    return status_rows


def normalize_scheduler_issues(
    *,
    repo: str,
    issues: list[IssueContext],
    scheduler_state: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], list[int]]:
    completed = set(int(value) for value in scheduler_state.get("completed") or [])
    completed.update(issue.number for issue in issues if issue.state.upper() == "CLOSED")
    running_by_issue = {
        int(item.get("issue"))
        for item in scheduler_state.get("workers") or []
        if isinstance(item, dict) and item.get("active")
    }
    issue_map = {issue.number: issue for issue in issues}
    internal_dependency_graph: dict[int, list[int]] = {}
    normalized: dict[str, dict[str, Any]] = {}
    dependency_cache: dict[int, dict[str, Any]] = {}

    for issue in issues:
        dependencies = extract_dependencies(issue.body)
        internal_dependency_graph[issue.number] = [
            dependency
            for dependency in dependencies
            if dependency in issue_map and dependency not in completed
        ]

    cycle = detect_dependency_cycle(internal_dependency_graph)
    cycle_nodes = {int(value) for value in cycle}

    for issue in sorted(issues, key=lambda item: item.number):
        dependencies = extract_dependencies(issue.body)
        run_log = read_run_log(issue.number)
        persisted_issue = dict((scheduler_state.get("issues") or {}).get(str(issue.number)) or {})
        persisted_terminal_state = str(persisted_issue.get("orchestration_state") or "")
        persisted_review_state = persisted_issue_state_from_review_context(persisted_issue)
        worker_id = None
        for worker in scheduler_state.get("workers") or []:
            if not isinstance(worker, dict):
                continue
            if int(worker.get("issue") or 0) == issue.number and worker.get("active"):
                worker_id = int(worker.get("id") or 0)
                break

        try:
            execution_mode = extract_execution_mode(issue.body)
        except OrchestratorError as exc:
            normalized[str(issue.number)] = build_scheduler_issue_entry(
                issue,
                dependencies=dependencies,
                blocked_by=[],
                blocked_reason=str(exc),
                orchestration_state=ISSUE_STATE_FAILED,
                execution_mode=EXECUTION_MODE_REPO_MUTATION,
                run_log=run_log,
                worker_id=worker_id,
                persisted_issue=persisted_issue,
            )
            continue

        if issue.number in cycle_nodes:
            normalized[str(issue.number)] = build_scheduler_issue_entry(
                issue,
                dependencies=dependencies,
                blocked_by=sorted(cycle_nodes - {issue.number}),
                blocked_reason="circular dependency detected",
                orchestration_state=ISSUE_STATE_FAILED,
                execution_mode=execution_mode,
                run_log=run_log,
                worker_id=worker_id,
                persisted_issue=persisted_issue,
            )
            continue

        pipeline_state = candidate_issue_state_from_pipeline(run_log)
        if issue.number in running_by_issue:
            normalized[str(issue.number)] = build_scheduler_issue_entry(
                issue,
                dependencies=dependencies,
                blocked_by=[],
                blocked_reason=(
                    "waiting for human review, merge, and issue closure"
                    if persisted_review_state == ISSUE_STATE_WAITING_REVIEW
                    else None
                ),
                orchestration_state=persisted_review_state or pipeline_state or ISSUE_STATE_RUNNING,
                execution_mode=execution_mode,
                run_log=run_log,
                worker_id=worker_id,
                persisted_issue=persisted_issue,
            )
            continue

        if ui_design.LABEL in issue.labels:
            design_state = ui_design.scheduler_state(design_api(), repo, issue, run_log)
            if design_state is not None:
                status, reason = design_state
                if status != ISSUE_STATE_READY:
                    normalized[str(issue.number)] = build_scheduler_issue_entry(
                        issue, dependencies=dependencies, blocked_by=[], blocked_reason=reason,
                        orchestration_state=status, execution_mode=execution_mode,
                        run_log=run_log, worker_id=None, persisted_issue=persisted_issue)
                    continue
                # Fresh feedback can reopen the queue, but must still pass readiness,
                # contract, and dependency checks below.
                pipeline_state = None
                persisted_terminal_state = ""
                persisted_review_state = None

        if issue.state.upper() == "CLOSED":
            normalized[str(issue.number)] = build_scheduler_issue_entry(
                issue,
                dependencies=dependencies,
                blocked_by=[],
                blocked_reason=None,
                orchestration_state=ISSUE_STATE_COMPLETED,
                execution_mode=execution_mode,
                run_log=run_log,
                worker_id=None,
                persisted_issue=persisted_issue,
            )
            continue

        pipeline_review_pr_number = pipeline_review_context_pr_number(run_log, persisted_issue)
        if pipeline_state in {ISSUE_STATE_WAITING_REVIEW, ISSUE_STATE_COMPLETED} or (
            pipeline_state == ISSUE_STATE_ESCALATED and pipeline_review_pr_number is not None
        ):
            normalized[str(issue.number)] = build_scheduler_issue_entry(
                issue,
                dependencies=dependencies,
                blocked_by=[],
                blocked_reason=(
                    "waiting for human review, merge, and issue closure"
                    if pipeline_state == ISSUE_STATE_WAITING_REVIEW
                    else None
                ),
                orchestration_state=pipeline_state,
                execution_mode=execution_mode,
                run_log=run_log,
                worker_id=worker_id,
                persisted_issue=persisted_issue,
            )
            continue

        if persisted_terminal_state in {ISSUE_STATE_WAITING_REVIEW, ISSUE_STATE_REWORK, ISSUE_STATE_ESCALATED} or (
            persisted_review_state in {ISSUE_STATE_WAITING_REVIEW, ISSUE_STATE_ESCALATED}
        ):
            preserved_state = (
                persisted_review_state
                if persisted_review_state in {ISSUE_STATE_WAITING_REVIEW, ISSUE_STATE_ESCALATED}
                else persisted_terminal_state
            )
            normalized[str(issue.number)] = build_scheduler_issue_entry(
                issue,
                dependencies=dependencies,
                blocked_by=[],
                blocked_reason=(
                    "waiting for human review, merge, and issue closure"
                    if preserved_state == ISSUE_STATE_WAITING_REVIEW
                    else persisted_issue.get("blocked_reason")
                ),
                orchestration_state=preserved_state,
                execution_mode=execution_mode,
                run_log=run_log,
                worker_id=worker_id,
                persisted_issue=persisted_issue,
            )
            continue

        if "tracking" in issue.labels and "agent-ready" not in issue.labels:
            normalized[str(issue.number)] = build_scheduler_issue_entry(
                issue,
                dependencies=dependencies,
                blocked_by=[],
                blocked_reason="tracking issue is not schedulable",
                orchestration_state=ISSUE_STATE_COMPLETED,
                execution_mode=execution_mode,
                run_log=run_log,
                worker_id=worker_id,
            )
            continue

        if "agent-ready" not in issue.labels:
            normalized[str(issue.number)] = build_scheduler_issue_entry(
                issue,
                dependencies=dependencies,
                blocked_by=[],
                blocked_reason="missing `agent-ready` label",
                orchestration_state=ISSUE_STATE_BLOCKED,
                execution_mode=execution_mode,
                run_log=run_log,
                worker_id=worker_id,
            )
            continue

        try:
            validate_agent_ready_issue(issue)
            if ui_design.LABEL in issue.labels:
                ui_design.validate_issue(design_api(), issue)
        except OrchestratorError as exc:
            normalized[str(issue.number)] = build_scheduler_issue_entry(
                issue,
                dependencies=dependencies,
                blocked_by=[],
                blocked_reason=str(exc),
                orchestration_state=ISSUE_STATE_FAILED,
                execution_mode=execution_mode,
                run_log=run_log,
                worker_id=worker_id,
            )
            continue

        blocked_by: list[int] = []
        for dependency in dependencies:
            dependency_payload = issue_map.get(dependency)
            if dependency_payload is not None and ui_design.LABEL in dependency_payload.labels:
                if not ui_design.dependency_approval(design_api(), repo, dependency):
                    blocked_by.append(dependency)
                continue
            if dependency in completed and dependency_payload is not None:
                continue
            if dependency in issue_map:
                dependency_issue = issue_map[dependency]
                dependency_labels = {str(label).strip().lower() for label in dependency_issue.labels}
                if "tracking" in dependency_labels and "agent-ready" not in dependency_labels:
                    continue
                blocked_by.append(dependency)
                continue
            if dependency not in dependency_cache:
                dependency_issue_json = gh_issue_json(repo, dependency)
                dependency_cache[dependency] = {
                    "state": str(dependency_issue_json.get("state") or "").lower(),
                    "labels": {
                        str(label).strip().lower()
                        for label in normalize_issue_labels(dependency_issue_json.get("labels", []))
                    },
                }
            dependency_state = str(dependency_cache[dependency]["state"])
            if ui_design.LABEL in dependency_cache[dependency]["labels"]:
                if not ui_design.dependency_approval(design_api(), repo, dependency):
                    blocked_by.append(dependency)
                continue
            if dependency_state == "closed":
                continue
            dependency_labels = {
                str(label).strip().lower()
                for label in dependency_cache[dependency]["labels"]
            }
            if "tracking" in dependency_labels and "agent-ready" not in dependency_labels:
                continue
            blocked_by.append(dependency)

        if not blocked_by:
            try:
                validate_issue_prompt(issue, extract_prompt(issue.body))
            except OrchestratorError as exc:
                normalized[str(issue.number)] = build_scheduler_issue_entry(
                    issue,
                    dependencies=dependencies,
                    blocked_by=[],
                    blocked_reason=str(exc),
                    orchestration_state=ISSUE_STATE_FAILED,
                    execution_mode=execution_mode,
                    run_log=run_log,
                    worker_id=worker_id,
                )
                continue

        normalized[str(issue.number)] = build_scheduler_issue_entry(
            issue,
            dependencies=dependencies,
            blocked_by=sorted(blocked_by),
            blocked_reason=None if not blocked_by else "waiting on dependency completion",
            orchestration_state=ISSUE_STATE_READY if not blocked_by else ISSUE_STATE_BLOCKED,
            execution_mode=execution_mode,
            run_log=run_log,
            worker_id=worker_id,
        )

    return normalized, cycle


def next_scheduler_worker_id(state: dict[str, Any]) -> int:
    existing = [int(item.get("id") or 0) for item in state.get("workers") or [] if isinstance(item, dict)]
    return (max(existing) if existing else 0) + 1


def worker_command_args(
    *,
    issue: int,
    repo: str,
    base: str,
    worktree_root: str | None,
    no_worktree: bool,
    validation: list[str] | None,
    model: str | None,
    profile: str | None,
    color: str | None,
    create_follow_up_issues: bool,
    no_run_validations: bool,
    worker_id: int,
) -> list[str]:
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "scheduler-worker",
        str(issue),
        "--repo",
        repo,
        "--base",
        base,
        "--worker-id",
        str(worker_id),
    ]
    if worktree_root:
        command.extend(["--worktree-root", worktree_root])
    if no_worktree:
        command.append("--no-worktree")
    for item in validation or []:
        command.extend(["--validation", item])
    if model:
        command.extend(["--model", model])
    if profile:
        command.extend(["--profile", profile])
    if color:
        command.extend(["--color", color])
    if create_follow_up_issues:
        command.append("--create-follow-up-issues")
    if no_run_validations:
        command.append("--no-run-validations")
    return command


def spawn_scheduler_worker(
    *,
    issue_entry: dict[str, Any],
    repo: str,
    base: str,
    worktree_root: str | None,
    no_worktree: bool,
    validation: list[str] | None,
    model: str | None,
    profile: str | None,
    color: str | None,
    create_follow_up_issues: bool,
    no_run_validations: bool,
    worker_id: int,
) -> dict[str, Any]:
    log_path = scheduler_worker_log_path(worker_id)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_handle = log_path.open("a", encoding="utf-8")
    command = worker_command_args(
        issue=int(issue_entry["number"]),
        repo=repo,
        base=base,
        worktree_root=worktree_root,
        no_worktree=no_worktree,
        validation=validation,
        model=model,
        profile=profile,
        color=color,
        create_follow_up_issues=create_follow_up_issues,
        no_run_validations=no_run_validations,
        worker_id=worker_id,
    )
    try:
        process = subprocess.Popen(
            command,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            text=True,
        )
    finally:
        log_handle.close()
    return {
        "id": worker_id,
        "issue": int(issue_entry["number"]),
        "pid": int(process.pid),
        "active": True,
        "state": ISSUE_STATE_RUNNING,
        "branch": issue_entry.get("branch"),
        "pr_number": issue_entry.get("pr_number"),
        "command": command,
        "started_at": now_iso(),
        "result_path": str(scheduler_worker_result_path(worker_id)),
        "log_path": str(log_path),
    }


def refresh_scheduler_workers(state: dict[str, Any]) -> dict[str, Any]:
    issues = dict(state.get("issues") or {})
    refreshed_workers: list[dict[str, Any]] = []
    for worker in state.get("workers") or []:
        if not isinstance(worker, dict):
            continue
        worker_copy = dict(worker)
        issue_number = int(worker_copy.get("issue") or 0)
        result_path = Path(
            str(
                worker_copy.get("result_path")
                or scheduler_worker_result_path(int(worker_copy.get("id") or 0))
            )
        )
        if result_path.exists():
            try:
                result = json.loads(result_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                if is_process_alive(int(worker_copy.get("pid") or 0)):
                    issue_entry = dict(issues.get(str(issue_number)) or {})
                    if issue_entry:
                        run_log = read_run_log(issue_number)
                        persisted_review_state = persisted_issue_state_from_review_context(issue_entry)
                        issue_entry["orchestration_state"] = (
                            persisted_review_state
                            or candidate_issue_state_from_pipeline(run_log)
                            or ISSUE_STATE_RUNNING
                        )
                        issue_entry["worker_id"] = int(worker_copy.get("id") or 0)
                        issue_entry["updated_at"] = now_iso()
                        issues[str(issue_number)] = issue_entry
                else:
                    worker_copy["active"] = False
                    worker_copy["finished_at"] = now_iso()
                    worker_copy["exit_code"] = worker_copy.get("exit_code", 1)
                    worker_copy["final_state"] = ISSUE_STATE_FAILED
                    worker_copy["state"] = ISSUE_STATE_FAILED
                    issue_entry = dict(issues.get(str(issue_number)) or {})
                    if issue_entry:
                        issue_entry["orchestration_state"] = ISSUE_STATE_FAILED
                        issue_entry["blocked_reason"] = "worker completion record was unreadable"
                        issue_entry["worker_id"] = None
                        issue_entry["updated_at"] = now_iso()
                        issues[str(issue_number)] = issue_entry
            else:
                worker_copy["active"] = False
                worker_copy["finished_at"] = result.get("finished_at")
                worker_copy["exit_code"] = result.get("exit_code")
                worker_copy["final_state"] = result.get("final_state")
                worker_copy["state"] = result.get("final_state")
                issue_entry = dict(issues.get(str(issue_number)) or {})
                if issue_entry:
                    issue_entry["orchestration_state"] = str(result.get("final_state") or ISSUE_STATE_FAILED)
                    issue_entry["worker_id"] = None
                    issue_entry["pr_number"] = result.get("pr_number") or issue_entry.get("pr_number")
                    issue_entry["pr_url"] = result.get("pr_url") or issue_entry.get("pr_url")
                    issue_entry["updated_at"] = now_iso()
                    issues[str(issue_number)] = issue_entry
        elif is_process_alive(int(worker_copy.get("pid") or 0)):
            issue_entry = dict(issues.get(str(issue_number)) or {})
            if issue_entry:
                run_log = read_run_log(issue_number)
                persisted_review_state = persisted_issue_state_from_review_context(issue_entry)
                issue_entry["orchestration_state"] = (
                    persisted_review_state or candidate_issue_state_from_pipeline(run_log) or ISSUE_STATE_RUNNING
                )
                issue_entry["worker_id"] = int(worker_copy.get("id") or 0)
                issue_entry["updated_at"] = now_iso()
                issues[str(issue_number)] = issue_entry
        else:
            worker_copy["active"] = False
            worker_copy["finished_at"] = now_iso()
            worker_copy["exit_code"] = worker_copy.get("exit_code", 1)
            worker_copy["final_state"] = ISSUE_STATE_FAILED
            worker_copy["state"] = ISSUE_STATE_FAILED
            issue_entry = dict(issues.get(str(issue_number)) or {})
            if issue_entry:
                issue_entry["orchestration_state"] = ISSUE_STATE_FAILED
                issue_entry["blocked_reason"] = "worker process exited without a persisted completion record"
                issue_entry["worker_id"] = None
                issue_entry["updated_at"] = now_iso()
                issues[str(issue_number)] = issue_entry
        refreshed_workers.append(worker_copy)
    state["workers"] = refreshed_workers
    state["issues"] = issues
    return rebuild_scheduler_indexes(state)


def checkout_agent_branch(base_branch: str, branch_name: str) -> None:
    try:
        run_command(["git", "show-ref", "--verify", f"refs/heads/{branch_name}"])
    except subprocess.CalledProcessError:
        run_command(["git", "switch", base_branch], capture_output=True)
        run_command(["git", "switch", "-c", branch_name], capture_output=True)
        return

    run_command(["git", "switch", branch_name], capture_output=True)


def branch_exists(branch_name: str) -> bool:
    try:
        run_command(["git", "show-ref", "--verify", f"refs/heads/{branch_name}"])
    except subprocess.CalledProcessError:
        return False
    return True


def list_worktrees() -> list[WorktreeInfo]:
    output = git_output("worktree", "list", "--porcelain")
    worktrees: list[WorktreeInfo] = []
    current_path: Path | None = None
    current_branch_name: str | None = None

    for line in output.splitlines():
        if not line.strip():
            if current_path is not None:
                worktrees.append(WorktreeInfo(path=current_path, branch=current_branch_name))
            current_path = None
            current_branch_name = None
            continue

        key, _, value = line.partition(" ")
        if key == "worktree":
            current_path = resolve_git_path(value)
        elif key == "branch":
            current_branch_name = value.removeprefix("refs/heads/")

    if current_path is not None:
        worktrees.append(WorktreeInfo(path=current_path, branch=current_branch_name))

    return worktrees


def remove_issue_worktree(worktree_path: Path) -> None:
    run_command(["git", "worktree", "remove", "--force", str(worktree_path)], capture_output=True)


def default_worktree_root_for_repo(repo: str, repository_root: Path) -> Path:
    override = os.environ.get("AGENT_ORCHESTRATOR_WORKTREE_ROOT")
    if override:
        return Path(override).expanduser()

    return repository_root.parent / "agents" / repository_root.name


def resolve_worktree_root(
    requested_root: str | None,
    *,
    repo: str,
    repository_root: Path,
) -> Path:
    if requested_root:
        return Path(requested_root).expanduser()
    return default_worktree_root_for_repo(repo, repository_root)


def worktree_dir_name(branch_name: str) -> str:
    return branch_name.replace("/", "-")


def resolve_issue_worktree_branch(
    issue_number: int,
    expected_branch_name: str,
    worktree_root: Path,
) -> str:
    worktree_path = (worktree_root / worktree_dir_name(expected_branch_name)).expanduser()
    worktrees = list_worktrees()
    existing_by_path = next((item for item in worktrees if item.path == worktree_path), None)
    if (
        existing_by_path is not None
        and branch_belongs_to_issue(existing_by_path.branch, issue_number)
    ):
        return str(existing_by_path.branch)
    return expected_branch_name


def ensure_issue_worktree(
    base_branch: str,
    branch_name: str,
    worktree_root: Path,
    *,
    issue_number: int,
) -> Path:
    worktree_path = (worktree_root / worktree_dir_name(branch_name)).expanduser()
    worktrees = list_worktrees()

    existing_by_path = next((item for item in worktrees if item.path == worktree_path), None)
    existing_by_branch = next((item for item in worktrees if item.branch == branch_name), None)

    if worktree_path.exists():
        if existing_by_path is None:
            raise OrchestratorError(
                f"Worktree path exists but is not registered with Git: {worktree_path}"
            )
        if existing_by_path.branch != branch_name:
            if branch_belongs_to_issue(existing_by_path.branch, issue_number):
                return worktree_path
            found = existing_by_path.branch or "(detached HEAD)"
            raise OrchestratorError(
                f"Worktree path exists but points to `{found}` instead of `{branch_name}`: "
                f"{worktree_path}"
            )
        return worktree_path

    if existing_by_branch is not None and existing_by_branch.path != worktree_path:
        raise OrchestratorError(
            f"Branch `{branch_name}` is already checked out at {existing_by_branch.path}. "
            f"Refusing to create a second worktree."
        )

    worktree_root.mkdir(parents=True, exist_ok=True)
    if branch_exists(branch_name):
        run_command(["git", "worktree", "add", str(worktree_path), branch_name], capture_output=True)
    else:
        run_command(
            ["git", "worktree", "add", "-b", branch_name, str(worktree_path), base_branch],
            capture_output=True,
        )
    return worktree_path


def cleanup_eligible_issue_state(orchestration_state: str) -> bool:
    return orchestration_state in {
        ISSUE_STATE_COMPLETED,
        ISSUE_STATE_FAILED,
        ISSUE_STATE_ESCALATED,
    }


def evaluate_cleanup_candidates(
    *,
    repo: str,
    scheduler_state: dict[str, Any],
) -> list[dict[str, Any]]:
    worker_issues = {
        int(item.get("issue") or 0)
        for item in scheduler_state.get("workers") or []
        if isinstance(item, dict) and item.get("active")
    }
    scheduler_issues = {
        str(key): value
        for key, value in (scheduler_state.get("issues") or {}).items()
        if isinstance(value, dict)
    }
    candidates: list[dict[str, Any]] = []

    for path in list_run_log_paths():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            candidates.append(
                {
                    "issue": 0,
                    "title": path.name,
                    "branch": "",
                    "worktree_path": "",
                    "run_log_path": str(path),
                    "pr_body_path": "",
                    "orchestration_state": ISSUE_STATE_FAILED,
                    "issue_state": "UNKNOWN",
                    "active_worker": False,
                    "eligible": False,
                    "reason": f"invalid run log: {exc}",
                    "exists": False,
                }
            )
            continue
        issue_payload = payload.get("issue") or {}
        issue_number = int(issue_payload.get("number") or 0)
        if issue_number <= 0:
            continue
        worktree_payload = payload.get("worktree") or {}
        if not worktree_payload.get("enabled", False):
            continue
        worktree_path = Path(str(worktree_payload.get("path") or "")).expanduser()
        branch_name = str(payload.get("branch") or "")
        scheduler_issue = dict(scheduler_issues.get(str(issue_number)) or {})
        orchestration_state = str(
            scheduler_issue.get("orchestration_state")
            or candidate_issue_state_from_pipeline(payload)
            or ISSUE_STATE_BLOCKED
        )
        active_worker = issue_number in worker_issues
        try:
            issue_state = str(gh_issue_json(repo, issue_number).get("state") or "")
        except Exception as exc:
            issue_state = str(issue_payload.get("state") or "")
            if not issue_state:
                issue_state = "UNKNOWN"
        issue_state = issue_state.upper()

        eligible = False
        reason: str
        if active_worker:
            reason = "active worker is still assigned"
        elif orchestration_state in {ISSUE_STATE_RUNNING, ISSUE_STATE_REWORK, ISSUE_STATE_WAITING_REVIEW}:
            reason = f"orchestration state is {orchestration_state}"
        elif issue_state == "CLOSED":
            eligible = True
            reason = "issue is closed"
        elif cleanup_eligible_issue_state(orchestration_state):
            eligible = True
            reason = f"orchestration state is {orchestration_state}"
        else:
            reason = f"issue is still {issue_state or 'OPEN'}"

        candidates.append(
            {
                "issue": issue_number,
                "title": str(issue_payload.get("title") or payload.get("issue", {}).get("title") or ""),
                "branch": branch_name,
                "worktree_path": str(worktree_path),
                "run_log_path": str(path),
                "pr_body_path": str(pr_body_path(issue_number)),
                "orchestration_state": orchestration_state,
                "issue_state": issue_state or "OPEN",
                "active_worker": active_worker,
                "eligible": eligible,
                "reason": reason,
                "exists": worktree_path.exists(),
            }
        )

    return candidates


def command_cleanup(args: argparse.Namespace) -> int:
    ensure_gh_available()
    repo = resolve_repo(args.repo)
    scheduler_state = normalize_scheduler_state(read_scheduler_state())
    candidates = evaluate_cleanup_candidates(repo=repo, scheduler_state=scheduler_state)
    removed: list[dict[str, Any]] = []

    if args.apply:
        for candidate in candidates:
            if not candidate["eligible"] or not candidate["exists"]:
                continue
            remove_issue_worktree(Path(candidate["worktree_path"]))
            removed.append(candidate)

    if args.json:
        print_json(
            {
                "repo": repo,
                "mode": "apply" if args.apply else "dry-run",
                "candidates": candidates,
                "removed": removed,
            }
        )
        return 0

    print("Cleanup plan" if not args.apply else "Cleanup applied")
    print(f"  repo: {repo}")
    print(f"  mode: {'apply' if args.apply else 'dry-run'}")
    print(f"  candidates: {len(candidates)}")
    print(f"  eligible: {len([item for item in candidates if item['eligible']])}")
    print(f"  removed: {len(removed)}")
    for candidate in candidates:
        status = "REMOVE" if candidate["eligible"] else "KEEP"
        print(f"#{candidate['issue']} [{status}] {candidate['title']}")
        print(f"  branch: {candidate['branch'] or '-'}")
        print(f"  worktree: {candidate['worktree_path']}")
        print(f"  issue_state: {candidate['issue_state']}")
        print(f"  orchestration_state: {candidate['orchestration_state']}")
        print(f"  reason: {candidate['reason']}")

    return 0


def combine_changed_files(base_branch: str, cwd: Path | None = None) -> list[str]:
    sources = [
        ["git", "diff", "--name-only", f"{base_branch}...HEAD"],
        ["git", "diff", "--name-only", "--cached"],
        ["git", "diff", "--name-only"],
        ["git", "ls-files", "--others", "--exclude-standard"],
    ]
    changed: set[str] = set()
    for source in sources:
        output = run_command(source, cwd=cwd).stdout
        changed.update(line.strip() for line in output.splitlines() if line.strip())
    return sorted(changed)


def validate_paths(changed_files: list[str], allowed_paths: list[str], forbidden_paths: list[str]) -> None:
    violations = collect_path_violations(changed_files, allowed_paths, forbidden_paths)
    if violations:
        joined = "; ".join(violations)
        raise OrchestratorError(f"Changed path validation failed: {joined}")


def run_validations(commands: list[str], cwd: Path | None = None) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for command in commands:
        completed = run_shell_command_in_dir(command, cwd) if cwd is not None else run_shell_command(command)
        results.append(
            {
                "command": command,
                "exit_code": completed.returncode,
                "passed": completed.returncode == 0,
                "stdout": completed.stdout,
                "stderr": completed.stderr,
            }
        )
    return results


def run_shell_command_in_dir(command: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        text=True,
        shell=True,
        capture_output=True,
        check=False,
        cwd=cwd,
    )


def create_review_worktree(pr_number: int, head_sha: str) -> Path:
    if not head_sha:
        raise OrchestratorError(
            f"PR #{pr_number} did not expose a head SHA. Cannot create a detached review worktree."
        )

    shared_state_dir().mkdir(parents=True, exist_ok=True)
    worktree_path = Path(
        tempfile.mkdtemp(prefix=f"pr-{pr_number}-review-", dir=str(shared_state_dir()))
    )
    try:
        run_command(["git", "fetch", "origin", f"pull/{pr_number}/head"], capture_output=True)
        run_command(["git", "worktree", "add", "--detach", str(worktree_path), head_sha], capture_output=True)
    except Exception:
        try:
            run_command(["git", "worktree", "remove", "--force", str(worktree_path)], capture_output=True)
        except Exception:
            shutil.rmtree(worktree_path, ignore_errors=True)
        raise
    return worktree_path


def remove_review_worktree(worktree_path: Path) -> None:
    run_command(["git", "worktree", "remove", "--force", str(worktree_path)], capture_output=True)


def tracked_worktree_modifications(cwd: Path) -> list[str]:
    output = run_command(["git", "status", "--short", "--untracked-files=no"], cwd=cwd).stdout
    modified: list[str] = []
    for line in output.splitlines():
        stripped = line.rstrip()
        if not stripped:
            continue
        path_value = stripped[3:] if len(stripped) > 3 else stripped
        modified.append(path_value)
    return modified


def pending_worktree_changes(cwd: Path) -> list[str]:
    output = run_command(["git", "status", "--short"], cwd=cwd).stdout
    pending: list[str] = []
    for line in output.splitlines():
        stripped = line.rstrip()
        if not stripped:
            continue
        path_value = stripped[3:] if len(stripped) > 3 else stripped
        pending.append(path_value)
    return pending


def ensure_logged_into_worktree(log_payload: dict[str, Any]) -> Path:
    worktree = log_payload.get("worktree") or {}
    worktree_path = Path(str(worktree.get("path") or log_payload["repository_root"])).expanduser()
    if not worktree_path.exists():
        raise OrchestratorError(f"Recorded worktree path does not exist: {worktree_path}")
    return worktree_path


def git_output_in_dir(cwd: Path, *args: str) -> str:
    return git_output(*args, cwd=cwd)


def current_branch_in_dir(cwd: Path) -> str:
    return git_output_in_dir(cwd, "branch", "--show-current")


def commit_all_changes(cwd: Path, message: str) -> str:
    run_command(["git", "add", "--all"], cwd=cwd)
    staged = git_output_in_dir(cwd, "diff", "--cached", "--name-only")
    if not staged:
        raise OrchestratorError("No staged changes were found after validation. Refusing to create an empty commit.")
    run_command(["git", "commit", "-m", message], cwd=cwd)
    return git_output_in_dir(cwd, "rev-parse", "HEAD")


def push_branch(cwd: Path, branch_name: str) -> None:
    run_command(["git", "push", "--set-upstream", "origin", branch_name], cwd=cwd, capture_output=False)


def find_existing_pr(repo: str, branch_name: str) -> dict[str, Any] | None:
    output = run_command(
        [
            "gh",
            "pr",
            "list",
            "--repo",
            repo,
            "--head",
            branch_name,
            "--state",
            "all",
            "--json",
            "number,url",
        ]
    ).stdout
    rows = json.loads(output)
    if not rows:
        return None
    return rows[0]


def branch_has_issue_commit(cwd: Path, base_branch: str, issue_number: int) -> bool:
    try:
        output = run_command(
            [
                "git",
                "log",
                "--format=%s",
                f"{base_branch}..HEAD",
            ],
            cwd=cwd,
        ).stdout
    except subprocess.CalledProcessError:
        return False
    suffix = f"(#{issue_number})"
    return any(line.rstrip().endswith(suffix) for line in output.splitlines())


def idempotent_repo_completion_state(
    log_payload: dict[str, Any],
    *,
    cwd: Path,
) -> dict[str, Any]:
    repo = str(log_payload["repo"])
    branch_name = str(log_payload["branch"])
    issue_number = int(log_payload["issue"]["number"])
    existing_pr = find_existing_pr(repo, branch_name)
    has_issue_commit = branch_has_issue_commit(cwd, str(log_payload["base_branch"]), issue_number)
    return {
        "existing_pr": existing_pr,
        "has_existing_pr": existing_pr is not None,
        "has_issue_commit": has_issue_commit,
        "is_valid": existing_pr is not None and has_issue_commit,
    }


def gh_create_issue(repo: str, title: str, body: str, labels: list[str]) -> dict[str, Any]:
    command = [
        "gh",
        "issue",
        "create",
        "--repo",
        repo,
        "--title",
        title,
        "--body",
        body,
    ]
    for label in labels:
        command.extend(["--label", label])

    completed = run_command(command)
    url = completed.stdout.strip().splitlines()[-1] if completed.stdout.strip() else ""
    number_match = ISSUE_URL_NUMBER_PATTERN.search(url)
    return {
        "title": title,
        "url": url,
        "number": int(number_match.group(1)) if number_match else None,
        "labels": labels,
    }


def gh_issue_snapshot_json(repo: str, issue_number: int) -> dict[str, Any]:
    output = run_command(
        [
            "gh",
            "issue",
            "view",
            str(issue_number),
            "--repo",
            repo,
            "--json",
            "number,title,body,url,state,labels,assignees,milestone",
        ]
    ).stdout
    return json.loads(output)


def gh_update_issue_contract(
    repo: str,
    issue_number: int,
    *,
    body: str | None = None,
    add_labels: list[str] | None = None,
    remove_labels: list[str] | None = None,
) -> None:
    command = ["gh", "issue", "edit", str(issue_number), "--repo", repo]
    temp_path: Path | None = None
    has_edit = False
    if body is not None:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as handle:
            handle.write(body)
            temp_path = Path(handle.name)
        command.extend(["--body-file", str(temp_path)])
        has_edit = True

    for label in add_labels or []:
        command.extend(["--add-label", label])
        has_edit = True
    for label in remove_labels or []:
        command.extend(["--remove-label", label])
        has_edit = True

    if not has_edit:
        return

    try:
        run_command(command)
    finally:
        if temp_path is not None:
            with contextlib.suppress(FileNotFoundError):
                temp_path.unlink()


def gh_issue_comment(repo: str, issue_number: int, body: str) -> None:
    run_command(
        [
            "gh",
            "issue",
            "comment",
            str(issue_number),
            "--repo",
            repo,
            "--body",
            body,
        ]
    )


def normalize_issue_snapshot(issue_json: dict[str, Any]) -> dict[str, Any]:
    labels: list[str] = []
    for label in issue_json.get("labels", []):
        if isinstance(label, dict):
            name = label.get("name")
            if name:
                labels.append(str(name))

    assignees: list[str] = []
    for assignee in issue_json.get("assignees", []):
        if isinstance(assignee, dict):
            login = assignee.get("login")
            if login:
                assignees.append(str(login))

    milestone_title = ""
    milestone = issue_json.get("milestone")
    if isinstance(milestone, dict):
        title = milestone.get("title")
        if title:
            milestone_title = str(title)

    return {
        "number": int(issue_json["number"]),
        "title": str(issue_json.get("title") or ""),
        "body": issue_json.get("body") or "",
        "url": str(issue_json.get("url") or ""),
        "state": str(issue_json.get("state") or ""),
        "labels": sorted(labels),
        "assignees": sorted(assignees),
        "milestone": milestone_title,
    }


def tracked_issue_numbers(issue: IssueContext) -> list[int]:
    tracked = {issue.number}
    tracked.update(extract_referenced_issue_numbers(issue.body))
    return sorted(tracked)


def collect_issue_snapshots(repo: str, issue_numbers: list[int]) -> list[dict[str, Any]]:
    return [
        normalize_issue_snapshot(gh_issue_snapshot_json(repo, issue_number))
        for issue_number in issue_numbers
    ]


def compare_issue_snapshots(
    before_snapshots: list[dict[str, Any]],
    after_snapshots: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    before_by_number = {int(item["number"]): item for item in before_snapshots}
    changed: list[dict[str, Any]] = []

    for after in after_snapshots:
        number = int(after["number"])
        before = before_by_number.get(number)
        if before is None:
            continue
        changed_fields = [
            field
            for field in ("title", "body", "state", "labels", "assignees", "milestone")
            if before.get(field) != after.get(field)
        ]
        if changed_fields:
            changed.append(
                {
                    "number": number,
                    "url": after.get("url") or before.get("url") or "",
                    "changed_fields": changed_fields,
                }
            )

    return changed


def build_issue_normalization_comment(
    issue: IssueContext,
    normalization: IssueNormalization,
    *,
    label_action: str,
    changed_fields: list[str],
) -> str:
    lines = [
        ISSUE_NORMALIZER_COMMENT_TAG,
        f"Issue normalization {'completed' if normalization.successful else 'blocked'} for #{issue.number}.",
        "",
        f"- Status: `{'normalized' if normalization.successful else 'ambiguity-detected'}`",
        f"- Execution mode: `{normalization.execution_mode}`",
        f"- Agent-ready label: `{label_action}`",
        f"- Changed fields: {', '.join(changed_fields) if changed_fields else 'none'}",
    ]
    if normalization.commit_summary:
        lines.append(f"- Commit summary: `{normalization.commit_summary}`")
    if normalization.allowed_paths:
        lines.append(
            "- Allowed paths: " + ", ".join(f"`{path}`" for path in normalization.allowed_paths)
        )
    if normalization.ambiguities:
        lines.append("- Ambiguities:")
        lines.extend(f"  - {value}" for value in normalization.ambiguities)
    else:
        lines.append("- Ambiguities: none")
    return "\n".join(lines)


def apply_issue_normalization(
    repo: str,
    issue: IssueContext,
    normalization: IssueNormalization,
) -> dict[str, Any]:
    before = normalize_issue_snapshot(gh_issue_snapshot_json(repo, issue.number))
    add_labels: list[str] = []
    remove_labels: list[str] = []
    body = None
    label_action = "unchanged"

    if normalization.successful:
        body = normalization.normalized_body
        if ISSUE_NORMALIZER_DEFAULT_LABEL not in issue.labels:
            add_labels.append(ISSUE_NORMALIZER_DEFAULT_LABEL)
            label_action = "added"
        else:
            label_action = "already-present"
    elif ISSUE_NORMALIZER_DEFAULT_LABEL in issue.labels:
        remove_labels.append(ISSUE_NORMALIZER_DEFAULT_LABEL)
        label_action = "removed"
    else:
        label_action = "not-added"

    gh_update_issue_contract(
        repo,
        issue.number,
        body=body,
        add_labels=add_labels,
        remove_labels=remove_labels,
    )
    after = normalize_issue_snapshot(gh_issue_snapshot_json(repo, issue.number))
    changed = compare_issue_snapshots([before], [after])
    changed_fields = changed[0]["changed_fields"] if changed else []
    gh_issue_comment(
        repo,
        issue.number,
        build_issue_normalization_comment(
            issue,
            normalization,
            label_action=label_action,
            changed_fields=changed_fields,
        ),
    )
    return {
        "issue": issue.number,
        "successful": normalization.successful,
        "label_action": label_action,
        "changed_fields": changed_fields,
        "ambiguities": list(normalization.ambiguities),
    }


def validate_execution_outcome(log_payload: dict[str, Any], changed_files: list[str]) -> list[dict[str, Any]]:
    mode = str(log_payload.get("execution_mode") or EXECUTION_MODE_REPO_MUTATION)
    if mode != EXECUTION_MODE_GITHUB_MUTATION:
        log_payload["mutated_issues"] = []
        return []

    tracked_numbers = [int(value) for value in log_payload.get("tracked_issue_numbers") or []]
    if not tracked_numbers:
        raise OrchestratorError(
            "GitHub mutation mode requires at least one tracked issue reference."
        )

    before_snapshots = log_payload.get("tracked_issue_snapshots") or []
    after_snapshots = collect_issue_snapshots(str(log_payload["repo"]), tracked_numbers)
    mutated_issues = compare_issue_snapshots(before_snapshots, after_snapshots)

    log_payload["tracked_issue_snapshots_after"] = after_snapshots
    log_payload["mutated_issues"] = mutated_issues
    if not mutated_issues:
        raise OrchestratorError(
            "GitHub mutation mode requires actual GitHub issue body or metadata updates. "
            "A repository PR with no tracked issue changes is not sufficient completion."
        )
    if not changed_files:
        log_payload["completion_mode"] = EXECUTION_MODE_GITHUB_MUTATION
    return mutated_issues


def prefixed_human_review_title(title: str) -> str:
    normalized = str(title or "").strip()
    if not normalized:
        return HUMAN_REVIEW_TITLE_PREFIX.strip()
    if normalized.startswith(HUMAN_REVIEW_TITLE_PREFIX):
        return normalized
    return f"{HUMAN_REVIEW_TITLE_PREFIX}{normalized}"


def is_orchestrated_pr_title(title: str, issue_number: int) -> bool:
    normalized = str(title or "").strip()
    if not normalized:
        return False
    canonical_prefix = f"Closes #{issue_number}: "
    if normalized.startswith(canonical_prefix):
        return True
    human_review_prefix = f"{HUMAN_REVIEW_TITLE_PREFIX}{canonical_prefix}"
    return normalized.startswith(human_review_prefix)


def resolve_pr_title(issue: IssueContext, existing_title: str | None) -> str:
    if is_orchestrated_pr_title(str(existing_title or ""), issue.number):
        return str(existing_title).strip()
    return build_pr_title(issue)


def sync_review_escalation_pr_metadata(
    repo: str,
    pr: PullRequestContext,
    review_log: dict[str, Any],
) -> dict[str, Any]:
    review_cycle = normalize_review_cycle_payload(review_log.get("review_cycle"))
    labels_to_add = [
        label
        for label in review_cycle.get("escalation_labels") or []
        if label and label not in (pr.labels or [])
    ]
    title_prefix_required = bool(review_cycle.get("title_prefix_required"))
    target_title = (
        prefixed_human_review_title(pr.title)
        if title_prefix_required
        else pr.title
    )
    title_changed = target_title != pr.title

    result = {
        "labels_added": labels_to_add,
        "title_before": pr.title,
        "title_after": target_title,
        "title_changed": title_changed,
        "updated": False,
    }
    if not labels_to_add and not title_changed:
        return result

    command = [
        "gh",
        "pr",
        "edit",
        str(pr.number),
        "--repo",
        repo,
    ]
    if title_changed:
        command.extend(["--title", target_title])
    for label in labels_to_add:
        command.extend(["--add-label", label])
    run_command(command, capture_output=False)
    result["updated"] = True
    return result


def sync_review_ready_for_review(repo: str, pr: PullRequestContext, review_log: dict[str, Any]) -> dict[str, Any]:
    approved_outcome = review_log["overall_outcome"] in {
        REVIEW_STATUS_PASS,
        REVIEW_OUTCOME_PASS_WITH_FINDINGS,
    }
    result = {
        "approved_outcome": approved_outcome,
        "draft_before": pr.is_draft,
        "draft_after": pr.is_draft,
        "updated": False,
    }
    if not approved_outcome or not pr.is_draft:
        return result

    run_command(
        [
            "gh",
            "pr",
            "ready",
            str(pr.number),
            "--repo",
            repo,
        ],
        capture_output=False,
    )
    result["draft_after"] = False
    result["updated"] = True
    return result


def create_or_update_pr(log_payload: dict[str, Any], pr_path: Path) -> dict[str, Any]:
    ensure_gh_available()
    repo = str(log_payload["repo"])
    branch_name = str(log_payload["branch"])
    existing_pr = find_existing_pr(repo, branch_name)
    draft = bool(log_payload.get("pr", {}).get("draft", True))

    if existing_pr is not None:
        run_command(
            [
                "gh",
                "pr",
                "edit",
                str(existing_pr["number"]),
                "--repo",
                repo,
                "--title",
                str(log_payload["pr"]["title"]),
                "--body-file",
                str(pr_path),
            ],
            capture_output=False,
        )
        return {"number": existing_pr["number"], "url": existing_pr["url"], "created": False}

    command = [
        "gh",
        "pr",
        "create",
        "--repo",
        repo,
        "--base",
        str(log_payload["base_branch"]),
        "--head",
        branch_name,
        "--title",
        str(log_payload["pr"]["title"]),
        "--body-file",
        str(pr_path),
    ]
    if draft:
        command.append("--draft")
    completed = run_command(command)
    pr_url = completed.stdout.strip().splitlines()[-1] if completed.stdout.strip() else ""
    created_pr = find_existing_pr(repo, branch_name)
    if created_pr is not None:
        return {"number": created_pr["number"], "url": created_pr["url"], "created": True}
    return {"number": None, "url": pr_url, "created": True}


def build_pr_title(issue: IssueContext) -> str:
    return f"Closes #{issue.number}: {ISSUE_PREFIX_PATTERN.sub('', issue.title).strip()}"


def build_commit_message(issue: IssueContext, commit_summary: str | None = None) -> str:
    summary = commit_summary.strip() if commit_summary else resolve_commit_summary(issue)
    summary = COMMIT_MESSAGE_SUFFIX_PATTERN.sub("", summary).strip()
    if not summary:
        raise OrchestratorError(f"Issue #{issue.number} produced an empty commit summary.")
    return f"{summary} (#{issue.number})"


def build_execution_prompt(issue: IssueContext, extracted_prompt: str) -> str:
    commit_message = build_commit_message(issue)
    prompt = extracted_prompt.rstrip()
    instructions = [
        "",
        "Additional orchestration instructions:",
        f"- If you create or propose a commit message, use exactly this format: `{commit_message}`.",
        "- The commit subject must be a past tense summary followed by the exact GitHub issue reference in parentheses.",
        f"- Always keep the trailing `(#{issue.number})` suffix unchanged.",
    ]
    return "\n".join([prompt, *instructions]).strip()


def relevant_review_thread_comment_ids(
    review_threads: list[dict[str, Any]],
) -> tuple[set[str], set[int]]:
    node_ids: set[str] = set()
    database_ids: set[int] = set()

    for thread in review_threads:
        if not isinstance(thread, dict):
            continue
        if bool(thread.get("isResolved")) or bool(thread.get("isOutdated")):
            continue
        comments = ((thread.get("comments") or {}).get("nodes") or [])
        if not isinstance(comments, list):
            continue
        for comment in comments:
            if not isinstance(comment, dict):
                continue
            node_id = str(comment.get("id") or "").strip()
            if node_id:
                node_ids.add(node_id)
            database_id = comment.get("databaseId")
            if database_id is None:
                continue
            try:
                database_ids.add(int(database_id))
            except (TypeError, ValueError):
                continue

    return node_ids, database_ids


def normalize_inline_review_comments(
    comments: list[dict[str, Any]],
    *,
    relevant_node_ids: set[str] | None = None,
    relevant_database_ids: set[int] | None = None,
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for comment in comments:
        if not isinstance(comment, dict):
            continue
        body = str(comment.get("body") or "").strip()
        if not body:
            continue
        comment_id = comment.get("id")
        comment_node_id = str(comment.get("node_id") or "").strip()
        if relevant_node_ids is not None or relevant_database_ids is not None:
            matches_relevant_thread = False
            if relevant_node_ids is not None and comment_node_id and comment_node_id in relevant_node_ids:
                matches_relevant_thread = True
            if (
                not matches_relevant_thread
                and relevant_database_ids is not None
                and comment_id is not None
            ):
                try:
                    matches_relevant_thread = int(comment_id) in relevant_database_ids
                except (TypeError, ValueError):
                    matches_relevant_thread = False
            if not matches_relevant_thread:
                continue
        user = comment.get("user") if isinstance(comment.get("user"), dict) else {}
        normalized.append(
            {
                "id": int(comment_id) if comment_id is not None else None,
                "path": str(comment.get("path") or ""),
                "line": int(comment["line"]) if comment.get("line") is not None else None,
                "side": str(comment.get("side") or ""),
                "commit_id": str(comment.get("commit_id") or ""),
                "created_at": str(comment.get("created_at") or ""),
                "url": str(comment.get("html_url") or comment.get("url") or ""),
                "author": str(user.get("login") or ""),
                "body": body,
            }
        )
    return sorted(
        normalized,
        key=lambda item: (
            str(item.get("path") or ""),
            -1 if item.get("line") is None else int(item["line"]),
            -1 if item.get("id") is None else int(item["id"]),
        ),
    )


def load_review_delta(repo: str, pr_number: int) -> dict[str, Any]:
    pr = parse_pull_request(gh_pr_json(repo, pr_number))
    review_log = read_review_log(pr_number)
    if review_log is None:
        raise OrchestratorError(
            f"Structured review summary for PR #{pr_number} was not found at {review_log_path(pr_number)}."
        )
    persisted_head_sha = str(((review_log.get("pr") or {}).get("head_sha")) or "").strip()
    if not persisted_head_sha:
        persisted_head_sha = str(
            (((review_log.get("structured_summary") or {}).get("review_cycle_metadata") or {}).get("pr_head_sha"))
            or ""
        ).strip()
    structured_summary = review_log.get("structured_summary") or normalize_review_summary(review_log)
    review_threads = gh_pr_review_threads(repo, pr_number)
    relevant_node_ids, relevant_database_ids = relevant_review_thread_comment_ids(review_threads)
    inline_comments = normalize_inline_review_comments(
        gh_pr_review_comments(repo, pr_number),
        relevant_node_ids=relevant_node_ids,
        relevant_database_ids=relevant_database_ids,
    )
    return {
        "pr": {
            "number": pr.number,
            "title": pr.title,
            "url": pr.url,
            "base_branch": pr.base_branch,
            "head_branch": pr.head_branch,
            "head_sha": pr.head_sha,
            "is_draft": pr.is_draft,
        },
        "source_issue": extract_source_issue_number_from_pr_body(pr.body),
        "persisted_head_sha": persisted_head_sha or None,
        "structured_summary": structured_summary,
        "inline_comments": inline_comments,
        "review_log_path": str(review_log_path(pr_number)),
    }


def validate_review_delta(log_payload: dict[str, Any], review_delta: dict[str, Any]) -> None:
    issue_number = int(log_payload["issue"]["number"])
    source_issue = review_delta.get("source_issue")
    if source_issue is not None and int(source_issue) != issue_number:
        raise OrchestratorError(
            f"Review delta PR #{review_delta['pr']['number']} belongs to issue #{source_issue}, "
            f"not issue #{issue_number}."
        )

    recorded_branch = str(log_payload["branch"])
    review_branch = str((review_delta.get("pr") or {}).get("head_branch") or "")
    if review_branch and review_branch != recorded_branch:
        raise OrchestratorError(
            f"Review delta PR #{review_delta['pr']['number']} uses branch `{review_branch}`, "
            f"but issue #{issue_number} is orchestrated on `{recorded_branch}`."
        )

    persisted_head_sha = str(review_delta.get("persisted_head_sha") or "").strip()
    live_head_sha = str((review_delta.get("pr") or {}).get("head_sha") or "").strip()
    if persisted_head_sha and live_head_sha and persisted_head_sha != live_head_sha:
        raise OrchestratorError(
            f"Review delta PR #{review_delta['pr']['number']} is stale: persisted review log head SHA "
            f"`{persisted_head_sha}` does not match live PR head SHA `{live_head_sha}`."
        )


def build_rework_prompt(
    issue: IssueContext,
    extracted_prompt: str,
    review_delta: dict[str, Any],
) -> str:
    prompt = build_execution_prompt(issue, extracted_prompt)
    review_delta_json = json.dumps(
        review_delta.get("structured_summary") or {},
        ensure_ascii=True,
        indent=2,
    )
    inline_comments_json = json.dumps(
        review_delta.get("inline_comments") or [],
        ensure_ascii=True,
        indent=2,
    )
    pr = review_delta["pr"]
    additions = [
        "",
        "Review-delta rework instructions:",
        f"- This is a rework pass for existing PR #{pr['number']}: {pr['url']}.",
        f"- Preserve the existing PR branch `{pr['head_branch']}` and update the existing PR instead of creating a new one.",
        "- Consume the structured review summary and inline review comments below before changing code.",
        "- Address the review delta without unnecessarily reimplementing already accepted behavior.",
        "- Re-run the full validation commands after the rework pass and record the results in the PR body.",
        "- Preserve deterministic review-summary structures and keep review-cycle tracking compatible with the existing PR.",
        "",
        "Structured review summary:",
        "```json",
        review_delta_json,
        "```",
        "",
        "Inline review comments:",
        "```json",
        inline_comments_json,
        "```",
    ]
    return "\n".join([prompt, *additions]).strip()


def build_follow_up_issue_body(entry: dict[str, Any], log: dict[str, Any]) -> str:
    issue = log["issue"]
    lines = [
        "## Summary",
        "",
        entry["summary"],
        "",
        "## Context",
        "",
        f"- Discovered while completing #{issue['number']}: {issue['title']}",
        f"- Source issue: {issue['url']}",
        f"- Source branch: `{log['branch']}`",
        "- This follow-up was split into its own issue to preserve the scope of the source PR.",
    ]

    pr_url = str(log.get("pr", {}).get("url") or "").strip()
    if pr_url:
        lines.append(f"- Source PR: {pr_url}")

    depends_on = entry.get("depends_on")
    if depends_on is not None:
        lines.extend(
            [
                "",
                "## Dependencies",
                "",
                f"Depends on #{depends_on}",
            ]
        )

    return "\n".join(lines) + "\n"


def follow_up_issue_identity(entry: dict[str, Any]) -> tuple[str, str, int | None, tuple[str, ...]]:
    labels = tuple(sorted(str(label) for label in entry.get("labels") or [] if str(label).strip()))
    depends_on = entry.get("depends_on")
    return (
        str(entry.get("title") or "").strip(),
        str(entry.get("summary") or "").strip(),
        int(depends_on) if depends_on is not None else None,
        labels,
    )


def create_follow_up_issues(log_payload: dict[str, Any]) -> list[dict[str, Any]]:
    ensure_gh_available()
    repo = str(log_payload["repo"])
    follow_ups = log_payload.get("follow_up_issues") or []
    created = log_payload.setdefault("created_follow_up_issues", [])
    created_entries = {follow_up_issue_identity(item) for item in created}
    new_entries: list[dict[str, Any]] = []

    for entry in follow_ups:
        identity = follow_up_issue_identity(entry)
        if identity in created_entries:
            continue
        issue_info = gh_create_issue(
            repo,
            str(entry["title"]),
            build_follow_up_issue_body(entry, log_payload),
            [str(label) for label in entry.get("labels") or []],
        )
        issue_info["summary"] = str(entry.get("summary") or "")
        issue_info["depends_on"] = entry.get("depends_on")
        created.append(issue_info)
        created_entries.add(identity)
        new_entries.append(issue_info)

    return new_entries


def build_pr_body(log: dict[str, Any]) -> str:
    issue = log["issue"]
    validation_results = log.get("validation_results", [])
    changed_files = log.get("changed_files", [])
    execution_mode = str(log.get("execution_mode") or EXECUTION_MODE_REPO_MUTATION)
    task_contract = log.get("task_contract") or {}
    follow_up_lines = render_follow_up_issues(log.get("follow_up_issues") or [])
    mutated_issue_lines = []
    for item in log.get("mutated_issues", []):
        fields = ", ".join(str(field) for field in item.get("changed_fields") or [])
        mutated_issue_lines.append(f"- #{item['number']} ({fields})")
    if not mutated_issue_lines:
        mutated_issue_lines = ["- None recorded."]
    dependency_lines = []
    for dependency in log.get("dependencies", []):
        state = "closed" if not dependency["blocking"] else dependency["state"]
        dependency_lines.append(f"- #{dependency['issue']} ({state})")
    if not dependency_lines:
        dependency_lines = ["- None"]

    validation_lines = []
    if validation_results:
        for result in validation_results:
            status = "passed" if result["passed"] else "failed"
            validation_lines.append(f"- `{result['command']}` ({status})")
    else:
        validation_lines.append("- No validation commands were recorded.")

    changed_lines = [f"- `{path_value}`" for path_value in changed_files] or ["- No tracked changes yet."]
    expected_output_lines = [f"- {value}" for value in task_contract.get("expected_output", [])] or [
        "- No expected output bullets were recorded."
    ]
    acceptance_lines = [f"- {value}" for value in task_contract.get("acceptance_criteria", [])] or [
        "- No acceptance criteria bullets were recorded."
    ]
    allowed_lines = [f"- {value}" for value in log.get("allowed_paths", [])] or ["- None recorded."]
    forbidden_lines = [f"- {value}" for value in log.get("forbidden_paths", [])] or ["- None recorded."]
    execution_prompt = (
        str(log.get("source_execution_prompt") or log.get("execution_prompt") or "").strip()
        or "No execution prompt was recorded."
    )
    execution = log.get("agent") or log.get("codex") or {}
    codex_command = str(execution.get("command") or "").strip()
    codex_lines = [f"- Command: `{codex_command}`"] if codex_command else ["- Command: not recorded"]
    codex_lines.insert(0, f"- Provider: `{log.get('provider', 'codex')}`")
    if log.get("provider") == "claude":
        codex_lines.extend([
            "- Design approval: human review required; automated validation is not approval.",
            f"- Design attempts: {(log.get('design') or {}).get('attempts', 0)}",
            f"- Design iteration limit: {(log.get('design') or {}).get('max_iterations', 3)}",
        ])
    codex_exit_code = execution.get("exit_code")
    if codex_exit_code is not None:
        codex_lines.append(f"- Exit code: `{codex_exit_code}`")
    commit_sha = str(log.get("commit", {}).get("sha") or "").strip()
    if commit_sha:
        codex_lines.append(f"- Commit: `{commit_sha}`")
    commit_message = str(log.get("commit", {}).get("message") or "").strip()
    if commit_message:
        codex_lines.append(f"- Commit message: `{commit_message}`")
    pr_url = str(log.get("pr", {}).get("url") or "").strip()
    if pr_url:
        codex_lines.append(f"- Pull request: {pr_url}")
    review_cycle = normalize_review_cycle_payload(log.get("review_cycle"))
    review_cycle_lines = [
        f"- Completed automated review cycles: {review_cycle['completed_cycles']}",
        f"- Current automated review cycle: {review_cycle['current_cycle']}",
        f"- Maximum automated review cycles: {review_cycle['max_cycles']}",
        (
            f"- Last reviewed head SHA: `{review_cycle['last_reviewed_head_sha']}`"
            if review_cycle.get("last_reviewed_head_sha")
            else "- Last reviewed head SHA: not reviewed yet"
        ),
        f"- Automation status: `{review_cycle['automation_status']}`",
        f"- Escalation status: `{review_cycle['escalation_status']}`",
        f"- Next action: {review_cycle['next_action']}",
        "- Repeat automated review of the same PR head SHA is blocked to prevent review loops.",
    ]
    if review_cycle.get("escalation_reason"):
        review_cycle_lines.append(f"- Escalation reason: {review_cycle['escalation_reason']}")

    return "\n".join(
        [
            f"# PR for issue #{issue['number']}",
            "",
            "## Summary",
            f"- Closes #{issue['number']}",
            f"- Issue title: {issue['title']}",
            f"- Source issue: {issue['url']}",
            f"- Execution mode: `{execution_mode}`",
            f"- Agent branch: `{log['branch']}`",
            f"- Base branch: `{log['base_branch']}`",
            "",
            "## Review Context",
            *expected_output_lines,
            "",
            "## Acceptance Criteria",
            *acceptance_lines,
            "",
            "## Review Cycle",
            *review_cycle_lines,
            "",
            "## Follow-up Issues",
            *follow_up_lines,
            "",
            "## Scope Guardrails",
            "Allowed paths:",
            *allowed_lines,
            "Forbidden paths:",
            *forbidden_lines,
            "",
            "## Agent Execution Prompt",
            "```md",
            execution_prompt,
            "```",
            "",
            "## Dependency Check",
            *dependency_lines,
            "",
            "## Validation",
            *validation_lines,
            "",
            "## Automation",
            *codex_lines,
            "",
            "## GitHub Issue Mutations",
            *mutated_issue_lines,
            "",
            "## Changed Files",
            *changed_lines,
            "",
            "## Notes",
            "- Review the implementation against the issue prompt, expected output, and acceptance criteria.",
            "- This PR was prepared by the local agent orchestrator and is never auto-merged.",
            "",
        ]
    )


def build_review_summary(review_log: dict[str, Any]) -> str:
    structured_summary = review_log.get("structured_summary") or normalize_review_summary(review_log)
    outcome = structured_summary["review_outcome"]
    validations = structured_summary["validations"]
    blockers = structured_summary["blockers"]
    warnings = structured_summary["warnings"]
    follow_ups = structured_summary["follow_ups"]
    cycle = structured_summary["review_cycle_metadata"]
    checklist_lines: list[str] = []
    for item in review_log.get("checklist") or []:
        finding_summary = ", ".join(
            f"{finding['severity']} ({'blocking' if finding['blocking'] else 'non-blocking'})"
            for finding in item.get("findings") or []
        ) or "none"
        checklist_lines.extend(
            [
                f"### {item['name']}",
                f"- Status: `{item['status']}`",
                f"- Findings: {finding_summary}",
                f"- Rule: {item['rule']}",
                f"- Evidence: {item['evidence']}",
                f"- Next action: {item['next_action']}",
                "",
            ]
        )

    validation_lines = [
        (
            f"- `{result['command']}` ({'passed' if result['passed'] else 'failed'}; "
            f"exit_code={result['exit_code']})"
        )
        for result in validations.get("results") or []
    ]
    if not validation_lines:
        validation_lines.append(
            "- Validation commands were not re-run."
            if not validations["re_run_requested"]
            else "- No validation commands were available to re-run."
        )

    blocker_lines = [
        f"- `{finding['severity']}` {finding['check']}: {finding['summary']} ({finding['details']})"
        for finding in blockers
    ] or ["- None."]
    warning_lines = [
        f"- `{finding['severity']}` {finding['check']}: {finding['summary']} ({finding['details']})"
        for finding in warnings
    ] or ["- None."]
    follow_up_lines = [
        f"- `{finding['severity']}` {finding['check']}: {finding['summary']} ({finding['details']})"
        for finding in follow_ups.get("findings") or []
    ]
    for entry in follow_ups.get("entries") or []:
        line = f"- {entry['title']}: {entry['summary']}"
        if entry.get("depends_on") is not None:
            line += f" (depends on #{entry['depends_on']})"
        follow_up_lines.append(line)
    if not follow_up_lines:
        follow_up_lines.append("- None.")

    changed_lines = [f"- `{path_value}`" for path_value in review_log.get("changed_files") or []] or ["- None recorded."]

    return "\n".join(
        [
            f"# Review Summary for PR #{outcome['pr_number']}",
            "",
            "## Review Outcome",
            f"- Overall outcome: `{outcome['overall_outcome']}`",
            f"- Blocking findings: {outcome['blocking_findings_count']}",
            f"- Warning findings: {outcome['warning_findings_count']}",
            f"- Follow-up findings: {outcome['follow_up_findings_count']}",
            f"- Pull request: {outcome['pr_url']}",
            f"- Title: {outcome['pr_title']}",
            f"- Base branch: `{outcome['base_branch']}`",
            f"- Head branch: `{outcome['head_branch']}`",
            f"- Source issue: {outcome['source_issue']}",
            "",
            "## Validations",
            f"- Re-run requested: `{str(validations['re_run_requested']).lower()}`",
            f"- Recorded validations: {validations['recorded_validations_count']}",
            f"- Re-run validations: {validations['re_run_validations_count']}",
            f"- Passed re-runs: {validations['passed_re_runs_count']}",
            f"- Failed re-runs: {validations['failed_re_runs_count']}",
            f"- Side effects: {validations['side_effect_count']}",
            *validation_lines,
            *[
                f"- Side effect: `{path_value}`"
                for path_value in validations.get("side_effects") or []
            ],
            "",
            "## Blockers",
            *blocker_lines,
            "",
            "## Warnings",
            *warning_lines,
            "",
            "## Follow-Ups",
            *follow_up_lines,
            "",
            "## Checklist",
            *checklist_lines,
            "## Changed Files",
            *changed_lines,
            "",
            "## Review-Cycle Metadata",
            f"- Reviewed at: `{cycle['reviewed_at']}`",
            f"- Repository: `{cycle['repo']}`",
            f"- PR number: {cycle['pr_number']}",
            f"- PR head SHA: `{cycle['pr_head_sha']}`",
            f"- PR draft: `{str(cycle['pr_is_draft']).lower()}`",
            f"- Completed automated cycles: {cycle['completed_cycles']}",
            f"- Current automated cycle: {cycle['current_cycle']}",
            f"- Attempted automated cycle: {cycle['attempted_cycle']}",
            f"- Maximum automated cycles: {cycle['max_cycles']}",
            f"- Current head already reviewed: `{str(cycle['current_head_previously_reviewed']).lower()}`",
            f"- Automated review blocked: `{str(cycle['automated_review_blocked']).lower()}`",
            f"- Automation status: `{cycle['automation_status']}`",
            f"- Escalation required: `{str(cycle['escalation_required']).lower()}`",
            f"- Escalation status: `{cycle['escalation_status']}`",
            f"- Escalation reason: {cycle['escalation_reason']}",
            f"- Escalation reason code: `{cycle['escalation_reason_code']}`",
            f"- Maximum cycles reached: `{str(cycle['max_cycles_reached']).lower()}`",
            (
                f"- Escalation labels: {', '.join(f'`{label}`' for label in cycle['escalation_labels'])}"
                if cycle["escalation_labels"]
                else "- Escalation labels: none"
            ),
            f"- Title prefix required: `{str(cycle['title_prefix_required']).lower()}`",
            f"- Title prefix applied: `{str(cycle['title_prefix_applied']).lower()}`",
            f"- Escalation PR title: {cycle['escalation_pr_title']}",
            f"- Next action: {cycle['next_action']}",
            f"- Checklist entries: {cycle['checklist_count']}",
            f"- Total findings: {cycle['total_findings_count']}",
            f"- Review-cycle state path: `{cycle['state_path']}`",
            f"- Summary path: `{cycle['summary_path']}`",
            f"- Log path: `{cycle['log_path']}`",
            "",
        ]
    )


def normalize_review_summary(review_log: dict[str, Any]) -> dict[str, Any]:
    findings = review_log.get("findings") or []
    follow_up_entries = review_log.get("follow_up_issues") or []
    blockers = [finding for finding in findings if finding.get("blocking")]
    follow_up_findings = [
        finding for finding in findings if not finding.get("blocking") and finding.get("check") == "Follow-Up Issue Quality"
    ]
    warnings = [
        finding for finding in findings if not finding.get("blocking") and finding.get("check") != "Follow-Up Issue Quality"
    ]
    validation_runs = review_log.get("validation_runs") or []
    validation_side_effects = review_log.get("validation_side_effects") or []
    pr = review_log["pr"]
    source_issue = review_log.get("source_issue")

    return {
        "review_outcome": {
            "overall_outcome": review_log["overall_outcome"],
            "blocking_findings_count": len(blockers),
            "warning_findings_count": len(warnings),
            "follow_up_findings_count": len(follow_up_findings),
            "pr_number": pr["number"],
            "pr_title": pr["title"],
            "pr_url": pr["url"],
            "base_branch": pr["base_branch"],
            "head_branch": pr["head_branch"],
            "source_issue": source_issue if source_issue is not None else "Not detected from PR body.",
        },
        "validations": {
            "re_run_requested": bool(review_log.get("validation_re_run_requested")),
            "recorded_validations_count": len(review_log.get("recorded_validation_results") or []),
            "re_run_validations_count": len(validation_runs),
            "passed_re_runs_count": sum(1 for item in validation_runs if item.get("passed")),
            "failed_re_runs_count": sum(1 for item in validation_runs if not item.get("passed")),
            "side_effect_count": len(validation_side_effects),
            "side_effects": validation_side_effects,
            "results": validation_runs,
        },
        "blockers": blockers,
        "warnings": warnings,
        "follow_ups": {
            "findings": follow_up_findings,
            "entries": follow_up_entries,
        },
        "review_cycle_metadata": {
            "reviewed_at": review_log["reviewed_at"],
            "repo": review_log["repo"],
            "pr_number": pr["number"],
            "pr_head_sha": pr["head_sha"],
            "pr_is_draft": pr["is_draft"],
            "completed_cycles": int((review_log.get("review_cycle") or {}).get("completed_cycles") or 0),
            "current_cycle": int((review_log.get("review_cycle") or {}).get("current_cycle") or 0),
            "attempted_cycle": int((review_log.get("review_cycle") or {}).get("attempted_cycle") or 0),
            "max_cycles": int((review_log.get("review_cycle") or {}).get("max_cycles") or DEFAULT_MAX_REVIEW_CYCLES),
            "current_head_previously_reviewed": bool((review_log.get("review_cycle") or {}).get("current_head_previously_reviewed")),
            "automated_review_blocked": bool((review_log.get("review_cycle") or {}).get("automated_review_blocked")),
            "automation_status": str((review_log.get("review_cycle") or {}).get("automation_status") or REVIEW_AUTOMATION_STATUS_PENDING),
            "escalation_required": bool((review_log.get("review_cycle") or {}).get("escalation_required")),
            "escalation_status": str((review_log.get("review_cycle") or {}).get("escalation_status") or REVIEW_ESCALATION_STATUS_NOT_REQUIRED),
            "escalation_reason": str((review_log.get("review_cycle") or {}).get("escalation_reason") or "None."),
            "escalation_reason_code": str((review_log.get("review_cycle") or {}).get("escalation_reason_code") or "none"),
            "max_cycles_reached": bool((review_log.get("review_cycle") or {}).get("max_cycles_reached")),
            "escalation_labels": [
                str(label)
                for label in (review_log.get("review_cycle") or {}).get("escalation_labels") or []
                if str(label).strip()
            ],
            "title_prefix_required": bool((review_log.get("review_cycle") or {}).get("title_prefix_required")),
            "title_prefix_applied": bool((review_log.get("review_cycle") or {}).get("title_prefix_applied")),
            "escalation_pr_title": str((review_log.get("review_cycle") or {}).get("escalation_pr_title") or pr["title"]),
            "next_action": str((review_log.get("review_cycle") or {}).get("next_action") or "No next action recorded."),
            "checklist_count": len(review_log.get("checklist") or []),
            "total_findings_count": len(findings),
            "state_path": str((review_log.get("review_cycle") or {}).get("state_path") or ""),
            "summary_path": review_log.get("summary_path") or "",
            "log_path": review_log.get("log_path") or "",
        },
    }


def review_pull_request(
    pr: PullRequestContext,
    *,
    repo: str,
    run_validation_commands: bool,
) -> dict[str, Any]:
    changed_files = gh_pr_changed_files(repo, pr.number)
    body_changed_files = extract_changed_files_from_pr_body(pr.body)
    recorded_validation_results = extract_validation_results_from_pr_body(pr.body)
    dependency_results = extract_dependency_results_from_pr_body(pr.body)
    follow_up_issues = parse_follow_up_issues(pr.body)
    source_issue = extract_source_issue_number_from_pr_body(pr.body)
    review_cycle = prepare_review_cycle(pr, repo, source_issue)

    if review_cycle["automated_review_blocked"]:
        blocking_finding = review_finding(
            check="Review Cycle Control",
            severity=REVIEW_SEVERITY_CRITICAL,
            summary=(
                "Automated review loop prevention blocked this review."
                if not review_cycle["escalation_required"]
                else "Automated review cycle budget was exhausted and human review is required."
            ),
            details=[
                f"current automated cycle: {review_cycle['current_cycle']}",
                f"attempted automated cycle: {review_cycle['attempted_cycle']}",
                f"maximum automated cycles: {review_cycle['max_cycles']}",
                str(review_cycle.get("escalation_reason") or "No escalation reason recorded."),
            ],
            blocking=True,
        )
        checklist = [
            attach_review_findings(
                review_entry(
                    "Review Cycle Control",
                    REVIEW_STATUS_FAIL,
                    "Automated review must not loop on the same PR head SHA and must escalate to human review after the maximum number of review cycles.",
                    [
                        f"completed automated cycles: {review_cycle['completed_cycles']}",
                        f"current automated cycle: {review_cycle['current_cycle']}",
                        f"attempted automated cycle: {review_cycle['attempted_cycle']}",
                        f"maximum automated cycles: {review_cycle['max_cycles']}",
                        str(review_cycle.get("escalation_reason") or "No escalation reason recorded."),
                    ],
                    str(review_cycle["next_action"]),
                ),
                [blocking_finding],
            )
        ]
        return finalize_review_log(
            pr=pr,
            repo=repo,
            source_issue=source_issue,
            run_validation_commands=False,
            changed_files=changed_files,
            follow_up_issues=follow_up_issues,
            recorded_validation_results=recorded_validation_results,
            checklist=checklist,
            validation_runs=[],
            validation_side_effects=[],
            review_cycle=review_cycle,
        )

    validation_runs: list[dict[str, Any]] = []
    validation_side_effects: list[str] = []
    if run_validation_commands and recorded_validation_results:
        worktree_path = create_review_worktree(pr.number, pr.head_sha)
        try:
            validation_runs = run_validations(
                [str(item["command"]) for item in recorded_validation_results],
                cwd=worktree_path,
            )
            validation_side_effects = tracked_worktree_modifications(worktree_path)
        finally:
            remove_review_worktree(worktree_path)

    allowed_paths = extract_path_block(pr.body, "Allowed paths")
    forbidden_paths = extract_path_block(pr.body, "Forbidden paths")
    path_violations = collect_path_violations(changed_files, allowed_paths, forbidden_paths)

    checklist: list[dict[str, Any]] = []
    checklist.append(
        attach_review_findings(
            review_entry(
                "Review Cycle Control",
                REVIEW_STATUS_PASS,
                "Automated review must not loop on the same PR head SHA and must escalate to human review after the maximum number of review cycles.",
                [
                    f"completed automated cycles before this review: {review_cycle['completed_cycles']}",
                    f"current automated cycle: {review_cycle['current_cycle']}",
                    f"attempted automated cycle: {review_cycle['attempted_cycle']}",
                    f"maximum automated cycles: {review_cycle['max_cycles']}",
                    f"head SHA already reviewed: {str(review_cycle['current_head_previously_reviewed']).lower()}",
                ],
                "No action required.",
            ),
            [],
        )
    )

    scope_failures: list[str] = []
    missing_from_pr_body = sorted(set(changed_files) - set(body_changed_files))
    missing_from_live_diff = sorted(set(body_changed_files) - set(changed_files))
    if missing_from_pr_body:
        scope_failures.append(
            "live diff contains files not listed in the PR body: "
            + ", ".join(missing_from_pr_body)
        )
    if missing_from_live_diff:
        scope_failures.append(
            "PR body lists files not present in the live diff: "
            + ", ".join(missing_from_live_diff)
        )
    if path_violations:
        scope_failures.extend(path_violations)
    checklist.append(
        attach_review_findings(
            review_entry(
            "Scope Discipline",
            REVIEW_STATUS_FAIL if scope_failures else REVIEW_STATUS_PASS,
            "The PR should match the documented scope and changed-file inventory.",
            [
                f"live changed files: {len(changed_files)}",
                f"PR body changed files: {len(body_changed_files)}",
                *scope_failures,
            ],
            "Update the PR so the live diff and documented scope match exactly."
            if scope_failures
            else "No action required.",
            ),
            [
                review_finding(
                    check="Scope Discipline",
                    severity=REVIEW_SEVERITY_HIGH,
                    summary="The live diff and the documented PR scope do not match.",
                    details=scope_failures,
                    blocking=True,
                )
            ]
            if scope_failures
            else [],
        )
    )

    checklist.append(
        attach_review_findings(
            review_entry(
            "Allowed Path Compliance",
            REVIEW_STATUS_FAIL if path_violations else REVIEW_STATUS_PASS,
            "Every changed file must stay inside allowed paths and outside forbidden paths.",
            [
                f"allowed paths: {', '.join(allowed_paths) or 'none recorded'}",
                f"forbidden paths: {', '.join(forbidden_paths) or 'none recorded'}",
                *path_violations,
            ],
            "Remove or relocate the violating file changes."
            if path_violations
            else "No action required.",
            ),
            [
                review_finding(
                    check="Allowed Path Compliance",
                    severity=REVIEW_SEVERITY_HIGH,
                    summary="One or more changed files violate the allowed or forbidden path guardrails.",
                    details=path_violations,
                    blocking=True,
                )
            ]
            if path_violations
            else [],
        )
    )

    validation_failures: list[str] = []
    if not recorded_validation_results:
        validation_failures.append("no recorded validation commands were found in the PR body")
    for recorded in recorded_validation_results:
        if not recorded["passed"]:
            validation_failures.append(f"recorded validation failed: {recorded['command']}")
    rerun_by_command = {str(item["command"]): item for item in validation_runs}
    for recorded in recorded_validation_results:
        rerun = rerun_by_command.get(str(recorded["command"]))
        if rerun is not None and not rerun["passed"]:
            validation_failures.append(f"validation re-run failed: {recorded['command']}")
    if validation_side_effects:
        validation_failures.append(
            "validation re-run modified tracked files in the detached review worktree: "
            + ", ".join(validation_side_effects)
        )
    checklist.append(
        attach_review_findings(
            review_entry(
            "Validation Success",
            REVIEW_STATUS_FAIL if validation_failures else REVIEW_STATUS_PASS,
            "Required validation commands must be recorded, succeed, and leave source files unchanged.",
            [
                f"recorded validations: {len(recorded_validation_results)}",
                f"validation re-runs: {len(validation_runs)}",
                f"validation side effects: {len(validation_side_effects)}",
                *validation_failures,
            ],
            "Record the correct validation commands and make them pass."
            if validation_failures
            else "No action required.",
            ),
            [
                review_finding(
                    check="Validation Success",
                    severity=REVIEW_SEVERITY_CRITICAL,
                    summary="Recorded validation evidence is missing, failing, or mutates tracked files.",
                    details=validation_failures,
                    blocking=True,
                )
            ]
            if validation_failures
            else [],
        )
    )

    dependency_failures = [
        f"dependency #{item['issue']} is `{item['state']}`" for item in dependency_results if item["state"] != "closed"
    ]
    checklist.append(
        attach_review_findings(
            review_entry(
            "Dependency Correctness",
            REVIEW_STATUS_FAIL if dependency_failures else REVIEW_STATUS_PASS,
            "Declared dependency checks must be closed before review passes.",
            [
                f"recorded dependencies: {len(dependency_results)}",
                *dependency_failures,
            ],
            "Close or remove the unresolved dependency."
            if dependency_failures
            else "No action required.",
            ),
            [
                review_finding(
                    check="Dependency Correctness",
                    severity=REVIEW_SEVERITY_CRITICAL,
                    summary="The PR depends on unresolved issues.",
                    details=dependency_failures,
                    blocking=True,
                )
            ]
            if dependency_failures
            else [],
        )
    )

    documentation_status = REVIEW_STATUS_PASS if any(
        path_matches_pattern(path_value, "docs/**") for path_value in changed_files
    ) else REVIEW_STATUS_NOT_APPLICABLE
    checklist.append(
        attach_review_findings(
            review_entry(
            "Documentation Completeness",
            documentation_status,
            "Documentation changes should accompany workflow or operator-facing behavior changes when required.",
            [
                "documentation files changed"
                if documentation_status == REVIEW_STATUS_PASS
                else "no documentation files changed; automated review cannot infer whether docs were required from PR metadata alone",
            ],
            "Confirm whether docs are required and update them if necessary."
            if documentation_status == REVIEW_STATUS_NOT_APPLICABLE
            else "No action required.",
            ),
            [],
        )
    )

    unrelated_status = REVIEW_STATUS_NOT_APPLICABLE
    unrelated_evidence = [
        "automated review did not inspect diff semantics deeply enough to prove unrelated edits were absent"
    ]
    checklist.append(
        attach_review_findings(
            review_entry(
            "Unrelated Change Detection",
            unrelated_status,
            "The diff should avoid cleanup or refactors unrelated to the source issue.",
            unrelated_evidence,
            "Perform a human diff review for semantic unrelated changes.",
            ),
            [],
        )
    )

    follow_up_status = REVIEW_STATUS_FOLLOW_UP if follow_up_issues else REVIEW_STATUS_PASS
    follow_up_evidence = [f"structured follow-up entries: {len(follow_up_issues)}"]
    follow_up_action = (
        "Track the deferred work outside this PR and keep the current change scoped."
        if follow_up_issues
        else "No action required."
    )
    checklist.append(
        attach_review_findings(
            review_entry(
            "Follow-Up Issue Quality",
            follow_up_status,
            "Any deferred work in the PR body must use the structured follow-up format.",
            follow_up_evidence,
            follow_up_action,
            ),
            [
                review_finding(
                    check="Follow-Up Issue Quality",
                    severity=REVIEW_SEVERITY_MEDIUM,
                    summary="Deferred work was intentionally tracked outside the current PR.",
                    details=follow_up_evidence,
                    blocking=False,
                )
            ]
            if follow_up_issues
            else [],
        )
    )

    return finalize_review_log(
        pr=pr,
        repo=repo,
        source_issue=source_issue,
        run_validation_commands=run_validation_commands,
        changed_files=changed_files,
        follow_up_issues=follow_up_issues,
        recorded_validation_results=recorded_validation_results,
        checklist=checklist,
        validation_runs=validation_runs,
        validation_side_effects=validation_side_effects,
        review_cycle=review_cycle,
    )


def start_run(options: StartOptions) -> dict[str, Any]:
    ensure_gh_available()

    repository_root = repo_root()
    repo = resolve_repo(options.repo)
    issue = parse_issue(gh_issue_json(repo, options.issue_number))
    validate_issue_prompt(issue, extract_prompt(issue.body))
    dependencies = extract_dependencies(issue.body)
    dependency_rows = ensure_dependency_states(repo, dependencies)
    branch_name = build_branch_name(issue)
    base_branch = options.base_branch
    ensure_local_branch(base_branch)

    if options.no_worktree:
        ensure_clean_worktree()
        checkout_agent_branch(base_branch, branch_name)
        worktree_path = repository_root
        worktree_enabled = False
        worktree_root = None
    else:
        worktree_root = resolve_worktree_root(
            options.worktree_root,
            repo=repo,
            repository_root=repository_root,
        )
        branch_name = resolve_issue_worktree_branch(issue.number, branch_name, worktree_root)
        worktree_path = ensure_issue_worktree(
            base_branch,
            branch_name,
            worktree_root,
            issue_number=issue.number,
        )
        worktree_enabled = True

    existing = read_run_log(issue.number)
    validation_commands = discover_validation_commands(
        issue=issue,
        explicit_commands=options.validation_commands,
        existing_log=existing,
    )
    execution_mode = extract_execution_mode(issue.body)
    tracked_numbers = tracked_issue_numbers(issue) if execution_mode == EXECUTION_MODE_GITHUB_MUTATION else []
    tracked_snapshots = (
        collect_issue_snapshots(repo, tracked_numbers)
        if execution_mode == EXECUTION_MODE_GITHUB_MUTATION
        else []
    )

    existing_pr = dict(existing.get("pr") or {}) if existing else {}
    existing_review_cycle = normalize_review_cycle_payload(
        (existing or {}).get("review_cycle")
    )

    log_payload = {
        "issue": {
            "number": issue.number,
            "title": issue.title,
            "url": issue.url,
            "state": issue.state,
            "labels": issue.labels,
        },
        "repo": repo,
        "base_branch": base_branch,
        "branch": branch_name,
        "repository_root": str(repository_root),
        "worktree": {
            "enabled": worktree_enabled,
            "path": str(worktree_path),
            "root": str(worktree_root) if worktree_root is not None else None,
        },
        "started_at": now_iso(),
        "status": "started",
        "execution_mode": execution_mode,
        "dependencies": dependency_rows,
        "validation_commands": validation_commands,
        "allowed_paths": extract_path_block(issue.body, "Allowed paths"),
        "forbidden_paths": extract_path_block(issue.body, "Forbidden paths"),
        "tracked_issue_numbers": tracked_numbers,
        "tracked_issue_snapshots": tracked_snapshots,
        "tracked_issue_snapshots_after": [],
        "mutated_issues": [],
        "task_contract": {
            "commit_summary": resolve_commit_summary(issue),
            "expected_output": extract_contract_block(issue.body, "Expected output"),
            "acceptance_criteria": extract_contract_block(issue.body, "Acceptance criteria"),
        },
        "follow_up_issues": [],
        "follow_up_issue_config": {
            "create": options.create_follow_up_issues,
        },
        "created_follow_up_issues": list((existing or {}).get("created_follow_up_issues") or []),
        "review_cycle": existing_review_cycle,
        "execution_prompt": None,
        "review_delta": None,
        "pr": {
            "title": resolve_pr_title(issue, existing_pr.get("title")),
            "body_path": str(pr_body_path(issue.number)),
            "draft": bool(existing_pr.get("draft", True)),
            "url": existing_pr.get("url"),
            "number": existing_pr.get("number"),
        },
    }
    if existing and existing.get("design"):
        log_payload["design"] = existing["design"]
        log_payload["provider"] = "claude"
    write_json(run_log_path(issue.number), log_payload)
    return log_payload


def finish_run(log_payload: dict[str, Any], issue_number: int) -> tuple[dict[str, Any], Path, list[dict[str, Any]]]:
    worktree_path = ensure_logged_into_worktree(log_payload)
    branch_name = str(log_payload["branch"])
    active_branch = current_branch_in_dir(worktree_path)
    if active_branch != branch_name:
        if branch_belongs_to_issue(active_branch, issue_number):
            log_payload["branch"] = active_branch
            branch_name = active_branch
        else:
            raise OrchestratorError(
                f"Current branch is `{active_branch or '(detached HEAD)'}` but issue #{issue_number} "
                f"expects `{branch_name}`. Run finish from the issue worktree."
            )

    changed_files = combine_changed_files(log_payload["base_branch"], cwd=worktree_path)
    validate_paths(
        changed_files,
        log_payload.get("allowed_paths") or [],
        log_payload.get("forbidden_paths") or [],
    )

    validation_commands = log_payload.get("validation_commands") or []
    if not validation_commands:
        validation_commands = validation_commands_for_paths(changed_files)
        log_payload["validation_commands"] = validation_commands
    validation_results = run_validations(validation_commands, cwd=worktree_path) if validation_commands else []
    failed = [result for result in validation_results if not result["passed"]]
    mutated_issues: list[dict[str, Any]] = []
    if not failed:
        mutated_issues = validate_execution_outcome(log_payload, changed_files)
    status = "validated" if not failed else "validation_failed"
    if not failed and str(log_payload.get("execution_mode")) == EXECUTION_MODE_GITHUB_MUTATION:
        status = "github_mutation_validated"

    log_payload["status"] = status
    log_payload["finished_at"] = now_iso()
    log_payload["changed_files"] = changed_files
    log_payload["validation_results"] = validation_results
    log_payload["mutated_issues"] = mutated_issues

    pr_path = pr_body_path(issue_number)
    if pr_path.exists():
        existing_pr_body = pr_path.read_text(encoding="utf-8")
        log_payload["follow_up_issues"] = parse_follow_up_issues(existing_pr_body)
    pr_path.parent.mkdir(parents=True, exist_ok=True)
    pr_path.write_text(build_pr_body(log_payload), encoding="utf-8")
    log_payload["pr"]["body_path"] = str(pr_path)

    write_json(run_log_path(issue_number), log_payload)
    return log_payload, pr_path, failed


def run_codex_exec(prompt: str, worktree_path: Path, args: argparse.Namespace) -> dict[str, Any]:
    command = build_codex_exec_command(prompt, worktree_path, args)
    completed = run_command(command, cwd=worktree_path, capture_output=False, check=False)
    return {
        "command": shlex.join(command),
        "exit_code": completed.returncode,
        "worktree": str(worktree_path),
        "ran_at": now_iso(),
    }


def build_codex_exec_command(
    prompt: str, worktree_path: Path, args: argparse.Namespace
) -> list[str]:
    ensure_codex_available()
    command = ["codex", "exec", "--cd", str(worktree_path), "--sandbox", "danger-full-access"]
    if getattr(args, "model", None):
        command.extend(["--model", args.model])
    if getattr(args, "profile", None):
        command.extend(["--profile", args.profile])
    if getattr(args, "color", None):
        command.extend(["--color", args.color])
    command.extend(["--", prompt])
    return command


def print_json(payload: Any) -> None:
    json.dump(payload, sys.stdout, ensure_ascii=True, indent=2)
    sys.stdout.write("\n")


def command_select(args: argparse.Namespace) -> int:
    ensure_gh_available()
    repo = resolve_repo(args.repo)
    issues = gh_issue_list_json(repo, args.limit, args.labels)
    rows: list[dict[str, Any]] = []

    for issue_json in issues:
        issue = parse_issue(issue_json)
        dependencies = extract_dependencies(issue.body)
        blocking: list[int] = []
        for dependency in dependencies:
            dependency_payload = gh_issue_json(repo, dependency)
            dependency_state = dependency_payload["state"].lower()
            if ui_design.LABEL in normalize_issue_labels(dependency_payload.get("labels", [])):
                if not ui_design.dependency_approval(design_api(), repo, dependency):
                    blocking.append(dependency)
            elif dependency_state != "closed":
                blocking.append(dependency)
        rows.append(
            {
                "issue": issue.number,
                "title": issue.title,
                "url": issue.url,
                "dependencies": dependencies,
                "blocking_dependencies": blocking,
                "ready": not blocking,
            }
        )

    if args.json:
        print_json(rows)
        return 0

    ready_count = sum(1 for row in rows if row["ready"])
    for row in rows:
        status = "ready" if row["ready"] else "blocked"
        blocking = (
            ", ".join(f"#{value}" for value in row["blocking_dependencies"])
            if row["blocking_dependencies"]
            else "-"
        )
        print(f"#{row['issue']} [{status}] {row['title']}")
        print(f"  branch: agent/{row['issue']}-{slugify_issue_title(row['title'])}")
        print(f"  depends_on: {', '.join(f'#{value}' for value in row['dependencies']) or '-'}")
        print(f"  blocking: {blocking}")
        print(f"  url: {row['url']}")

    if ready_count == 0:
        if rows:
            print()
        print(build_no_executable_issues_message(rows, args.labels))

    return 0


def command_issue_normalizer(args: argparse.Namespace) -> int:
    ensure_gh_available()
    repo = resolve_repo(args.repo)
    limit = int(args.limit)
    labels = list(args.labels or ["agents"])
    apply_changes = not bool(getattr(args, "dry_run", False))
    requested_issue = int(args.issue) if getattr(args, "issue", None) is not None else None
    if requested_issue is not None:
        issues = [parse_issue(gh_issue_json(repo, requested_issue))]
    else:
        issues = [parse_issue(item) for item in gh_issue_list_json(repo, limit, labels)]
    normalization_rows: list[dict[str, Any]] = []
    normalized_issues: list[IssueContext] = []

    if not args.json:
        mode = "apply" if apply_changes else "dry-run"
        label_text = ", ".join(labels) if labels else "-"
        scope_text = f"issue #{requested_issue}" if requested_issue is not None else f"{len(issues)} issues"
        print(f"Starting issue-normalizer for {scope_text}")
        print(f"  repo: {repo}")
        print(f"  mode: {mode}")
        print(f"  labels: {label_text}")
        print(f"  limit: {limit}")

    for index, issue in enumerate(issues, start=1):
        if not args.json:
            print(f"[{index}/{len(issues)}] normalizing #{issue.number} {issue.title}")
        normalization = normalize_issue_for_execution(issue)
        applied = None
        current_issue = issue
        if not args.json:
            if normalization.successful:
                print(f"  normalized: yes")
            else:
                print(
                    "  normalized: no"
                    + (
                        f" ({'; '.join(normalization.ambiguities)})"
                        if normalization.ambiguities
                        else ""
                    )
                )
        if apply_changes:
            if not args.json:
                print("  applying issue updates...")
            applied = apply_issue_normalization(repo, issue, normalization)
            current_issue = parse_issue(gh_issue_json(repo, issue.number))
            if not args.json:
                changed_fields = ", ".join(applied.get("changed_fields") or []) or "-"
                print(f"  agent_ready: {applied.get('label_action') or '-'}")
                print(f"  changed_fields: {changed_fields}")
        normalized_issues.append(current_issue)
        normalization_rows.append(
            {
                "issue": issue.number,
                "successful": normalization.successful,
                "execution_mode": normalization.execution_mode,
                "commit_summary": normalization.commit_summary,
                "allowed_paths": normalization.allowed_paths,
                "forbidden_paths": normalization.forbidden_paths,
                "ambiguities": normalization.ambiguities,
                "applied": applied,
            }
        )

    scheduler_state = normalize_scheduler_state(read_scheduler_state())
    normalized, cycle = normalize_scheduler_issues(
        repo=repo,
        issues=normalized_issues,
        scheduler_state=scheduler_state,
    )
    rows: list[dict[str, Any]] = []
    normalization_by_issue = {item["issue"]: item for item in normalization_rows}
    for key in sorted(normalized, key=lambda value: int(value)):
        row = dict(normalized[key])
        row["normalization"] = normalization_by_issue.get(int(key), {})
        rows.append(row)

    if args.json:
        print_json(
            {
                "repo": repo,
                "cycle": cycle,
                "apply": apply_changes,
                "issues": rows,
            }
        )
        return 0

    for row in rows:
        print(f"#{row['number']} [{row['orchestration_state']}] {row['title']}")
        normalization = row.get("normalization") or {}
        print(f"  normalized: {'yes' if normalization.get('successful') else 'no'}")
        print(f"  branch: {row['branch']}")
        print(f"  dependencies: {', '.join(f'#{value}' for value in row['dependencies']) or '-'}")
        print(f"  blocked_by: {', '.join(f'#{value}' for value in row['blocked_by']) or '-'}")
        print(f"  reason: {row['blocked_reason'] or '-'}")
        ambiguities = normalization.get("ambiguities") or []
        print(f"  ambiguities: {'; '.join(ambiguities) if ambiguities else '-'}")
        applied = normalization.get("applied") or {}
        if apply_changes:
            print(f"  agent_ready: {applied.get('label_action') or '-'}")
            print(f"  changed_fields: {', '.join(applied.get('changed_fields') or []) or '-'}")
        print(f"  url: {row['url']}")
    if cycle:
        print()
        print("circular dependency detected:")
        print("  " + " -> ".join(f"#{value}" for value in cycle))
    return 0


def command_scheduler_worker(args: argparse.Namespace) -> int:
    result_path = scheduler_worker_result_path(args.worker_id)
    started_at = now_iso()
    exit_code = 1
    final_state = ISSUE_STATE_FAILED
    pr_number = None
    pr_url = None
    try:
        pipeline_args = argparse.Namespace(
            issue=args.issue,
            repo=args.repo,
            base=args.base,
            worktree_root=args.worktree_root,
            no_worktree=args.no_worktree,
            validation=args.validation,
            model=args.model,
            profile=args.profile,
            color=args.color,
            create_follow_up_issues=args.create_follow_up_issues,
            no_run_validations=args.no_run_validations,
            json=False,
        )
        exit_code = command_pipeline(pipeline_args)
        run_log = read_run_log(args.issue) or {}
        pr_payload = run_log.get("pr") or {}
        pr_number = pr_payload.get("number")
        pr_url = pr_payload.get("url")
        review_cycle = normalize_review_cycle_payload(run_log.get("review_cycle"))
        if exit_code == 0:
            final_state = ISSUE_STATE_WAITING_REVIEW
        elif review_cycle.get("escalation_required") or review_cycle.get("max_cycles_reached"):
            final_state = ISSUE_STATE_ESCALATED
        else:
            final_state = ISSUE_STATE_FAILED
        return exit_code
    finally:
        write_json(
            result_path,
            {
                "worker_id": args.worker_id,
                "issue": args.issue,
                "repo": args.repo,
                "started_at": started_at,
                "finished_at": now_iso(),
                "exit_code": exit_code,
                "final_state": final_state,
                "pr_number": pr_number,
                "pr_url": pr_url,
            },
        )


def command_scheduler(args: argparse.Namespace) -> int:
    ensure_gh_available()
    repo = resolve_repo(args.repo)
    labels = list(args.labels or ["agents"])
    limit = int(args.limit)
    max_parallel_agents = int(args.max_parallel_agents or configured_max_parallel_agents())
    poll_seconds = int(args.poll_seconds)
    watch_mode = bool(getattr(args, "watch", False))

    def scheduler_counts_line(current_state: dict[str, Any]) -> str:
        return (
            f"tracked={len(current_state.get('issues') or {})} "
            f"running={len(current_state.get('running') or [])} "
            f"ready={len(current_state.get('ready') or [])} "
            f"blocked={len(current_state.get('blocked') or [])} "
            f"completed={len(current_state.get('completed') or [])} "
            f"failed={len(current_state.get('failed') or [])} "
            f"escalated={len(current_state.get('escalated') or [])}"
        )

    def format_issue_queue(issue_ids: Sequence[int], max_items: int = 8) -> str:
        if not issue_ids:
            return "none"
        ordered_ids = sorted(int(issue_id) for issue_id in issue_ids)
        visible_ids = ordered_ids[:max_items]
        rendered = ",".join(f"#{issue_id}" for issue_id in visible_ids)
        remaining = len(ordered_ids) - len(visible_ids)
        if remaining > 0:
            rendered += f" ...(+{remaining})"
        return rendered

    with scheduler_lock():
        state = normalize_scheduler_state(read_scheduler_state())
        state["max_parallel_agents"] = max_parallel_agents
        state["label_filter"] = labels
        state["scheduler_mode"] = "watch" if watch_mode else "batch"
        state["watch"] = watch_mode
        state["watch_active"] = watch_mode
        if watch_mode and not state.get("watch_started_at"):
            state["watch_started_at"] = now_iso()
        if not watch_mode:
            state["watch_started_at"] = None
        state["watch_stopped_at"] = None
        state["stop_reason"] = None
        state["poll_seconds"] = poll_seconds

        try:
            while True:
                state["tick_count"] = int(state.get("tick_count") or 0) + 1
                state = refresh_scheduler_workers(state)
                issues = [parse_issue(item) for item in gh_issue_list_json(repo, limit, labels)]
                normalized, cycle = normalize_scheduler_issues(
                    repo=repo,
                    issues=issues,
                    scheduler_state=state,
                )
                state["issues"] = normalized
                state["last_tick_at"] = now_iso()
                state = rebuild_scheduler_indexes(state)

                active_workers = [
                    item for item in state.get("workers") or [] if isinstance(item, dict) and item.get("active")
                ]
                available_slots = max(0, max_parallel_agents - len(active_workers))
                ready_issue_ids = [
                    int(value)
                    for value in state.get("ready") or []
                    if int(value) not in {int(worker.get("issue") or 0) for worker in active_workers}
                ]

                if cycle:
                    for value in cycle:
                        issue_key = str(int(value))
                        issue_entry = dict(state["issues"].get(issue_key) or {})
                        if issue_entry:
                            issue_entry["orchestration_state"] = ISSUE_STATE_FAILED
                            issue_entry["blocked_reason"] = "circular dependency detected"
                            state["issues"][issue_key] = issue_entry
                    state = rebuild_scheduler_indexes(state)

                for issue_number in sorted(ready_issue_ids)[:available_slots]:
                    issue_entry = dict(state["issues"].get(str(issue_number)) or {})
                    if not issue_entry:
                        continue
                    worker_id = next_scheduler_worker_id(state)
                    worker = spawn_scheduler_worker(
                        issue_entry=issue_entry,
                        repo=repo,
                        base=args.base,
                        worktree_root=args.worktree_root,
                        no_worktree=args.no_worktree,
                        validation=args.validation,
                        model=args.model,
                        profile=args.profile,
                        color=args.color,
                        create_follow_up_issues=args.create_follow_up_issues,
                        no_run_validations=args.no_run_validations,
                        worker_id=worker_id,
                    )
                    state.setdefault("workers", []).append(worker)
                    issue_entry["orchestration_state"] = ISSUE_STATE_RUNNING
                    issue_entry["worker_id"] = worker_id
                    issue_entry["updated_at"] = now_iso()
                    state["issues"][str(issue_number)] = issue_entry
                    state = rebuild_scheduler_indexes(state)

                still_running = any(
                    isinstance(item, dict) and item.get("active") for item in state.get("workers") or []
                )
                has_ready = bool(state.get("ready"))
                if still_running or has_ready:
                    state["idle_since"] = None
                elif not state.get("idle_since"):
                    state["idle_since"] = now_iso()

                state = write_scheduler_state(state)

                if watch_mode and not args.json:
                    launched_ids = sorted(
                        int(worker.get("issue") or 0)
                        for worker in state.get("workers") or []
                        if isinstance(worker, dict)
                        and worker.get("active")
                        and int(worker.get("issue") or 0) in set(ready_issue_ids[:available_slots])
                    )
                    waiting_ids = [
                        int(value)
                        for value in state.get("ready") or []
                        if int(value) not in launched_ids
                    ]
                    failed_ids = [int(value) for value in state.get("failed") or []]
                    tick_line = (
                        f"[watch] tick={state.get('tick_count')} "
                        f"{scheduler_counts_line(state)}"
                    )
                    if waiting_ids:
                        tick_line += " waiting=" + format_issue_queue(waiting_ids)
                    if failed_ids:
                        tick_line += " failed_items=" + format_issue_queue(failed_ids)
                    if launched_ids:
                        tick_line += " launched=" + ",".join(f"#{issue_id}" for issue_id in launched_ids)
                    elif not still_running and not has_ready:
                        tick_line += " idle=true"
                    print(tick_line)

                if not watch_mode and not still_running and not has_ready:
                    state["watch_active"] = False
                    state["stop_reason"] = "completed"
                    state = write_scheduler_state(state)
                    break
                time.sleep(poll_seconds)
        except KeyboardInterrupt:
            state["watch_active"] = False
            state["watch_stopped_at"] = now_iso()
            state["stop_reason"] = "interrupted"
            state = write_scheduler_state(state)
            if not watch_mode:
                raise

    if args.json:
        print_json(state)
    else:
        if watch_mode and state.get("stop_reason") == "interrupted":
            print("Scheduler watch stopped")
        else:
            print("Scheduler run completed")
        print(f"  repo: {repo}")
        print(f"  mode: {state.get('scheduler_mode')}")
        print(f"  label_filter: {','.join(state.get('label_filter') or [])}")
        print(f"  tracked_issues: {len(state.get('issues') or {})}")
        print(f"  max_parallel_agents: {state['max_parallel_agents']}")
        print(f"  tick_count: {state.get('tick_count')}")
        print(f"  running: {len(state.get('running') or [])}")
        print(f"  ready: {len(state.get('ready') or [])}")
        print(f"  blocked: {len(state.get('blocked') or [])}")
        print(f"  completed: {len(state.get('completed') or [])}")
        print(f"  failed: {len(state.get('failed') or [])}")
        print(f"  escalated: {len(state.get('escalated') or [])}")

    if watch_mode and state.get("stop_reason") == "interrupted":
        return 0
    return 1 if state.get("failed") or state.get("escalated") else 0


def command_start(args: argparse.Namespace) -> int:
    log_payload = start_run(
        StartOptions(
            issue_number=args.issue,
            repo=args.repo,
            base_branch=args.base,
            worktree_root=args.worktree_root,
            no_worktree=args.no_worktree,
            validation_commands=args.validation or [],
            create_follow_up_issues=args.create_follow_up_issues,
        )
    )

    if args.json:
        print_json(log_payload)
    else:
        worktree_path = log_payload["worktree"]["path"]
        issue_number = log_payload["issue"]["number"]
        print(f"Started agent run for #{issue_number}")
        print(f"  repository: {log_payload['repo']}")
        print(f"  execution_mode: {log_payload.get('execution_mode', EXECUTION_MODE_REPO_MUTATION)}")
        print(f"  branch: {log_payload['branch']}")
        print(f"  worktree: {worktree_path}")
        print(f"  run_log: {run_log_path(issue_number)}")
        print("  validation_commands:")
        validation_commands = log_payload.get("validation_commands") or []
        if validation_commands:
            for command in validation_commands:
                print(f"    - {command}")
        else:
            print("    - none recorded")
    return 0


def command_status(args: argparse.Namespace) -> int:
    log_payload = read_run_log(args.issue)
    if not log_payload:
        raise OrchestratorError(f"No run log found for issue #{args.issue}.")

    if args.json:
        print_json(log_payload)
        return 0

    print(f"Issue #{log_payload['issue']['number']}: {log_payload['issue']['title']}")
    print(f"  status: {log_payload['status']}")
    print(f"  execution_mode: {log_payload.get('execution_mode', EXECUTION_MODE_REPO_MUTATION)}")
    print(f"  branch: {log_payload['branch']}")
    print(f"  base_branch: {log_payload['base_branch']}")
    worktree = log_payload.get("worktree") or {}
    if worktree.get("path"):
        print(f"  worktree: {worktree['path']}")
    print(f"  started_at: {log_payload['started_at']}")
    print(f"  run_log: {run_log_path(args.issue)}")

    validations = log_payload.get("validation_results", [])
    if validations:
        for result in validations:
            status = "passed" if result["passed"] else "failed"
            print(f"  validation: {result['command']} [{status}]")
    else:
        print("  validation: not run")
    return 0


def command_finish(args: argparse.Namespace) -> int:
    log_payload = read_run_log(args.issue)
    if not log_payload:
        raise OrchestratorError(f"No run log found for issue #{args.issue}.")
    log_payload, pr_path, failed = finish_run(log_payload, args.issue)
    create_follow_ups = bool(args.create_follow_up_issues) or bool(
        (log_payload.get("follow_up_issue_config") or {}).get("create")
    )

    if args.open_pr:
        if failed:
            raise OrchestratorError("Validation failed. Refusing to open a PR.")
        if (
            str(log_payload.get("execution_mode") or EXECUTION_MODE_REPO_MUTATION)
            == EXECUTION_MODE_GITHUB_MUTATION
            and not (log_payload.get("changed_files") or [])
        ):
            raise OrchestratorError(
                "GitHub mutation mode cannot treat a repository PR with no tracked changes as completion."
            )
        pr_info = create_or_update_pr(log_payload, pr_path)
        log_payload["pr"].update(pr_info)
        log_payload["status"] = "pr_opened"
        write_json(run_log_path(args.issue), log_payload)

    created_follow_ups: list[dict[str, Any]] = []
    if create_follow_ups and not failed:
        created_follow_ups = create_follow_up_issues(log_payload)
        if created_follow_ups:
            log_payload["status"] = "follow_up_issues_created"
            write_json(run_log_path(args.issue), log_payload)

    if args.json:
        print_json(log_payload)
    else:
        print(f"Finished agent run for #{args.issue}")
        print(f"  status: {log_payload['status']}")
        print(f"  execution_mode: {log_payload.get('execution_mode', EXECUTION_MODE_REPO_MUTATION)}")
        print(f"  changed_files: {len(log_payload.get('changed_files') or [])}")
        print(f"  mutated_issues: {len(log_payload.get('mutated_issues') or [])}")
        print(f"  pr_body: {pr_path}")
        if failed:
            print("  validation: failed")
        else:
            print("  validation: passed")
        print(f"  follow_up_issues_created: {len(created_follow_ups)}")
    return 0 if not failed else 1


def command_prompt(args: argparse.Namespace) -> int:
    ensure_gh_available()
    repo = resolve_repo(args.repo)
    issue = parse_issue(gh_issue_json(repo, args.issue))
    prompt = extract_prompt(issue.body)
    validate_issue_prompt(issue, prompt)

    if args.json:
        print_json(
            {
                "issue": issue.number,
                "title": issue.title,
                "url": issue.url,
                "prompt": prompt,
            }
        )
    else:
        print(prompt)
    return 0


def command_run(args: argparse.Namespace) -> int:
    if args.no_commit and not args.no_push:
        raise OrchestratorError("`run --no-commit` requires `--no-push` because there is no commit to push.")
    if args.no_push and not args.no_open_pr:
        raise OrchestratorError("`run --no-push` requires `--no-open-pr` because a PR cannot be opened before the branch is pushed.")

    repo = resolve_repo(args.repo)
    issue = parse_issue(gh_issue_json(repo, int(args.issue)))
    if ui_design.LABEL in issue.labels:
        return ui_design.run(design_api(), args, issue)
    validate_code_agent_issue(issue)

    log_payload = start_run(
        StartOptions(
            issue_number=args.issue,
            repo=repo,
            base_branch=args.base,
            worktree_root=args.worktree_root,
            no_worktree=args.no_worktree,
            validation_commands=args.validation or [],
            create_follow_up_issues=args.create_follow_up_issues,
        )
    )
    issue_number = int(log_payload["issue"]["number"])
    worktree_path = ensure_logged_into_worktree(log_payload)
    issue = parse_issue(gh_issue_json(str(log_payload["repo"]), issue_number))
    extracted_prompt = extract_prompt(issue.body)
    validate_issue_prompt(issue, extracted_prompt)
    if getattr(args, "review_delta", None) is not None:
        review_delta = load_review_delta(str(log_payload["repo"]), int(args.review_delta))
        validate_review_delta(log_payload, review_delta)
        log_payload["review_delta"] = review_delta
        log_payload["pr"].update(
            {
                "title": review_delta["pr"]["title"],
                "draft": bool(review_delta["pr"]["is_draft"]),
                "url": review_delta["pr"]["url"],
                "number": review_delta["pr"]["number"],
            }
        )
        prompt = build_rework_prompt(issue, extracted_prompt, review_delta)
    else:
        prompt = build_execution_prompt(issue, extracted_prompt)
    log_payload["execution_prompt"] = prompt
    log_payload["source_execution_prompt"] = extracted_prompt
    write_json(run_log_path(issue_number), log_payload)

    codex_result = run_codex_exec(prompt, worktree_path, args)
    log_payload["codex"] = codex_result
    log_payload["status"] = "codex_completed" if codex_result["exit_code"] == 0 else "codex_failed"
    write_json(run_log_path(issue_number), log_payload)
    if codex_result["exit_code"] != 0:
        raise OrchestratorError("Codex execution failed. Skipping validation, commit, push, and PR creation.")

    log_payload, pr_path, failed = finish_run(log_payload, issue_number)
    if failed:
        return 1

    execution_mode = str(log_payload.get("execution_mode") or EXECUTION_MODE_REPO_MUTATION)
    has_repo_changes = bool(log_payload.get("changed_files"))
    pending_changes = pending_worktree_changes(worktree_path) if not args.no_commit else []
    has_pending_changes = bool(pending_changes)
    idempotent_state = (
        idempotent_repo_completion_state(log_payload, cwd=worktree_path)
        if execution_mode != EXECUTION_MODE_GITHUB_MUTATION and not has_pending_changes and not args.no_commit
        else {
            "existing_pr": None,
            "has_existing_pr": False,
            "has_issue_commit": False,
            "is_valid": False,
        }
    )
    if idempotent_state["is_valid"]:
        log_payload["idempotent_completion"] = {
            "used": True,
            "pr_number": (idempotent_state["existing_pr"] or {}).get("number"),
            "pr_url": (idempotent_state["existing_pr"] or {}).get("url"),
            "issue_commit_detected": True,
            "completed_at": now_iso(),
        }
        existing_pr_number = (idempotent_state["existing_pr"] or {}).get("number")
        existing_pr_url = (idempotent_state["existing_pr"] or {}).get("url")
        if existing_pr_number is not None:
            log_payload["pr"]["number"] = existing_pr_number
        if existing_pr_url:
            log_payload["pr"]["url"] = existing_pr_url
        write_json(run_log_path(issue_number), log_payload)
    should_commit = not args.no_commit and has_pending_changes

    if not args.no_commit and not has_pending_changes and execution_mode != EXECUTION_MODE_GITHUB_MUTATION:
        if not idempotent_state["is_valid"]:
            raise OrchestratorError(
                "No pending changes were found after validation, and the branch is not in an idempotent "
                "completion state. Refusing to create an empty commit."
            )

    if should_commit:
        commit_message = build_commit_message(issue)
        commit_sha = commit_all_changes(worktree_path, commit_message)
        log_payload["commit"] = {
            "sha": commit_sha,
            "message": commit_message,
            "created_at": now_iso(),
        }
        log_payload["status"] = "committed"
        write_json(run_log_path(issue_number), log_payload)

    if not args.no_push:
        if args.no_commit:
            raise OrchestratorError("Cannot push without creating a commit. Remove `--no-push` or allow auto-commit.")
        if not should_commit:
            if execution_mode == EXECUTION_MODE_GITHUB_MUTATION:
                args.no_open_pr = True
            elif idempotent_state["is_valid"]:
                log_payload["status"] = "validated"
                write_json(run_log_path(issue_number), log_payload)
            else:
                raise OrchestratorError("Cannot push without creating a commit. Remove `--no-push` or allow auto-commit.")
        else:
            push_branch(worktree_path, str(log_payload["branch"]))
            log_payload["push"] = {"remote": "origin", "branch": log_payload["branch"], "pushed_at": now_iso()}
            log_payload["status"] = "pushed"
            write_json(run_log_path(issue_number), log_payload)

    if not args.no_open_pr:
        if not has_repo_changes:
            if execution_mode == EXECUTION_MODE_GITHUB_MUTATION:
                raise OrchestratorError(
                    "GitHub mutation mode cannot treat a repository PR with no tracked changes as completion."
                )
            if not idempotent_state["is_valid"]:
                raise OrchestratorError("Cannot open a PR without tracked repository changes.")
        pr_path.write_text(build_pr_body(log_payload), encoding="utf-8")
        pr_info = create_or_update_pr(log_payload, pr_path)
        log_payload["pr"].update(pr_info)
        log_payload["status"] = "pr_opened"
        write_json(run_log_path(issue_number), log_payload)

    created_follow_ups: list[dict[str, Any]] = []
    if bool(args.create_follow_up_issues) or bool(
        (log_payload.get("follow_up_issue_config") or {}).get("create")
    ):
        created_follow_ups = create_follow_up_issues(log_payload)
        if created_follow_ups:
            log_payload["status"] = "follow_up_issues_created"
            write_json(run_log_path(issue_number), log_payload)

    if args.json:
        print_json(log_payload)
    else:
        print(f"Completed agent run for #{issue_number}")
        print(f"  execution_mode: {execution_mode}")
        print(f"  branch: {log_payload['branch']}")
        print(f"  worktree: {worktree_path}")
        print(f"  validation: passed")
        print(f"  changed_files: {len(log_payload.get('changed_files') or [])}")
        print(f"  mutated_issues: {len(log_payload.get('mutated_issues') or [])}")
        if log_payload.get("commit", {}).get("sha"):
            print(f"  commit: {log_payload['commit']['sha']}")
        if log_payload.get("pr", {}).get("url"):
            print(f"  pr: {log_payload['pr']['url']}")
        print(f"  follow_up_issues_created: {len(created_follow_ups)}")
    return 0


def command_review(args: argparse.Namespace) -> int:
    ensure_gh_available()
    repo = resolve_repo(args.repo)
    pr = parse_pull_request(gh_pr_json(repo, args.pr))
    source_issue = extract_source_issue_number_from_pr_body(pr.body)
    source_log = (read_run_log(source_issue) or {}) if source_issue is not None else {}
    if ui_design.LABEL in pr.labels or source_log.get("provider") == "claude":
        snapshot = ui_design.review_snapshot(design_api(), repo, pr.number)
        result = {"pr": pr.number, "design_approval": "human-only",
                  "approved": snapshot["approved"], "merged": snapshot["merged"],
                  "approval": snapshot["approval"]}
        print_json(result)
        return 0
    review_log = review_pull_request(
        pr,
        repo=repo,
        run_validation_commands=not args.no_run_validations,
    )
    review_pr_metadata = sync_review_escalation_pr_metadata(repo, pr, review_log)
    review_ready_state = sync_review_ready_for_review(repo, pr, review_log)
    review_log["pr_update"] = {
        "escalation": review_pr_metadata,
        "ready_for_review": review_ready_state,
    }
    if not review_ready_state["draft_after"]:
        review_log["pr"]["is_draft"] = False
    review_log["review_cycle"]["title_prefix_applied"] = bool(
        review_log["review_cycle"].get("title_prefix_required")
        and str(review_pr_metadata["title_after"]).startswith(HUMAN_REVIEW_TITLE_PREFIX)
    )
    review_log["review_cycle"]["escalation_pr_title"] = review_pr_metadata["title_after"]
    review_log["structured_summary"] = normalize_review_summary(review_log)
    write_json(review_cycle_state_path(pr.number), review_log["review_cycle"])
    sync_review_cycle_to_run_log(
        review_log.get("source_issue"),
        review_log["review_cycle"],
    )
    sync_review_pr_draft_to_run_log(
        review_log.get("source_issue"),
        bool(review_log["pr"]["is_draft"]),
    )
    Path(review_log["summary_path"]).write_text(build_review_summary(review_log), encoding="utf-8")
    write_json(Path(review_log["log_path"]), review_log)

    if args.json:
        print_json(review_log)
    else:
        print(f"Reviewed PR #{pr.number}")
        print(f"  outcome: {review_log['overall_outcome']}")
        print(f"  pr: {pr.url}")
        print(f"  changed_files: {len(review_log.get('changed_files') or [])}")
        print(
            f"  blocking_findings: {len([item for item in review_log.get('findings') or [] if item.get('blocking')])}"
        )
        print(
            f"  non_blocking_findings: {len([item for item in review_log.get('findings') or [] if not item.get('blocking')])}"
        )
        print(f"  validation_re_runs: {len(review_log.get('validation_runs') or [])}")
        print(f"  review_summary: {review_log['summary_path']}")
        print(f"  review_log: {review_log['log_path']}")
    return 0 if review_log["overall_outcome"] != REVIEW_STATUS_FAIL else 1


def command_pipeline(args: argparse.Namespace) -> int:
    def build_run_args(review_delta: int | None = None) -> argparse.Namespace:
        return argparse.Namespace(
            issue=args.issue,
            repo=args.repo,
            base=args.base,
            worktree_root=args.worktree_root,
            no_worktree=args.no_worktree,
            validation=args.validation,
            model=args.model,
            profile=args.profile,
            color=args.color,
            no_commit=False,
            no_push=False,
            no_open_pr=False,
            create_follow_up_issues=args.create_follow_up_issues,
            review_delta=review_delta,
            json=False,
        )

    try:
        with contextlib.redirect_stdout(io.StringIO()) if args.json else contextlib.nullcontext():
            run_result = command_run(build_run_args())
    except OrchestratorError:
        sync_pipeline_to_run_log(
            args.issue,
            code_agent_status=PIPELINE_STAGE_STATUS_FAILED,
            review_agent_status=PIPELINE_STAGE_STATUS_SKIPPED,
            review_reason="Skipped because code-agent did not complete successfully.",
        )
        raise

    run_log = read_run_log(args.issue)
    if run_result != 0:
        sync_pipeline_to_run_log(
            args.issue,
            code_agent_status=PIPELINE_STAGE_STATUS_FAILED,
            review_agent_status=PIPELINE_STAGE_STATUS_SKIPPED,
            review_reason="Skipped because code-agent validation or PR creation failed.",
        )
        return run_result
    if not run_log:
        raise OrchestratorError(f"No run log found for issue #{args.issue} after code-agent completed.")
    if run_log.get("provider") == "claude":
        if args.json:
            print_json(run_log)
        return 0  # The human feedback loop resumes on the next invocation or scheduler tick.

    pr_number = run_log.get("pr", {}).get("number")
    if pr_number is None:
        raise OrchestratorError(
            "The code-agent run completed without recording a PR number. "
            "Review-agent requires a generated PR."
        )

    sync_pipeline_to_run_log(
        args.issue,
        code_agent_status=PIPELINE_STAGE_STATUS_COMPLETED,
        review_agent_status=PIPELINE_STAGE_STATUS_PENDING,
        pr_number=int(pr_number),
    )
    review_log: dict[str, Any] | None = None

    while True:
        review_args = argparse.Namespace(
            repo=run_log["repo"],
            pr=int(pr_number),
            no_run_validations=args.no_run_validations,
            json=False,
        )
        try:
            with contextlib.redirect_stdout(io.StringIO()) if args.json else contextlib.nullcontext():
                review_result = command_review(review_args)
        except OrchestratorError:
            sync_pipeline_to_run_log(
                args.issue,
                code_agent_status=PIPELINE_STAGE_STATUS_COMPLETED,
                review_agent_status=PIPELINE_STAGE_STATUS_FAILED,
                pr_number=int(pr_number),
            )
            raise

        review_log = read_review_log(int(pr_number))
        if not review_log:
            raise OrchestratorError(
                f"Review-agent did not record a structured review log for PR #{pr_number}."
            )
        review_cycle = normalize_review_cycle_payload(review_log.get("review_cycle"))

        if review_log["overall_outcome"] != REVIEW_STATUS_FAIL:
            sync_pipeline_to_run_log(
                args.issue,
                code_agent_status=PIPELINE_STAGE_STATUS_COMPLETED,
                review_agent_status=PIPELINE_STAGE_STATUS_COMPLETED,
                pr_number=int(pr_number),
            )
            break

        if review_cycle.get("escalation_required") or review_cycle.get("max_cycles_reached"):
            sync_pipeline_to_run_log(
                args.issue,
                code_agent_status=PIPELINE_STAGE_STATUS_COMPLETED,
                review_agent_status=PIPELINE_STAGE_STATUS_FAILED,
                pr_number=int(pr_number),
                review_reason=str(review_cycle.get("next_action") or "Automated review cycles were exhausted."),
            )
            if args.json:
                pipeline_run_log = read_run_log(args.issue) or {}
                print_json(
                    {
                        "pipeline": pipeline_run_log.get("pipeline") or {},
                        "run": pipeline_run_log,
                        "review": review_log,
                    }
                )
            return 1

        sync_pipeline_to_run_log(
            args.issue,
            code_agent_status=PIPELINE_STAGE_STATUS_COMPLETED,
            review_agent_status=PIPELINE_STAGE_STATUS_REWORK_REQUIRED,
            pr_number=int(pr_number),
            review_reason=str(review_cycle.get("next_action") or "Review findings require remediation."),
        )

        try:
            with contextlib.redirect_stdout(io.StringIO()) if args.json else contextlib.nullcontext():
                rerun_result = command_run(build_run_args(review_delta=int(pr_number)))
        except OrchestratorError:
            sync_pipeline_to_run_log(
                args.issue,
                code_agent_status=PIPELINE_STAGE_STATUS_FAILED,
                review_agent_status=PIPELINE_STAGE_STATUS_REWORK_REQUIRED,
                pr_number=int(pr_number),
                review_reason="Rework-mode failed before a new review cycle could start.",
            )
            raise

        run_log = read_run_log(args.issue)
        if rerun_result != 0:
            sync_pipeline_to_run_log(
                args.issue,
                code_agent_status=PIPELINE_STAGE_STATUS_FAILED,
                review_agent_status=PIPELINE_STAGE_STATUS_REWORK_REQUIRED,
                pr_number=int(pr_number),
                review_reason="Rework-mode validation, commit, push, or PR update failed.",
            )
            return rerun_result
        if not run_log:
            raise OrchestratorError(f"No run log found for issue #{args.issue} after rework-mode completed.")

        pr_number = run_log.get("pr", {}).get("number")
        if pr_number is None:
            raise OrchestratorError(
                "Rework-mode completed without recording a PR number. "
                "Review continuity requires the existing PR."
            )

        sync_pipeline_to_run_log(
            args.issue,
            code_agent_status=PIPELINE_STAGE_STATUS_COMPLETED,
            review_agent_status=PIPELINE_STAGE_STATUS_PENDING,
            pr_number=int(pr_number),
        )

    if args.json:
        pipeline_run_log = read_run_log(args.issue) or {}
        print_json(
            {
                "pipeline": pipeline_run_log.get("pipeline") or {},
                "run": pipeline_run_log,
                "review": review_log or {},
            }
        )
    return 0


def command_check_path_matching(args: argparse.Namespace) -> int:
    results: list[dict[str, Any]] = []

    for case in path_match_self_check_cases():
        matched = path_matches_pattern(case["path"], case["pattern"])
        results.append(
            {
                **case,
                "matched": matched,
                "passed": matched == case["expected"],
            }
        )

    failed = [result for result in results if not result["passed"]]

    if args.json:
        print_json({"passed": not failed, "results": results})
    else:
        for result in results:
            status = "passed" if result["passed"] else "failed"
            print(
                f"{status}: {result['path']} {'matched' if result['matched'] else 'did not match'} "
                f"{result['pattern']} (expected {result['expected']})"
            )

    if failed:
        raise OrchestratorError("Path matching self-check failed.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Agman: standalone orchestration for Codex development and Claude UI design."
    )
    parser.add_argument("-C", "--project", help="Local target Git checkout (defaults to the current directory).")
    parser.add_argument("--config", help="Configuration JSON path, relative to the invocation directory.")
    parser.add_argument(
        "--max-iterations", type=int,
        help="Maximum review iterations for new runs (positive integer; default: 3).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    select_parser = subparsers.add_parser(
        "select",
        help="List candidate issues and whether dependency checks currently allow execution.",
    )
    select_parser.add_argument("--repo", help="GitHub repository in owner/name format.")
    select_parser.add_argument(
        "--label",
        dest="labels",
        action="append",
        default=["agents", "agent-ready"],
        help="Issue label filter. Repeat to add more labels.",
    )
    select_parser.add_argument("--limit", type=int, default=20, help="Maximum issues to inspect.")
    select_parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    select_parser.set_defaults(func=command_select)

    normalize_parser = subparsers.add_parser(
        "issue-normalizer",
        help="Normalize issue metadata into explicit orchestration readiness states.",
    )
    normalize_parser.add_argument("--repo", help="GitHub repository in owner/name format.")
    normalize_parser.add_argument(
        "--label",
        dest="labels",
        action="append",
        default=["agents"],
        help="Issue label filter. Repeat to add more labels.",
    )
    normalize_parser.add_argument(
        "--issue",
        type=int,
        help="Normalize a specific issue number instead of scanning by label.",
    )
    normalize_parser.add_argument("--limit", type=int, default=100, help="Maximum issues to inspect.")
    normalize_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report normalization results without mutating GitHub issues.",
    )
    normalize_parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    normalize_parser.set_defaults(func=command_issue_normalizer)

    start_parser = subparsers.add_parser(
        "start",
        help="Check dependencies, create or reuse the issue worktree, and record the run.",
    )
    start_parser.add_argument("issue", type=int, help="Issue number to start.")
    start_parser.add_argument("--repo", help="GitHub repository in owner/name format.")
    start_parser.add_argument("--base", default="main", help="Base branch for the agent branch.")
    start_parser.add_argument(
        "--worktree-root",
        help="Root directory that stores dedicated issue worktrees.",
    )
    start_parser.add_argument(
        "--no-worktree",
        action="store_true",
        help="Use the legacy in-place branch workflow instead of a dedicated worktree.",
    )
    start_parser.add_argument(
        "--validation",
        action="append",
        help="Validation command to record for the run. Repeat for multiple commands.",
    )
    start_parser.add_argument(
        "--create-follow-up-issues",
        action="store_true",
        help="Record that structured follow-up entries should be created as GitHub issues during finish or run.",
    )
    start_parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    start_parser.set_defaults(func=command_start)

    status_parser = subparsers.add_parser(
        "status",
        help="Inspect the recorded status of an agent run.",
    )
    status_parser.add_argument("issue", type=int, help="Issue number to inspect.")
    status_parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    status_parser.set_defaults(func=command_status)

    prompt_parser = subparsers.add_parser(
        "prompt",
        help="Extract the `## Agent Execution Prompt` section from a GitHub issue.",
    )
    prompt_parser.add_argument("issue", type=int, help="Issue number to inspect.")
    prompt_parser.add_argument("--repo", help="GitHub repository in owner/name format.")
    prompt_parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    prompt_parser.set_defaults(func=command_prompt)

    finish_parser = subparsers.add_parser(
        "finish",
        help="Run finish checks from the issue branch or worktree and prepare PR metadata.",
    )
    finish_parser.add_argument("issue", type=int, help="Issue number to finish.")
    finish_parser.add_argument(
        "--open-pr",
        action="store_true",
        help="Open a draft PR after successful validation.",
    )
    finish_parser.add_argument(
        "--create-follow-up-issues",
        action="store_true",
        help="Create GitHub issues from structured follow-up entries in the PR body draft after successful validation.",
    )
    finish_parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    finish_parser.set_defaults(func=command_finish)

    run_parser = subparsers.add_parser(
        "run",
        help="Execute Codex development or Claude ui-design, validate, and publish a PR.",
    )
    run_parser.add_argument("issue", type=int, help="Issue number to execute.")
    run_parser.add_argument("--repo", help="GitHub repository in owner/name format.")
    run_parser.add_argument("--base", default="main", help="Base branch for the agent branch.")
    run_parser.add_argument(
        "--worktree-root",
        help="Root directory that stores dedicated issue worktrees.",
    )
    run_parser.add_argument(
        "--no-worktree",
        action="store_true",
        help="Use the legacy in-place branch workflow instead of a dedicated worktree.",
    )
    run_parser.add_argument(
        "--validation",
        action="append",
        help="Validation command to record for the run. Repeat for multiple commands.",
    )
    run_parser.add_argument("--model", help="Model for the selected agent; ui_design.model takes precedence for Claude.")
    run_parser.add_argument("--profile", help="Codex config profile to use for `codex exec`.")
    run_parser.add_argument(
        "--color",
        choices=["always", "never", "auto"],
        default="auto",
        help="Color mode for `codex exec` output.",
    )
    run_parser.add_argument(
        "--no-commit",
        action="store_true",
        help="Stop after successful validation without creating a commit.",
    )
    run_parser.add_argument(
        "--no-push",
        action="store_true",
        help="Create the commit but do not push the branch.",
    )
    run_parser.add_argument(
        "--no-open-pr",
        action="store_true",
        help="Push the branch but do not create or update a draft PR.",
    )
    run_parser.add_argument(
        "--create-follow-up-issues",
        action="store_true",
        help="Create GitHub issues from structured follow-up entries recorded in the PR body draft.",
    )
    run_parser.add_argument(
        "--review-delta",
        type=int,
        help="Reuse structured review-agent output and inline review comments from an existing PR during the code-agent rework pass.",
    )
    run_parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    run_parser.set_defaults(func=command_run)

    pipeline_parser = subparsers.add_parser(
        "agent-pipeline",
        help="Run code-agent end-to-end, then review the generated PR with review-agent.",
    )
    pipeline_parser.add_argument("issue", type=int, help="Issue number to execute.")
    pipeline_parser.add_argument("--repo", help="GitHub repository in owner/name format.")
    pipeline_parser.add_argument("--base", default="main", help="Base branch for the agent branch.")
    pipeline_parser.add_argument(
        "--worktree-root",
        help="Root directory that stores dedicated issue worktrees.",
    )
    pipeline_parser.add_argument(
        "--no-worktree",
        action="store_true",
        help="Use the legacy in-place branch workflow instead of a dedicated worktree.",
    )
    pipeline_parser.add_argument(
        "--validation",
        action="append",
        help="Validation command to record for the run. Repeat for multiple commands.",
    )
    pipeline_parser.add_argument("--model", help="Model for the selected agent; ui_design.model takes precedence for Claude.")
    pipeline_parser.add_argument("--profile", help="Codex config profile to use for `codex exec`.")
    pipeline_parser.add_argument(
        "--color",
        choices=["always", "never", "auto"],
        default="auto",
        help="Color mode for `codex exec` output.",
    )
    pipeline_parser.add_argument(
        "--create-follow-up-issues",
        action="store_true",
        help="Create GitHub issues from structured follow-up entries recorded in the PR body draft.",
    )
    pipeline_parser.add_argument(
        "--no-run-validations",
        action="store_true",
        help="Skip re-running validation commands recorded in the generated PR during review-agent.",
    )
    pipeline_parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    pipeline_parser.set_defaults(func=command_pipeline)

    scheduler_parser = subparsers.add_parser(
        "scheduler",
        help="Run the dependency-aware bounded parallel multi-agent scheduler.",
    )
    scheduler_parser.add_argument("--repo", help="GitHub repository in owner/name format.")
    scheduler_parser.add_argument("--base", default="main", help="Base branch for agent branches.")
    scheduler_parser.add_argument(
        "--worktree-root",
        help="Root directory that stores dedicated issue worktrees.",
    )
    scheduler_parser.add_argument(
        "--no-worktree",
        action="store_true",
        help="Use the legacy in-place branch workflow instead of dedicated worktrees.",
    )
    scheduler_parser.add_argument(
        "--label",
        dest="labels",
        action="append",
        default=None,
        help="Issue label filter. Repeat to add more labels.",
    )
    scheduler_parser.add_argument("--limit", type=int, default=100, help="Maximum issues to inspect per scheduling tick.")
    scheduler_parser.add_argument(
        "--max-parallel-agents",
        type=int,
        default=DEFAULT_MAX_PARALLEL_AGENTS,
        help="Maximum number of concurrently active agent pipelines.",
    )
    scheduler_parser.add_argument(
        "--poll-seconds",
        type=int,
        default=5,
        help="Polling delay between scheduling ticks while workers are active.",
    )
    scheduler_parser.add_argument(
        "--watch",
        action="store_true",
        help="Keep polling after the queue drains until interrupted manually.",
    )
    scheduler_parser.add_argument(
        "--validation",
        action="append",
        help="Validation command to pass through to worker pipelines. Repeat for multiple commands.",
    )
    scheduler_parser.add_argument("--model", help="Worker model; use ui_design.model to select a separate Claude model.")
    scheduler_parser.add_argument("--profile", help="Codex config profile for worker runs.")
    scheduler_parser.add_argument(
        "--color",
        choices=["always", "never", "auto"],
        default="auto",
        help="Color mode for worker `codex exec` output.",
    )
    scheduler_parser.add_argument(
        "--create-follow-up-issues",
        action="store_true",
        help="Create GitHub issues from structured follow-up entries recorded by worker PR bodies.",
    )
    scheduler_parser.add_argument(
        "--no-run-validations",
        action="store_true",
        help="Skip re-running validation commands during worker review-agent passes.",
    )
    scheduler_parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    scheduler_parser.set_defaults(func=command_scheduler)

    cleanup_parser = subparsers.add_parser(
        "agent-cleanup",
        help="Inspect and optionally remove inactive issue worktrees that no longer need to stay on disk.",
    )
    cleanup_parser.add_argument("--repo", help="GitHub repository in owner/name format.")
    cleanup_parser.add_argument(
        "--apply",
        action="store_true",
        help="Remove eligible worktrees. Without this flag the command only prints the cleanup plan.",
    )
    cleanup_parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    cleanup_parser.set_defaults(func=command_cleanup)

    review_parser = subparsers.add_parser(
        "review-agent",
        aliases=["review"],
        help="Review an existing PR, optionally re-run recorded validations, and write a structured review summary.",
    )
    review_parser.add_argument("pr", type=int, help="Pull request number to review.")
    review_parser.add_argument("--repo", help="GitHub repository in owner/name format.")
    review_parser.add_argument(
        "--no-run-validations",
        action="store_true",
        help="Skip re-running validation commands recorded in the PR body.",
    )
    review_parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    review_parser.set_defaults(func=command_review)

    check_path_parser = subparsers.add_parser(
        "check-path-matching",
        help="Run focused self-checks for allowed and forbidden path glob matching.",
    )
    check_path_parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    check_path_parser.set_defaults(func=command_check_path_matching)

    worker_parser = subparsers.add_parser(
        "scheduler-worker",
        help=argparse.SUPPRESS,
    )
    worker_parser.add_argument("issue", type=int, help=argparse.SUPPRESS)
    worker_parser.add_argument("--repo", required=True, help=argparse.SUPPRESS)
    worker_parser.add_argument("--base", default="main", help=argparse.SUPPRESS)
    worker_parser.add_argument("--worktree-root", help=argparse.SUPPRESS)
    worker_parser.add_argument("--no-worktree", action="store_true", help=argparse.SUPPRESS)
    worker_parser.add_argument("--validation", action="append", help=argparse.SUPPRESS)
    worker_parser.add_argument("--model", help=argparse.SUPPRESS)
    worker_parser.add_argument("--profile", help=argparse.SUPPRESS)
    worker_parser.add_argument("--color", choices=["always", "never", "auto"], default="auto", help=argparse.SUPPRESS)
    worker_parser.add_argument("--create-follow-up-issues", action="store_true", help=argparse.SUPPRESS)
    worker_parser.add_argument("--no-run-validations", action="store_true", help=argparse.SUPPRESS)
    worker_parser.add_argument("--worker-id", type=int, required=True, help=argparse.SUPPRESS)
    worker_parser.set_defaults(func=command_scheduler_worker)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        if args.max_iterations is not None:
            if args.max_iterations <= 0:
                raise OrchestratorError("`--max-iterations` must be an integer greater than zero.")
            # Workers inherit the same limit without requiring another CLI argument.
            os.environ[MAX_REVIEW_CYCLES_ENV] = str(args.max_iterations)
        # Pin external configuration before changing directories. Workers inherit it.
        config_override = args.config or os.environ.get(CONFIG_ENV, "").strip()
        if config_override:
            os.environ[CONFIG_ENV] = str(Path(config_override).expanduser().resolve())
        if args.project:
            project = Path(args.project).expanduser().resolve()
            if not project.is_dir():
                raise OrchestratorError(f"Project directory does not exist: {project}")
            os.chdir(project)
        if args.command != "check-path-matching":
            os.chdir(repo_root())
            load_validation_config()
            configured_max_review_cycles()
        return args.func(args)
    except OrchestratorError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as exc:
        command = shlex.join(exc.cmd) if isinstance(exc.cmd, list) else str(exc.cmd)
        stderr = exc.stderr.strip() if exc.stderr else ""
        if stderr:
            print(f"error: command failed: {command}\n{stderr}", file=sys.stderr)
        else:
            print(f"error: command failed: {command}", file=sys.stderr)
        return exc.returncode or 1


if __name__ == "__main__":
    sys.exit(main())
